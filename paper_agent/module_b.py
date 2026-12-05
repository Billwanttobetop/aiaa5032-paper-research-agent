"""Module B contract and replay of explicitly saved retrieval results."""

from .contracts import EvidenceSearch, PaperStore, SearchResult


class FixtureEvidenceSearch:
    """Replay the saved hit order. This adapter performs no ranking or rewriting."""

    def __init__(self, cases: list[dict], store: PaperStore):
        self.store = store
        self.answers = {}
        for case in cases:
            key = (case["question"]["text"], tuple(case["paper_ids"]))
            if key in self.answers:
                raise ValueError(f"duplicate saved search: {key}")
            self.answers[key] = case["hits"]

    def search_evidence(
        self, question: str, paper_ids: list[str], top_k: int = 5
    ) -> SearchResult:
        if type(top_k) is not int or top_k < 1:
            raise ValueError("top_k must be a positive integer")
        key = (question, tuple(paper_ids))
        if key not in self.answers:
            raise ValueError("no saved retrieval for this question and ordered paper IDs")
        eligible = []
        seen_ids = set()
        for hit in self.answers[key]:
            record = self.store.get_evidence(hit["evidence_id"])
            paper_id = record["paper_id"]
            if paper_id not in paper_ids:
                raise ValueError(f"saved hit belongs to an unselected paper: {paper_id}")
            if record["evidence_id"] in seen_ids:
                raise ValueError(f"duplicate saved hit: {record['evidence_id']}")
            seen_ids.add(record["evidence_id"])
            eligible.append({**record, "score": hit["score"]})
        selected = eligible[:top_k]
        available = {item["paper_id"] for item in eligible}
        returned = {item["paper_id"] for item in selected}
        return SearchResult(
            evidence=selected,
            no_evidence=[pid for pid in paper_ids if pid not in available],
            excluded_by_budget=[pid for pid in paper_ids if pid in available - returned],
        )
