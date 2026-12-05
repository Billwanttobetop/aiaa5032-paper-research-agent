"""Opt-in local HTTP protocol test. Run explicitly with python3 tests/http_loopback.py.

The provider returns fixed responses on 127.0.0.1. Its reported token counts
and prices are test values. No online model or account is used.
"""

import hashlib
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODEL = "protocol-test-model"
TEST_TOKEN = "fictional-loopback-token"
TOKEN_COST = (100 * 2 + 20 * 8) / 1_000_000


def scripted_reply(payload):
    if "statements" in payload:
        return {"claims": [
            {"id": s["id"], "text": s["texts"][-1], "evidence_ids": s["evidence_ids"]}
            for s in payload["statements"]
        ]}
    if "allowed_fields" in payload:
        return {"fields": ["method"], "cells": [
            {"paper_id": "birch", "field": "method", "value": "causal convolution",
             "evidence_ids": ["birch-method"]}
        ]}
    if payload["requested_pairs"] != [["aster-96", "birch-96"]]:
        raise ValueError("unexpected test question")
    ids = ["aster-table", "birch-table"]
    return {
        "result_table": [{"baseline": "aster-96", "candidate": "birch-96", "label": "matched",
                          "reasons": [], "evidence_ids": ids,
                          "difference": {"absolute": "-0.05", "relative_percent": "-10",
                                         "unit": "score", "interpretation": "improved"}}],
        "claims": [{"text": "Birch's reported MSE was 10% lower than Aster's.", "evidence_ids": ids}],
    }


class MockProvider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        request = json.loads(raw)
        payload = json.loads(request["messages"][1]["content"])
        self.server.seen.append({
            "path": self.path, "authorized": self.headers.get("Authorization") == "Bearer " + TEST_TOKEN,
            "request": request, "payload": payload, "sha256": hashlib.sha256(raw).hexdigest(),
        })
        if self.server.mode == "unavailable":
            self.send_error(503)
            return
        content = ("not json" if self.server.mode == "malformed" else json.dumps(scripted_reply(payload)))
        body = json.dumps({
            "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class HttpProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), MockProvider)
        cls.addClassCleanup(cls.server.server_close)
        thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join, 2)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.server.mode = "ok"
        self.server.seen = []

    def cli(self, condition="full", *extra, success=True):
        # Build an isolated child environment with only the loopback endpoint,
        # fictional key, and a temporary budget ledger.
        env = {
            "AIAA_MODEL_BASE_URL": f"http://127.0.0.1:{self.server.server_port}/mock/v1",
            "AIAA_MODEL_NAME": MODEL, "AIAA_MODEL_API_KEY": TEST_TOKEN,
            "AIAA_MODEL_TEMPERATURE": "0.25", "AIAA_MODEL_MAX_TOKENS": "64",
            "AIAA_MODEL_TIMEOUT": "3", "AIAA_MODEL_INPUT_RMB_PER_MTOK": "2",
            "AIAA_MODEL_OUTPUT_RMB_PER_MTOK": "8", "NO_PROXY": "*", "no_proxy": "*",
            "AIAA_BUDGET_LEDGER": str(self.temp / "fixture.sqlite"),
        }
        proc = subprocess.run([sys.executable, "-B", "-m", "paper_agent", "demo", "--model",
                               "--json", "--condition", condition, *extra], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=15)
        self.assertNotIn(TEST_TOKEN, proc.stdout + proc.stderr)
        if success:
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)["comparison"]
        self.assertNotEqual(proc.returncode, 0)
        return json.loads(proc.stderr)

    def test_four_conditions_over_http(self):
        for arm, expected_calls in (("full", 1), ("direct", 1),
                                    ("no_comparability", 2), ("no_arithmetic", 2)):
            with self.subTest(condition=arm):
                self.server.seen.clear()
                result = self.cli(arm)
                self.assertEqual(result["condition"], arm)
                self.assertEqual(result["status"], "ok")
                self.assertEqual(result["result_table"][0]["difference"]["relative_percent"], "-10")
                calls = result["usage"]["calls"]
                self.assertEqual(len(calls), expected_calls)
                self.assertEqual(len(self.server.seen), expected_calls)
                self.assertAlmostEqual(sum(c["cost_rmb"] for c in calls), expected_calls * TOKEN_COST)
                for event, call in zip(self.server.seen, calls):
                    self.assertEqual(event["path"], "/mock/v1/chat/completions")
                    self.assertTrue(event["authorized"])
                    request = event["request"]
                    self.assertEqual(request["model"], MODEL)
                    self.assertEqual(request["response_format"], {"type": "json_object"})
                    self.assertEqual(request["temperature"], 0.25)
                    self.assertEqual(request["max_tokens"], 64)
                    self.assertEqual(call["request_sha256"], event["sha256"])
                    self.assertTrue(call["request_sent"])
                    self.assertEqual((call["status"], call["budget_state"]), ("ok", "settled"))
                    self.assertEqual((call["prompt_tokens"], call["completion_tokens"]), (100, 20))
                    self.assertAlmostEqual(float(call["budget_accounted_rmb"]), TOKEN_COST)
                first = self.server.seen[0]["payload"]
                self.assertEqual("checked_settings" in first, arm == "no_arithmetic")
                self.assertEqual("statements" in first, arm == "full")
                self.assertEqual("requested_pairs" in first, arm != "full")

    def test_method_extraction_and_synthesis(self):
        fixture = json.loads((ROOT / "examples" / "demo.json").read_text())
        del fixture["cards"][1]["fields"]["method"]
        path = self.temp / "missing-field.json"
        path.write_text(json.dumps(fixture), encoding="utf-8")
        result = self.cli("full", "--fixture", str(path), "--case", "methods")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(self.server.seen), 2)
        self.assertIn("allowed_fields", self.server.seen[0]["payload"])
        self.assertIn("statements", self.server.seen[1]["payload"])
        self.assertEqual(result["method_table"][1]["value"], "causal convolution")

    def test_http_failure_and_error_trace(self):
        self.server.mode = "unavailable"
        result = self.cli()
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["result_table"][0]["difference"]["absolute"], "-0.05")
        call = result["usage"]["calls"][0]
        self.assertIn("503", call["error"])
        self.assertEqual((call["status"], call["budget_state"]), ("error", "usage_unknown"))
        self.assertIsNone(call["cost_rmb"])
        self.assertTrue(call["request_sent"])
        failed = self.cli("direct", success=False)
        self.assertIn("503", failed["error"])
        self.assertEqual(failed["trace"][-1]["status"], "error")

    def test_invalid_json_with_reported_usage(self):
        self.server.mode = "malformed"
        result = self.cli()
        self.assertEqual(result["status"], "partial")
        call = result["usage"]["calls"][0]
        self.assertEqual((call["status"], call["budget_state"]), ("error", "settled"))
        self.assertAlmostEqual(call["cost_rmb"], TOKEN_COST)
        self.assertIn("Invalid JSON", call["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
