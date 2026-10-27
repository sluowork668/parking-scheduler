"""Save parking tasks in a local SQLite file.

The file is the only persistence detail. A later cloud store can offer
the same add, list, get, and cancel operations.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from scheduling.model import CANCELED, PENDING, ScheduledTask, SchedulingError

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
    max_charge_cents INTEGER
);
CREATE INDEX IF NOT EXISTS idx_parking_tasks_status_time
    ON parking_tasks (status, scheduled_at);
"""


class TaskNotFound(SchedulingError):
    """No saved task has this id."""


class TaskNotPending(SchedulingError):
    """The task exists, but it can no longer be canceled."""


class TaskStore:
    """Read and write tasks. Each call opens the database and closes it."""

    def __init__(self, path: Path = DEFAULT_DATABASE) -> None:
        self.path = path

    def add(self, task: ScheduledTask) -> None:
        """Insert one pending task."""
        if task.status != PENDING:
            raise SchedulingError("Only a pending task can be saved.")
        with self._connection(create=True) as connection:
            try:
                connection.execute(
                    """
                    INSERT INTO parking_tasks (
                        id, zone_number, vehicle, duration_minutes, scheduled_at,
                        timezone, fold, status, created_at, max_charge_cents
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    _row(task),
                )
            except sqlite3.IntegrityError:
                raise SchedulingError("A task with this id is already saved.") from None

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

    def cancel(self, task_id: str) -> ScheduledTask:
        """Mark a pending task canceled and return the updated task."""
        task = self.get(task_id)
        if task.status != PENDING:
            raise TaskNotPending(f"This task is already {task.status}.")
        with self._connection(create=False) as connection:
            connection.execute(
                "UPDATE parking_tasks SET status = ? WHERE id = ? AND status = ?",
                (CANCELED, task_id, PENDING),
            )
        return self.get(task_id)

    def _connection(self, *, create: bool) -> sqlite3.Connection:
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.executescript(_SCHEMA)
        return _ClosingConnection(connection)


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
    )


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse_stamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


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
