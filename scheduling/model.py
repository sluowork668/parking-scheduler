"""Validate a parking task before it is saved.

Times are resolved to one exact instant. The browser automation does not
belong here.
"""

import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "America/New_York"
PENDING = "pending"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCELED = "canceled"
STATUSES = (PENDING, RUNNING, SUCCEEDED, FAILED, CANCELED)

_WHEN_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M")


class SchedulingError(Exception):
    """A problem that should be shown to the user as plain text."""


class ValidationError(SchedulingError):
    """The task details cannot be saved as entered."""


@dataclass(frozen=True)
class ScheduledTask:
    """One saved parking task.

    scheduled_at is the exact UTC instant. The execution fields stay empty
    until a scheduler claims the task.
    """

    id: str
    zone_number: str
    vehicle: str
    duration_minutes: int
    scheduled_at: datetime
    timezone: str
    fold: int
    status: str
    created_at: datetime
    max_charge_cents: int | None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    executor: str | None = None
    execution_note: str | None = None
    # Monday is 0. Each series has at most one pending occurrence.
    repeat_days: str = ""
    series_id: str | None = None
    payment_approval: str = ""
    keep_awake: bool = False

    def local_time(self) -> datetime:
        """Return the scheduled wall-clock time in the task's timezone."""
        return self.scheduled_at.astimezone(ZoneInfo(self.timezone))


def plan_task(
    *,
    zone_number: str,
    vehicle: str,
    duration_minutes: int,
    when: str,
    timezone_name: str = DEFAULT_TIMEZONE,
    max_charge: str | None = None,
    fold: str | None = None,
    now: datetime,
    task_id: str | None = None,
    created_at: datetime | None = None,
    repeat_days: str = "",
) -> ScheduledTask:
    """Check the inputs and return a pending task. This does not save it."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValidationError("The current time needs a timezone.")

    zone = _zone_number(zone_number)
    label = _vehicle(vehicle)
    minutes = _duration(duration_minutes)
    zone_info = _timezone(timezone_name)
    if repeat_days:
        if not re.fullmatch(r"[0-6]{1,7}", repeat_days):
            raise ValidationError("Choose at least one valid weekday.")
        repeat_days = "".join(sorted(set(repeat_days)))
        start = _parse_when(when)
        offset = next(i for i in range(7) if str((start.weekday() + i) % 7) in repeat_days)
        when = (start + timedelta(days=offset)).strftime("%Y-%m-%d %H:%M")
    scheduled, used_fold = _scheduled_time(when, zone_info, fold, now)
    cents = None if max_charge is None else parse_charge_cents(max_charge)
    created = now if created_at is None else created_at
    if created.tzinfo is None or created.utcoffset() is None:
        raise ValidationError("The creation time needs a timezone.")

    identifier = task_id or str(uuid4())
    return ScheduledTask(
        id=identifier,
        repeat_days=repeat_days,
        series_id=identifier if repeat_days else None,
        zone_number=zone,
        vehicle=label,
        duration_minutes=minutes,
        scheduled_at=scheduled.astimezone(timezone.utc),
        timezone=timezone_name.strip(),
        fold=used_fold,
        status=PENDING,
        created_at=created.astimezone(timezone.utc),
        max_charge_cents=cents,
    )


def next_occurrence(task: ScheduledTask, now: datetime) -> ScheduledTask | None:
    """Advance in local calendar days. Skip missed runs and missing DST times."""
    if not task.repeat_days:
        return None
    local = task.local_time()
    day = max(local.date() + timedelta(days=1), now.astimezone(local.tzinfo).date())
    for offset in range(15):
        candidate = day + timedelta(days=offset)
        if str(candidate.weekday()) not in task.repeat_days:
            continue
        wall = datetime.combine(candidate, local.time()).replace(fold=0)
        aware = wall.replace(tzinfo=local.tzinfo)
        stamp = aware.astimezone(timezone.utc)
        if stamp <= now or not _same_wall_time(wall, aware):
            continue
        return replace(task, id=str(uuid4()), scheduled_at=stamp, created_at=now, fold=0,
                       status=PENDING, started_at=None, finished_at=None,
                       executor=None, execution_note=None, keep_awake=False)
    raise SchedulingError("No valid next occurrence was found.")


def format_money(cents: int | None) -> str:
    """Show a stored charge as dollars, or say that none was set."""
    if cents is None:
        return "not set"
    return f"${cents // 100}.{cents % 100:02d}"


def format_when(task: ScheduledTask) -> str:
    """Show the wall-clock time, abbreviation, and UTC offset."""
    return _format_local(task.local_time(), task.timezone, seconds=False)


def format_clock(value: datetime, timezone_name: str) -> str:
    """Show an actual instant in a task timezone, including seconds."""
    return _format_local(value.astimezone(ZoneInfo(timezone_name)), timezone_name, seconds=True)


def format_details(task: ScheduledTask) -> str:
    """Show every saved field, without asking the user to confirm."""
    created = task.created_at.astimezone(ZoneInfo(task.timezone))
    lines = [
        f"Task id: {task.id}",
        f"  Zone: {task.zone_number}",
        f"  Vehicle: {task.vehicle}",
        f"  Duration: {task.duration_minutes} minutes",
        f"  Run at: {format_when(task)}",
        f"  Maximum charge: {format_money(task.max_charge_cents)}",
        f"  Status: {task.status}",
    ]
    if task.repeat_days:
        names = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
        lines.append("  Repeat: " + ", ".join(names[int(d)] for d in task.repeat_days))
    if task.executor:
        lines.append(f"  Executor: {task.executor}")
    if task.started_at is not None:
        lines.append(f"  Actual: {format_clock(task.started_at, task.timezone)}")
    if task.finished_at is not None and task.finished_at != task.started_at:
        lines.append(f"  Finished: {format_clock(task.finished_at, task.timezone)}")
    if task.execution_note:
        lines.append(f"  Note: {task.execution_note}")
    lines.append(f"  Created: {created.strftime('%Y-%m-%d %H:%M')} {task.timezone}")
    return "\n".join(lines)


def _format_local(local: datetime, timezone_name: str, *, seconds: bool) -> str:
    raw_offset = local.strftime("%z")
    offset = f"UTC{raw_offset[:3]}:{raw_offset[3:]}"
    abbreviation = local.tzname() or timezone_name
    pattern = "%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M"
    return f"{local.strftime(pattern)} {abbreviation} ({timezone_name}, {offset})"


def format_summary(task: ScheduledTask) -> str:
    """Describe the task in the confirmation shown before it is saved."""
    return "\n".join(
        [
            "Review this parking task",
            format_details(task),
            "This only saves the task on this Mac. It does not open Passport or pay.",
        ]
    )


def _zone_number(value: str) -> str:
    zone = value.strip()
    if not zone.isdigit():
        raise ValidationError("The zone number needs to be digits.")
    return zone


def _vehicle(value: str) -> str:
    label = value.strip()
    if not label:
        raise ValidationError("A vehicle label is required.")
    if len(label) > 120:
        raise ValidationError("The vehicle label needs to be 120 characters or fewer.")
    return label


def _duration(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValidationError("The duration needs to be more than zero minutes.")
    return value


def _timezone(name: str) -> ZoneInfo:
    cleaned = name.strip()
    if not cleaned:
        raise ValidationError("A timezone is required.")
    try:
        return ZoneInfo(cleaned)
    except ZoneInfoNotFoundError:
        raise ValidationError(f"Unknown timezone: {cleaned}") from None


def parse_charge_cents(value: str) -> int:
    text = value.strip().removeprefix("$").strip()
    if not re.fullmatch(r"[0-9]+(?:[.][0-9]+)?", text):
        raise ValidationError("The maximum charge needs to be a positive amount like 12.50.")
    dollars, _, fraction = text.partition(".")
    if len(fraction) > 2:
        raise ValidationError("The maximum charge can use at most two decimal places.")
    if len(dollars) > 12:
        raise ValidationError("The maximum charge is too large.")
    cents = int(dollars) * 100 + int(fraction.ljust(2, "0"))
    if cents <= 0:
        raise ValidationError("The maximum charge needs to be more than zero.")
    return cents


def _scheduled_time(
    when: str,
    zone_info: ZoneInfo,
    fold: str | None,
    now: datetime,
) -> tuple[datetime, int]:
    naive = _parse_when(when)
    if fold not in (None, "first", "second"):
        raise ValidationError("The daylight-saving choice needs to be first or second.")

    first = naive.replace(tzinfo=zone_info, fold=0)
    second = naive.replace(tzinfo=zone_info, fold=1)
    first_exists = _same_wall_time(naive, first)
    second_exists = _same_wall_time(naive, second)
    ambiguous = first_exists and second_exists and first.utcoffset() != second.utcoffset()
    if not first_exists and not second_exists:
        raise ValidationError(
            "This clock time does not exist because daylight saving time is beginning. "
            "Choose a different time."
        )
    if ambiguous:
        if fold is None:
            raise ValidationError(
                "This clock time happens twice because daylight saving time is ending. "
                "Pass --fold first or --fold second."
            )
        chosen = first if fold == "first" else second
        used_fold = 0 if fold == "first" else 1
    else:
        if fold is not None:
            raise ValidationError("This clock time happens only once, so --fold is not used.")
        chosen = first if first_exists else second
        used_fold = 0 if chosen is first else 1

    if chosen.astimezone(timezone.utc) <= now.astimezone(timezone.utc):
        raise ValidationError("The scheduled time needs to be in the future.")
    return chosen, used_fold


def _parse_when(when: str) -> datetime:
    text = when.strip()
    for pattern in _WHEN_FORMATS:
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            continue
    raise ValidationError('The time needs to look like "2030-06-15 18:00".')


def _same_wall_time(naive: datetime, aware: datetime) -> bool:
    """Return True when converting to UTC and back keeps this clock time."""
    restored = aware.astimezone(timezone.utc).astimezone(aware.tzinfo)
    return (restored.year, restored.month, restored.day, restored.hour, restored.minute) == (
        naive.year,
        naive.month,
        naive.day,
        naive.hour,
        naive.minute,
    )
