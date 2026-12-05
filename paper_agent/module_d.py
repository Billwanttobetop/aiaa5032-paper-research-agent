"""Module D contract and the fixed A → B → C integration demonstration."""

from typing import Callable

from .contracts import Controller, EvidenceSearch, PaperStore
from .tracing import PipelineError as DemoToolError, trace_step


class DemoController:
    """Exercise interfaces in a fixed order using the injected adapters."""

    def __init__(self, store: PaperStore, search: EvidenceSearch, compare: Callable):
        self.store = store
        self.search = search
        self.compare = compare

    def answer_question(self, question: str | dict, paper_ids: list[str]) -> dict:
        if not paper_ids or len(set(paper_ids)) != len(paper_ids):
            raise ValueError("select a nonempty list of distinct paper IDs")
        text = question["text"] if isinstance(question, dict) else question
        trace = []
        cards, rows = [], []
        for paper_id in paper_ids:
            with trace_step(trace, "A.get_paper", paper_id=paper_id) as event:
                bundle = self.store.get_paper(paper_id)
                cards.append(bundle.card)
                rows.extend(bundle.rows)
                event["outputs"] = {
                    "row_ids": [r["row_id"] for r in bundle.rows],
                    "evidence_ids": bundle.evidence_ids,
                }
        with trace_step(trace, "B.search_evidence", question=text, paper_ids=paper_ids, top_k=5) as event:
            hits = self.search.search_evidence(text, paper_ids, top_k=5)
            evidence_ids = [item["evidence_id"] for item in hits.evidence]
            event["outputs"] = {
                "evidence_ids": evidence_ids, "no_evidence": hits.no_evidence,
                "excluded_by_budget": hits.excluded_by_budget,
            }
        with trace_step(trace, "C.compare_papers", question=question, paper_ids=paper_ids,
                   evidence_ids=evidence_ids, row_ids=[row["row_id"] for row in rows]) as event:
            result = self.compare(question, cards, hits.evidence, rows)
            event["outputs"] = {"comparison_status": result["status"]}
        return {
            "mode": "fixed_fixture_replay", "question": question, "paper_ids": paper_ids,
            "trace": trace, "comparison": result,
        }
