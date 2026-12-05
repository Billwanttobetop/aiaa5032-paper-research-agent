"""Module B entry point and an offline starter for the rest of the team."""

from collections import deque
from dataclasses import replace

from paper_agent.contracts import EvidenceSearch, PaperStore, SearchResult
from paper_agent.module_b import FixtureEvidenceSearch


class StarterSearch:
    """Replay known passages, or expose unranked records for integration."""

    def __init__(self, corpus: dict, store: PaperStore):
        self.store = store
        self.replay = FixtureEvidenceSearch(corpus.get("cases", []), store)

    def search_evidence(
        self, question: str, paper_ids: list[str], top_k: int = 5
    ) -> SearchResult:
        if type(top_k) is not int or top_k < 1:
            raise ValueError("top_k must be a positive integer")
        if len(set(paper_ids)) != len(paper_ids):
            raise ValueError("select distinct paper IDs")
        if (question, tuple(paper_ids)) in self.replay.answers:
            hits = self.replay.search_evidence(question, paper_ids, top_k)
            return replace(hits, strategy="saved_hits")

        # Keep each paper's record order. Take one per paper per round, so
        # the first paper cannot consume another paper's place in the budget.
        pending = deque()
        no_evidence = []
        for paper_id in paper_ids:
            ids = self.store.get_paper(paper_id).evidence_ids
            if ids:
                pending.append((paper_id, iter(ids)))
            else:
                no_evidence.append(paper_id)

        selected = []
        seen = set()
        covered = set()
        while pending and len(selected) < top_k:
            paper_id, ids = pending.popleft()
            evidence_id = next(ids, None)
            if evidence_id is None:
                continue
            record = self.store.get_evidence(evidence_id)
            if record["paper_id"] != paper_id or record["evidence_id"] != evidence_id:
                raise ValueError(f"source identity differs for {paper_id}/{evidence_id}")
            if evidence_id in seen:
                raise ValueError(f"duplicate evidence ID in paper store: {evidence_id}")
            seen.add(evidence_id)
            covered.add(paper_id)
            selected.append({k: v for k, v in record.items() if k != "score"})
            pending.append((paper_id, ids))
        return SearchResult(
            evidence=selected,
            no_evidence=no_evidence,
            excluded_by_budget=[pid for pid in paper_ids if pid not in covered and pid not in no_evidence],
            strategy="unranked",
        )


def build_search(corpus: dict, store: PaperStore) -> EvidenceSearch:
    """Return the search instance used by D. A is available through store."""
    import os
    config = corpus.get("module_b", {})
    if corpus.get("provider") != "module_a_full10" and "paper_ids" not in config:
        return StarterSearch(corpus, store)
    from .index import full10_ids
    from .retriever import RankedEvidenceSearch
    ids = full10_ids() if corpus.get("provider") == "module_a_full10" else config["paper_ids"]
    return RankedEvidenceSearch(store, ids, config.get("method", os.getenv("AIAA_B_METHOD", "Baseline")),
                                float(config.get("threshold", 0)), float(config.get("bonus", .05)))
