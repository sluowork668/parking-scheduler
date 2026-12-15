"""Local payment history. Only confirmed receipts contribute to spending."""

import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from scheduling.model import ScheduledTask


SCENARIO_LABELS = {
    "approved": "Approved",
    "declined": "Card declined",
    "failed": "Payment failed",
    "disconnect": "Connection lost",
    "missing-receipt": "Missing receipt",
    "wrong-total": "Amount mismatch",
    "wrong-reference": "Reference mismatch",
    "inactive": "Session inactive",
}


def history_path(tasks: Path) -> Path:
    return tasks.with_name(tasks.name + ".payments.sqlite")


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS simulation_details (
            task_id TEXT PRIMARY KEY REFERENCES simulated_attempts(task_id),
            zone TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            parking INTEGER,
            convenience INTEGER,
            limit_cents INTEGER,
            scenario TEXT
        );
        CREATE TABLE IF NOT EXISTS confirmed_receipts (
            reference TEXT NOT NULL UNIQUE,
            task_id TEXT PRIMARY KEY NOT NULL,
            zone TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            minutes INTEGER NOT NULL,
            parking INTEGER NOT NULL,
            convenience INTEGER NOT NULL,
            cents INTEGER NOT NULL,
            CHECK(parking >= 0 AND convenience >= 0 AND cents = parking + convenience AND cents > 0)
        );
        CREATE TABLE IF NOT EXISTS live_attempts (
            task_id TEXT PRIMARY KEY NOT NULL,
            zone TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            minutes INTEGER NOT NULL CHECK(minutes > 0),
            parking INTEGER NOT NULL CHECK(parking >= 0),
            convenience INTEGER NOT NULL CHECK(convenience >= 0),
            cents INTEGER NOT NULL CHECK(cents = parking + convenience AND cents > 0),
            limit_cents INTEGER NOT NULL CHECK(cents <= limit_cents),
            outcome TEXT NOT NULL CHECK(outcome IN ('unknown','blocked','paid','not_charged'))
        );
    """)


def _stamp(at):
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("A receipt needs a timezone.")
    return at.astimezone(timezone.utc).isoformat()


def record_simulation(db, task, parking, convenience, scenario):
    """Use the same transaction as the attempt reservation, including on crashes."""
    db.execute(
        "INSERT INTO simulation_details VALUES (?, ?, ?, ?, ?, ?, ?)",
        (task.id, task.zone_number, _stamp(datetime.now(timezone.utc)),
         parking, convenience, task.max_charge_cents, scenario if scenario in SCENARIO_LABELS else None),
    )


class PaymentHistory:
    def __init__(self, path: Path):
        self.path = path

    def reserve_live(self, attempt_id, task, quote, now):
        """Commit before the click. This first supervised version allows one stay at a time."""
        if (quote.issues or quote.minutes != task.duration_minutes
                or not attempt_id or not task.max_charge_cents or not quote.total_cents):
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            initialize(db)
            db.execute("BEGIN IMMEDIATE")
            busy = db.execute("""
                SELECT 1 FROM live_attempts
                WHERE task_id = ? OR outcome = 'unknown'
                UNION ALL
                SELECT 1 FROM confirmed_receipts WHERE task_id = ?
                   OR unixepoch(recorded_at) + minutes * 60 > ?
                LIMIT 1
            """, (attempt_id, attempt_id, now.timestamp())).fetchone()
            if busy:
                return False
            db.execute("""
                INSERT INTO live_attempts VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unknown')
            """, (attempt_id, task.zone_number, _stamp(now), task.duration_minutes,
                  quote.parking_cents, quote.convenience_cents, quote.total_cents,
                  task.max_charge_cents))
            return True

    def mark_unsubmitted(self, attempt_id):
        """Only for a definitive pre-click cancellation, never after an exception."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE live_attempts SET outcome='blocked' WHERE task_id=? AND outcome='unknown'",
                       (attempt_id,))

    def unresolved(self):
        """Return the single pending local record for supervised reconciliation."""
        if not self.path.exists():
            return None
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='live_attempts'").fetchone():
                return None
            rows = db.execute("SELECT * FROM live_attempts WHERE outcome='unknown'").fetchall()
            if len(rows) > 1:
                raise ValueError("Multiple unresolved attempts. Check the payment log.")
            return dict(rows[0]) if rows else None

    def reconcile(self, attempt_id, *, total, reference=None):
        """Record an operator-verified provider outcome without a new submission."""
        if type(total) is not int or total < 0:
            raise ValueError("Invalid verified total.")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM live_attempts WHERE task_id=? AND outcome='unknown'",
                             (attempt_id,)).fetchone()
            if not row:
                if reference and total > 0 and db.execute(
                    "SELECT 1 FROM confirmed_receipts WHERE task_id=? AND reference=? AND cents=?",
                    (attempt_id, reference, total),
                ).fetchone():
                    return
                raise ValueError("Attempt is no longer unresolved.")
            if total == 0 and reference is None:
                status = "not_charged"
            else:
                if (total != row["cents"] or not isinstance(reference, str)
                        or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", reference)):
                    raise ValueError("Receipt reference or total did not match.")
                db.execute("""
                    INSERT INTO confirmed_receipts
                    SELECT ?, task_id, zone, recorded_at, minutes, parking, convenience, cents
                    FROM live_attempts WHERE task_id = ?
                """, (reference, attempt_id))
                status = "paid"
            db.execute("UPDATE live_attempts SET outcome=? WHERE task_id=?", (status, attempt_id))

    def add_confirmed(self, task: ScheduledTask, *, reference: str, paid_at: datetime,
                      parking: int, convenience: int, total: int) -> bool:
        """Internal storage for an already verified receipt. No web write endpoint."""
        if (not isinstance(reference, str) or not reference.strip() or not task.id
                or not re.fullmatch(r"[0-9]+", task.zone_number)
                or any(type(n) is not int or n < 0 for n in (parking, convenience, total))
                or not total or total != parking + convenience):
            raise ValueError("Invalid receipt.")
        row = (reference, task.id, task.zone_number, _stamp(paid_at), task.duration_minutes,
               parking, convenience, total)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            initialize(db)
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM confirmed_receipts WHERE reference = ? OR task_id = ?",
                (reference, task.id),
            ).fetchall()
            if existing == [row]:
                return False
            if existing:
                raise ValueError("Conflicting receipt for this payment or task.")
            live = db.execute("""
                SELECT zone, minutes, parking, convenience, cents, outcome FROM live_attempts
                WHERE task_id = ?
            """, (task.id,)).fetchone()
            if live:
                if live != (task.zone_number, task.duration_minutes, parking, convenience, total, "unknown"):
                    raise ValueError("Receipt conflicts with the submitted quote.")
                db.execute("UPDATE live_attempts SET outcome='paid' WHERE task_id=?", (task.id,))
            db.execute("INSERT INTO confirmed_receipts VALUES (?, ?, ?, ?, ?, ?, ?, ?)", row)
            return True

    def read(self):
        payments, simulations = [], []
        if self.path.exists():
            with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN")
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "confirmed_receipts" in tables:
                    payments = [dict(row) for row in db.execute("""
                        SELECT zone, recorded_at AS recordedAt, minutes, parking, convenience,
                               cents, 'paid' AS outcome
                        FROM confirmed_receipts ORDER BY recorded_at DESC, rowid DESC
                    """)]
                if "live_attempts" in tables:
                    payments.extend(dict(row) for row in db.execute("""
                        SELECT zone, recorded_at AS recordedAt, minutes, parking, convenience,
                               cents, limit_cents AS maxCharge, outcome
                        FROM live_attempts WHERE outcome != 'paid'
                    """))
                    payments.sort(key=lambda row: row["recordedAt"], reverse=True)
                if {"simulated_attempts", "simulation_details"} <= tables:
                    simulations = [dict(row) for row in db.execute("""
                        SELECT d.zone, d.scenario, d.recorded_at AS recordedAt, (a.end-a.start)/60 AS minutes,
                               d.parking, d.convenience, a.cents, d.limit_cents AS maxCharge, a.outcome
                        FROM simulated_attempts a LEFT JOIN simulation_details d USING(task_id)
                        ORDER BY d.recorded_at DESC, a.rowid DESC
                    """)]
        for row in simulations:
            row["scenario"] = SCENARIO_LABELS.get(row["scenario"])
        return dict(payments=payments, simulations=simulations,
                    paidCents=sum(p["cents"] for p in payments if p["outcome"] == "paid"))
