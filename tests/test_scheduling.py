"""Offline checks for local parking-task scheduling.

These tests use a temporary SQLite file. They do not open Passport, read
the Keychain, or make a network request.
"""

import ast
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import main
from scheduling.cli import main as scheduling_main
from scheduling.model import ValidationError, format_summary, format_when, plan_task
from scheduling.store import DEFAULT_DATABASE, TaskNotFound, TaskNotPending, TaskStore

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 10, 26, 16, 0, tzinfo=timezone.utc)
FUTURE = "2030-06-15 18:00"


def _task(tmp_path, **overrides):
    values = {
        "zone_number": "6840",
        "vehicle": "Blue Car",
        "duration_minutes": 120,
        "when": FUTURE,
        "timezone_name": "America/New_York",
        "now": NOW,
    }
    values.update(overrides)
    return plan_task(**values)


def _create_command(database: Path, *extra: str) -> list[str]:
    return [
        "task",
        "create",
        "--db",
        str(database),
        "--zone",
        "6840",
        "--vehicle",
        "Blue Car",
        "--minutes",
        "120",
        "--at",
        FUTURE,
        *extra,
    ]


def test_startup_message_does_not_schedule(capsys) -> None:
    assert main.main([]) == 0
    assert capsys.readouterr().out.strip() == "Parking Scheduler initialized successfully!"


def test_scheduling_modules_do_not_import_browser_code() -> None:
    banned = {"passport", "login", "parking", "playwright", "keyring", "browser_executor"}
    paths = [ROOT / "main.py", *(ROOT / "scheduling").glob("*.py")]
    for path in paths:
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module.split(".")[0]]
            assert banned.isdisjoint(modules), path.name


def test_default_database_is_gitignored() -> None:
    completed = subprocess.run(
        ["git", "check-ignore", "-q", str(DEFAULT_DATABASE)],
        cwd=ROOT,
        check=False,
    )
    assert completed.returncode == 0


def test_inputs_are_validated() -> None:
    with pytest.raises(ValidationError, match="digits"):
        _task(None, zone_number="6840A")
    with pytest.raises(ValidationError, match="vehicle"):
        _task(None, vehicle="   ")
    with pytest.raises(ValidationError, match="duration"):
        _task(None, duration_minutes=0)
    with pytest.raises(ValidationError, match="duration"):
        _task(None, duration_minutes=False)
    with pytest.raises(ValidationError, match="more than zero"):
        _task(None, max_charge="0")
    with pytest.raises(ValidationError, match="two decimal places"):
        _task(None, max_charge="12.555")
    with pytest.raises(ValidationError, match="positive amount"):
        _task(None, max_charge="-5")
    with pytest.raises(ValidationError, match="Unknown timezone"):
        _task(None, timezone_name="Mars/Base")
    with pytest.raises(ValidationError, match="look like"):
        _task(None, when="next Friday")
    with pytest.raises(ValidationError, match="in the future"):
        _task(None, when="2026-10-26 11:00")


def test_charge_and_vehicle_are_normalized() -> None:
    task = _task(None, vehicle="  Blue Car  ", max_charge="$12.50")

    assert task.vehicle == "Blue Car"
    assert task.zone_number == "6840"
    assert task.max_charge_cents == 1250
    assert task.status == "pending"
    assert "not set" in format_summary(_task(None))
    assert "$12.50" in format_summary(task)


def test_equal_instant_is_not_in_the_future() -> None:
    same_instant = datetime(2030, 6, 15, 22, 0, tzinfo=timezone.utc)
    with pytest.raises(ValidationError, match="in the future"):
        _task(None, when="2030-06-15 18:00", now=same_instant)
    saved = _task(None, when="2030-06-15 18:01", now=same_instant)
    assert saved.scheduled_at - same_instant == timedelta(minutes=1)


def test_spring_forward_gap_is_rejected() -> None:
    early = datetime(2026, 3, 1, 15, 0, tzinfo=timezone.utc)
    with pytest.raises(ValidationError, match="does not exist"):
        _task(None, when="2026-03-08 02:30", now=early)
    with pytest.raises(ValidationError, match="does not exist"):
        _task(None, when="2026-03-08 02:00", now=early, fold="first")

    before_gap = _task(None, when="2026-03-08 01:30", now=early)
    after_gap = _task(None, when="2026-03-08 03:30", now=early)
    assert "EST" in format_when(before_gap)
    assert "EDT" in format_when(after_gap)


def test_fall_back_hour_needs_an_explicit_choice() -> None:
    with pytest.raises(ValidationError, match="happens twice"):
        _task(None, when="2026-11-01 01:30")
    with pytest.raises(ValidationError, match="only once"):
        _task(None, when=FUTURE, fold="first")

    first = _task(None, when="2026-11-01 01:30", fold="first", task_id="first")
    second = _task(None, when="2026-11-01 01:30", fold="second", task_id="second")
    assert first.scheduled_at == datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc)
    assert second.scheduled_at == datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc)
    assert first.fold == 0
    assert second.fold == 1
    assert "EDT" in format_when(first)
    assert "EST" in format_when(second)
    assert first.local_time().strftime("%Y-%m-%d %H:%M") == "2026-11-01 01:30"
    assert second.local_time().strftime("%Y-%m-%d %H:%M") == "2026-11-01 01:30"


def test_tasks_persist_and_round_trip_timezone(tmp_path) -> None:
    database = tmp_path / "tasks.sqlite"
    store = TaskStore(database)
    first = _task(None, when="2026-11-01 01:30", fold="first", task_id="fold-first", max_charge="4")
    second = _task(None, when="2026-11-01 01:30", fold="second", task_id="fold-second")
    later = _task(None, task_id="later")
    store.add(later)
    store.add(first)
    store.add(second)

    reopened = TaskStore(database)
    listed = reopened.list_tasks()
    assert [task.id for task in listed] == ["fold-first", "fold-second", "later"]
    restored = reopened.get("fold-first")
    assert restored == first
    assert restored.max_charge_cents == 400
    assert reopened.list_tasks("pending")[0].id == "fold-first"
    assert reopened.list_tasks("canceled") == []


def test_cancel_is_limited_to_pending_tasks(tmp_path) -> None:
    store = TaskStore(tmp_path / "tasks.sqlite")
    task = _task(None, task_id="to-cancel")
    store.add(task)

    canceled = store.cancel(task.id)
    assert canceled.status == "canceled"
    with pytest.raises(TaskNotPending, match="already canceled"):
        store.cancel(task.id)
    with pytest.raises(TaskNotFound, match="No task"):
        store.get("missing")


def test_create_requires_confirmation(tmp_path, monkeypatch, capsys) -> None:
    database = tmp_path / "tasks.sqlite"
    monkeypatch.setattr("scheduling.cli._can_prompt", lambda: False)

    code = scheduling_main(_create_command(database))

    assert code == 1
    assert not database.exists()
    output = capsys.readouterr().out
    assert "Review this parking task" in output
    assert "does not open Passport or pay" in output
    assert "Pass --yes" in output
    assert "Task saved" not in output


def test_declining_the_prompt_does_not_save(tmp_path, monkeypatch, capsys) -> None:
    database = tmp_path / "tasks.sqlite"
    monkeypatch.setattr("scheduling.cli._can_prompt", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")

    code = scheduling_main(_create_command(database))

    assert code == 1
    assert not database.exists()
    assert "Task was not saved." in capsys.readouterr().out


def test_yes_saves_after_showing_the_summary(tmp_path, capsys) -> None:
    database = tmp_path / "tasks.sqlite"

    code = scheduling_main(
        _create_command(database, "--max-charge", "15.00", "--timezone", "America/Los_Angeles", "--yes")
    )

    output = capsys.readouterr().out
    assert code == 0
    assert output.index("Review this parking task") < output.index("Task saved:")
    assert "America/Los_Angeles" in output
    assert "$15.00" in output
    saved = TaskStore(database).list_tasks()
    assert len(saved) == 1
    assert saved[0].zone_number == "6840"
    assert saved[0].vehicle == "Blue Car"
    assert saved[0].duration_minutes == 120
    assert saved[0].max_charge_cents == 1500
    assert saved[0].timezone == "America/Los_Angeles"
    assert saved[0].status == "pending"


def test_prompt_yes_saves(tmp_path, monkeypatch, capsys) -> None:
    database = tmp_path / "tasks.sqlite"
    prompts = []
    monkeypatch.setattr("scheduling.cli._can_prompt", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or "yes")

    code = scheduling_main(_create_command(database))

    assert code == 0
    assert prompts == ["Save this task? [y/N] "]
    assert len(TaskStore(database).list_tasks()) == 1
    assert "Review this parking task" in capsys.readouterr().out


def test_list_show_and_cancel_from_the_cli(tmp_path, capsys) -> None:
    database = tmp_path / "tasks.sqlite"
    assert scheduling_main(["task", "list", "--db", str(database)]) == 0
    assert "No saved tasks." in capsys.readouterr().out
    assert not database.exists()

    assert scheduling_main(_create_command(database, "--yes")) == 0
    created = capsys.readouterr().out
    task_id = created.split("Task saved: ", 1)[1].splitlines()[0]

    assert scheduling_main(["task", "show", "--db", str(database), task_id]) == 0
    shown = capsys.readouterr().out
    assert f"Task id: {task_id}" in shown
    assert "Status: pending" in shown
    assert "2030-06-15 18:00" in shown

    assert scheduling_main(["task", "cancel", "--db", str(database), task_id]) == 1
    declined = capsys.readouterr().out
    assert "Pass --yes" in declined
    assert TaskStore(database).get(task_id).status == "pending"

    assert scheduling_main(["task", "cancel", "--db", str(database), task_id, "--yes"]) == 0
    assert "Task canceled:" in capsys.readouterr().out
    assert TaskStore(database).get(task_id).status == "canceled"

    assert scheduling_main(["task", "list", "--db", str(database), "--status", "pending"]) == 0
    assert "No saved tasks." in capsys.readouterr().out
    assert scheduling_main(["task", "list", "--db", str(database), "--status", "canceled"]) == 0
    assert task_id in capsys.readouterr().out

    assert scheduling_main(["task", "cancel", "--db", str(database), task_id, "--yes"]) == 1
    assert "already canceled" in capsys.readouterr().out


def test_main_routes_task_commands(tmp_path, capsys) -> None:
    database = tmp_path / "tasks.sqlite"
    assert main.main(["task", "list", "--db", str(database)]) == 0
    assert "No saved tasks." in capsys.readouterr().out
