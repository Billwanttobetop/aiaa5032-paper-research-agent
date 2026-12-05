"""Check scoring edge cases independently of the comparison implementation."""
from copy import deepcopy
from argparse import Namespace
from unittest.mock import patch
import unittest
from .study import canonical, input_hash, review_key, runner_config, score_one, validate


class StudyScoring(unittest.TestCase):
    def setUp(self):
        self.group = {"id": "q1", "split": "dev", "task": "result",
                      "question": {"text": "Change?"}, "cards": [{"paper_id": "a"}, {"paper_id": "b"}],
                      "rows": [{"row_id": "r1"}, {"row_id": "r2"}], "evidence": [{"evidence_id": "e"}],
                      "gold": {"items": [{"id": "i", "description": "State the absolute change.", "evidence_ids": ["e"]}],
                               "pairs": [{"baseline": "r1", "candidate": "r2", "label": "matched",
                                          "absolute": "-0.05", "relative_percent": "-10", "unit": "score", "places": 2}]}}
        self.row = {"baseline": "r1", "candidate": "r2", "label": "matched",
                    "difference": {"absolute": "-0.05001", "relative_percent": "-10", "unit": "score"}}
        self.record = {"run_id": "q1--full--01", "input_sha256": "test", "error": None,
                       "condition": "full", "repeat": 1, "output": {"result_table": [self.row],
                       "claims": [{"text": "The absolute change is −0.05.", "evidence_ids": ["e"]}]}}
        self.judgment = {"output_sha256": review_key(self.record), "items": {"i": {"covered": True, "correct": True}},
                         "claims": [{"text": self.record["output"]["claims"][0]["text"], "evidence_ids": ["e"], "supported": True}]}

    def test_display_precision_and_pending_review(self):
        metrics = score_one(self.group, self.record, None)["metrics"]
        self.assertEqual(metrics["numerical_correctness"], 1)
        self.assertIsNone(metrics["coverage"])
        self.assertIsNone(metrics["evidence_support"])

    def test_wrong_unit_invalidates_absolute_difference(self):
        self.row["difference"]["unit"] = "s"
        self.assertEqual(score_one(self.group, self.record, None)["metrics"]["numerical_correctness"], .5)

    def test_incomplete_or_stale_review(self):
        self.assertEqual(score_one(self.group, self.record, self.judgment)["metrics"]["coverage"], 1)
        self.judgment["items"]["i"]["covered"] = None
        with self.assertRaises(ValueError):
            score_one(self.group, self.record, self.judgment)
        self.record["output"]["claims"][0]["text"] = "Changed"
        with self.assertRaisesRegex(ValueError, "Stale"):
            score_one(self.group, self.record, self.judgment)

    def test_failure_stays_in_denominators(self):
        self.record.update(error="timeout", output=None)
        result = score_one(self.group, self.record, None)
        self.assertEqual(result["counts"]["eligible_differences"], 2)
        self.assertEqual(result["metrics"], {"item_accuracy": 0., "coverage": 0., "comparability_accuracy": 0.,
                                            "numerical_correctness": 0., "evidence_support": None})

    def test_empty_success_has_zero_coverage(self):
        self.record["output"] = {"claims": [], "result_table": [], "method_table": []}
        self.assertEqual(score_one(self.group, self.record, None)["metrics"]["coverage"], 0)
        self.assertIsNone(score_one(self.group, self.record, None)["metrics"]["evidence_support"])

    def test_reversed_or_duplicate_pair(self):
        self.record["output"]["result_table"] = [self.row, deepcopy(self.row)]
        self.assertEqual(score_one(self.group, self.record, None)["metrics"]["numerical_correctness"], 0)
        self.row.update(baseline="r2", candidate="r1")
        self.record["output"]["result_table"] = [self.row]
        self.assertEqual(score_one(self.group, self.record, None)["metrics"]["comparability_accuracy"], 0)

    def test_unsafe_arithmetic(self):
        gold = self.group["gold"]["pairs"][0]
        gold.update(label="mismatched", absolute=None, relative_percent=None)
        result = score_one(self.group, self.record, None)
        self.assertEqual(result["counts"]["unsafe_differences"], 1)
        self.assertIsNone(result["metrics"]["numerical_correctness"])
        gold.update(label="matched", absolute="-0.05")
        result = score_one(self.group, self.record, None)
        self.assertEqual(result["counts"]["unsafe_differences"], 1)
        self.assertEqual(result["counts"]["eligible_differences"], 1)

    def test_split_size_and_question_leakage(self):
        validate({"groups": [self.group]}, True)
        with self.assertRaisesRegex(ValueError, "retrieval_shortfall"):
            validate({"groups": [self.group]}, False)
        second = deepcopy(self.group)
        second.update(split="heldout", id="q2")
        with self.assertRaisesRegex(ValueError, "repeated main wording"):
            validate({"groups": [self.group, second]}, True)

    def test_formal_design_retains_retrieval_shortfalls_and_separate_figure_records(self):
        groups = []
        for split in ("dev", "heldout"):
            for i in range(15):
                g = deepcopy(self.group)
                g.update(id=f"{split}-{i}", split=split, task="method" if i < 10 else "result")
                g["question"]["text"] = f"Distinct question {g['id']}"
                g["evidence"] = [{"evidence_id": "figure", "type": "figure"}]
                g["retrieved_passage_ids"] = []
                g["retrieval_shortfall"] = "No eligible text passages passed the frozen retrieval threshold."
                groups.append(g)
        validate({"groups": groups}, False)
        groups[0]["evidence"][0]["type"] = "text"
        with self.assertRaisesRegex(ValueError, "supplemental evidence"):
            validate({"groups": groups}, False)

    def test_freeze_includes_prompt_order_and_budget_without_credentials(self):
        self.group["question"]["kind"] = "result"
        reorder = deepcopy(self.group)
        reorder["question"] = dict(reversed(list(reorder["question"].items())))
        self.assertNotEqual(input_hash(self.group), input_hash(reorder))
        with patch.dict("os.environ", {
                "AIAA_BUDGET_LEDGER": "/private/tmp/hidden-study-ledger", "AIAA_MODEL_API_KEY": "secret-key-here",
                "AIAA_BUDGET_MEMBER_RMB": "10", "AIAA_BUDGET_INPUT_TOKEN_BOUND": "400"}, clear=True):
            config = runner_config({"groups": [self.group]}, Namespace(offline=False, pilot=True, repeats=1))
            self.assertEqual(config["budget_settings"]["AIAA_BUDGET_INPUT_TOKEN_BOUND"], "400")
            self.assertEqual(config["budget_settings"]["AIAA_BUDGET_MEMBER_RMB"], "10")
            self.assertNotIn("hidden-study-ledger", canonical(config))
            self.assertNotIn("secret-key-here", canonical(config))
