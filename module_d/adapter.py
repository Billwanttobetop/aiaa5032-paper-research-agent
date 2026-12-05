"""Fixed orchestration starter for Module D. A, B and C are injected by the outer app."""

import re

from paper_agent.contracts import ComparePapers, Controller, EvidenceSearch, PaperStore
from paper_agent.tracing import trace_step


_QUESTION_KEYS = {"text", "kind", "pairs", "fields", "required_settings"}
_COMPARE_TEXT = re.compile(
    r"\b(compar\w*|versus|vs|differ\w*|chang\w*|improv\w*|reduc\w*|increase\w*|decrease\w*)\b"
    r"|比较|对比|相比|差[异值多少]|相差|降低|提高|提升|增加|减少|变化", re.IGNORECASE
)


def _request(question, paper_ids):
    if (not isinstance(paper_ids, list) or not paper_ids
            or not all(isinstance(p, str) and p.strip() for p in paper_ids)
            or len(set(paper_ids)) != len(paper_ids)):
        raise ValueError("paper_ids must be a nonempty list of distinct paper IDs")
    if isinstance(question, dict):
        # Only the question interface reaches the tools; evaluation labels stay outside D.
        request = {k: v for k, v in question.items() if k in _QUESTION_KEYS}
        if request.get("kind") == "auto":
            request.pop("kind")
        text = request.get("text")
    elif isinstance(question, str):
        request = question
        text = question
    else:
        raise ValueError("question must be text or an object containing text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("question text must be a nonempty string")
    kind = request.get("kind") if isinstance(request, dict) else None
    if kind is not None and kind not in ("lookup", "method", "result", "both"):
        raise ValueError("kind must be lookup, method, result or both")
    has_comparison_fields = isinstance(request, dict) and any(
        k in request for k in ("pairs", "fields", "required_settings"))
    if kind == "lookup" and (len(paper_ids) != 1 or has_comparison_fields):
        raise ValueError("lookup takes one paper and no comparison fields")
    lookup = kind == "lookup" or (kind is None and len(paper_ids) == 1
                                 and not has_comparison_fields and not _COMPARE_TEXT.search(text))
    return request, text, lookup


def _excerpt(source):
    for field, label in (("text", ""), ("caption", "Caption: "), ("description", "Figure description: ")):
        content = source.get(field)
        if isinstance(content, str) and content.strip():
            return f"[{source['evidence_id']}, p. {source['page']}] {label}{content}"
    return ""


class FixedController:
    """Load selected papers, request five passages, then quote sources or call Module C."""

    def __init__(self, store: PaperStore, search: EvidenceSearch, compare: ComparePapers):
        self.store = store
        self.search = search
        self.compare = compare

    def answer_question(self, question: str | dict, paper_ids: list[str]) -> dict:
        request, text, lookup = _request(question, paper_ids)
        trace, cards, rows = [], [], []
        full10 = False
        for paper_id in paper_ids:
            with trace_step(trace, "A.get_paper", paper_id=paper_id) as event:
                bundle = self.store.get_paper(paper_id)
                cards.append(bundle.card)
                rows.extend(bundle.rows)
                if bundle.card.get("provider") == "module_a_full10":
                    full10 = True
                    event["outputs"] = {"row_count": len(bundle.rows), "evidence_count": len(bundle.evidence_ids),
                                        "source_version": bundle.card["source_version"]}
                else:
                    event["outputs"] = {"row_ids": [r["row_id"] for r in bundle.rows],
                                        "evidence_ids": bundle.evidence_ids}

        with trace_step(trace, "B.search_evidence", question=text, paper_ids=paper_ids, top_k=5) as event:
            hits = self.search.search_evidence(text, paper_ids, top_k=5)
            sources = hits.evidence
            ids = [s["evidence_id"] for s in sources]
            event["outputs"] = {"evidence_ids": ids, "strategy": hits.strategy,
                                "no_evidence": hits.no_evidence, "excluded_by_budget": hits.excluded_by_budget}
        follow = [f"Find evidence for {p} addressing: {text}" for p in hits.no_evidence]
        follow.extend(f"Retrieve evidence for {p} in a separate search to fit the passage budget."
                      for p in hits.excluded_by_budget)
        result = None
        if lookup:
            excerpts = [item for s in sources if (item := _excerpt(s))]
            if excerpts:
                title = "Unranked source excerpts" if hits.strategy == "unranked" else "Source excerpts"
                answer = title + "\n" + "\n".join(excerpts)
                if hits.strategy == "unranked":
                    follow.append(f"Check which returned passage supports an answer to: {text}")
            else:
                answer = "No readable passages were returned for this question."
                if not follow:
                    follow.append(f"Find a readable passage in {paper_ids[0]} addressing: {text}")
        else:
            row_trace = {"available_rows": len(rows)} if full10 else {"row_ids": [r["row_id"] for r in rows]}
            with trace_step(trace, "C.compare_papers", question=request, paper_ids=paper_ids,
                            evidence_ids=ids, **row_trace) as event:
                result = self.compare(request, cards, sources, rows)
                event["outputs"] = {"comparison_status": result["status"]}
                if "input_scope" in result:
                    event["outputs"]["selected_row_ids"] = result["input_scope"]["selected_row_ids"]
                follow.extend(result.get("follow_up_questions", []))
                sources = result.get("sources", sources)
                lines = [f"{claim['text']} [{', '.join(claim['evidence_ids'])}]"
                         for claim in result.get("claims", []) if claim.get("text") and claim.get("evidence_ids")]
                answer = "\n".join(lines or result.get("issues", []) or follow)
        status = "partial" if follow or result is not None and result["status"] != "ok" else "ok"
        return {"status": status, "mode": "fixed_pipeline", "question": request, "paper_ids": paper_ids,
                "answer": answer, "sources": sources, "follow_up_questions": list(dict.fromkeys(follow)),
                "trace": trace, "comparison": result}


def build_controller(store: PaperStore, search: EvidenceSearch, compare: ComparePapers) -> Controller:
    """Construct D with the team's selected adapters and the configured C callable."""
    return FixedController(store, search, compare)
