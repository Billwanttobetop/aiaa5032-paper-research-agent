import io
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

from module_c.budget import BudgetError, BudgetLedger
from module_c.model import ModelClient, ModelError


def attempt_one(path):
    ledger = BudgetLedger(path, member_rmb="0.000001", team_rmb="0.000001")
    try:
        ledger.reserve(0, 1, 0, 1, "concurrent-test")
    except BudgetError:
        return False
    return True


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "budget.sqlite"

    def test_atomic_across_processes_and_restart(self):
        with ProcessPoolExecutor(max_workers=3) as pool:
            successes = list(pool.map(attempt_one, [self.path] * 5))
        self.assertEqual(sum(successes), 1)
        self.assertFalse(attempt_one(self.path))

    def test_member_and_team_limits(self):
        a = BudgetLedger(self.path, member="A", member_rmb="0.000001", team_rmb="0.000002")
        b = BudgetLedger(self.path, member="B", member_rmb="0.000002", team_rmb="0.000002")
        a.reserve(0, 1, 0, 1, "first")
        with self.assertRaises(BudgetError):
            a.reserve(0, 1, 0, 1, "individual exhausted")
        b.reserve(0, 1, 0, 1, "second")
        with self.assertRaises(BudgetError):
            b.reserve(0, 1, 0, 1, "team exhausted")
        with self.assertRaises(BudgetError):
            BudgetLedger(self.path, member="A", member_rmb=100, team_rmb=100)

    def test_reserve_estimate_and_release_verified_usage(self):
        ledger = BudgetLedger(self.path, member_rmb=1, team_rmb=1, input_token_bound=500)
        entry = ledger.reserve(100, 1000, 2, 3, "ok")
        self.assertEqual(entry["input_token_bound"], 500)
        self.assertAlmostEqual(entry["budget_reserved_rmb"], 0.004)
        actual = ledger.settle(entry["budget_reservation_id"], 200, 100)
        self.assertEqual(actual["budget_state"], "settled")
        self.assertAlmostEqual(actual["budget_accounted_rmb"], 0.0007)
        self.assertEqual(ledger.settle(entry["budget_reservation_id"], 200, 100), actual)
        self.assertEqual(ledger.settle(entry["budget_reservation_id"]), actual)
        with self.assertRaises(BudgetError):
            ledger.settle(entry["budget_reservation_id"], 201, 100)

    def test_unknown_usage_stays_reserved_and_can_be_reconciled(self):
        ledger = BudgetLedger(self.path, member_rmb="0.000001", team_rmb=1)
        entry = ledger.reserve(0, 1, 0, 1, "timed-out")
        self.assertEqual(ledger.settle(entry["budget_reservation_id"], 0)["budget_state"], "usage_unknown")
        with self.assertRaises(BudgetError):
            ledger.reserve(0, 1, 0, 1, "retry")
        ledger.settle(entry["budget_reservation_id"], 0, 0)
        ledger.reserve(0, 1, 0, 1, "verified no charge")

    def test_real_charge_kept_when_provider_exceeds_bound(self):
        ledger = BudgetLedger(self.path, member_rmb="0.000002", team_rmb=1)
        entry = ledger.reserve(0, 1, 0, 1, "underestimated")
        event = ledger.settle(entry["budget_reservation_id"], 1, 3)
        self.assertTrue(event["budget_exceeded_reservation"])
        self.assertAlmostEqual(event["budget_accounted_rmb"], 0.000003)
        with self.assertRaises(BudgetError):
            ledger.reserve(0, 1, 0, 1, "stop")

    def test_client_failure_holds_funds_and_denial_does_not_send(self):
        ledger = BudgetLedger(self.path, member_rmb="0.000001", team_rmb=1)
        client = ModelClient("http://localhost:9999/v1", "fixture", max_tokens=1,
                             input_rate=0, output_rate=1, budget=ledger)
        client._opener = Mock()
        client._opener.open.side_effect = TimeoutError()
        with self.assertRaises(ModelError):
            client.complete("JSON", {})
        self.assertEqual(client.calls[0]["budget_state"], "usage_unknown")
        self.assertTrue(client.calls[0]["request_sent"])
        with self.assertRaises(ModelError):
            client.complete("JSON", {})
        self.assertFalse(client.calls[1]["request_sent"])
        client._opener.open.assert_called_once()

    def test_client_settles_even_if_completion_is_malformed(self):
        ledger = BudgetLedger(self.path)
        client = ModelClient("http://localhost:9999/v1", "fixture", input_rate=2, output_rate=3, budget=ledger)
        client._opener = Mock()
        response = {"usage": {"prompt_tokens": 2, "completion_tokens": 2},
                    "choices": [{"message": {"content": "invalid"}}]}
        client._opener.open.return_value = io.BytesIO(json.dumps(response).encode())
        with self.assertRaises(ModelError):
            client.complete("JSON", {})
        self.assertEqual(client.calls[0]["budget_state"], "settled")
        self.assertAlmostEqual(client.calls[0]["budget_accounted_rmb"], 0.00001)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT state,billed_nano FROM budget_requests").fetchall(),
                             [("settled", 10000)])

    def test_prices_required_only_in_budget_mode(self):
        ledger = BudgetLedger(self.path)
        with self.assertRaises(ModelError):
            ModelClient("http://localhost:9999/v1", "fixture", budget=ledger)
        ModelClient("http://localhost:9999/v1", "fixture")
