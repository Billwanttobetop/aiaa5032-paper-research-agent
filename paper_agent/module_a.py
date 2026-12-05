"""Module A contract and a read-only adapter for already prepared records."""

from .contracts import PaperBundle, PaperStore


def _index(records: list[dict], field: str) -> dict[str, dict]:
    indexed = {}
    for record in records:
        key = record[field]
        if key in indexed:
            raise ValueError(f"duplicate fixture {field}: {key}")
        indexed[key] = record
    return indexed


class FixturePaperStore:
    """Look up saved A responses. The team can plug in its own PDF extractor."""

    def __init__(self, fixture: dict):
        self.cards = _index(fixture["cards"], "paper_id")
        self.rows = _index(fixture["rows"], "row_id")
        self.evidence = _index(fixture["evidence"], "evidence_id")

    def get_paper(self, paper_id: str) -> PaperBundle:
        card = self.cards[paper_id]
        return PaperBundle(
            card=card,
            rows=[row for row in self.rows.values() if row["paper_id"] == paper_id],
            evidence_ids=[
                key for key, item in self.evidence.items() if item["paper_id"] == paper_id
            ],
        )

    def get_evidence(self, evidence_id: str) -> dict:
        return self.evidence[evidence_id]

    def get_figure(self, evidence_id: str) -> dict:
        item = self.get_evidence(evidence_id)
        if item["type"] != "figure":
            raise ValueError(f"{evidence_id}: expected a figure record")
        return item
