"""Task-scoped execution events. Only fixed labels enter the activity log."""

from contextlib import contextmanager
from contextvars import ContextVar
from enum import Enum


class Step(Enum):
    CANCELED = "Task canceled"
    SKIPPED = "Occurrence skipped"
    STOPPED = "Recurring series stopped"
    NEXT = "Next occurrence scheduled"
    DRY_RUN = "Simulated task without opening Passport"
    OPENED = "Passport opened in browser"
    AUTH = "Checking sign-in"
    SIGNED_IN = "Signed-in session confirmed"
    ZONE_SENT = "Zone submitted"
    REMINDER = "Vehicle reminder acknowledged"
    ZONE_OK = "Zone confirmed"
    VEHICLE = "Saved vehicle selected"
    DURATION = "Duration set"
    NO_PAYMENT = "Passport reported no payment required"
    LIMIT_OK = "Displayed total checked against the charge limit"
    # Legacy event codes remain readable for existing databases.
    REVIEWED = "Manual review recorded. No payment authorized"
    REVIEW = "Previous workflow requested a review. Payment was disabled"
    VERIFIED = "Parking details prepared"
    INTERRUPTED = "Interrupted run detected"


_sink = ContextVar("activity_sink", default=None)


@contextmanager
def recording(sink):
    """Route steps only to the current scheduler execution."""
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)


def record(step: Step):
    sink = _sink.get()
    if sink is not None:
        sink(step)


def timeline(task, events):
    """Combine stored steps with lifecycle timestamps, including older tasks."""
    entries = []

    def add(at, label, kind="info"):
        entries.append(dict(at=at.isoformat() if at else None, label=label, kind=kind))

    add(task.created_at, "Task created")
    if task.started_at:
        add(task.started_at, "Scheduler picked up task")
    for at, step in events:
        if step != Step.REVIEWED:
            add(at, step.value, "muted" if task.status == "canceled" else "info")
    if task.status == "canceled" and not events:
        add(None, "Task canceled", "muted")
    if task.finished_at:
        if task.status == "failed":
            code = (task.execution_note or "").partition(":")[0]
            reasons = {
                "DUPLICATE_TASK": "Overlapping browser task blocked",
                "EXPIRED": "Task expired before execution",
                "AUTH_REQUIRED": "Sign-in required",
                "ZONE_NOT_FOUND": "Zone not confirmed",
                "VEHICLE_NOT_FOUND": "Vehicle not selected",
                "CHECKOUT_MISMATCH": "Checkout verification failed",
                "PAYMENT_BOUNDARY": "Stopped before payment",
                "UNEXPECTED_LAYOUT": "Unexpected page or dialog",
                "BROWSER_FAILURE": "Browser execution failed",
            }
            add(task.finished_at, reasons.get(code, "Task failed"), "failed")
        elif task.status == "succeeded":
            label = "Dry run completed" if task.executor == "dry_run" else "Task completed"
            add(task.finished_at, label, "success")
    for at, step in events:
        if step == Step.REVIEWED:
            add(at, step.value, "success")
    return entries
