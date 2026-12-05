"""Fixed fixture A/B/D adapters must exercise the same Module C as the raw JSON CLI."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from module_c import compare_papers
from paper_agent.module_a import FixturePaperStore
from paper_agent.module_b import FixtureEvidenceSearch
from paper_agent.module_d import DemoController, DemoToolError


ROOT = Path(__file__).resolve().parents[1]


def cli(*args):
    process = subprocess.run([sys.executable, "-B", "-m", "paper_agent", *args],
                             cwd=ROOT, capture_output=True, text=True, timeout=10)
    if process.returncode != 0:
        raise AssertionError(process.stderr)
    return json.loads(process.stdout)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads((ROOT / "examples" / "demo.json").read_text())
        self.store = FixturePaperStore(self.fixture)
        self.search = FixtureEvidenceSearch(self.fixture["cases"], self.store)

    def test_matched_cli(self):
        output = cli("demo", "--case", "matched", "--json")
        self.assertEqual([event["tool"] for event in output["trace"]],
                         ["A.get_paper", "A.get_paper", "B.search_evidence", "C.compare_papers"])
        self.assertTrue(all(event["status"] == "ok" for event in output["trace"]))
        pair = output["comparison"]["result_table"][0]
        self.assertEqual(pair["label"], "matched")
        self.assertEqual(pair["difference"]["absolute"], "-0.05")
        self.assertEqual(pair["difference"]["relative_percent"], "-10")
        self.assertEqual(output["comparison"]["usage"]["model_calls"], 0)

    def test_mismatch_cli(self):
        output = cli("demo", "--case", "mismatch", "--json")
        pair = output["comparison"]["result_table"][0]
        self.assertEqual(pair["label"], "mismatched")
        self.assertEqual(pair["checks"]["horizon"]["status"], "inconsistent")
        self.assertIsNone(pair["difference"])

    def test_methods_cli(self):
        result = cli("demo", "--case", "methods", "--json")["comparison"]
        self.assertEqual([(r["paper_id"], r["value"], r["evidence_ids"])
                          for r in result["method_table"]],
                         [("aster", "linear projection", ["aster-method"]),
                          ("birch", "causal convolution", ["birch-method"])])

    def test_raw_cli_matches_controller(self):
        case = self.fixture["cases"][0]
        bundle = {key: self.fixture[key] for key in ("cards", "rows")}
        hits = self.search.search_evidence(case["question"]["text"], case["paper_ids"])
        bundle.update(question=case["question"], evidence=hits.evidence)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input.json"
            path.write_text(json.dumps(bundle), encoding="utf-8")
            result = cli("compare", str(path))
        demo = cli("demo", "--case", case["id"], "--json")["comparison"]
        for key in ("result_table", "claims", "issues", "sources"):
            self.assertEqual(result[key], demo[key])

    def test_new_question_and_repeated_pairs_on_paper_records(self):
        result = cli("compare", "examples/papers.json", "--question", "温度缩放改变了多少 ECE？能与 ImageNet 的错误率比较吗？",
                     "--kind", "result", "--pair", "uncalibrated", "temperature",
                     "--pair", "temperature", "bn-single")
        matched, mismatched = result["result_table"]
        self.assertEqual((matched["baseline"], matched["candidate"], matched["label"]),
                         ("uncalibrated", "temperature", "matched"))
        self.assertEqual(matched["difference"]["absolute"], "-3.77")
        self.assertEqual((mismatched["baseline"], mismatched["candidate"], mismatched["label"]),
                         ("temperature", "bn-single", "mismatched"))
        self.assertIsNone(mismatched["difference"])

    def test_fixture_budget_and_failure_trace(self):
        case = self.fixture["cases"][0]
        hits = self.search.search_evidence(case["question"]["text"], case["paper_ids"], top_k=1)
        self.assertEqual(hits.excluded_by_budget, ["birch"])
        self.assertEqual(hits.no_evidence, [])
        controller = DemoController(self.store, self.search, compare_papers)
        with self.assertRaises(DemoToolError) as caught:
            controller.answer_question("A question without a saved B response", case["paper_ids"])
        trace = caught.exception.trace
        self.assertEqual([event["status"] for event in trace], ["ok", "ok", "error"])
        self.assertEqual(trace[-1]["tool"], "B.search_evidence")


if __name__ == "__main__":
    unittest.main()
