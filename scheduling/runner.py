"""Run due parking tasks once.

The file lock keeps two passes from entering at the same time. SQLite then
claims each task. A task left running by a dead process is marked failed
and is not executed again. Only a still-pending task can run.
"""

import fcntl
import sqlite3
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic

from scheduling.activity import recording
from scheduling.executor import ParkingDenied, PaymentBlocked, INTERRUPTED_NOTE, TaskExecutor, failure_note, format_execution_log
from scheduling.model import FAILED, SUCCEEDED, ScheduledTask, SchedulingError, ValidationError
from scheduling.store import TaskStore


@dataclass(frozen=True)
class RunReport:
    """Counts for one scheduler pass."""

    succeeded: int
    failed: int
    interrupted: int
    busy: bool = False


def lock_path(database: Path) -> Path:
    """Return the lock file that sits beside a task database."""
    return database.with_name(database.name + ".lock")


def run_due(
    store: TaskStore,
    executor: TaskExecutor,
    now: datetime,
    log: Callable[[str], None] = print,
    *,
    notify: Callable[[ScheduledTask], None] | None = None,
) -> RunReport:
    """Run each pending task whose scheduled time has passed.

    The dry-run executor has no lateness limit, so a late task is still
    logged once. An executor with max_lateness, such as browser preparation,
    marks a later task failed and does not call it.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValidationError("The current time needs a timezone.")
    if not store.path.exists():
        log("No due tasks.")
        return RunReport(0, 0, 0)

    completed = []
    with _exclusive_lock(store.path) as acquired:
        if not acquired:
            log("Scheduler is already running. This pass did nothing.")
            return RunReport(0, 0, 0, busy=True)
        report = _run_locked(store, executor, now, log, completed.append)

    # Finish all due tasks and release the database lock before showing UI.
    if notify is not None:
        for task in completed:
            try:
                notify(task)
            except Exception:
                log("Notification unavailable. Task result saved. Check macOS notification settings.")
    return report


def _run_locked(
    store: TaskStore,
    executor: TaskExecutor,
    now: datetime,
    log: Callable[[str], None],
    on_saved: Callable[[ScheduledTask], None],
) -> RunReport:
    # Preserve the injected scheduler clock, including simulated --now runs.
    origin = monotonic()

    def clock():
        return now + timedelta(seconds=monotonic() - origin)

    interrupted_tasks = store.fail_running(now, INTERRUPTED_NOTE)
    for task in interrupted_tasks:
        on_saved(task)
        actual = task.started_at or now
        note = task.execution_note or INTERRUPTED_NOTE
        log(format_execution_log(task, actual, task.status, note))

    succeeded = 0
    failed = 0
    while True:
        task = store.claim_next(clock(), executor.name)
        if task is None:
            break
        started = task.started_at or now

        def save_step(step):
            try:
                store.record_step(task.id, clock(), step)
            except sqlite3.Error:
                log("Could not save an activity step. Execution will continue.")

        limit = getattr(executor, "max_lateness", None)
        if limit is not None and started - task.scheduled_at > limit:
            note = _expired_note(limit)
        elif executor.name in {"browser", "auto_pay"} and store.has_browser_conflict(task):
            note = "DUPLICATE_TASK: An earlier browser run overlaps this vehicle. No parking was purchased."
        else:
            try:
                with recording(save_step):
                    note = executor.execute(task, started)
            except ParkingDenied as error:
                note = str(error)
            except Exception as error:
                if executor.name == "auto_pay":
                    note = ("PAYMENT_BLOCKED: No payment submitted." if isinstance(error, PaymentBlocked)
                            else "PAYMENT_UNKNOWN: Check Passport. No automatic retry.")
                else:
                    note = failure_note(error)
            else:
                saved = store.finish(task.id, status=SUCCEEDED, finished_at=clock(), note=note)
                on_saved(saved)
                succeeded += 1
                continue

        try:
            saved = store.finish(task.id, status=FAILED, finished_at=clock(), note=note)
        except SchedulingError:
            log("Task failure could not be saved.")
        else:
            on_saved(saved)
        log(format_execution_log(task, started, FAILED, note))
        failed += 1

    interrupted = len(interrupted_tasks)
    if succeeded == 0 and failed == 0 and interrupted == 0:
        log("No due tasks.")
    else:
        log(
            "Scheduler pass finished. "
            f"Succeeded: {succeeded}. Failed: {failed}. Interrupted: {interrupted}."
        )
    return RunReport(succeeded, failed, interrupted)


def _expired_note(limit: timedelta) -> str:
    """Explain that a late task was claimed and then not carried out."""
    minutes = max(1, int(limit.total_seconds() // 60))
    return (
        f"EXPIRED: This task was more than {minutes} minutes late, "
        "so it was not executed. No parking was purchased."
    )


@contextmanager
def _exclusive_lock(database: Path):
    """Hold a process lock until the pass finishes.

    The operating system releases this lock if the process dies, so the
    next pass can recover a task that was left running.
    """
    path = lock_path(database)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        yield False
        return
    try:
        yield True
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()
