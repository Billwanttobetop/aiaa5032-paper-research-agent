"""Contract tests for the D owner. Replace only the factory's implementation to run these on a new D."""

import unittest
from unittest.mock import Mock

from paper_agent.contracts import PaperBundle, SearchResult
from paper_agent.tracing import PipelineError
from . import build_controller
from .adapter import FixedController


class ControllerInputs:
    make_controller = staticmethod(build_controller)

    def setUp(self):
        self.store, self.search, self.compare = Mock(), Mock(), Mock()
        self.controller = self.make_controller(self.store, self.search, self.compare)
        self.passages = [
            {"paper_id": "P1", "evidence_id": "e1", "source_version": "v1", "page": 2,
             "text": "The model uses batch normalization.", "type": "text"},
            {"paper_id": "P2", "evidence_id": "e2", "source_version": "v2", "page": 3,
             "text": "The study applies temperature scaling.", "type": "text"},
        ]
        self.bundles = {
            s["paper_id"]: PaperBundle(
                {"paper_id": s["paper_id"], "source_version": s["source_version"], "fields": {}},
                [{"row_id": f"r{i}", "paper_id": s["paper_id"]}], [s["evidence_id"]])
            for i, s in enumerate(self.passages, start=1)
        }
        self.store.get_paper.side_effect = self.bundles.__getitem__
        self.search.search_evidence.return_value = SearchResult(self.passages, [], [], strategy="saved_hits")
        self.compare.return_value = {
            "status": "ok", "claims": [{"text": "The techniques differ.", "evidence_ids": ["e1", "e2"]}],
            "sources": self.passages, "follow_up_questions": [], "issues": [],
        }

class PublicControllerContractTests(ControllerInputs, unittest.TestCase):
    def test_compare_returns_sources_and_preserves_clean_request(self):
        question = {"text": "Compare the methods.", "kind": "method"}
        answer = self.controller.answer_question(dict(question, gold="hidden"), ["P2", "P1"])
        required = {"status", "mode", "question", "paper_ids", "answer", "sources",
                    "follow_up_questions", "trace", "comparison"}
        self.assertTrue(required.issubset(answer))
        self.assertTrue(answer["answer"].strip())
        self.assertEqual(answer["paper_ids"], ["P2", "P1"])
        self.assertEqual(answer["status"], "ok")
        self.assertIsInstance(answer["comparison"], dict)
        self.assertTrue(answer["trace"])
        self.assertNotIn("gold", answer["question"])
        self.assertTrue(self.compare.called)
        for call in self.compare.call_args_list:
            req = call.args[0] if call.args else call.kwargs["question"]
            self.assertNotIn("gold", req)
        self.assertEqual({(s["paper_id"], s["evidence_id"], s["page"], s["source_version"])
                          for s in answer["sources"]},
                         {(s["paper_id"], s["evidence_id"], s["page"], s["source_version"])
                          for s in self.passages})

    def test_lookup_returns_citable_paper_evidence(self):
        self.search.search_evidence.return_value = SearchResult(self.passages[:1], [], [], strategy="saved_hits")
        question = {"kind": "lookup", "text": "What method does P1 use?"}
        answer = self.controller.answer_question(question, ["P1"])
        self.assertEqual(answer["status"], "ok")
        self.assertTrue(answer["answer"].strip())
        self.assertEqual(answer["sources"][0]["evidence_id"], "e1")
        self.assertEqual(answer["sources"][0]["page"], 2)
        self.assertIsNone(answer["comparison"])

    def test_missing_evidence_identified(self):
        self.bundles["P1"].evidence_ids.clear()
        self.search.search_evidence.return_value = SearchResult([], ["P1"], [], strategy="saved_hits")
        answer = self.controller.answer_question({"kind": "lookup", "text": "What method?"}, ["P1"])
        self.assertEqual(answer["status"], "partial")
        self.assertEqual(answer["sources"], [])
        self.assertTrue(all(isinstance(q, str) and q.strip() for q in answer["follow_up_questions"]))
        self.assertTrue(answer["follow_up_questions"])

    def test_requires_a_paper_and_question(self):
        for question, ids in [("", ["P1"]), ({"text": "Read", "kind": "lookup"}, [])]:
            with self.subTest(question=question, ids=ids), self.assertRaises(ValueError):
                self.controller.answer_question(question, ids)


class FixedControllerRegressionTests(ControllerInputs, unittest.TestCase):
    make_controller = staticmethod(FixedController)

    def test_two_papers_flow_in_selected_order_without_labels(self):
        user = {"text": "Compare the methods.", "kind": "method", "fields": ["method"]}
        result = self.controller.answer_question(dict(user, gold={"answer": "hidden"}), ["P2", "P1"])
        self.search.search_evidence.assert_called_once_with(user["text"], ["P2", "P1"], top_k=5)
        self.compare.assert_called_once_with(
            user, [self.bundles[p].card for p in ("P2", "P1")], self.passages,
            self.bundles["P2"].rows + self.bundles["P1"].rows)
        self.assertEqual(result["comparison"], self.compare.return_value)
        self.assertEqual(result["status"], "ok")
        self.assertIn("The techniques differ.", result["answer"])
        self.assertTrue(all(key in result["answer"] for key in ("e1", "e2")))
        self.assertEqual(result["sources"], self.passages)
        self.assertEqual([e["tool"] for e in result["trace"]],
                         ["A.get_paper", "A.get_paper", "B.search_evidence", "C.compare_papers"])
        self.assertTrue(all(e["status"] == "ok" for e in result["trace"]))
        self.assertEqual(result["trace"][2]["outputs"]["strategy"], "saved_hits")
        self.assertNotIn("gold", result["question"])

    def test_single_paper_source_lookup(self):
        source = self.passages[0]
        self.search.search_evidence.return_value = SearchResult([source], [], [], strategy="saved_hits")
        result = self.controller.answer_question("What is the method?", ["P1"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["sources"], [source])
        self.assertIn("e1", result["answer"])
        self.assertIn(source["text"], result["answer"])
        self.assertIsNone(result["comparison"])
        self.compare.assert_not_called()

    def test_unranked_lookup_marks_unresolved_relevance(self):
        figure = dict(self.passages[0], type="figure", text="", caption="Model architecture.")
        self.search.search_evidence.return_value = SearchResult([figure], [], [], strategy="unranked")
        result = self.controller.answer_question({"text": "What is depicted?", "kind": "lookup"}, ["P1"])
        self.assertIn("Unranked", result["answer"])
        self.assertIn("Caption: Model architecture.", result["answer"])
        self.assertTrue(result["follow_up_questions"])
        self.assertEqual(result["status"], "partial")
        self.compare.assert_not_called()

    def test_missing_source_returns_actionable_lookup(self):
        self.search.search_evidence.return_value = SearchResult([], ["P1"], [], strategy="saved_hits")
        result = self.controller.answer_question("What did the paper use?", ["P1"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["sources"], [])
        self.assertTrue(any("P1" in q for q in result["follow_up_questions"]))
        self.compare.assert_not_called()

    def test_single_paper_comparison_reaches_c(self):
        self.search.search_evidence.return_value = SearchResult(self.passages[:1], [], [], strategy="saved_hits")
        self.compare.return_value.update(status="partial", follow_up_questions=["Find the split."])
        output = self.controller.answer_question("How do the results compare?", ["P1"])
        self.assertEqual(output["status"], "partial")
        self.assertIn("Find the split.", output["follow_up_questions"])
        self.compare.assert_called_once()

    def test_failure_trace_preserves_successful_steps(self):
        self.search.search_evidence.side_effect = TimeoutError("retrieval timeout")
        with self.assertRaises(PipelineError) as caught:
            self.controller.answer_question("Compare methods", ["P1", "P2"])
        self.assertEqual([e["status"] for e in caught.exception.trace], ["ok", "ok", "error"])
        self.assertEqual(caught.exception.trace[-1]["error_type"], "TimeoutError")
        self.compare.assert_not_called()

    def test_invalid_request_fails_before_calls(self):
        for question, ids in [("", ["P1"]), ("lookup", ["P1", "P1"]),
                              ({"text": "Read", "kind": "lookup"}, ["P1", "P2"])]:
            with self.subTest(question=question, ids=ids), self.assertRaises(ValueError):
                self.controller.answer_question(question, ids)
        self.store.get_paper.assert_not_called()
