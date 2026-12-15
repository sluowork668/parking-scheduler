"""Offline payment attempts. This module has no gateway or live browser adapter."""

import sqlite3
from contextlib import closing
from datetime import datetime
from enum import Enum
from pathlib import Path

from payment_review import inspect_confirmation
from scheduling.payment_history import initialize, record_simulation
from scheduling.model import PENDING, ScheduledTask


class Outcome(str, Enum):
    BLOCKED = "blocked"
    DUPLICATE = "duplicate"
    SUCCESS = "success"
    DECLINED = "declined"
    FAILED = "failed"
    UNKNOWN = "unknown"


class AttemptLog:
    """Commit an unknown outcome before submission. Never replay an attempt."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS simulated_attempts (
                task_id TEXT PRIMARY KEY NOT NULL,
                vehicle_token TEXT NOT NULL,
                start INTEGER NOT NULL,
                end INTEGER NOT NULL,
                cents INTEGER NOT NULL CHECK(cents > 0),
                outcome TEXT NOT NULL
            )""")
            initialize(db)

    def reserve(self, task: ScheduledTask, vehicle_token: str, cents: int,
                parking=None, convenience=None, scenario=None) -> bool:
        start = int(task.scheduled_at.timestamp())
        end = start + task.duration_minutes * 60
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                """SELECT 1 FROM simulated_attempts WHERE task_id = ?
                   OR (vehicle_token = ? AND start < ? AND end > ?) LIMIT 1""",
                (task.id, vehicle_token, end, start),
            ).fetchone()
            if existing:
                return False
            db.execute(
                "INSERT INTO simulated_attempts VALUES (?, ?, ?, ?, ?, ?)",
                (task.id, vehicle_token, start, end, cents, Outcome.UNKNOWN.value),
            )
            record_simulation(db, task, parking, convenience, scenario)
            return True

    def finish(self, task_id: str, outcome: Outcome):
        with closing(sqlite3.connect(self.path)) as db, db:
            changed = db.execute(
                "UPDATE simulated_attempts SET outcome = ? WHERE task_id = ? AND outcome = ?",
                (outcome.value, task_id, Outcome.UNKNOWN.value),
            )
            if changed.rowcount != 1:
                raise sqlite3.IntegrityError("Missing or finalized simulation attempt.")

    def outcome(self, task_id: str) -> Outcome | None:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT outcome FROM simulated_attempts WHERE task_id = ?",
                             (task_id,)).fetchone()
            return Outcome(row[0]) if row else None


def _result(receipt, reference, cents):
    """Require one correlated result. Only explicit terminal responses are conclusive."""
    if not isinstance(receipt, dict) or receipt.get("reference") != reference:
        return Outcome.UNKNOWN
    if type(receipt.get("cents")) is not int or receipt["cents"] != cents:
        return Outcome.UNKNOWN
    if receipt.get("status") == "approved" and receipt.get("active") is True:
        return Outcome.SUCCESS
    if receipt.get("active") is False:
        if receipt.get("status") == "declined":
            return Outcome.DECLINED
        if receipt.get("status") == "failed":
            return Outcome.FAILED
    return Outcome.UNKNOWN


def simulate_attempt(checkout, task: ScheduledTask, log: AttemptLog, now: datetime) -> Outcome:
    """One synthetic occurrence, with no automatic retries even after a crash."""
    if (not task.id or task.status != PENDING or task.repeat_days or not checkout.vehicle_token
            or now.tzinfo is None or now.replace(second=0, microsecond=0) != task.scheduled_at):
        return Outcome.BLOCKED
    try:
        if log.outcome(task.id) is not None:
            return Outcome.DUPLICATE
        quote = inspect_confirmation(checkout.page, task, checkout.selected_label, now=now)
        if quote.issues or not quote.total_cents:
            return Outcome.BLOCKED
        if not log.reserve(task, checkout.vehicle_token, quote.total_cents,
                           quote.parking_cents, quote.convenience_cents, checkout.scenario):
            return Outcome.DUPLICATE
    except sqlite3.Error:
        return Outcome.BLOCKED
    try:
        current = inspect_confirmation(checkout.page, task, checkout.selected_label, now=now)
        if current != quote:
            outcome = Outcome.BLOCKED
        else:
            receipt = checkout.simulate_submit(task.id)
            outcome = _result(receipt, task.id, quote.total_cents)
        log.finish(task.id, outcome)
        return outcome
    except Exception:
        # The precommitted UNKNOWN survives a lost reply or a failed final write.
        return Outcome.UNKNOWN
