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
    PARKING_NOT_ALLOWED = "Parking not allowed by Passport"
    DAILY_LIMIT_REACHED = "Daily parking limit reached"
    AUTHORIZED = "One-time Auto Pay authorized"
    SUBMITTING = "Payment attempt reserved"
    RECHECK = "Rechecking Active Session without resubmitting payment"
    RECONCILED = "Payment confirmed from the original receipt"
    RECEIPT = "Active session and transaction receipt verified"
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
        if step not in (Step.REVIEWED, Step.RECONCILED):
            add(at, step.value, "muted" if task.status == "canceled" else "info")
    if task.status == "canceled" and not events:
        add(None, "Task canceled", "muted")
    if task.finished_at:
        if task.status == "failed":
            code = (task.execution_note or "").partition(":")[0]
            reasons = {
                "PAYMENT_UNKNOWN": "Payment status unknown. Check Passport before retrying",
                "PAYMENT_BLOCKED": "Auto Pay stopped before submission",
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
            if code in {"PARKING_NOT_ALLOWED", "DAILY_LIMIT_REACHED"}:
                action = "Auto Pay" if task.executor == "auto_pay" else "Preparation"
                reasons[code] = f"{action} stopped. No payment submitted"
            add(task.finished_at, reasons.get(code, "Task failed"), "failed")
        elif any(step == Step.RECONCILED for _, step in events):
            add(task.finished_at, "Initial receipt verification inconclusive", "muted")
        elif task.status == "succeeded":
            label = "Dry run completed" if task.executor == "dry_run" else "Task completed"
            add(task.finished_at, label, "success")
    for at, step in events:
        if step in (Step.REVIEWED, Step.RECONCILED):
            add(at, step.value, "success")
    return entries
