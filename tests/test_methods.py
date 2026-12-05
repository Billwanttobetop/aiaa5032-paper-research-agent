import io
import json
import unittest
from unittest.mock import Mock

from module_c.methods import align_methods
from module_c.model import ModelClient, ModelError


class MethodAlignmentTests(unittest.TestCase):
    def setUp(self):
        self.q = {"text": "Compare the methods.", "kind": "method", "fields": ["method"]}
        self.card = {"paper_id": "a", "source_version": "v1", "title": "Study A", "fields": {}}
        self.ev = {"evidence_id": "c", "paper_id": "a", "source_version": "v1",
                   "type": "figure", "page": 3, "text": "We propose spectral\n filtering for time series."}
        self.cell = {"value": "spectral filtering", "evidence_ids": ["c"]}

    def test_exact_extract_and_skip_paid_call(self):
        self.card["fields"]["method"] = self.cell
        model = Mock()
        rows, issues = align_methods(self.q, [self.card], [self.ev], model)
        self.assertEqual(issues, [])
        self.assertEqual(rows[0]["evidence_ids"], ["c"])
        self.assertEqual(rows[0]["status"], "known")
        model.complete.assert_not_called()

    def test_scope_identity_and_boundary(self):
        self.card["fields"]["method"] = self.cell
        for change in [{"source_version": "v2"}, {"paper_id": "b"}, {"page": 0},
                       {"page": True}, {"text": "spectral filterings"}, {"text": "Spectral filtering"}]:
            with self.subTest(change=change):
                row, issues = align_methods(self.q, [self.card], [dict(self.ev, **change)])
                self.assertEqual(row[0]["status"], "unknown")
                self.assertTrue(issues)
        row, _ = align_methods(self.q, [self.card], [self.ev, dict(self.ev, page=2)])
        self.assertEqual(row[0]["status"], "unknown")

    def test_original_conflict_cannot_be_overwritten(self):
        self.card["fields"]["method"] = dict(self.cell, status="conflict")
        rows, issues = align_methods(dict(self.q, fields=[]), [self.card], [self.ev],
                                     self.model_with(self.cell))
        self.assertEqual(rows[0], {"paper_id": "a", "field": "method", "status": "conflict",
                                   "value": None, "evidence_ids": ["c"]})
        self.assertTrue(issues)

    def model_with(self, cell):
        model = Mock()
        model.complete.return_value = {"fields": ["method"], "cells": [
            dict(cell, paper_id="a", field="method")
        ]}
        return model

    def test_model_assisted_extraction(self):
        rows, issues = align_methods(self.q, [self.card], [self.ev], self.model_with(self.cell))
        self.assertEqual(issues, [])
        self.assertEqual(rows[0]["status"], "known")

    def test_model_fabrication_is_an_unresolved_cell(self):
        proposed = dict(self.cell, value="recurrent attention")
        rows, issues = align_methods(self.q, [self.card], [self.ev], self.model_with(proposed))
        self.assertEqual(rows[0]["status"], "unknown")
        self.assertTrue(issues)

    def test_actual_failures_remain_visible(self):
        model = Mock()
        model.complete.side_effect = ModelError("HTTP 503")
        rows, issues = align_methods(self.q, [self.card], [self.ev], model)
        self.assertEqual(rows[0]["status"], "unknown")
        self.assertTrue(any("503" in item for item in issues))

    def test_upstream_summary_with_verified_caption(self):
        self.card["fields"]["method"] = dict(self.cell, value="Frequency-domain filter",
                                               quote="spectral filtering")
        fig = {k: v for k, v in self.ev.items() if k != "text"}
        fig.update(caption="Diagram of spectral filtering.", description="Two layers.")
        rows, issues = align_methods(self.q, [self.card], [fig])
        self.assertFalse(issues)
        self.assertEqual(rows[0]["basis"], "upstream_summary_with_quote")
        self.assertEqual(rows[0]["source_quotes"], [
            {"evidence_id": "c", "source_field": "caption", "quote": "spectral filtering"}])
        self.card["fields"]["method"]["quote"] = "Two layers."
        rows, _ = align_methods(self.q, [self.card], [fig])
        self.assertEqual(rows[0]["source_quotes"][0]["source_field"], "description")

    def test_summary_with_multiple_exact_quotes(self):
        self.card["fields"]["method"] = {"value": "A two-stage method", "evidence_ids": ["c", "c2"],
                                          "quotes": {"c": "spectral filtering", "c2": "fast projection"}}
        evidence = [self.ev, dict(self.ev, evidence_id="c2", text="This uses fast projection.")]
        rows, issues = align_methods(self.q, [self.card], evidence)
        self.assertFalse(issues)
        self.assertEqual(len(rows[0]["source_quotes"]), 2)
        self.card["fields"]["method"]["quotes"]["c2"] = "missing quote"
        rows, issues = align_methods(self.q, [self.card], evidence)
        self.assertEqual(rows[0]["status"], "unknown")
        self.assertTrue(issues)

    def test_raw_figure_does_not_create_evidence(self):
        self.card["fields"]["method"] = self.cell
        fig = {k: v for k, v in self.ev.items() if k != "text"}
        fig["crop"] = "figure-1.png"
        rows, issues = align_methods(self.q, [self.card], [fig])
        self.assertEqual(rows[0]["status"], "unknown")
        self.assertTrue(issues)

    def test_online_extraction_cannot_use_a_quote_to_invent_a_summary(self):
        proposed = dict(self.cell, value="unrelated method", quote="spectral filtering")
        rows, issues = align_methods(self.q, [self.card], [self.ev], self.model_with(proposed))
        self.assertEqual(rows[0]["status"], "unknown")
        self.assertTrue(issues)

    def test_inferred_user_dimensions(self):
        self.card["fields"] = {"method": self.cell, "training_data": self.cell}
        rows, _ = align_methods({"text": "比较使用的训练数据", "kind": "method"}, [self.card], [self.ev])
        self.assertEqual([row["field"] for row in rows], ["training_data"])


class ModelClientTests(unittest.TestCase):
    def client_with(self, message, **kwargs):
        client = ModelClient("http://localhost:9999/v1", "fake", **kwargs)
        client._opener = Mock()
        response = {"usage": {"prompt_tokens": 100, "completion_tokens": 20}, "choices": [
            {"finish_reason": "stop", "message": {"content": message}}]}
        client._opener.open.return_value = io.BytesIO(json.dumps(response).encode())
        return client

    def test_valid_json_and_accounting(self):
        client = self.client_with('{"answer": 12}', input_rate=2, output_rate=3)
        self.assertEqual(client.complete("return JSON", {"input": "value"}), {"answer": 12})
        log = client.calls[0]
        self.assertEqual(log["status"], "ok")
        self.assertEqual(log["prompt_tokens"], 100)
        self.assertAlmostEqual(log["cost_rmb"], 260 / 1_000_000)
        self.assertGreaterEqual(log["latency_ms"], 0)

    def test_invalid_json_retains_attempt_and_usage(self):
        for invalid in ["[1, 2]", "not JSON", '{"value": NaN}']:
            with self.subTest(invalid=invalid):
                client = self.client_with(invalid)
                with self.assertRaises(ModelError):
                    client.complete("JSON", {})
                self.assertEqual(client.calls[0]["status"], "error")
                self.assertEqual(client.calls[0]["completion_tokens"], 20)
                self.assertIsNone(client.calls[0]["cost_rmb"])

    def test_network_failure_counted_once(self):
        client = self.client_with("")
        client._opener.open.side_effect = TimeoutError()
        with self.assertRaises(ModelError):
            client.complete("JSON", {})
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(client.calls[0]["status"], "error")
        self.assertIsNone(client.calls[0]["prompt_tokens"])

    def test_misconfigured_remote(self):
        with self.assertRaises(ModelError):
            ModelClient("http://provider.invalid/v1", "fake")
