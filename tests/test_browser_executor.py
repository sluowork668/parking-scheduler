"""Offline checks for browser preparation.

These tests use a local HTML page or a fake browser. They do not open
Passport, read the Keychain, use the saved browser profile, install a
launch agent, or make a network request.
"""

import importlib.util
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from playwright.sync_api import Error, sync_playwright

import browser_executor
import parking
import passport
from browser_executor import (
    AUTH_REQUIRED,
    BROWSER_FAILURE,
    CHECKOUT_MISMATCH,
    PAYMENT_BOUNDARY,
    PREPARED,
    UNEXPECTED_LAYOUT,
    VEHICLE_NOT_FOUND,
    ZONE_NOT_FOUND,
    BrowserExecutor,
    PreparationError,
    run_preparation,
)
from scheduling.cli import main as scheduling_main
from scheduling.executor import DryRunExecutor, format_execution_log
from scheduling.model import plan_task
from scheduling.runner import run_due
from scheduling.store import TaskStore

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 10, 26, 16, 0, tzinfo=timezone.utc)


def _load_pages():
    path = Path(__file__).with_name("test_parking_preparation.py")
    spec = importlib.util.spec_from_file_location("parking_preparation_pages", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PAGES = _load_pages()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch(headless=True)
        yield chromium
        chromium.close()


@pytest.fixture
def page(browser):
    tab = browser.new_page()
    yield tab
    tab.close()


def _task(task_id: str = "browser-task", vehicle: str = "Blue Car", max_charge: str | None = None):
    return plan_task(
        zone_number="6840",
        vehicle=vehicle,
        duration_minutes=120,
        when="2030-06-15 18:00",
        timezone_name="America/New_York",
        max_charge=max_charge,
        now=NOW,
        task_id=task_id,
    )


def _parking(vehicle: str = "Blue Car", minutes: int = 120, zone: str = "6840"):
    return parking.ParkingTask(zone, vehicle, minutes)


@contextmanager
def _yield_page(page):
    yield page


def _add_duration_note(page, element_id: str, text: str) -> None:
    page.evaluate(
        """([elementId, text]) => {
            const note = document.createElement("div");
            note.id = elementId;
            note.textContent = text;
            document.getElementById("durationPickerPage").appendChild(note);
        }""",
        [element_id, text],
    )


def test_browser_executor_declares_a_lateness_limit() -> None:
    assert BrowserExecutor.name == "browser"
    assert BrowserExecutor.max_lateness == timedelta(minutes=15)
    assert getattr(DryRunExecutor(), "max_lateness", None) is None


def test_browser_log_masks_a_plate_and_names_preparation() -> None:
    task = replace(_task(vehicle="ABC123"), executor="browser")

    text = format_execution_log(
        task,
        task.scheduled_at,
        "succeeded",
        "PREPARED: Stopped before payment. No parking was purchased.",
    )

    assert text.startswith("Browser preparation")
    assert "Result: prepared, not purchased" in text
    assert "Vehicle: A****3" in text
    assert "ABC123" not in text
    assert "Dry run" not in text


def test_executor_delegates_login_and_never_clicks_payment() -> None:
    source = (ROOT / "browser_executor.py").read_text()
    for banned in ("login_if_needed", "keyring", "getpass", "storage_state", ".click("):
        assert banned not in source


def test_prepares_zone_vehicle_and_duration_without_paying(page, capsys) -> None:
    PAGES.open_app(page)

    report = run_preparation(page, _parking())

    assert report.ok is True
    assert report.code == PREPARED
    assert "Duration is 120 minutes." in report.detail
    assert "Stopped before payment." in report.detail
    assert "No fee was shown" in report.detail
    counts = PAGES.click_counts(page)
    assert counts["vehicle"] == 1
    assert counts["hourPlus"] == 2
    PAGES.assert_payment_controls_untouched(counts)
    assert "Next was not clicked." in capsys.readouterr().out


def test_authentication_required_does_not_type_a_password(page) -> None:
    page.set_content(
        """
        <html><head><title>Secure Login</title></head>
        <body>
          <div id="login" class="ui-page ui-page-active">
            <input id="phoneNumberEmailInput" value="">
            <input id="pin" type="password" value="">
          </div>
        </body></html>
        """
    )

    report = run_preparation(page, _parking())

    assert report == type(report)(False, AUTH_REQUIRED, "Sign-in is required. No password was entered.")
    assert page.locator("#pin").input_value() == ""
    assert page.locator("#phoneNumberEmailInput").input_value() == ""

    page.set_content(
        """
        <html><head><title>Welcome</title></head>
        <body>
          <div id="mobilewebstart" class="ui-page ui-page-active">
            <div id="guestContent">
              <a href="#">Sign In</a>
              <a href="#">Register</a>
              <a href="#">Continue as Guest</a>
            </div>
          </div>
          <script>
            window.clicks = 0;
            document.addEventListener("click", () => { window.clicks += 1; });
          </script>
        </body></html>
        """
    )

    welcome = run_preparation(page, _parking())

    assert welcome.code == AUTH_REQUIRED
    assert page.evaluate("() => window.clicks") == 0


def test_missing_zone_stops(page) -> None:
    PAGES.open_app(page, zoneSubmit="list")

    report = run_preparation(page, _parking(zone="1111"))

    assert report.code == ZONE_NOT_FOUND
    counts = PAGES.click_counts(page)
    assert counts["listedZone"] == 0
    assert counts["vehicle"] == 0
    PAGES.assert_payment_controls_untouched(counts)


def test_missing_vehicle_stops(page) -> None:
    PAGES.open_app(page)

    report = run_preparation(page, _parking(vehicle="Not a saved car"))

    assert report.code == VEHICLE_NOT_FOUND
    counts = PAGES.click_counts(page)
    assert counts["vehicle"] == 0
    assert counts["hourPlus"] == 0
    PAGES.assert_payment_controls_untouched(counts)


def test_checkout_fee_above_the_maximum_is_a_mismatch(page) -> None:
    PAGES.open_app(page)
    _add_duration_note(page, "convenienceFeeBreakMessageDuration", "Convenience fee $25.00")

    report = run_preparation(page, _parking(), max_charge_cents=500)

    assert report.code == CHECKOUT_MISMATCH
    assert "$25.00" in report.detail
    assert "$5.00" in report.detail
    PAGES.assert_payment_controls_untouched(PAGES.click_counts(page))


def test_convenience_fee_alone_does_not_confirm_the_total(page) -> None:
    PAGES.open_app(page)
    _add_duration_note(page, "convenienceFeeBreakMessageDuration", "Convenience fee $2.50")

    report = run_preparation(page, _parking(), max_charge_cents=1200)

    assert report.code == CHECKOUT_MISMATCH
    assert "No positive total" in report.detail
    PAGES.assert_payment_controls_untouched(PAGES.click_counts(page))


def test_checkout_zone_mismatch_stops(page) -> None:
    PAGES.open_app(page)
    _add_duration_note(page, "checkoutZone", "Zone 9999")

    report = run_preparation(page, _parking())

    assert report.code == CHECKOUT_MISMATCH
    assert "zone" in report.detail.lower()
    PAGES.assert_payment_controls_untouched(PAGES.click_counts(page))


def test_checkout_duration_mismatch_stops(page) -> None:
    PAGES.open_app(page)
    assert parking.prepare_parking_session(page, _parking()) is True
    page.evaluate("() => { document.getElementById('durationShow').textContent = '90 minutes'; }")

    report = browser_executor._validate_checkout(page, _parking(), None)

    assert report.code == CHECKOUT_MISMATCH
    assert "duration" in report.detail.lower()
    PAGES.assert_payment_controls_untouched(PAGES.click_counts(page))


def test_unreadable_fee_is_not_copied_into_the_result(page) -> None:
    PAGES.open_app(page)
    _add_duration_note(page, "convenienceFeeBreakMessageDuration", "Fee $2.5")

    report = run_preparation(page, _parking(), max_charge_cents=500)

    assert report.code == CHECKOUT_MISMATCH
    assert report.detail == "A fee was shown but it could not be checked."
    PAGES.assert_payment_controls_untouched(PAGES.click_counts(page))


def test_unexpected_layout_stops(page) -> None:
    page.set_content(
        """
        <html><head><title>Something Else</title></head>
        <body><div id="mystery" class="ui-page ui-page-active"><p>Lost</p></div></body>
        </html>
        """
    )

    unknown = run_preparation(page, _parking())

    assert unknown.code == UNEXPECTED_LAYOUT

    page.set_content(
        """
        <html><head><title>Enter Zone</title></head>
        <body><div id="options" class="ui-page ui-page-active"><p>Hello</p></div></body>
        </html>
        """
    )

    signed_in_but_unusable = run_preparation(page, _parking())

    assert signed_in_but_unusable.code == UNEXPECTED_LAYOUT


def test_length_of_stay_choices_are_not_clicked(page) -> None:
    PAGES.open_app(page, afterVehicle="stay")

    report = run_preparation(page, _parking())

    assert report.code == PAYMENT_BOUNDARY
    counts = PAGES.click_counts(page)
    assert counts["shortcut"] == 0
    PAGES.assert_payment_controls_untouched(counts)


def test_payment_screen_is_not_clicked(page) -> None:
    PAGES.open_app(page)
    page.evaluate("() => show('paymentMethod')")

    report = run_preparation(page, _parking())

    assert report.code == PAYMENT_BOUNDARY
    counts = PAGES.click_counts(page)
    assert counts["payNow"] == 0
    assert counts["zoneNext"] == 0


def test_active_session_is_not_extended(page) -> None:
    PAGES.open_app(page)
    page.evaluate("() => show('session')")

    report = run_preparation(page, _parking())

    assert report.code == PAYMENT_BOUNDARY
    assert PAGES.click_counts(page)["zoneNext"] == 0


def test_browser_failure_does_not_store_page_secrets(tmp_path) -> None:
    @contextmanager
    def broken():
        raise Error("https://park.example/?token=secret-token raw-page-secret")
        yield None

    store = TaskStore(tmp_path / "tasks.sqlite")
    task = _task("broken")
    store.add(task)

    report = run_due(store, BrowserExecutor(session_factory=broken), task.scheduled_at)

    assert report.failed == 1
    saved = store.get("broken")
    assert saved.status == "failed"
    assert saved.execution_note is not None
    assert "BROWSER_FAILURE" in saved.execution_note
    assert "No parking was purchased." in saved.execution_note
    assert "secret-token" not in saved.execution_note
    assert "raw-page-secret" not in saved.execution_note


def test_expired_task_does_not_open_the_browser(tmp_path, capsys) -> None:
    calls = {"n": 0}

    @contextmanager
    def factory():
        calls["n"] += 1
        raise AssertionError("browser opened")
        yield None

    store = TaskStore(tmp_path / "tasks.sqlite")
    task = _task("late")
    store.add(task)
    late = task.scheduled_at + timedelta(minutes=15, seconds=1)

    report = run_due(store, BrowserExecutor(session_factory=factory), late)

    assert report.failed == 1
    assert calls["n"] == 0
    saved = store.get("late")
    assert saved.status == "failed"
    assert saved.executor == "browser"
    assert saved.execution_note is not None
    assert "EXPIRED" in saved.execution_note
    assert "more than 15 minutes" in saved.execution_note
    assert "No parking was purchased." in saved.execution_note
    assert "Result: not purchased" in capsys.readouterr().out

    again = run_due(store, BrowserExecutor(session_factory=factory), late + timedelta(hours=2))

    assert again.failed == 0
    assert again.succeeded == 0
    assert calls["n"] == 0
    assert store.get("late").status == "failed"


def test_task_at_the_lateness_limit_still_prepares(page, tmp_path) -> None:
    PAGES.open_app(page)
    store = TaskStore(tmp_path / "tasks.sqlite")
    task = _task("on-limit")
    store.add(task)

    report = run_due(
        store,
        BrowserExecutor(session_factory=lambda: _yield_page(page)),
        task.scheduled_at + timedelta(minutes=15),
    )

    assert report.succeeded == 1
    assert store.get("on-limit").status == "succeeded"
    PAGES.assert_payment_controls_untouched(PAGES.click_counts(page))


def test_successful_preparation_is_not_run_twice(page, tmp_path, capsys) -> None:
    PAGES.open_app(page)
    calls = {"n": 0}

    @contextmanager
    def factory():
        calls["n"] += 1
        yield page

    store = TaskStore(tmp_path / "tasks.sqlite")
    task = _task("once")
    store.add(task)
    executor = BrowserExecutor(session_factory=factory)

    report = run_due(store, executor, task.scheduled_at)

    output = capsys.readouterr().out
    assert report.succeeded == 1
    assert calls["n"] == 1
    _, events = store.activity("once")
    assert [step.name for _, step in events] == [
        "OPENED", "AUTH", "SIGNED_IN", "ZONE_SENT", "REMINDER",
        "ZONE_OK", "VEHICLE", "DURATION", "VERIFIED",
    ]
    saved = store.get("once")
    assert saved.status == "succeeded"
    assert saved.executor == "browser"
    assert saved.execution_note is not None
    assert saved.execution_note.startswith("PREPARED:")
    assert "Stopped before payment." in saved.execution_note
    assert "No parking was purchased." in saved.execution_note
    assert "Browser preparation" in output
    assert "Result: prepared, not purchased" in output
    assert "Dry run" not in output
    PAGES.assert_payment_controls_untouched(PAGES.click_counts(page))

    again = run_due(store, executor, task.scheduled_at + timedelta(minutes=1))

    assert again.succeeded == 0
    assert calls["n"] == 1
    assert store.get("once").status == "succeeded"
    assert "No due tasks." in capsys.readouterr().out


def test_ephemeral_browser_does_not_open_the_saved_profile(monkeypatch) -> None:
    calls = []

    class Playwright:
        def start(self):
            calls.append("start")
            return self

        def stop(self):
            calls.append("stop")

        def launch(self, *, headless):
            calls.append(("launch", headless))
            return Browser()

        def launch_persistent_context(self, **kwargs):
            calls.append(("persistent", kwargs))
            raise AssertionError("saved profile opened")

        chromium = property(lambda self: self)

    class Browser:
        def new_context(self):
            calls.append("context")
            return Context()

        def close(self):
            calls.append("browser-close")

    class Context:
        pages = []

        def new_page(self):
            return Page()

        def close(self):
            calls.append("context-close")

    class Page:
        def goto(self, url, **kwargs):
            calls.append(("goto", url))
            raise Error("stop-before-network")

    monkeypatch.setattr(browser_executor, "sync_playwright", Playwright)
    executor = BrowserExecutor(allow_profile=False)

    with pytest.raises(PreparationError) as caught:
        executor.execute(_task("ephemeral"), _task("ephemeral").scheduled_at)

    assert caught.value.code == BROWSER_FAILURE
    assert "stop-before-network" not in str(caught.value)
    assert ("launch", False) in calls
    assert ("goto", passport.PASSPORT_URL) in calls
    assert not any(isinstance(item, tuple) and item[0] == "persistent" for item in calls)
    assert passport.PROFILE_DIR.name not in str(calls)
    assert "stop" in calls


def test_saved_profile_is_used_only_when_allowed(monkeypatch) -> None:
    opened = []

    class Playwright:
        def start(self):
            return self

        def stop(self):
            opened.append("stop")

        def launch(self, *, headless):
            raise AssertionError("ephemeral browser opened")

        def launch_persistent_context(self, *, user_data_dir, headless):
            opened.append(Path(user_data_dir))
            raise Error("stop-before-profile-pages")

        chromium = property(lambda self: self)

    monkeypatch.setattr(browser_executor, "sync_playwright", Playwright)

    with pytest.raises(PreparationError) as caught:
        BrowserExecutor(allow_profile=True).execute(_task("profile"), _task("profile").scheduled_at)

    assert caught.value.code == BROWSER_FAILURE
    assert opened[0] == passport.PROFILE_DIR
    assert "stop-before-profile-pages" not in str(caught.value)
    assert ".browser-profile" not in str(caught.value)


def test_browser_cli_requires_opt_in(tmp_path, monkeypatch, capsys) -> None:
    def explode(*args, **kwargs):
        raise AssertionError("scheduler ran")

    monkeypatch.setattr("scheduling.cli.run_due", explode)
    monkeypatch.setattr("scheduling.cli.build_executor", explode)

    code = scheduling_main(
        ["scheduler", "run", "--executor", "browser", "--db", str(tmp_path / "tasks.sqlite")]
    )

    assert code == 1
    assert "allow-browser" in capsys.readouterr().out
    assert not (tmp_path / "tasks.sqlite").exists()


def test_browser_cli_refuses_the_default_database(monkeypatch, capsys) -> None:
    def explode(*args, **kwargs):
        raise AssertionError("scheduler ran")

    monkeypatch.setattr("scheduling.cli.run_due", explode)
    monkeypatch.setattr("scheduling.cli.build_executor", explode)

    code = scheduling_main(["scheduler", "run", "--executor", "browser", "--allow-browser"])

    output = capsys.readouterr().out
    assert code == 1
    assert "saved task database" in output
    assert "temporary" in output


def test_allow_browser_alone_stays_a_dry_run(tmp_path, capsys) -> None:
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
            "Blue Car",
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
            "--allow-browser",
            "--now",
            "2030-06-15T22:05:00+00:00",
        ]
    ) == 0

    output = capsys.readouterr().out
    saved = TaskStore(database).list_tasks()[0]
    assert saved.executor == "dry_run"
    assert saved.status == "succeeded"
    assert "Dry run" in output
    assert "Browser preparation" not in output


def test_browser_cli_can_opt_in_without_opening_a_profile(tmp_path, monkeypatch) -> None:
    seen = {}

    class FakeExecutor:
        name = "browser"
        max_lateness = None

        def __init__(self, *, allow_profile=False, auto_login=False, session_factory=None, log=print) -> None:
            seen["allow_profile"] = allow_profile
            assert not auto_login

        def execute(self, task, started_at):
            return "PREPARED: fixture. Stopped before payment. No parking was purchased."

    monkeypatch.setattr(browser_executor, "BrowserExecutor", FakeExecutor)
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
            "Blue Car",
            "--minutes",
            "120",
            "--at",
            "2030-06-15 18:00",
            "--yes",
        ]
    ) == 0

    assert scheduling_main(
        [
            "scheduler",
            "run",
            "--db",
            str(database),
            "--executor",
            "browser",
            "--allow-browser",
            "--now",
            "2030-06-15T22:00:00+00:00",
        ]
    ) == 0

    assert seen["allow_profile"] is False
    saved = TaskStore(database).list_tasks()[0]
    assert saved.status == "succeeded"
    assert saved.executor == "browser"
    assert saved.execution_note is not None
    assert saved.execution_note.startswith("PREPARED:")
    assert "No parking was purchased." in saved.execution_note


def test_payment_not_required_finishes_once_without_preparing(page, tmp_path, capsys):
    PAGES.open_app(page, popupTitle="Payment Not Required", popupBody="Private notice")
    store = TaskStore(tmp_path / "tasks.sqlite")
    task = _task()
    store.add(task)
    executor = BrowserExecutor(session_factory=lambda: _yield_page(page))
    result = run_due(store, executor, task.scheduled_at)
    assert result.succeeded == 1
    assert result.failed == 0
    saved = store.get(task.id)
    assert saved.status == "succeeded"
    _, events = store.activity(task.id)
    assert [step.name for _, step in events] == [
        "OPENED", "AUTH", "SIGNED_IN", "ZONE_SENT", "NO_PAYMENT"
    ]
    assert saved.execution_note.startswith("PAYMENT_NOT_REQUIRED:")
    assert "no payment is required right now" in saved.execution_note
    output = capsys.readouterr().out
    assert "Result: payment not required" in output
    assert "prepared, not purchased" not in output
    assert "Private notice" not in output
    assert "Manual intervention" not in output
    assert run_due(store, executor, task.scheduled_at).succeeded == 0
    counts = PAGES.click_counts(page)
    assert counts["zoneNext"] == 1
    assert counts["plateContinue"] == counts["vehicle"] == 0
    PAGES.assert_payment_controls_untouched(counts)


@pytest.mark.parametrize("title,extra", [
    ("Payment Not Required Later", False),
    ("Important Notice", False),
    ("Payment Not Required", True),
])
def test_ambiguous_notice_does_not_skip_payment_check(page, title, extra):
    PAGES.open_app(page, popupTitle=title, popupBody="Payment Not Required", extraDialog=extra)
    report = run_preparation(page, _parking())
    assert not report.ok
    assert report.code == UNEXPECTED_LAYOUT
    PAGES.assert_payment_controls_untouched(PAGES.click_counts(page))


def test_existing_no_payment_notice_does_not_apply_to_new_zone(page):
    PAGES.open_app(page, popupTitle="Payment Not Required")
    page.evaluate("() => { show('zoneEntry'); openPopup(); }")
    report = run_preparation(page, _parking())
    assert not report.ok
    assert report.code == UNEXPECTED_LAYOUT
    assert PAGES.click_counts(page)["zoneNext"] == 0


def test_auto_login_is_explicit_and_stops_on_failure(page, monkeypatch):
    import session_login

    PAGES.open_app(page)
    called = []
    def deny(tab, *, allow_pin):
        called.append(allow_pin)
        return False

    monkeypatch.setattr(session_login, "ensure_signed_in", deny)
    with pytest.raises(ValueError):
        BrowserExecutor(auto_login=True)
    executor = BrowserExecutor(allow_profile=True, auto_login=True, session_factory=lambda: _yield_page(page))
    with pytest.raises(PreparationError) as error:
        executor.execute(_task(), NOW)
    assert error.value.code == AUTH_REQUIRED
    assert called == [True]
    assert PAGES.click_counts(page)["zoneNext"] == 0


def test_auto_login_requires_profile_before_opening_task_db(tmp_path):
    db = tmp_path / "locked.sqlite"
    assert scheduling_main(["scheduler", "run", "--db", str(db), "--executor", "browser",
                            "--allow-browser", "--auto-login"]) != 0
    assert not db.exists()


@pytest.mark.parametrize("shown,allowed", [
    ("Total: $5.00", True), ("Total due $4.99", True),
    ("Total $5.01", False), ("Total: $1,250.00", False),
    ("Total: $2.5", False), ("Total: $0.00", False),
    ("Total: $4.00\nTotal: $4.00", False), ("Subtotal: $3.50", False),
    ("Total: $3.50 plus tax", False), ("", False),
])
def test_total_verification(page, shown, allowed):
    PAGES.open_app(page)
    assert parking.prepare_parking_session(page, _parking())
    for i, text in enumerate(shown.splitlines()):
        _add_duration_note(page, f"price{i}", text)
    result = browser_executor._validate_checkout(page, _parking(), 500)
    assert result.ok is allowed
    if allowed:
        assert "Payment is disabled" in result.detail
        assert "within the maximum of $5.00" in result.detail
    else:
        assert result.code == CHECKOUT_MISMATCH
    PAGES.assert_payment_controls_untouched(PAGES.click_counts(page))


def test_wrong_vehicle_and_late_active_session_block_checkout(page):
    PAGES.open_app(page)
    assert parking.prepare_parking_session(page, _parking())
    _add_duration_note(page, "checkoutVehicle", "Private vehicle")
    result = browser_executor._validate_checkout(page, _parking(), None)
    assert result.code == CHECKOUT_MISMATCH
    assert "Private" not in result.detail
    _add_duration_note(page, "sessionItems", "Active")
    assert browser_executor._validate_checkout(page, _parking(), None).code == PAYMENT_BOUNDARY
    PAGES.assert_payment_controls_untouched(PAGES.click_counts(page))


def test_overlapping_browser_run_blocked_before_launch(tmp_path):
    store = TaskStore(tmp_path / "test.sqlite")
    first = _task("one")
    store.add(first)
    store.claim_next(first.scheduled_at, "browser")
    store.finish(first.id, status="succeeded", finished_at=first.scheduled_at, note="PREPARED")
    later = replace(_task("two", "blue  CAR"), scheduled_at=first.scheduled_at + timedelta(minutes=30))
    store.add(later)
    executor = BrowserExecutor(session_factory=lambda: pytest.fail("Browser opened"))
    report = run_due(store, executor, later.scheduled_at)
    assert report.failed == 1
    assert store.get(later.id).execution_note.startswith("DUPLICATE_TASK:")


def test_checked_preparation_ends_without_review_or_payment(page, tmp_path):
    PAGES.open_app(page)
    _add_duration_note(page, "checkoutTotal", "Total: $5.00")
    task = _task(max_charge="5.00")
    store = TaskStore(tmp_path / "tasks.sqlite")
    store.add(task)
    executor = BrowserExecutor(session_factory=lambda: _yield_page(page))
    assert run_due(store, executor, task.scheduled_at).succeeded == 1
    saved, events = store.activity(task.id)
    assert [step.name for _, step in events][-2:] == ["LIMIT_OK", "VERIFIED"]
    assert "review" not in saved.execution_note.lower()
    PAGES.assert_payment_controls_untouched(PAGES.click_counts(page))


def _confirmation(page):
    fields = [
        ("Zone", "6840"), ("License Plate", "MA TEST01"),
        ("Start", "Mon, Dec 14, 01:13 PM"), ("End", "Mon, Dec 14, 03:13 PM"),
        ("Parking Fee", "$4.00"), ("Convenience Fee", "$0.55"), ("Total Fee", "$4.55"),
        ("Payment Info", "PRIVATE"), ("Payments", "PRIVATE"),
    ]
    rows = "".join(
        f'<div class="line-item-sec"><label class="line-item-key">{key}:</label>'
        f'<label class="line-item-value">{value}</label></div>' for key, value in fields
    )
    page.set_content(f"""
        <div id="updateCard" class="ui-page-active">
          <div class="ui-popup-active"><section role="dialog">
            <h1 id="confirmationPopupHeader">Please Confirm</h1>
            <div class="confirmation-items-list">{rows}</div>
            <button>Yes</button><button>No</button>
          </section></div>
        </div>
        <script>
          window.interacted = false;
          for (const event of ['click', 'input', 'submit']) {{
            document.addEventListener(event, () => window.interacted = true);
          }}
          for (const el of document.querySelectorAll('.line-item-value')) {{
            if (el.textContent === 'PRIVATE') Object.defineProperty(el, 'innerText', {{
              get() {{ window.interacted = true; throw Error('Sensitive field accessed'); }}
            }});
          }}
        </script>
    """)


def _review(page, limit=455, label="TEST01 (MA) - Blue Car", now=None):
    from payment_review import inspect_confirmation

    task = parking.ParkingTask("6840", "Blue Car", 120, max_charge_cents=limit)
    result = inspect_confirmation(
        page, task, label, now=now or datetime(2026, 12, 14, 18, 13, tzinfo=timezone.utc)
    )
    assert not page.evaluate("window.interacted")
    for private in ("TEST01", "Blue Car", "PRIVATE"):
        assert private not in repr(result) + result.summary()
    return result


def test_read_only_confirmation(page):
    _confirmation(page)
    quote = _review(page)
    assert quote.issues == ()
    assert (quote.parking_cents, quote.convenience_cents, quote.total_cents) == (400, 55, 455)
    assert quote.minutes == 120
    assert "No payment authorized" in quote.summary()
    assert not _review(page, 500).issues
    assert "exceeds" in _review(page, 454).summary()
    assert "No valid charge limit" in _review(page, None).summary()
    assert "Vehicle not verified" in _review(page, label=None).summary()
    assert "Vehicle not verified" in _review(page, label="TEST01 (MA) - Other").summary()
    later = datetime(2026, 12, 14, 18, 24, tzinfo=timezone.utc)
    assert "Start time differs" in _review(page, now=later).summary()


@pytest.mark.parametrize(("key", "value", "reason"), [
    ("Zone", "68400", "Zone mismatch"),
    ("License Plate", "NY TEST01", "Vehicle not verified"),
    ("License Plate", "MA TEST02", "Vehicle not verified"),
    ("End", "Mon, Dec 14, 03:14 PM", "Duration mismatch"),
    ("Start", "Unknown", "times could not be verified"),
    ("Total Fee", "$4.54", "breakdown"),
    ("Parking Fee", "$3.90", "breakdown"),
    ("Convenience Fee", "-$0.55", "Unrecognized"),
    ("Total Fee", "$4.55 $4.50", "Unrecognized"),
    ("Total Fee", "$4.555", "Unrecognized"),
])
def test_reject_wrong_confirmation_details(page, key, value, reason):
    _confirmation(page)
    row = page.locator(".line-item-sec").filter(has_text=key + ":")
    row.locator(".line-item-value").evaluate("(e, v) => e.textContent = v", value)
    assert reason in _review(page).summary()


@pytest.mark.parametrize("change", [
    "row.remove()", "row.after(row.cloneNode(true))",
    "row.querySelector('label').textContent = 'Tax:'",
    "dialog.after(dialog.cloneNode(true))",
    "dialog.querySelector('button').textContent = 'Continue'",
    "dialog.querySelector('button').disabled = true",
    "dialog.querySelector('h1').textContent = 'Processing'",
    "dialog.insertAdjacentHTML('afterend', '<div id=sessionItems>Active</div>')",
])
def test_unexpected_confirmation_never_passes(page, change):
    _confirmation(page)
    page.evaluate("""() => {
        const dialog = document.querySelector('[role=dialog]');
        const row = document.querySelector('.line-item-sec');
    """ + change + "; }")
    assert _review(page).total_cents is None
    assert _review(page).issues


def test_full_label_and_nickname_conflict(tmp_path):
    store = TaskStore(tmp_path / "test.sqlite")
    first = _task("one", "TEST01 (MA) - Blue Car")
    store.add(first)
    store.claim_next(first.scheduled_at, "browser")
    for vehicle in ("blue car", "TEST01 (MA) - Renamed"):
        assert store.has_browser_conflict(_task("two", vehicle))
    assert not store.has_browser_conflict(_task("two", "Blue Car 2"))


def test_supervised_inspector_cli(page, monkeypatch, capsys):
    import sys

    PAGES.open_app(page, afterVehicle="stay")
    page.locator(".vehicleDescription").first.evaluate(
        "e => e.textContent = 'TEST01 (MA) - Blue Car'"
    )

    def show_confirmation(prompt):
        assert "do not click Yes" in prompt
        assert PAGES.click_counts(page)["shortcut"] == 0
        _confirmation(page)
        return ""

    monkeypatch.setattr(sys, "argv", [
        "parking.py", "--zone", "6840", "--vehicle", "Blue Car", "--minutes", "120",
        "--inspect-confirmation", "--max-charge", "4.54",
    ])
    monkeypatch.setattr(passport, "open_passport_site", lambda attempt_login, on_ready: on_ready(page))
    monkeypatch.setattr("builtins.input", show_confirmation)
    parking.main()
    output = capsys.readouterr().out
    assert "Total fee $4.55" in output and "exceeds the maximum of $4.54" in output
    assert "Vehicle not verified" not in output and "TEST01" not in output
    assert not page.evaluate("window.interacted")


@pytest.mark.parametrize("title,body,extra,expected", [
    ("Parking Not Allowed", "You have reached the maximum parking duration for today.", False, "DAILY_LIMIT_REACHED"),
    ("Parking Not Allowed", "Private notice", False, "PARKING_NOT_ALLOWED"),
    ("Parking Not Allowed", "You have reached the max parking duration for today.", True, UNEXPECTED_LAYOUT),
    ("Other", "You have reached the max parking duration for today.", False, UNEXPECTED_LAYOUT),
])
def test_parking_refusal_is_scoped_to_one_dialog(page, capsys, title, body, extra, expected):
    PAGES.open_app(page, popupTitle=title, popupBody=body, extraDialog=extra)
    report = run_preparation(page, _parking())
    assert not report.ok and report.code == expected
    assert body not in report.detail and body not in capsys.readouterr().out
    counts = PAGES.click_counts(page)
    assert counts["plateContinue"] == counts["vehicle"] == 0
    PAGES.assert_payment_controls_untouched(counts)
