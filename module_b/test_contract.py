"""Verify B with a tiny in-memory A collaborator; no parser or model is needed."""

import unittest

from module_b import build_search
from module_b.adapter import StarterSearch
from paper_agent.contracts import PaperBundle, SearchResult


class ExampleStore:
    def __init__(self):
        self.records = {
            eid: {"paper_id": paper, "evidence_id": eid, "source_version": "v1",
                  "type": "text", "page": page, "text": f"{paper} trains a CNN, section {eid}."}
            for paper, eid, page in (("A", "a1", 1), ("A", "a2", 2), ("B", "b", 3))
        }

    def get_paper(self, paper_id):
        if paper_id not in {"A", "B", "empty"}:
            raise KeyError(paper_id)
        return PaperBundle({"paper_id": paper_id, "source_version": "v1"}, [],
                           [eid for eid, r in self.records.items() if r["paper_id"] == paper_id])

    def get_evidence(self, evidence_id):
        return self.records[evidence_id]

    def get_figure(self, evidence_id):
        self.get_evidence(evidence_id)
        raise ValueError("this fixture contains text")


class SearchContract(unittest.TestCase):
    def test_public_search_uses_body_and_provenance_from_selected_papers(self):
        store = ExampleStore()
        search = build_search({}, store)
        hit = search.search_evidence("How do A and B train a CNN?", ["A", "B", "empty"], top_k=2)
        self.assertIsInstance(hit, SearchResult)
        self.assertLessEqual(len(hit.evidence), 2)
        self.assertTrue(hit.evidence)
        self.assertIn("empty", hit.no_evidence)
        for record in hit.evidence:
            source = store.get_evidence(record["evidence_id"])
            self.assertIn(record["paper_id"], {"A", "B"})
            for field in ("text", "page", "source_version", "type", "paper_id"):
                self.assertEqual(record[field], source[field])

    def test_budget_must_be_a_positive_integer(self):
        search = build_search({}, ExampleStore())
        for value in (True, 0, -1, 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                search.search_evidence("question", ["A"], value)


class StarterBehaviour(unittest.TestCase):
    def test_saved_hits_keep_order_scores_and_real_empty_searches(self):
        store = ExampleStore()
        cases = [
            {"question": {"text": "known"}, "paper_ids": ["A", "B"],
             "hits": [{"evidence_id": "b", "score": 0.9}, {"evidence_id": "a1", "score": 0.4}]},
            {"question": {"text": "none"}, "paper_ids": ["A"], "hits": []},
        ]
        search = StarterSearch({"cases": cases}, store)
        ranked = search.search_evidence("known", ["A", "B"], 1)
        self.assertEqual(ranked.strategy, "saved_hits")
        self.assertEqual(ranked.evidence, [dict(store.get_evidence("b"), score=0.9)])
        self.assertEqual(ranked.no_evidence, [])
        self.assertEqual(ranked.excluded_by_budget, ["A"])
        empty = search.search_evidence("none", ["A"])
        self.assertEqual((empty.evidence, empty.no_evidence), ([], ["A"]))

    def test_unranked_fallback_shares_budget_and_keeps_missing_separate(self):
        store = ExampleStore()
        store.records["a1"]["score"] = 0.3  # Old query score must not migrate to a new query.
        search = StarterSearch({}, store)
        for budget, ids, excluded in ((1, ["a1"], ["B"]), (2, ["a1", "b"], []),
                                      (5, ["a1", "b", "a2"], [])):
            with self.subTest(budget=budget):
                hit = search.search_evidence("unseen", ["A", "empty", "B"], budget)
                self.assertEqual(hit.strategy, "unranked")
                self.assertEqual([s["evidence_id"] for s in hit.evidence], ids)
                self.assertEqual(hit.excluded_by_budget, excluded)
                self.assertEqual(hit.no_evidence, ["empty"])
                self.assertNotIn("score", hit.evidence[0])
        self.assertEqual(store.records["a1"]["score"], 0.3)

    def test_missing_paper_or_wrong_owner_fails_at_interface(self):
        store = ExampleStore()
        search = StarterSearch({}, store)
        with self.assertRaises(KeyError):
            search.search_evidence("missing", ["unknown"])
        store.get_evidence = lambda eid: {"paper_id": "B", "evidence_id": eid}
        with self.assertRaisesRegex(ValueError, "source identity"):
            search.search_evidence("out of scope", ["A"])


if __name__ == "__main__":
    unittest.main()
