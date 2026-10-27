"""Carry out one saved task.

A later browser executor can implement the same method. The only executor
in this step is a dry run. It writes a log and does not open Passport,
sign in, or pay.
"""

from datetime import datetime
from typing import Protocol

from scheduling.model import SUCCEEDED, ScheduledTask, SchedulingError, format_clock, format_when

ON_TIME_SECONDS = 90
INTERRUPTED_NOTE = (
    "The scheduler stopped before this task finished. "
    "It was not run again. No parking was purchased."
)


class TaskExecutor(Protocol):
    """One way to carry out a saved task."""

    name: str

    def execute(self, task: ScheduledTask, started_at: datetime) -> str:
        """Finish the task and return the note to store.

        Log a success record before returning. If the work fails, raise
        instead of logging a success record.
        """


class DryRunExecutor:
    """Log what would run, then stop. No browser and no payment."""

    name = "dry_run"

    def __init__(self, log=print) -> None:
        self._log = log

    def execute(self, task: ScheduledTask, started_at: datetime) -> str:
        note = describe_timing(task, started_at)
        self._log(format_execution_log(task, started_at, SUCCEEDED, note))
        return note


def build_executor(name: str) -> TaskExecutor:
    """Return the named executor. Only the dry run exists in this step."""
    if name == DryRunExecutor.name:
        return DryRunExecutor()
    raise SchedulingError(
        "Only the dry_run executor is available. It does not open Passport or pay."
    )


def mask_vehicle(label: str) -> str:
    """Mask a vehicle label when it contains a digit.

    A nickname such as "Blue Car" stays readable. A plate or other id such
    as "ABC123" keeps only its first and last character.
    """
    if not any(character.isdigit() for character in label):
        return label
    if len(label) <= 2:
        return "*" * len(label)
    return label[0] + ("*" * (len(label) - 2)) + label[-1]


def describe_timing(task: ScheduledTask, started_at: datetime) -> str:
    """Describe how late this pass is, and state that nothing was purchased."""
    delay = int((started_at - task.scheduled_at).total_seconds())
    if delay <= 0:
        timing = "Started at the scheduled time."
    elif delay <= ON_TIME_SECONDS:
        timing = f"Started {delay} seconds after the scheduled time."
    else:
        timing = f"Late by {delay} seconds. The check ran after the scheduled time."
    return f"{timing} No parking was purchased."


def failure_note(error: Exception) -> str:
    """Turn an executor error into one stored sentence."""
    message = " ".join(str(error).split()) or error.__class__.__name__
    note = f"{message} No parking was purchased."
    if len(note) > 500:
        return note[:497] + "..."
    return note


def format_execution_log(
    task: ScheduledTask,
    started_at: datetime,
    status: str,
    note: str,
) -> str:
    """Build the dry-run record. The vehicle is masked when it looks sensitive."""
    lines = [
        "Dry run",
        f"  Task id: {task.id}",
        f"  Zone: {task.zone_number}",
        f"  Vehicle: {mask_vehicle(task.vehicle)}",
        f"  Duration: {task.duration_minutes} minutes",
        f"  Scheduled: {format_when(task)}",
        f"  Actual: {format_clock(started_at, task.timezone)}",
        f"  Status: {status}",
    ]
    if task.executor:
        lines.append(f"  Executor: {task.executor}")
    lines.append(f"  Note: {note}")
    return "\n".join(lines)
