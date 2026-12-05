import json
from copy import deepcopy
from pathlib import Path
import unittest

from evaluation.diagnostics import CASES, inputs
from module_c import compare_papers
from module_c.comparison import display
from module_c.numerics import number


def compare(payload, **options):
    return compare_papers(**payload, **options)


class ScienceRecordTests(unittest.TestCase):
    def setUp(self):
        self.p = inputs(CASES[0])

    def test_bad_numeric_transcription(self):
        self.p["rows"][1]["value"] = "0.4"  # Source contains 0.45, not 0.4.
        out = compare(self.p)
        self.assertEqual(out["result_table"][0]["label"], "unknown")
        self.assertIsNone(out["result_table"][0]["difference"])
        self.assertTrue(any("corroborate" in s for s in out["issues"]))

    def test_bound_table_cell_prevents_reading_another_column(self):
        evidence = self.p["evidence"][1]
        evidence["text"] += " Another column reports 0.39."
        evidence["cells"] = {"P2-result": "0.45"}
        self.p["rows"][1]["value"] = "0.39"
        self.assertEqual(compare(self.p)["result_table"][0]["label"], "unknown")

    def test_unrelated_bound_cell_cannot_verify_the_target_row(self):
        table = self.p["evidence"][1]
        table.update(cells={"another-row": "0.45"},
                     text="Another row reports 0.45. The target row was not reported.")
        pair = compare(self.p)["result_table"][0]
        self.assertEqual(pair["label"], "unknown")
        self.assertIsNone(pair["difference"])

    def test_independent_text_can_verify_a_value_but_cannot_override_its_cell(self):
        row, table = self.p["rows"][1], self.p["evidence"][1]
        table.update(cells={"another-row": "0.22"}, text="Another row reports 0.22.")
        passage = {k: table[k] for k in ("paper_id", "source_version", "page")}
        passage.update(evidence_id="independent-text", type="text", text="P2 reports MSE of 0.45.")
        self.p["evidence"].append(passage)
        row["evidence_ids"].insert(0, passage["evidence_id"])
        pair = compare(self.p)["result_table"][0]
        self.assertEqual((pair["label"], pair["difference"]["absolute"]), ("matched", "-0.05"))

        table["cells"][row["row_id"]] = "0.48"
        pair = compare(self.p)["result_table"][0]
        self.assertEqual(pair["label"], "unknown")
        self.assertIsNone(pair["difference"])

    def test_printed_uncertainty_keeps_both_originals(self):
        for row, source in zip(self.p["rows"], self.p["evidence"]):
            row["value"] += " ± 0.02"
            source["cells"] = {row["row_id"]: row["value"]}
        result = compare(self.p)["result_table"][0]
        self.assertEqual(result["difference"]["absolute"], "-0.05")
        self.assertEqual(result["original"][0]["value"], "0.50 ± 0.02")
        self.p["rows"][1]["value"] = "[0.43, 0.47]"
        self.assertIsNone(compare(self.p)["result_table"][0]["difference"])

    def test_missing_forecast_horizon_on_both_sides(self):
        del self.p["question"]["required_settings"]
        for row in self.p["rows"]:
            del row["settings"]["horizon"]
        result = compare(self.p)["result_table"][0]
        self.assertEqual(result["checks"]["horizon"]["status"], "unknown")
        self.assertIsNone(result["difference"])

    def test_field_specific_sources_and_conflict_precedence(self):
        self.p["rows"][1]["settings"]["split"] = {"value": "train", "evidence_ids": ["P1-table"]}
        self.p["rows"][1]["settings"]["dataset"] = "Different dataset"
        result = compare(self.p)["result_table"][0]
        self.assertEqual(result["label"], "mismatched")
        self.assertEqual(result["checks"]["split"]["candidate_evidence_ids"], [])
        self.assertEqual(result["checks"]["dataset"]["candidate_evidence_ids"], ["P2-table"])

    def test_bad_source_does_not_discard_other_pairs(self):
        row, card, source = [deepcopy(self.p[k][1]) for k in ("rows", "cards", "evidence")]
        row.update(row_id="third", paper_id="P3", evidence_ids=["third-ev"])
        source.update(paper_id="P3", evidence_id="third-ev")
        card["paper_id"] = "P3"
        self.p["cards"].append(card)
        self.p["rows"].append(row)
        self.p["evidence"].extend([source, dict(source, text="Inconsistent transcription.")])
        self.p["question"]["pairs"].append(["P1-result", "third"])
        out = compare(self.p)
        self.assertEqual([p["label"] for p in out["result_table"]], ["matched", "unknown"])

    def test_input_is_not_mutated(self):
        original = deepcopy(self.p)
        compare(self.p)
        self.assertEqual(self.p, original)

    def test_question_scopes_rows_and_direction(self):
        root = Path(__file__).resolve().parents[1]
        fixture = json.loads((root / "examples" / "demo.json").read_text())
        args = {k: fixture[k] for k in ("cards", "evidence", "rows")}
        out = compare_papers("Compare the 96-step MSE", **args)
        self.assertEqual(len(out["result_table"]), 1)
        reverse = compare_papers("How does MSE change from birch-96 to aster-96?", **args)
        self.assertEqual(reverse["result_table"][0]["difference"]["absolute"], "0.05")

    def test_unknown_unit_and_nonfinite_value(self):
        for field, value in [("unit", "unparsed custom scale"), ("value", "NaN")]:
            p = deepcopy(self.p)
            p["rows"][1][field] = value
            self.assertEqual(compare(p)["result_table"][0]["label"], "unknown")

    def test_figure_caption_with_no_text_and_text_chunk_alias(self):
        ev = self.p["evidence"][0]
        ev["type"] = "figure"
        ev["caption"] = ev.pop("text")
        ev = self.p["evidence"][1]
        ev["type"], ev["chunk_id"] = "text", ev.pop("evidence_id")
        out = compare(self.p)
        self.assertEqual(out["result_table"][0]["label"], "matched")
        self.assertEqual(out["claims"][0]["evidence_chunk_ids"], ["P2-table"])

    def test_higher_lower_negative_reference_and_zero(self):
        for spec in (CASES[1], CASES[3], CASES[4]):
            pair = compare(inputs(spec))["result_table"][0]
            self.assertEqual(pair["difference"]["relative_percent"], spec["relative"])
            self.assertEqual(pair["difference"]["interpretation"],
                             "worsened" if spec is CASES[3] else "improved")
        self.assertEqual(display(number("100")), "100")

    def test_contradictory_model_statement_conserves_checked_result(self):
        class WrongModel:
            def complete(self, system, payload):
                return {"claims": [{"id": 0, "text": "MSE increases by 70.", "evidence_ids": ["wrong"]}]}
        out = compare(self.p, model=WrongModel())
        self.assertEqual(out["status"], "partial")
        self.assertIn("-0.05", out["claims"][0]["text"])
        self.assertNotIn("70", out["claims"][0]["text"])
        self.assertTrue(any("disagreed" in s for s in out["issues"]))
