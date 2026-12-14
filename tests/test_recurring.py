"""Calendar recurrence, atomic rollover and restart behavior."""

from datetime import datetime, timedelta, timezone

import pytest

from scheduling.executor import DryRunExecutor
from scheduling.model import ValidationError, next_occurrence, plan_task
from scheduling.runner import run_due
from scheduling.store import TaskNotPending, TaskStore

NOW = datetime(2029, 12, 1, tzinfo=timezone.utc)


def recurring(days="5", start="2030-03-04 08:00"):
    return plan_task(zone_number="6840", vehicle="Blue", duration_minutes=120,
                     when=start, repeat_days=days, now=NOW)


@pytest.mark.parametrize(("days","first","second"), [
    ("5","03-09","03-16"), ("0123456","03-04","03-05"),
    ("024","03-04","03-06"), ("13","03-05","03-07"),
])
def test_rollover_across_restart(tmp_path, days, first, second):
    task = recurring(days)
    store = TaskStore(tmp_path / "test.sqlite")
    store.add(task)
    assert task.local_time().strftime("%m-%d %H:%M") == first + " 08:00"
    assert store.claim_next(task.scheduled_at, "browser") is None
    run_due(store, DryRunExecutor(), task.scheduled_at)
    store = TaskStore(store.path)
    assert run_due(store, DryRunExecutor(), task.scheduled_at).succeeded == 0
    history, upcoming = store.list_tasks()
    assert history.status == "succeeded"
    assert upcoming.series_id == task.id and upcoming.id != task.id
    assert upcoming.local_time().strftime("%m-%d %H:%M") == second + " 08:00"
    assert upcoming.started_at is None and upcoming.execution_note is None


def test_skip_and_stop(tmp_path):
    task = recurring()
    store = TaskStore(tmp_path / "test.sqlite")
    store.add(task)
    store.cancel(task.id)
    with pytest.raises(TaskNotPending):
        store.cancel(task.id)
    following, = store.list_tasks("pending")
    store.cancel(following.id, stop_series=True)
    assert [event.name for _, event in store.activity(task.id)[1]] == ["SKIPPED", "NEXT"]
    assert [event.name for _, event in store.activity(following.id)[1]] == ["STOPPED"]
    assert not store.list_tasks("pending")
    assert len(store.list_tasks("canceled")) == 2


def test_missed_days_and_crash(tmp_path):
    task = recurring("0123456")
    store = TaskStore(tmp_path / "test.sqlite")
    store.add(task)
    late = task.scheduled_at + timedelta(days=20)
    store.claim_next(late, "dry_run")
    assert run_due(store, DryRunExecutor(), late).interrupted == 1
    upcoming, = store.list_tasks("pending")
    assert late < upcoming.scheduled_at <= late + timedelta(days=1)


def test_dst():
    spring = recurring("0123456", "2030-03-09 02:30")
    assert next_occurrence(spring, spring.scheduled_at).local_time().day == 11
    fall = recurring("0123456", "2030-11-02 01:30")
    following = next_occurrence(fall, fall.scheduled_at)
    assert following.local_time().fold == 0
    assert next_occurrence(following, following.scheduled_at).local_time().day == 4
    with pytest.raises(ValidationError):
        recurring("7")
