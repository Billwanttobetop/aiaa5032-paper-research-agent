"""Merge checks for replacing any teammate's factory in the normal application."""

import itertools
import json
import subprocess
import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from module_a import build_store
from module_b import build_search
from module_c import compare_papers
from module_d import build_controller
from paper_agent.contracts import SearchResult
from paper_agent.module_d import DemoToolError
from paper_agent.runtime import build_agent


ROOT = Path(__file__).resolve().parents[1]
PAPERS = ROOT / "examples" / "papers.json"
RESULT = {
    "text": "How much did calibration change ECE?",
    "kind": "result",
    "pairs": [["uncalibrated", "temperature"]],
}


class TeamWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.corpus = json.loads(PAPERS.read_text(encoding="utf-8"))

    def test_each_module_can_merge_before_or_after_the_other_two(self):
        # Each replacement makes a visible change. Their effects must compose
        # whether the other slots contain the starter or a teammate's version.
        for a, b, d in itertools.product((False, True), repeat=3):
            with self.subTest(replace_a=a, replace_b=b, replace_d=d):
                used = set()

                def updated_store(corpus):
                    revised = deepcopy(corpus)
                    row = next(r for r in revised["rows"] if r["row_id"] == "uncalibrated")
                    table = next(e for e in revised["evidence"] if e["evidence_id"] == "guo-table")
                    row["value"] = "3.6"
                    table["cells"]["uncalibrated"] = "3.6"
                    table["text"] = table["text"].replace("4.6%", "3.6%")
                    used.add("a")
                    return build_store(revised)

                def custom_search(corpus, store):
                    class PaperSearch:
                        def search_evidence(self, question, paper_ids, top_k=5):
                            used.add("b")
                            ids = ["guo-table", "guo-split", "guo-ece"][:top_k]
                            return SearchResult([store.get_evidence(i) for i in ids],
                                                [], [], strategy="test_search")
                    return PaperSearch()

                def custom_controller(store, search, compare):
                    starter = build_controller(store, search, compare)

                    class Controller:
                        def answer_question(self, question, paper_ids):
                            used.add("d")
                            run = starter.answer_question(question, paper_ids)
                            return {**run, "answer": "Team presentation. " + run["answer"]}
                    return Controller()

                agent = build_agent(
                    self.corpus, store_factory=updated_store if a else None,
                    search_factory=custom_search if b else None,
                    controller_factory=custom_controller if d else None,
                )
                out = agent.answer_question(RESULT, ["guo2017"])
                self.assertEqual(used, {name for name, flag in zip("abd", (a, b, d)) if flag})
                self.assertEqual(out["status"], "ok")
                pair = out["comparison"]["result_table"][0]
                self.assertEqual(pair["label"], "matched")
                self.assertEqual(pair["difference"]["absolute"], "-2.77" if a else "-3.77")
                self.assertEqual(out["answer"].startswith("Team presentation. "), d)

    def test_public_cli_accepts_a_new_question_and_explicit_pair(self):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "paper_agent", "ask", "--corpus", str(PAPERS),
             "--paper", "guo2017", "--question", "校准前后误差相差多少？", "--kind", "result",
             "--pair", "uncalibrated", "temperature"],
            cwd=ROOT, text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        answer = json.loads(proc.stdout)
        self.assertEqual(answer["status"], "ok")
        self.assertTrue(answer["answer"])
        self.assertEqual(answer["comparison"]["result_table"][0]["difference"]["unit"], "percentage points")
        self.assertTrue(all(e["paper_id"] == "guo2017" for e in answer["sources"]))
        self.assertIn("guo-table", [e["evidence_id"] for e in answer["sources"]])

    def test_team_adapters_receive_runtime_records_and_no_scoring_labels(self):
        marker = "for-independent-reviewers-only"
        self.corpus["gold"] = {"note": marker}
        self.corpus["cases"][0]["gold"]["note"] = marker

        def inspected_store_factory(records):
            self.assertNotIn(marker, json.dumps(records))
            return build_store(records)

        def inspected_search_factory(records, store):
            self.assertNotIn(marker, json.dumps(records))
            return build_search(records, store)

        agent = build_agent(self.corpus, store_factory=inspected_store_factory,
                            search_factory=inspected_search_factory)
        run = agent.answer_question(RESULT, ["guo2017"])
        self.assertNotIn(marker, json.dumps(run))
        self.assertEqual(self.corpus["cases"][0]["gold"]["note"], marker)

    def test_store_without_replay_cases_answers_lookup_without_comparison(self):
        # A paper-only corpus is a supported team input even before a retrieval
        # benchmark exists. A lookup should expose the sources that were read.
        corpus = {k: self.corpus[k] for k in ["cards", "rows", "evidence"]}

        def unused_compare(*args, **kwargs):
            self.fail("A lookup route should not invoke C")

        agent = build_agent(corpus, compare=unused_compare)
        out = agent.answer_question({"text": "Show the available passages.", "kind": "lookup"},
                                    ["ioffe2015"])
        self.assertIsNone(out["comparison"])
        self.assertTrue(out["answer"])
        self.assertTrue(out["sources"])
        self.assertTrue(all(e["paper_id"] == "ioffe2015" for e in out["sources"]))

    def test_absent_evidence_produces_an_incomplete_comparison(self):
        class EmptySearch:
            def search_evidence(self, question, paper_ids, top_k=5):
                return SearchResult([], list(paper_ids), [], strategy="no_matches")

        agent = build_agent(self.corpus, search_factory=lambda corpus, store: EmptySearch())
        out = agent.answer_question(RESULT, ["guo2017"])
        self.assertEqual(out["status"], "partial")
        self.assertTrue(out["follow_up_questions"])
        row = out["comparison"]["result_table"][0]
        self.assertEqual(row["label"], "unknown")
        self.assertIsNone(row["difference"])

    def test_a_bad_search_result_has_a_failed_trace_before_comparison(self):
        comparisons = []

        def observed_compare(*args, **kwargs):
            comparisons.append(True)
            return compare_papers(*args, **kwargs)

        for failure in ("foreign_paper", "invalid_page"):
            with self.subTest(failure=failure):
                def bad_search(corpus, store):
                    class Search:
                        def search_evidence(self, question, paper_ids, top_k=5):
                            if failure == "foreign_paper":
                                hit = store.get_evidence("bn-figure")
                            else:
                                hit = dict(store.get_evidence("guo-table"), page=0)
                            return SearchResult([hit], [], [], strategy="bad_input")
                    return Search()

                agent = build_agent(self.corpus, search_factory=bad_search, compare=observed_compare)
                with self.assertRaises(DemoToolError) as caught:
                    agent.answer_question(RESULT, ["guo2017"])
                trace = caught.exception.trace
                self.assertEqual(trace[-1]["tool"], "B.search_evidence")
                self.assertEqual(trace[-1]["status"], "error")
                self.assertIn("A.get_paper", [step["tool"] for step in trace[:-1]])
        self.assertEqual(comparisons, [])

    def test_lookup_cannot_cite_a_stale_or_undeclared_record(self):
        # B and A's evidence lookup agree on a record. A's paper bundle must
        # still identify the same evidence and PDF version as the selected paper.
        for fault in ("stale_version", "undeclared_id"):
            with self.subTest(fault=fault):
                def store_factory(corpus):
                    original = build_store(corpus)
                    broken = Mock(wraps=original)
                    if fault == "stale_version":
                        def stale(evidence_id):
                            return dict(original.get_evidence(evidence_id), source_version="superseded")
                        broken.get_evidence.side_effect = stale
                    else:
                        def without_table(paper_id):
                            bundle = original.get_paper(paper_id)
                            return replace(bundle, evidence_ids=[i for i in bundle.evidence_ids if i != "guo-table"])
                        broken.get_paper.side_effect = without_table
                    return broken

                def search_factory(corpus, store):
                    class TableSearch:
                        def search_evidence(self, question, paper_ids, top_k=5):
                            return SearchResult([store.get_evidence("guo-table")], [], [], strategy="table")
                    return TableSearch()

                agent = build_agent(self.corpus, store_factory=store_factory, search_factory=search_factory)
                with self.assertRaises(DemoToolError) as caught:
                    agent.answer_question({"text": "Show the table.", "kind": "lookup"}, ["guo2017"])
                self.assertEqual(caught.exception.trace[-1]["status"], "error")


if __name__ == "__main__":
    unittest.main()
