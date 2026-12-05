"""Fit a sparse index to a public PaperStore snapshot. No source bodies are serialized."""
from collections import defaultdict, Counter
from dataclasses import dataclass
import json
import re
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer


def full10_ids():
    manifest = Path(__file__).resolve().parents[1] / "module_a/corpus10_full_v1/papers.json"
    return [paper["paper_id"] for paper in json.loads(manifest.read_text(encoding="utf8"))]


def words(parts):
    return " ".join(str(x) for x in parts if x is not None and str(x).strip())


@dataclass(frozen=True)
class Entry:
    paper: str
    key: str
    version: str
    section: str
    aliases: tuple
    source_kind: str
    figure_number: str


class EvidenceIndex:
    def __init__(self, store, paper_ids):
        self.versions = {}
        self.counts = Counter()
        self.entries = []
        documents = []
        for pid in sorted(paper_ids):
            bundle = store.get_paper(pid)
            version = bundle.card["source_version"]
            self.versions[pid] = version
            rows = defaultdict(list)
            for row in bundle.rows:
                for eid in row.get("value_evidence_ids", []):
                    rows[eid].append(row)
            sources = [store.get_evidence(key) for key in bundle.evidence_ids]
            sections = {(s.get("chunk_id"), s["page"]): words(s["section_path"])
                        for s in sources if s.get("section_path") and s.get("chunk_id")}
            captions = {}
            for s in sources:
                if s.get("source_kind") == "caption" and s.get("object_id") and s.get("text"):
                    captions[s["object_id"]] = s["text"]
            groups = defaultdict(list)
            for key, s in zip(bundle.evidence_ids, sources):
                if (s["paper_id"], s["evidence_id"], s["source_version"]) != (pid, key, version):
                    raise ValueError("source identity or version mismatch: " + key)
                kind = s.get("source_kind", s["type"])
                self.counts[kind] += 1
                section = words(s.get("section_path") or []) or sections.get((s.get("chunk_id"), s["page"]), "")
                body = s.get("text") or ""
                if s.get("semantic_support") == "rejected":
                    continue
                if kind == "figure":
                    if not s.get("caption") and not s.get("description"):
                        continue
                    rep = words([s.get("display_label"), s.get("caption"), s.get("description")])
                elif kind in ("table_cell","table"):
                    # Join through the released row-to-value relation, never by matching a number.
                    context = [*s.get("row_header_path", []), *s.get("col_header_path", [])]
                    for row in rows[key]:
                        context.extend(row.get(k) for k in ("method","dataset","split","task","metric","unit"))
                        context.extend(f"{k} {v}" for k,v in (row.get("setting") or {}).items() if v is not None)
                    if not body or not context:
                        continue
                    rep = words([body, *context, captions.get(s.get("object_id"))])
                elif body:
                    rep = s.get("index_text") or words([section, body])
                else:
                    continue
                # Identical text passages can alias. Located tables, captions and figure objects retain identity.
                group = (kind, body, section, s.get("semantic_support")) if kind in ("text","chunk") else (key,)
                figure_number = ""
                if kind == "caption":
                    label = re.match(r"\s*fig(?:ure)?\.?\s*(\d+)\b", body, re.I)
                    if label:
                        figure_number = label.group(1)
                groups[group].append((key, section, rep, kind, figure_number))
            for duplicates in groups.values():
                ordered = sorted(duplicates)
                key, section, rep, kind, figure_number = ordered[0]
                self.entries.append(Entry(pid, key, version, section, tuple(d[0] for d in ordered[1:]), kind, figure_number))
                documents.append(rep)
        self.vectorizer = TfidfVectorizer(stop_words="english", token_pattern=r"(?u)\b\w+(?:\.\d+)?\b")
        try:
            self.matrix = self.vectorizer.fit_transform(documents)
        except ValueError as exc:
            if "empty vocabulary" not in str(exc):
                raise
            self.matrix = None
