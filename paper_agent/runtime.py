"""Assemble the four module owners' factories at the project's normal entry point."""

import module_a
import module_b
import module_d
from module_c import compare_papers
from module_c.comparison import parse_request, select_pairs

from .boundaries import CheckedSearch, CheckedStore
from .contracts import Controller
from .module_a import FixturePaperStore
from .module_b import FixtureEvidenceSearch
from .module_d import DemoController


def _full10_compare(compare):
    """Give C requested rows or rows grounded by this retrieval, including for replacement controllers."""
    def compare_selected(question, cards, evidence, rows):
        request = parse_request(question)
        selected = []
        if request["kind"] != "method":
            if "pairs" in request:
                pairs = select_pairs(request, {row["row_id"]: row for row in rows})
                selected_ids = {key for pair in pairs for key in pair}
                selected = [row for row in rows if row["row_id"] in selected_ids]
            else:
                hits = {item["evidence_id"] for item in evidence}
                selected = [row for row in rows if hits.intersection(row["value_evidence_ids"])]
        result = compare(question, cards, evidence, selected)
        return {**result, "input_scope": {"available_rows": len(rows),
                                         "selected_row_ids": [row["row_id"] for row in selected]}}
    return compare_selected


def build_agent(corpus: dict, *, store_factory=None, search_factory=None,
                controller_factory=None, compare=None) -> Controller:
    """Build one pipeline. Override any one factory to test it with the other starters."""
    if not isinstance(corpus, dict):
        raise ValueError("corpus must be a JSON object")
    # Demo corpora may include evaluation labels. The runtime needs only routing and hits.
    inputs = {key: value for key, value in corpus.items() if key not in ("cases", "gold")}
    if "cases" in corpus:
        cases = corpus["cases"]
        if not isinstance(cases, list) or not all(isinstance(case, dict) for case in cases):
            raise ValueError("corpus cases must be a list of objects")
        inputs["cases"] = [{key: case[key] for key in ("id", "question", "paper_ids", "hits") if key in case}
                           for case in cases]
    make_store = module_a.build_store if store_factory is None else store_factory
    make_search = module_b.build_search if search_factory is None else search_factory
    make_controller = module_d.build_controller if controller_factory is None else controller_factory
    store = CheckedStore(make_store(inputs))
    search = CheckedSearch(make_search(inputs, store), store)
    comparison = compare_papers if compare is None else compare
    if inputs.get("provider") == "module_a_full10":
        comparison = _full10_compare(comparison)
    return make_controller(store, search, comparison)


def build_replay_agent(corpus: dict, *, compare=None) -> Controller:
    """Keep published examples and frozen study inputs reproducible as team modules evolve."""
    return build_agent(corpus, store_factory=FixturePaperStore,
                       search_factory=lambda data, store: FixtureEvidenceSearch(data["cases"], store),
                       controller_factory=DemoController, compare=compare)
