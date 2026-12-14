"""Save parking tasks in a local SQLite file.

The file is the only persistence detail. A later cloud store can offer
the same add, list, get, and cancel operations. Claiming a due task is one
update, so two schedulers cannot execute that task.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from scheduling.activity import Step
from scheduling.model import (
    CANCELED,
    FAILED,
    PENDING,
    RUNNING,
    SUCCEEDED,
    ScheduledTask,
    SchedulingError,
    next_occurrence,
)

DEFAULT_DATABASE = Path(__file__).resolve().parent.parent / "data" / "tasks.sqlite"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS parking_tasks (
    id TEXT PRIMARY KEY,
    zone_number TEXT NOT NULL,
    vehicle TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL,
    scheduled_at TEXT NOT NULL,
    timezone TEXT NOT NULL,
    fold INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    max_charge_cents INTEGER,
    started_at TEXT,
    finished_at TEXT,
    executor TEXT,
    execution_note TEXT,
    repeat_days TEXT NOT NULL DEFAULT '',
    series_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_parking_tasks_status_time
    ON parking_tasks (status, scheduled_at);
CREATE TABLE IF NOT EXISTS task_activity (
    seq INTEGER PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES parking_tasks(id),
    recorded_at TEXT NOT NULL,
    step TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_activity ON task_activity (task_id, seq);
"""

_ADDED_COLUMNS = (
    ("started_at", "TEXT"),
    ("finished_at", "TEXT"),
    ("executor", "TEXT"),
    ("execution_note", "TEXT"),
    ("repeat_days", "TEXT NOT NULL DEFAULT ''"),
    ("series_id", "TEXT"),
)


class TaskNotFound(SchedulingError):
    """No saved task has this id."""


class TaskNotPending(SchedulingError):
    """The task exists, but it can no longer be canceled."""


class TaskStore:
    """Read and write tasks. Each call opens the database and closes it."""

    def __init__(self, path: Path = DEFAULT_DATABASE) -> None:
        self.path = path

    def add(self, task: ScheduledTask, *, prevent_duplicate: bool = False) -> None:
        """Insert one pending task."""
        if task.status != PENDING:
            raise SchedulingError("Only a pending task can be saved.")
        with self._connection(create=True) as connection:
            if prevent_duplicate:
                connection.execute("BEGIN IMMEDIATE")
                matches = connection.execute(
                    "SELECT vehicle FROM parking_tasks WHERE scheduled_at = ? AND status IN (?, ?)",
                    (_stamp(task.scheduled_at), PENDING, RUNNING),
                )
                if any(_vehicle_key(row["vehicle"]) == _vehicle_key(task.vehicle) for row in matches):
                    raise SchedulingError("This vehicle already has a task at that time. Check Upcoming.")
            try:
                _insert(connection, task)
            except sqlite3.IntegrityError:
                raise SchedulingError("A task with this id is already saved.") from None

    def has_browser_conflict(self, task: ScheduledTask) -> bool:
        """Reject overlapping browser runs for the same vehicle in this database."""
        with self._connection(create=False) as connection:
            rows = connection.execute(
                """SELECT vehicle, scheduled_at, duration_minutes FROM parking_tasks
                   WHERE id != ? AND executor = 'browser' AND status IN (?, ?, ?)
                   AND COALESCE(execution_note, '') NOT LIKE 'DUPLICATE_TASK:%'
                   AND COALESCE(execution_note, '') NOT LIKE 'EXPIRED:%'""",
                (task.id, RUNNING, SUCCEEDED, FAILED),
            )
            for row in rows:
                if _vehicle_key(row["vehicle"]) != _vehicle_key(task.vehicle):
                    continue
                seconds = (task.scheduled_at - _parse_stamp(row["scheduled_at"])).total_seconds()
                if -task.duration_minutes * 60 < seconds < row["duration_minutes"] * 60:
                    return True
        return False

    def list_tasks(self, status: str | None = None) -> list[ScheduledTask]:
        """Return saved tasks, soonest scheduled time first."""
        if not self.path.exists():
            return []
        query = "SELECT * FROM parking_tasks"
        parameters: tuple[str, ...] = ()
        if status is not None:
            query += " WHERE status = ?"
            parameters = (status,)
        query += " ORDER BY scheduled_at ASC, id ASC"
        with self._connection(create=False) as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [_task(row) for row in rows]

    def get(self, task_id: str) -> ScheduledTask:
        """Return one task, or raise TaskNotFound."""
        if not self.path.exists():
            raise TaskNotFound("No task has that id.")
        with self._connection(create=False) as connection:
            row = connection.execute(
                "SELECT * FROM parking_tasks WHERE id = ?",
                (task_id,),
            ).fetchone()
        if row is None:
            raise TaskNotFound("No task has that id.")
        return _task(row)

    def record_step(self, task_id: str, at: datetime, step: Step) -> None:
        with self._connection(create=False) as connection:
            _event(connection, task_id, at, step)

    def activity(self, task_id: str):
        """Read one task and its events from a consistent SQLite snapshot."""
        if not self.path.exists():
            raise TaskNotFound("No task has that id.")
        with self._connection(create=False) as connection:
            connection.execute("BEGIN")
            return _activity(connection, task_id)

    def cancel(self, task_id: str, *, stop_series: bool = False) -> ScheduledTask:
        """Mark a pending task canceled and return the updated task."""
        if not self.path.exists():
            raise TaskNotFound("No task has that id.")
        with self._connection(create=False) as connection:
            row = connection.execute(
                """
                UPDATE parking_tasks
                SET status = ?
                WHERE id = ? AND status = ?
                RETURNING *
                """,
                (CANCELED, task_id, PENDING),
            ).fetchone()
            if row is not None:
                task = _task(row)
                now = datetime.now(timezone.utc)
                step = Step.CANCELED
                if task.repeat_days:
                    step = Step.STOPPED if stop_series else Step.SKIPPED
                _event(connection, task.id, now, step)
                if not stop_series:
                    _advance(connection, task, now)
                return task
            current = connection.execute(
                "SELECT status FROM parking_tasks WHERE id = ?",
                (task_id,),
            ).fetchone()
        if current is None:
            raise TaskNotFound("No task has that id.")
        raise TaskNotPending(f"This task is already {current['status']}.")

    def claim_next(self, now: datetime, executor_name: str) -> ScheduledTask | None:
        """Mark the next due pending task running, or return None.

        Only one row changes, and only if it is still pending. A second
        caller waits for this write, then does not see the same task.
        """
        if not self.path.exists():
            return None
        started = _stamp(now)
        with self._connection(create=False) as connection:
            row = connection.execute(
                """
                UPDATE parking_tasks
                SET status = ?, started_at = ?, finished_at = NULL,
                    executor = ?, execution_note = NULL
                WHERE id = (
                    SELECT id FROM parking_tasks
                    WHERE status = ? AND scheduled_at <= ?
                      AND (repeat_days = '' OR ? = 'dry_run')
                    ORDER BY scheduled_at ASC, id ASC
                    LIMIT 1
                )
                RETURNING *
                """,
                (RUNNING, started, executor_name, PENDING, started, executor_name),
            ).fetchone()
            if row is not None:
                _advance(connection, _task(row), now)
        if row is None:
            return None
        return _task(row)

    def finish(
        self,
        task_id: str,
        *,
        status: str,
        finished_at: datetime,
        note: str,
    ) -> ScheduledTask:
        """Save the result of a task that is currently running."""
        if status not in (SUCCEEDED, FAILED):
            raise SchedulingError("A running task can only be marked succeeded or failed.")
        if not self.path.exists():
            raise TaskNotFound("No task has that id.")
        with self._connection(create=False) as connection:
            row = connection.execute(
                """
                UPDATE parking_tasks
                SET status = ?, finished_at = ?, execution_note = ?
                WHERE id = ? AND status = ?
                RETURNING *
                """,
                (status, _stamp(finished_at), _limit(note), task_id, RUNNING),
            ).fetchone()
        if row is None:
            raise SchedulingError("This task is not running, so its result was not saved.")
        return _task(row)

    def fail_running(self, now: datetime, note: str) -> list[ScheduledTask]:
        """Mark leftover running tasks failed so a restart cannot run them again."""
        if not self.path.exists():
            return []
        with self._connection(create=False) as connection:
            rows = connection.execute(
                """
                UPDATE parking_tasks
                SET status = ?, finished_at = ?, execution_note = ?
                WHERE status = ?
                RETURNING *
                """,
                (FAILED, _stamp(now), _limit(note), RUNNING),
            ).fetchall()
            for row in rows:
                _event(connection, row["id"], now, Step.INTERRUPTED)
        tasks = [_task(row) for row in rows]
        tasks.sort(key=lambda task: (task.started_at or task.scheduled_at, task.id))
        return tasks

    def _connection(self, *, create: bool) -> sqlite3.Connection:
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.executescript(_SCHEMA)
        connection.execute("BEGIN IMMEDIATE")
        _migrate(connection)
        connection.commit()
        return _ClosingConnection(connection)


def _activity(connection, task_id):
    row = connection.execute("SELECT * FROM parking_tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise TaskNotFound("No task has that id.")
    events = connection.execute(
        "SELECT recorded_at, step FROM task_activity WHERE task_id = ? ORDER BY seq",
        (task_id,),
    ).fetchall()
    return _task(row), [(_parse_stamp(e["recorded_at"]), Step[e["step"]]) for e in events]


def _vehicle_key(value):
    return " ".join(value.casefold().split())


def _event(connection, task_id, at, step):
    connection.execute(
        "INSERT INTO task_activity (task_id, recorded_at, step) VALUES (?, ?, ?)",
        (task_id, _stamp(at), step.name),
    )


def _advance(connection, task, now):
    # The update and its successor commit together, even if execution later fails.
    following = next_occurrence(task, now)
    if following is not None:
        _insert(connection, following)
        _event(connection, task.id, now, Step.NEXT)


def _insert(connection, task):
    connection.execute(
        """
        INSERT INTO parking_tasks (
            id, zone_number, vehicle, duration_minutes, scheduled_at,
            timezone, fold, status, created_at, max_charge_cents,
            started_at, finished_at, executor, execution_note, repeat_days, series_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, _row(task),
    )


def _row(task: ScheduledTask) -> tuple:
    return (
        task.id,
        task.zone_number,
        task.vehicle,
        task.duration_minutes,
        _stamp(task.scheduled_at),
        task.timezone,
        task.fold,
        task.status,
        _stamp(task.created_at),
        task.max_charge_cents,
        None if task.started_at is None else _stamp(task.started_at),
        None if task.finished_at is None else _stamp(task.finished_at),
        task.executor,
        task.execution_note,
        task.repeat_days,
        task.series_id,
    )


def _task(row: sqlite3.Row) -> ScheduledTask:
    return ScheduledTask(
        id=row["id"],
        zone_number=row["zone_number"],
        vehicle=row["vehicle"],
        duration_minutes=row["duration_minutes"],
        scheduled_at=_parse_stamp(row["scheduled_at"]),
        timezone=row["timezone"],
        fold=row["fold"],
        status=row["status"],
        created_at=_parse_stamp(row["created_at"]),
        max_charge_cents=row["max_charge_cents"],
        started_at=_optional_stamp(row["started_at"]),
        finished_at=_optional_stamp(row["finished_at"]),
        executor=row["executor"],
        execution_note=row["execution_note"],
        repeat_days=row["repeat_days"],
        series_id=row["series_id"],
    )


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse_stamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _optional_stamp(value: str | None) -> datetime | None:
    if value is None:
        return None
    return _parse_stamp(value)


def _limit(note: str) -> str:
    text = " ".join(note.split())
    if not text:
        return "No details were recorded."
    if len(text) > 500:
        return text[:497] + "..."
    return text


def _migrate(connection: sqlite3.Connection) -> None:
    """Add missing execution and recurrence fields without changing old tasks."""
    existing = {row["name"] for row in connection.execute("PRAGMA table_info(parking_tasks)")}
    for name, kind in _ADDED_COLUMNS:
        if name not in existing:
            connection.execute(f'ALTER TABLE parking_tasks ADD COLUMN "{name}" {kind}')


class _ClosingConnection:
    """Commit on success and always close. sqlite3's own context manager leaves the file open."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def __enter__(self) -> sqlite3.Connection:
        return self._connection

    def __exit__(self, exc_type, exc, traceback) -> None:
        try:
            if exc_type is None:
                self._connection.commit()
            else:
                self._connection.rollback()
        finally:
            self._connection.close()
