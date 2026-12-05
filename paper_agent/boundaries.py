"""Check the handoffs the team shares, while leaving scientific decisions to C."""

from .contracts import EvidenceSearch, PaperBundle, PaperStore, SearchResult


class ContractError(ValueError):
    """A provider returned a shape or source identity another module cannot use."""


def _id_list(value, location):
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ContractError(f"{location}: expected a list of nonempty IDs")
    if len(set(value)) != len(value):
        raise ContractError(f"{location}: duplicate IDs")
    return value


def _source(record, expected_id=None):
    if not isinstance(record, dict):
        raise ContractError("evidence record must be an object")
    for field in ("paper_id", "evidence_id", "source_version"):
        if not isinstance(record.get(field), str) or not record[field].strip():
            raise ContractError(f"evidence record is missing {field}")
    key = record["evidence_id"]
    if expected_id is not None and key != expected_id:
        raise ContractError(f"requested evidence {expected_id}, received {key}")
    if type(record.get("page")) is not int or record["page"] < 1:
        raise ContractError(f"evidence {key}: page must be a one-based PDF page")
    if record.get("type") not in ("text", "table", "figure"):
        raise ContractError(f"evidence {key}: unknown source type")
    return key


class CheckedStore:
    def __init__(self, store: PaperStore):
        self._store = store

    def get_paper(self, paper_id: str) -> PaperBundle:
        bundle = self._store.get_paper(paper_id)
        if not isinstance(bundle, PaperBundle) or not isinstance(bundle.card, dict):
            raise ContractError("A.get_paper must return PaperBundle with a paper card")
        if bundle.card.get("paper_id") != paper_id:
            raise ContractError(f"A.get_paper returned the wrong paper for {paper_id}")
        version = bundle.card.get("source_version")
        if not isinstance(version, str) or not version.strip():
            raise ContractError(f"paper {paper_id}: missing source_version")
        if not isinstance(bundle.card.get("fields", {}), dict):
            raise ContractError(f"paper {paper_id}: fields must be an object")
        _id_list(bundle.evidence_ids, f"paper {paper_id} evidence_ids")
        if not isinstance(bundle.rows, list) or not all(isinstance(r, dict) for r in bundle.rows):
            raise ContractError(f"paper {paper_id}: rows must be a list of objects")
        _id_list([row.get("row_id") for row in bundle.rows], f"paper {paper_id} row_id")
        for row in bundle.rows:
            if row.get("paper_id") != paper_id or row.get("source_version") != version:
                raise ContractError(f"row {row['row_id']} does not belong to {paper_id} at {version}")
            if not isinstance(row.get("settings", {}), dict):
                raise ContractError(f"row {row['row_id']}: settings must be an object")
        return bundle

    def get_evidence(self, evidence_id: str) -> dict:
        source = self._store.get_evidence(evidence_id)
        _source(source, evidence_id)
        return source

    def get_figure(self, evidence_id: str) -> dict:
        source = self._store.get_figure(evidence_id)
        _source(source, evidence_id)
        if source["type"] != "figure":
            raise ContractError(f"A.get_figure returned a nonfigure for {evidence_id}")
        return source


class CheckedSearch:
    def __init__(self, search: EvidenceSearch, store: PaperStore):
        self._search = search
        self._store = store

    def search_evidence(self, question: str, paper_ids: list[str], top_k: int = 5) -> SearchResult:
        if type(top_k) is not int or top_k < 1:
            raise ValueError("top_k must be a positive integer")
        result = self._search.search_evidence(question, paper_ids, top_k=top_k)
        if not isinstance(result, SearchResult) or not isinstance(result.evidence, list):
            raise ContractError("B.search_evidence must return SearchResult with an evidence list")
        if len(result.evidence) > top_k:
            raise ContractError("B returned more passages than the requested top_k")
        selected = set(paper_ids)
        _id_list([_source(record) for record in result.evidence], "B evidence")
        returned = set()
        bundles = {}
        for record in result.evidence:
            paper, key = record["paper_id"], record["evidence_id"]
            if paper not in selected:
                raise ContractError(f"B returned evidence {key} from unselected paper {paper}")
            if paper not in bundles:
                bundle = self._store.get_paper(paper)
                bundles[paper] = (bundle.card["source_version"], set(bundle.evidence_ids))
            version, evidence_ids = bundles[paper]
            if record["source_version"] != version or key not in evidence_ids:
                raise ContractError(f"B evidence {key} is not in the selected version of paper {paper}")
            original = self._store.get_evidence(key)
            # B may add ranking/alias metadata, but an ID still cites A's original record.
            protected = (original.keys() | {"text", "caption", "description", "cells", "location",
                                             "source_kind", "alignment_status", "semantic_support"}) - {"score", "aliases"}
            for field in sorted(protected):
                if record.get(field) != original.get(field):
                    raise ContractError(f"B evidence {key}: {field} differs from A's record")
            returned.add(paper)
        missing = set(_id_list(result.no_evidence, "B no_evidence"))
        excluded = set(_id_list(result.excluded_by_budget, "B excluded_by_budget"))
        if missing & excluded or returned & (missing | excluded) or returned | missing | excluded != selected:
            raise ContractError("B must account for each selected paper as returned, missing, or excluded by budget")
        return result
