import math
import re
import time
from sklearn.metrics.pairwise import cosine_similarity

from paper_agent.contracts import SearchResult
from .index import EvidenceIndex
from .variants import from_environment

METHODS = ("Baseline","Rewrite","Section","Combined")
# Query rules use the English original. Section labels come from A's chunk or a page-local join.
RULES = [
    (r"accuracy|performance|result|baseline|benchmark|ablation|evaluation", r"experiment|result|ablation|evaluation"),
    (r"method|architecture|approach|how|train|framework|learn", r"method|approach|framework|architecture|prompt tuning"),
    (r"background|motivat|prior|related", r"introduction|related work|background")
]


def source_intent(question):
    """Read only the question wording. Numeric requests keep the baseline ranking."""
    figure = re.search(r"\bfig(?:ure)?\.?\s*(\d+)\b", question, re.I)
    if figure:
        return "figure", figure.group(1)
    ordinal = re.search(r"\b(first|second|third|fourth) figure\b", question, re.I)
    if ordinal:
        return "figure", str(("first", "second", "third", "fourth").index(ordinal.group(1).lower()) + 1)
    if re.search(r"\b(accuracy|results?|scores?|datasets?|baselines?|entries|figures?|diagrams?|captions?|percent|averag\w*|shot|table)\b|\d", question, re.I):
        return "", ""
    if re.search(r"\b(how|why|compare|mechanism|architecture|methods?)\b", question, re.I):
        return "explanation", ""
    return "", ""


class RankedEvidenceSearch:
    def __init__(self, store, paper_ids, method="Baseline", threshold=0., bonus=.05, variants=None):
        if method not in (*METHODS, "SourceAware") or not all(math.isfinite(x) and x >= 0 for x in (threshold,bonus)):
            raise ValueError("invalid ranking configuration")
        self.store, self.method = store, method
        self.threshold, self.bonus = threshold, bonus
        self.variants = variants or from_environment()
        start = time.perf_counter()
        self.index = EvidenceIndex(store,paper_ids)
        self.build_seconds = time.perf_counter()-start

    def search_evidence(self, question: str, paper_ids: list[str], top_k: int = 5) -> SearchResult:
        if not isinstance(question,str) or not question.strip() or type(top_k) is not int or top_k<1:
            raise ValueError("nonempty question and positive integer top_k required")
        if not isinstance(paper_ids,list) or not paper_ids or any(not isinstance(p,str) for p in paper_ids) or len(set(paper_ids))!=len(paper_ids):
            raise ValueError("select a nonempty list of distinct paper IDs")
        for p in paper_ids:
            if p not in self.index.versions:
                raise KeyError(p)
        english = question.strip()
        strategy = "tfidf_"+self.method.lower()
        self.last = dict(question=question,english=english,rewrite=None,events=[],scores={})
        if re.search(r"[\u3400-\u9fff]",english):
            english,event = self.variants.get("translate",english)
            self.last["english"] = english
            self.last["events"].append(event)
            if not english:
                return SearchResult([],list(paper_ids),[],strategy+"_translation_unavailable")
        queries = [english]
        if self.method in ("Rewrite","Combined"):
            rewrite,event = self.variants.get("rewrite",english)
            self.last["events"].append(event)
            self.last["rewrite"] = rewrite
            if rewrite:
                queries.append(rewrite)
            else:
                strategy += "_original_fallback"
        ix = self.index
        if ix.matrix is None:
            return SearchResult([],list(paper_ids),[],strategy)
        rows = [i for i,e in enumerate(ix.entries) if e.paper in paper_ids]
        if not rows:
            return SearchResult([],list(paper_ids),[],strategy)
        sims = cosine_similarity(ix.vectorizer.transform(queries),ix.matrix[rows]).max(axis=0)
        section_rule = next((s for q,s in RULES if re.search(q,english,re.I)),None)
        intent, number = source_intent(english) if self.method == "SourceAware" else ("", "")
        candidates = []
        for i,lex in zip(rows,sims):
            if lex <= 0 or lex < self.threshold:
                continue
            e = ix.entries[i]
            match = self.method in ("Section","Combined") and section_rule and re.search(section_rule,e.section,re.I)
            boost = self.bonus if match else 0.
            if intent == "figure" and e.figure_number == number:
                boost = 0.25
            elif intent == "explanation" and e.source_kind in ("table_cell", "table", "caption", "figure", "figure_region"):
                boost = -0.65 * float(lex)
            candidates.append((float(lex)+boost,e,float(lex),boost))
        candidates.sort(key=lambda item:(-item[0],item[1].key))
        best = {}
        for item in candidates:
            best.setdefault(item[1].paper,item)
        selected = list(best.values())[:top_k]
        reserved = {e.key for _,e,_,_ in selected}
        selected.extend([item for item in candidates if item[1].key not in reserved][:top_k-len(selected)])
        evidence = []
        for score,e,lex,boost in selected:
            source = self.store.get_evidence(e.key)
            if source["source_version"]!=e.version:
                raise ValueError("A version changed; rebuild the search factory")
            record = dict(source,score=score)
            if e.aliases:
                record["aliases"] = sorted(set(source.get("aliases",[])).union(e.aliases))
            evidence.append(record)
            self.last["scores"][e.key] = dict(lexical=lex,bonus=boost,score=score)
        returned = {d["paper_id"] for d in evidence}
        return SearchResult(evidence,[p for p in paper_ids if p not in best],
                            [p for p in paper_ids if p in best and p not in returned],strategy)
