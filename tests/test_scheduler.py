"""Offline checks for the dry-run scheduler and the launchd agent file.

These tests use a temporary SQLite file and a fake launchctl. They do not
open Passport, read the Keychain, install a real launch agent, or use the
network.
"""

import plistlib
import select
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import main
from scheduling.cli import main as scheduling_main
from scheduling.executor import DryRunExecutor, mask_vehicle
from scheduling.launchd import (
    LABEL,
    CommandResult,
    install_agent,
    render_plist,
    scheduler_python,
    scheduler_status,
    uninstall_agent,
)
from scheduling.model import SchedulingError, plan_task
from scheduling.runner import lock_path, run_due
from scheduling.store import DEFAULT_DATABASE, TaskStore

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 10, 26, 16, 0, tzinfo=timezone.utc)
HOLD_LOCK = """
import fcntl, sys, time
handle = open(sys.argv[1], "a+")
fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
print("locked", flush=True)
time.sleep(30)
"""


class RecordingExecutor:
    """Test double. It does not log and it does not open a browser."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[str] = []
        self.error = error
        self.name = "dry_run"

    def execute(self, task, started_at: datetime) -> str:
        self.calls.append(task.id)
        if self.error is not None:
            raise self.error
        return "recorded"


def _pending(task_id: str, when: str = "2030-06-15 18:00", vehicle: str = "Blue Car"):
    return plan_task(
        zone_number="6840",
        vehicle=vehicle,
        duration_minutes=120,
        when=when,
        timezone_name="America/New_York",
        now=NOW,
        task_id=task_id,
    )


def _save(tmp_path: Path, *tasks) -> TaskStore:
    store = TaskStore(tmp_path / "tasks.sqlite")
    for task in tasks:
        store.add(task)
    return store


def _silence(message: str) -> None:
    return None


def test_vehicle_labels_with_digits_are_masked() -> None:
    assert mask_vehicle("Blue Car") == "Blue Car"
    assert mask_vehicle("ABC123") == "A****3"
    assert "ABC123" not in mask_vehicle("ABC123")
    assert mask_vehicle("AB-1234") == "A*****4"
    assert mask_vehicle("A1") == "**"
    assert mask_vehicle("7") == "*"


@pytest.mark.parametrize(
    ("delay", "expected"),
    [
        (0, "Started at the scheduled time."),
        (90, "Started 90 seconds after the scheduled time."),
        (91, "Late by 91 seconds."),
    ],
)
def test_dry_run_records_timing(tmp_path, capsys, delay, expected) -> None:
    task = _pending("timed")
    store = _save(tmp_path, task)

    report = run_due(store, DryRunExecutor(), task.scheduled_at + timedelta(seconds=delay))

    output = capsys.readouterr().out
    assert report.succeeded == 1
    assert "Task id: timed" in output
    assert "Zone: 6840" in output
    assert "Vehicle: Blue Car" in output
    assert "Duration: 120 minutes" in output
    assert "Scheduled: 2030-06-15 18:00 EDT" in output
    assert "Status: succeeded" in output
    assert "Executor: dry_run" in output
    assert expected in output
    assert "No parking was purchased." in output
    saved = store.get("timed")
    assert saved.status == "succeeded"
    assert saved.executor == "dry_run"
    assert expected in saved.execution_note


def test_missed_schedule_is_caught_up_once(tmp_path, capsys) -> None:
    task = _pending("missed")
    store = _save(tmp_path, task)
    late = task.scheduled_at + timedelta(hours=6)

    report = run_due(store, DryRunExecutor(), late)

    assert report.succeeded == 1
    assert "Late by 21600 seconds." in capsys.readouterr().out
    assert store.get("missed").status == "succeeded"

    again = run_due(store, DryRunExecutor(), late + timedelta(hours=1))

    assert again.succeeded == 0
    assert capsys.readouterr().out.strip() == "No due tasks."
    assert store.get("missed").status == "succeeded"


def test_due_tasks_run_in_scheduled_order(tmp_path) -> None:
    store = _save(
        tmp_path,
        _pending("later", when="2030-06-15 19:00"),
        _pending("early", when="2030-06-15 18:00"),
    )
    executor = RecordingExecutor()

    report = run_due(
        store,
        executor,
        datetime(2030, 6, 15, 23, 30, tzinfo=timezone.utc),
        _silence,
    )

    assert report.succeeded == 2
    assert executor.calls == ["early", "later"]


def test_future_and_canceled_tasks_are_not_run(tmp_path) -> None:
    store = _save(tmp_path, _pending("future", when="2030-06-16 18:00"), _pending("canceled"))
    store.cancel("canceled")
    executor = RecordingExecutor()

    report = run_due(
        store,
        executor,
        datetime(2030, 6, 15, 22, 5, tzinfo=timezone.utc),
        _silence,
    )

    assert report == type(report)(0, 0, 0)
    assert executor.calls == []
    assert store.get("future").status == "pending"
    assert store.get("canceled").status == "canceled"


def test_failure_is_saved_and_not_retried(tmp_path, capsys) -> None:
    store = _save(tmp_path, _pending("bad"))
    executor = RecordingExecutor(error=RuntimeError("disk full"))
    when = store.get("bad").scheduled_at

    report = run_due(store, executor, when)

    assert report.failed == 1
    assert report.succeeded == 0
    assert executor.calls == ["bad"]
    saved = store.get("bad")
    assert saved.status == "failed"
    assert "disk full" in saved.execution_note
    assert "No parking was purchased." in saved.execution_note
    assert "Status: failed" in capsys.readouterr().out

    run_due(store, executor, when + timedelta(minutes=5))

    assert executor.calls == ["bad"]
    assert "No due tasks." in capsys.readouterr().out


def test_restart_does_not_run_a_task_left_running(tmp_path, capsys) -> None:
    store = _save(tmp_path, _pending("first"), _pending("second", when="2030-06-15 18:10"))
    claimed = store.claim_next(store.get("first").scheduled_at, "dry_run")
    assert claimed is not None
    assert claimed.status == "running"
    executor = RecordingExecutor()

    report = run_due(store, executor, datetime(2030, 6, 15, 22, 30, tzinfo=timezone.utc))

    assert executor.calls == ["second"]
    assert report.interrupted == 1
    assert report.succeeded == 1
    interrupted = store.get("first")
    assert interrupted.status == "failed"
    assert "not run again" in interrupted.execution_note
    assert "Succeeded: 1. Failed: 0. Interrupted: 1." in capsys.readouterr().out
    assert store.get("second").status == "succeeded"


def test_concurrent_claims_do_not_share_a_task(tmp_path) -> None:
    store = _save(tmp_path, _pending("only"))
    when = store.get("only").scheduled_at
    barrier = threading.Barrier(2)
    found = []

    def claim() -> None:
        barrier.wait()
        found.append(store.claim_next(when, "dry_run"))

    threads = [threading.Thread(target=claim) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert [task.id for task in found if task is not None] == ["only"]
    assert store.get("only").status == "running"


def test_a_second_process_does_not_enter_the_pass(tmp_path, capsys) -> None:
    store = _save(tmp_path, _pending("held"))
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLD_LOCK, str(lock_path(store.path))],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        ready, _, _ = select.select([holder.stdout], [], [], 5)
        assert ready, "the lock helper did not start"
        assert holder.stdout.readline().strip() == "locked"
        report = run_due(store, RecordingExecutor(), store.get("held").scheduled_at)
    finally:
        holder.terminate()
        try:
            holder.wait(timeout=5)
        except subprocess.TimeoutExpired:
            holder.kill()
            holder.wait(timeout=5)

    assert report.busy is True
    assert "already running" in capsys.readouterr().out
    assert store.get("held").status == "pending"


def test_only_a_running_task_can_be_finished(tmp_path) -> None:
    store = _save(tmp_path, _pending("still"))

    with pytest.raises(SchedulingError, match="not running"):
        store.finish("still", status="succeeded", finished_at=NOW, note="nope")

    assert store.get("still").status == "pending"


def test_running_task_cannot_be_canceled(tmp_path, capsys) -> None:
    store = _save(tmp_path, _pending("busy-task"))
    store.claim_next(store.get("busy-task").scheduled_at, "dry_run")

    code = scheduling_main(["task", "cancel", "--db", str(store.path), "busy-task", "--yes"])

    assert code == 1
    assert "already running" in capsys.readouterr().out
    assert store.get("busy-task").status == "running"


def test_old_database_gains_execution_columns(tmp_path, capsys) -> None:
    database = tmp_path / "tasks.sqlite"
    scheduled = datetime(2030, 6, 15, 22, 0, tzinfo=timezone.utc)
    created = datetime(2026, 10, 26, 16, 0, tzinfo=timezone.utc)
    connection = sqlite3.connect(database)
    connection.executescript(
        """
        CREATE TABLE parking_tasks (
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
        """
    )
    connection.execute(
        """
        INSERT INTO parking_tasks (
            id, zone_number, vehicle, duration_minutes, scheduled_at,
            timezone, fold, status, created_at, max_charge_cents
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "old",
            "6840",
            "Blue Car",
            120,
            scheduled.isoformat(timespec="seconds"),
            "America/New_York",
            0,
            "pending",
            created.isoformat(timespec="seconds"),
            None,
        ),
    )
    connection.commit()
    connection.close()

    store = TaskStore(database)
    assert store.get("old").started_at is None
    report = run_due(store, DryRunExecutor(), scheduled + timedelta(minutes=5))

    assert report.succeeded == 1
    assert store.get("old").status == "succeeded"
    assert "No parking was purchased." in capsys.readouterr().out


def test_run_without_a_database_does_nothing(tmp_path, capsys) -> None:
    database = tmp_path / "tasks.sqlite"

    assert main.main(["scheduler", "run", "--db", str(database)]) == 0

    assert capsys.readouterr().out.strip() == "No due tasks."
    assert not database.exists()


def test_cli_dry_run_masks_a_plate_and_does_not_repeat(tmp_path, capsys) -> None:
    database = tmp_path / "tasks.sqlite"
    assert scheduling_main(
        [
            "task",
            "create",
            "--db",
            str(database),
            "--zone",
            "6840",
            "--vehicle",
            "ABC123",
            "--minutes",
            "120",
            "--at",
            "2030-06-15 18:00",
            "--yes",
        ]
    ) == 0
    capsys.readouterr()

    assert scheduling_main(
        [
            "scheduler",
            "run",
            "--db",
            str(database),
            "--now",
            "2030-06-15T22:05:00+00:00",
        ]
    ) == 0
    output = capsys.readouterr().out
    assert "Dry run" in output
    assert "Zone: 6840" in output
    assert "Vehicle: A****3" in output
    assert "ABC123" not in output
    assert "Duration: 120 minutes" in output
    assert "Scheduled: 2030-06-15 18:00" in output
    assert "Actual: 2030-06-15 18:05:00" in output
    assert "Status: succeeded" in output
    assert "Late by 300 seconds." in output
    task_id = TaskStore(database).list_tasks()[0].id

    assert scheduling_main(["task", "show", "--db", str(database), task_id]) == 0
    assert "ABC123" in capsys.readouterr().out

    assert scheduling_main(
        [
            "scheduler",
            "run",
            "--db",
            str(database),
            "--now",
            "2030-06-15T23:00:00+00:00",
        ]
    ) == 0
    assert capsys.readouterr().out.strip() == "No due tasks."
    assert TaskStore(database).get(task_id).status == "succeeded"

    assert scheduling_main(["task", "list", "--db", str(database), "--status", "pending"]) == 0
    assert "No saved tasks." in capsys.readouterr().out
    assert scheduling_main(["task", "list", "--db", str(database), "--status", "succeeded"]) == 0
    assert task_id in capsys.readouterr().out


def test_scheduler_clock_and_executor_are_checked(tmp_path, capsys) -> None:
    database = tmp_path / "tasks.sqlite"
    assert scheduling_main(["scheduler", "run", "--db", str(database), "--now", "tomorrow"]) == 1
    assert "look like" in capsys.readouterr().out
    assert scheduling_main(
        ["scheduler", "run", "--db", str(database), "--now", "2030-06-15T22:05:00"]
    ) == 1
    assert "timezone" in capsys.readouterr().out
    assert scheduling_main(
        ["scheduler", "run", "--db", str(database), "--executor", "playwright"]
    ) == 1
    assert "Only the dry_run executor" in capsys.readouterr().out
    assert not database.exists()


def test_plist_checks_every_minute_and_on_load() -> None:
    root = Path("/proj")
    python = Path("/proj/.venv/bin/python")

    text = render_plist(root, python)

    loaded = plistlib.loads(text.encode())
    assert "StartInterval" not in loaded
    assert loaded["Label"] == LABEL
    assert loaded["RunAtLoad"] is True
    assert [item["Minute"] for item in loaded["StartCalendarInterval"]] == list(range(60))
    assert loaded["ProgramArguments"] == [
        "/proj/.venv/bin/python",
        "/proj/main.py",
        "scheduler",
        "run",
        "--db",
        "/proj/data/tasks.sqlite",
    ]
    assert "--now" not in loaded["ProgramArguments"]
    assert "--executor" not in loaded["ProgramArguments"]
    assert "--allow-browser" not in loaded["ProgramArguments"]
    assert "browser" not in loaded["ProgramArguments"]
    assert loaded["StandardOutPath"] == "/proj/data/scheduler.log"
    assert loaded["StandardErrorPath"] == "/proj/data/scheduler.err.log"
    assert loaded["EnvironmentVariables"] == {"PYTHONUNBUFFERED": "1"}
    assert "passport" not in text.lower()


def test_scheduler_python_keeps_the_venv_symlink(tmp_path) -> None:
    binary = tmp_path / "real-python"
    binary.write_text("")
    link = tmp_path / ".venv" / "bin" / "python"
    link.parent.mkdir(parents=True)
    link.symlink_to(binary)

    chosen = scheduler_python(tmp_path)

    assert chosen == link.absolute()
    assert chosen.is_symlink()


def test_install_loads_the_agent_without_touching_the_home_folder(tmp_path) -> None:
    calls = []

    def fake(args: list[str]) -> CommandResult:
        calls.append(list(args))
        return CommandResult(0)

    message = install_agent(
        agents_dir=tmp_path / "agents",
        launchctl_run=fake,
        uid=501,
        root=tmp_path / "project",
        python=Path("/proj/.venv/bin/python"),
    )

    plist = tmp_path / "agents" / f"{LABEL}.plist"
    assert plist.exists()
    assert plistlib.loads(plist.read_bytes())["Label"] == LABEL
    assert calls == [
        ["bootstrap", "gui/501", str(plist)],
        ["enable", f"gui/501/{LABEL}"],
    ]
    assert "Scheduler installed." in message
    assert "does not open Passport or pay" in message


def test_install_reloads_an_agent_that_is_already_loaded(tmp_path) -> None:
    calls = []
    bootstraps = {"count": 0}

    def fake(args: list[str]) -> CommandResult:
        calls.append(args[0])
        if args[0] == "bootstrap":
            bootstraps["count"] += 1
            if bootstraps["count"] == 1:
                return CommandResult(1, stderr="already loaded")
        return CommandResult(0)

    install_agent(
        agents_dir=tmp_path / "agents",
        launchctl_run=fake,
        uid=501,
        root=tmp_path / "project",
        python=Path("/usr/bin/python3"),
    )

    assert calls == ["bootstrap", "bootout", "bootstrap", "enable"]


def test_install_keeps_the_file_when_launchctl_rejects_it(tmp_path) -> None:
    def fake(args: list[str]) -> CommandResult:
        if args[0] == "bootstrap":
            return CommandResult(1, stderr="bad plist")
        return CommandResult(0)

    with pytest.raises(SchedulingError, match="bad plist"):
        install_agent(
            agents_dir=tmp_path / "agents",
            launchctl_run=fake,
            uid=501,
            root=tmp_path / "project",
            python=Path("/usr/bin/python3"),
        )

    assert (tmp_path / "agents" / f"{LABEL}.plist").exists()


def test_uninstall_removes_the_file_and_reports_a_missing_agent(tmp_path) -> None:
    agents = tmp_path / "agents"
    agents.mkdir()
    plist = agents / f"{LABEL}.plist"
    plist.write_text("agent", encoding="utf-8")

    removed = uninstall_agent(
        agents_dir=agents,
        launchctl_run=lambda args: CommandResult(1, stderr="not loaded"),
        uid=501,
    )

    assert not plist.exists()
    assert "Removed" in removed

    with pytest.raises(SchedulingError, match="not installed"):
        uninstall_agent(
            agents_dir=agents,
            launchctl_run=lambda args: CommandResult(1, stderr="No such process"),
            uid=501,
        )


def test_status_reports_a_missing_agent_and_a_loaded_one() -> None:
    seen = []

    def missing(args: list[str]) -> CommandResult:
        seen.append(args)
        return CommandResult(1, stderr="Could not find service")

    code, message = scheduler_status(launchctl_run=missing, uid=501)
    assert code == 1
    assert seen == [["print", f"gui/501/{LABEL}"]]
    assert "not loaded" in message
    assert "scheduler install --yes" in message

    code, message = scheduler_status(
        launchctl_run=lambda args: CommandResult(0, stdout="state = running\n"),
        uid=501,
    )
    assert code == 0
    assert message == "state = running\n"


def test_install_requires_confirmation(monkeypatch, capsys) -> None:
    def fail() -> str:
        raise AssertionError("install should wait for confirmation")

    monkeypatch.setattr("scheduling.cli._can_prompt", lambda: False)
    monkeypatch.setattr("scheduling.cli.install_agent", fail)

    assert scheduling_main(["scheduler", "install"]) == 1
    assert "Pass --yes" in capsys.readouterr().out


def test_install_yes_uses_the_installer(monkeypatch, capsys) -> None:
    monkeypatch.setattr("scheduling.cli.install_agent", lambda: "Scheduler installed.")

    assert scheduling_main(["scheduler", "install", "--yes"]) == 0

    output = capsys.readouterr().out
    assert "does not open Passport or pay" in output
    assert "powered off" in output
    assert "Scheduler installed." in output


def test_print_plist_does_not_install(monkeypatch, capsys) -> None:
    def fail(**kwargs):
        raise AssertionError("print-plist should not install")

    monkeypatch.setattr("scheduling.cli.install_agent", fail)

    assert scheduling_main(["scheduler", "print-plist"]) == 0

    output = capsys.readouterr().out
    loaded = plistlib.loads(output.encode())
    assert loaded["Label"] == LABEL
    assert loaded["RunAtLoad"] is True
    assert "StartInterval" not in loaded


def test_scheduler_lock_is_gitignored() -> None:
    lock = DEFAULT_DATABASE.with_name(DEFAULT_DATABASE.name + ".lock")
    completed = subprocess.run(
        ["git", "check-ignore", "-q", str(lock)],
        cwd=ROOT,
        check=False,
    )
    assert completed.returncode == 0


@pytest.mark.parametrize(("status", "code", "expected"), [
    ("succeeded", "PREPARED", "No parking session was started"),
    ("succeeded", "PAYMENT_NOT_REQUIRED", "no payment is required right now"),
    ("failed", "AUTH_REQUIRED", "Sign-in failed"),
    ("failed", "ZONE_NOT_FOUND", "parking zone"),
    ("failed", "VEHICLE_NOT_FOUND", "vehicle"),
    ("failed", "CHECKOUT_MISMATCH", "fee"),
    ("failed", "PAYMENT_BOUNDARY", "Stopped before payment"),
    ("failed", "UNEXPECTED_LAYOUT", "dialog"),
    ("failed", "BROWSER_FAILURE", "Browser error"),
    ("failed", "EXPIRED", "expired"),
    ("failed", "unknown", "Task failed"),
])
def test_notification_uses_safe_result_text(status, code, expected):
    from dataclasses import replace
    from scheduling.notifications import notification_text

    task = replace(_pending("test", vehicle="PRIVATE123"), executor="browser",
                   status=status, execution_note=f"{code}: confidential")
    label, body = notification_text(task)
    assert label == "Zone 6840 · Scheduled for 18:00 EDT"
    assert expected in body
    assert "PRIVATE123" not in label + body
    assert "confidential" not in label + body


def test_notifications_follow_saved_results_only(tmp_path):
    from scheduling.notifications import notification_text

    first = _pending("first")
    store = _save(tmp_path, first, _pending("second", when="2030-06-15 18:10"))
    store.claim_next(first.scheduled_at, "dry_run")
    results = []
    def collect(task):
        results.append((store.get(task.id).status, notification_text(task)[1]))

    when = first.scheduled_at + timedelta(minutes=20)
    run_due(store, DryRunExecutor(), when, notify=collect)
    run_due(store, DryRunExecutor(), when, notify=collect)
    assert [status for status, body in results] == ["failed", "succeeded"]
    assert "interrupted" in results[0][1]
    assert "Dry run completed" in results[1][1]


def test_alert_error_does_not_retry_or_mask_failure(tmp_path, capsys):
    first = _pending("a")
    store = _save(tmp_path, first, _pending("b"))
    executor = RecordingExecutor(RuntimeError("error"))
    alerts = []
    def unavailable(task):
        alerts.append(task.status)
        raise OSError("private notification error")

    for _ in range(2):
        run_due(store, executor, first.scheduled_at, notify=unavailable)
    assert alerts == ["failed", "failed"]
    assert len(executor.calls) == 2
    output = capsys.readouterr().out
    assert "Notification unavailable" in output
    assert "private notification error" not in output


@pytest.mark.parametrize(("primary", "flags", "expected"), [
    (True, [], 1), (True, ["--no-notify"], 0),
    (False, [], 0), (False, ["--notify"], 1),
])
def test_notification_cli(tmp_path, monkeypatch, primary, flags, expected):
    store = _save(tmp_path, _pending("demo"))
    if primary:
        monkeypatch.setattr("scheduling.cli.DEFAULT_DATABASE", store.path)
    calls = []
    monkeypatch.setattr("scheduling.notifications.subprocess.run",
                        lambda args, **kw: calls.append(args))
    args = ["scheduler", "run", "--db", str(store.path), "--now", "2030-06-15T22:00:00Z"]
    assert scheduling_main(args + flags) == 0
    assert len(calls) == expected
    if expected:
        assert calls[0][0] == "/usr/bin/osascript"
        assert "Dry run completed" in calls[0][-1]


@pytest.mark.parametrize("banner", [True, False])
def test_dialog_and_banner_are_bounded_and_run_after_scheduler_lock(tmp_path, monkeypatch, banner):
    from scheduling.notifications import notify_task

    task = _pending("test")
    store = _save(tmp_path, task)
    calls = []
    def record(args, **kwargs):
        calls.append((args, kwargs, run_due(store, DryRunExecutor(), task.scheduled_at).busy))

    monkeypatch.setattr("scheduling.notifications.subprocess.run", record)
    run_due(store, DryRunExecutor(), task.scheduled_at, notify=lambda t: notify_task(t, banner=banner))
    (command, options, busy), = calls
    assert not busy
    assert ("display notification" if banner else "giving up after 15") in command[2]
    if not banner:
        assert 'buttons {"OK"}' in command[2]
    assert 'with title "Parking Scheduler"' in command[2]
    assert options["timeout"] <= 20


def test_activity_failure_is_private_and_persistent(tmp_path):
    from scheduling.activity import timeline

    task = _pending("failed")
    store = _save(tmp_path, task)
    run_due(store, RecordingExecutor(RuntimeError("AUTH_REQUIRED: private data")), task.scheduled_at)
    events = timeline(*TaskStore(store.path).activity(task.id))
    assert [e["label"] for e in events] == [
        "Task created", "Scheduler picked up task", "Sign-in required",
    ]
    assert events[-1]["kind"] == "failed"
    assert "private data" not in str(events)


def test_activity_cancellation_and_recovery(tmp_path):
    from scheduling.activity import timeline

    canceled, interrupted = _pending("canceled"), _pending("interrupted")
    store = _save(tmp_path, canceled, interrupted)
    store.cancel(canceled.id)
    event = timeline(*store.activity(canceled.id))[-1]
    assert event["label"] == "Task canceled"
    assert event["at"] is not None
    assert timeline(store.get(canceled.id), [])[-1]["at"] is None
    store.claim_next(interrupted.scheduled_at, "dry_run")
    run_due(store, DryRunExecutor(), interrupted.scheduled_at + timedelta(minutes=1))
    events = timeline(*store.activity(interrupted.id))
    assert events[-2]["label"] == "Interrupted run detected"
    assert events[-1]["kind"] == "failed"
