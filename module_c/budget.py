"""Shared, durable API cost reservations. All participating callers use the same SQLite file."""

import os
import sqlite3
import uuid
from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path


class BudgetError(RuntimeError):
    """The call could not be reserved or its usage could not be reconciled."""


NANO = Decimal(1_000_000_000)


def _nonnegative(value, name):
    try:
        n = Decimal(str(value))
    except (ValueError, InvalidOperation) as exc:
        raise BudgetError(f"{name} must be a finite nonnegative number.") from exc
    if not n.is_finite() or n < 0 or n > 1_000_000_000:
        raise BudgetError(f"{name} is outside the supported nonnegative range.")
    return n


def _charge(inp, out, input_rate, output_rate):
    # Integer nano-RMB prevents concurrent floating point accumulation or under-reservation.
    raw = (inp * input_rate + out * output_rate) * NANO / 1_000_000
    result = int(raw.to_integral_value(rounding=ROUND_CEILING))
    if result > 2**63 - 1:
        raise BudgetError("Request charge exceeds the supported range.")
    return result


def _rmb(amount):
    return float(Decimal(amount) / NANO)


class BudgetLedger:
    def __init__(self, path, *, member="C", member_rmb=150, team_rmb=600, input_token_bound=None):
        if not path or str(path) == ":memory:":
            raise BudgetError("Choose a persistent SQLite file for the shared budget.")
        if not isinstance(member, str) or not member.strip():
            raise BudgetError("The budget member must have a name.")
        self.path = Path(path).expanduser().resolve()
        self.member = member.strip()
        self.member_cap = int((_nonnegative(member_rmb, "member_rmb") * NANO).to_integral_value(rounding=ROUND_FLOOR))
        self.team_cap = int((_nonnegative(team_rmb, "team_rmb") * NANO).to_integral_value(rounding=ROUND_FLOOR))
        try:
            self.input_token_bound = None if input_token_bound is None else int(str(input_token_bound))
        except (ValueError, TypeError) as exc:
            raise BudgetError("input_token_bound must be a positive integer.") from exc
        if self.input_token_bound is not None and self.input_token_bound < 1:
            raise BudgetError("input_token_bound must be a positive integer.")
        if self.input_token_bound is not None and self.input_token_bound > 2**63 - 1:
            raise BudgetError("input_token_bound is outside the supported range.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS budget_caps (name TEXT PRIMARY KEY, limit_nano INTEGER NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS budget_requests (
                id TEXT PRIMARY KEY, member TEXT NOT NULL, fingerprint TEXT NOT NULL,
                input_bound INTEGER NOT NULL, output_bound INTEGER NOT NULL,
                input_rate TEXT NOT NULL, output_rate TEXT NOT NULL,
                reserve_nano INTEGER NOT NULL, billed_nano INTEGER, state TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT
            )""")
            for key, cap in [("team", self.team_cap), ("member:"+self.member, self.member_cap)]:
                db.execute("INSERT OR IGNORE INTO budget_caps VALUES (?, ?)", (key, cap))
                if db.execute("SELECT limit_nano FROM budget_caps WHERE name=?", (key,)).fetchone()[0] != cap:
                    raise BudgetError(f"Configured {key} cap differs from the cap saved in this ledger.")

    @classmethod
    def from_env(cls):
        path = os.getenv("AIAA_BUDGET_LEDGER")
        if not path:
            return None
        return cls(path, member=os.getenv("AIAA_BUDGET_MEMBER", "C"),
                   member_rmb=os.getenv("AIAA_BUDGET_MEMBER_RMB", "150"),
                   team_rmb=os.getenv("AIAA_BUDGET_TEAM_RMB", "600"),
                   input_token_bound=os.getenv("AIAA_BUDGET_INPUT_TOKEN_BOUND"))

    @contextmanager
    def _transaction(self):
        try:
            with closing(sqlite3.connect(self.path, timeout=20)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                yield db
        except sqlite3.Error as exc:
            raise BudgetError(f"Budget ledger unavailable ({type(exc).__name__}).") from exc

    def reserve(self, serialized_bytes, max_output, input_rate, output_rate, fingerprint):
        if type(serialized_bytes) is not int or serialized_bytes < 0 or type(max_output) is not int or max_output < 1:
            raise BudgetError("Invalid request size or output limit.")
        # UTF-8 bytes conservatively bound visible text tokens for byte-backed
        # tokenizers. Allow chat framing; a provider-supplied higher bound covers
        # additional hidden inputs. No images are sent by this text-only client.
        inp = max(serialized_bytes + 256, self.input_token_bound or 0)
        if max(inp, max_output) > 2**63 - 1:
            raise BudgetError("Token limits exceed the ledger's supported range.")
        ir = _nonnegative(input_rate, "input_rate")
        outr = _nonnegative(output_rate, "output_rate")
        amount = _charge(inp, max_output, ir, outr)
        entry = uuid.uuid4().hex
        with self._transaction() as db:
            team, member = db.execute("""SELECT
                COALESCE(SUM(COALESCE(billed_nano,reserve_nano)),0),
                COALESCE(SUM(CASE WHEN member=? THEN COALESCE(billed_nano,reserve_nano) ELSE 0 END),0)
                FROM budget_requests""", (self.member,)).fetchone()
            if team+amount > self.team_cap or member+amount > self.member_cap:
                raise BudgetError("Request would exceed the available member or team budget.")
            db.execute("""INSERT INTO budget_requests
                (id,member,fingerprint,input_bound,output_bound,input_rate,output_rate,reserve_nano,state)
                VALUES (?,?,?,?,?,?,?,?,'reserved')""",
                       (entry, self.member, fingerprint, inp, max_output, str(ir), str(outr), amount))
        return {"budget_reservation_id": entry, "budget_reserved_rmb": _rmb(amount), "input_token_bound": inp}

    def settle(self, entry, input_tokens=None, output_tokens=None):
        """Idempotently reconcile known token usage. Unknown or interrupted calls hold the full reserve."""
        with self._transaction() as db:
            row = db.execute("""SELECT input_rate,output_rate,reserve_nano,billed_nano
                                FROM budget_requests WHERE id=? AND member=?""", (entry, self.member)).fetchone()
            if row is None:
                raise BudgetError("Reservation not found for this member.")
            ir, outr, reserve, billed = row
            if any(type(t) is not int or t < 0 for t in (input_tokens, output_tokens)):
                if billed is None:
                    db.execute("UPDATE budget_requests SET state='usage_unknown', updated_at=CURRENT_TIMESTAMP WHERE id=?", (entry,))
                    return {"budget_state": "usage_unknown", "budget_accounted_rmb": _rmb(reserve)}
                charge = billed
            else:
                charge = _charge(input_tokens, output_tokens, Decimal(ir), Decimal(outr))
                if billed is not None and billed != charge:
                    raise BudgetError("A different charge is already recorded for this reservation.")
                db.execute("""UPDATE budget_requests SET state='settled', billed_nano=?, updated_at=CURRENT_TIMESTAMP
                              WHERE id=?""", (charge, entry))
        return {"budget_state": "settled", "budget_accounted_rmb": _rmb(charge),
                "budget_exceeded_reservation": charge > reserve}
