"""The paper pilot reuses D's inputs and keeps reference answers in the scorer."""

import argparse
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from evaluation import study
from examples.pilot_manifest import DEFAULT_FIXTURE, DEFAULT_OUTPUT, ROOT, build_manifest
from module_c import compare_papers


def execute(*args):
    proc = subprocess.run([sys.executable, "-B", "-m", *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=15)
    if proc.returncode:
        raise AssertionError(f"{proc.stdout}\n{proc.stderr}")
    return proc.stdout


class PaperPilotTests(unittest.TestCase):
    def test_saved_manifest_reproducible_and_labels_only_reach_scorer(self):
        fixture = study.read(DEFAULT_FIXTURE)
        self.assertEqual(build_manifest(fixture), study.read(DEFAULT_OUTPUT))
        marker = "label-access-test::8e2ca8d6"
        fixture["cases"][0]["gold"]["items"][0]["description"] = marker
        manifest = build_manifest(fixture)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.json"
            study.save(path, manifest)
            args = argparse.Namespace(manifest=path, out=Path(temp) / "study",
                                      pilot=True, offline=True, resume=False, repeats=1)
            with patch("module_c.compare_papers", wraps=compare_papers) as compare:
                self.assertEqual(study.run(args), 0)
            self.assertEqual(len(compare.call_args_list), len(fixture["cases"]))
            for call, group in zip(compare.call_args_list, manifest["groups"]):
                actual = call.kwargs
                self.assertEqual(set(actual), {*study.INPUT_KEYS, "model", "condition"})
                self.assertNotIn(marker, json.dumps(actual))
                self.assertEqual(json.dumps({k: actual[k] for k in study.INPUT_KEYS}),
                                 json.dumps({k: group[k] for k in study.INPUT_KEYS}))

    def test_cli_and_study_agree_on_each_real_question(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest, out = root / "manifest.json", root / "study"
            execute("examples.pilot_manifest", "--output", str(manifest))
            execute("evaluation.study", "run", str(manifest), str(out), "--pilot", "--offline")
            execute("evaluation.study", "score", str(manifest), str(out))
            records = list(study.get_records(manifest, out))
            self.assertEqual({group["id"] for group, run in records},
                             {"ece", "methods", "footnote", "cross"})
            for group, record in records:
                with self.subTest(case=group["id"]):
                    demo = json.loads(execute("paper_agent", "demo", "--fixture", str(DEFAULT_FIXTURE),
                                              "--case", group["id"], "--json"))
                    self.assertIsNone(record["error"])
                    for key in ("claims", "result_table", "method_table", "sources", "issues", "status"):
                        self.assertEqual(demo["comparison"][key], record["output"][key])
            scores = study.read(out / "scores.json")
            self.assertEqual(scores["human_review"], "pending")
            self.assertTrue(all(not row["errors"] for row in scores["per_run"]))
            self.assertEqual(sum(row["counts"]["correct_labels"] for row in scores["per_run"]), 3)
            self.assertEqual(sum(row["counts"]["correct_differences"] for row in scores["per_run"]), 2)


if __name__ == "__main__":
    unittest.main()
