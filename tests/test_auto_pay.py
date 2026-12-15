"""Offline dashboard-to-receipt checks on an intercepted fictional origin."""

from contextlib import contextmanager
import os
from dataclasses import replace
from datetime import datetime, timedelta
from threading import Thread
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright, expect

import browser_executor
import parking
import passport
import payment_receipt
import session_login
from dashboard.server import Dashboard
from payment_review import Review
import auto_pay
from auto_pay import AutoPayExecutor, Authorization, approve_once
from scheduling.executor import DryRunExecutor
from scheduling.model import SchedulingError
from scheduling.notifications import notification_text
from scheduling.runner import run_due
from scheduling.store import TaskStore
from tools import pay_once
from tools.payment_demo import NOW, _fixture, demo_task

SITE = "https://test-checkout.invalid"


def receipt():
    fields = [
        ("Transaction Number", "123456789"), ("Zone", "Test Street (4102)"),
        ("License Plate", "MA DEMO01"), ("Start", "Wed, Jun 12, 10:30 AM"),
        ("End", "Wed, Jun 12, 12:30 PM"), ("Parking Fee", "$4.00"),
        ("Convenience Fee", "$0.55"), ("Total Fee", "$4.55"), ("Payment Info", "PRIVATE")
    ]
    rows = "".join(
        f'<div class="line-item-sec"><label class="line-item-key">{key}:</label>'
        f'<label class="line-item-value">{value}</label></div>' for key, value in fields
    )
    return f'<div class="ui-page-active" id="session"><h1>Active Session</h1><div id="sessionItems">{rows}</div></div>'


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=os.getenv("PARKING_LOCKED_DEMO") != "1")
        yield b
        b.close()


@pytest.fixture
def page(browser, monkeypatch):
    context = browser.new_context(offline=True, service_workers="block")
    context.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html", body="<body></body>"))
    p = context.new_page()
    p.clock.set_fixed_time(NOW)
    p.goto(SITE)
    monkeypatch.setattr(passport, "PASSPORT_URL", SITE)
    yield p
    context.close()


@pytest.mark.parametrize("before,after", [
    ("Active Session", "Expired"), ("123456789", ""), ("4102", "14102"),
    ("MA DEMO01", "NY DEMO01"), ("10:30", "10:31"), ("12:30", "12:29"),
    ("$4.00", "$4.01"), ("$0.55", "$0.54"), ("$4.55", "$4.56"),
    ("Transaction Number:", "Total Fee:"), ("sessionItems", "other"),
])
def test_bad_receipt(page, before, after):
    page.set_content(receipt().replace(before, after))
    task = parking.ParkingTask("4102", "Demo Car", 120, max_charge_cents=500)
    task.selected_label = "DEMO01 (MA) - Demo Car"
    assert payment_receipt.read_reference(page, task, Review((), 400, 55, 455, 120), NOW) is None


def authorize(task):
    return replace(task, payment_approval=auto_pay._binding(task))


def test_authorization_does_not_transfer(tmp_path):
    task = authorize(demo_task())
    store = TaskStore(tmp_path / "queue.sqlite")
    store.add(task)
    assert store.claim_next(NOW, "dry_run") is None
    assert store.claim_next(NOW, "browser") is None
    saved = store.claim_next(NOW, "auto_pay")
    request = parking.ParkingTask("4102", "Demo Car", 120, max_charge_cents=500)
    assert Authorization(saved).valid_for(saved.id, request, NOW)
    for change in (dict(id="other"), dict(max_charge_cents=501), dict(vehicle="Changed"),
                   dict(repeat_days="1"), dict(scheduled_at=NOW - timedelta(seconds=1))):
        assert not Authorization(replace(saved, **change)).valid_for(saved.id, request, NOW)
    assert not Authorization(saved).valid_for(saved.id, request, NOW+timedelta(minutes=3))
    run_due(store, DryRunExecutor(), NOW)
    recovered = store.get(task.id)
    assert recovered.execution_note.startswith("PAYMENT_UNKNOWN:")
    assert "unknown" in notification_text(recovered)[1]
    assert store.claim_next(NOW, "auto_pay") is None


def test_opt_in_required(monkeypatch):
    for task in [replace(demo_task(), repeat_days="6"), replace(demo_task(), max_charge_cents=None)]:
        with pytest.raises(SchedulingError):
            approve_once(task)
    monkeypatch.setattr(auto_pay.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1))
    with pytest.raises(SchedulingError):
        approve_once(demo_task())


def test_dashboard_auto_pay(tmp_path, browser, monkeypatch):
    with Dashboard(tmp_path / "tasks.sqlite", port=0, enable_payments=True) as server:
        server.worker = SimpleNamespace(is_alive=lambda: True)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        tab = browser.new_page()
        tab.set_default_timeout(4500)
        try:
            monkeypatch.setattr("dashboard.server.approve_once", authorize)
            tab.goto("http://" + server.address)
            expect(tab.locator("#paymentMode")).to_have_value("auto_pay")
            tab.select_option("#paymentMode", "dry_run")
            expect(tab.locator("#repeat")).to_be_enabled()
            tab.click("#refresh")
            expect(tab.locator("#paymentMode")).to_have_value("dry_run")
            tab.select_option("#paymentMode", "auto_pay")
            expect(tab.locator("#repeat")).to_be_disabled()
            expect(tab.locator("#save")).to_contain_text("Review Auto Pay")
            tab.fill("#vehicle", "Demo Car")
            tab.fill("#date", "2030-06-12")
            tab.fill("#maxCharge", "5.00")
            tab.click("#save")
            expect(tab.locator("#tasks")).to_contain_text("Auto Pay")
            expect(tab.locator("#paymentMode")).to_have_value("auto_pay")
            tab.click(".row")
            expect(tab.locator("#safetyText")).to_contain_text("One real payment")
            tab.click("#reuse")
            expect(tab.locator("#save")).to_contain_text("Schedule dry run")
            task, = server.store.list_tasks()
            assert task.payment_approval and server.store.cancel(task.id).status == "canceled"
        finally:
            tab.close()
            server.shutdown()
            thread.join()


def test_full_offline_flow(tmp_path, page, monkeypatch):
    _execute_flow(tmp_path, page, monkeypatch, "paid")


@pytest.mark.parametrize("scenario", ["cap", "extra_card", "wrong_receipt", "unavailable_duration", "daily", "denied"])
def test_unattended_safety(tmp_path, page, monkeypatch, scenario):
    _execute_flow(tmp_path, page, monkeypatch, scenario)


def _execute_flow(tmp_path, page, monkeypatch, scenario):
    from test_parking_preparation import APP_HTML

    page.set_content(APP_HTML)
    page.evaluate("""([confirmation, receipt, scenario]) => {
        window.flow.afterVehicle = 'stay';
        if (scenario === 'daily' || scenario === 'denied') {
            document.querySelector('.selectVehicle').addEventListener('click', () => {
                window.flow.popupTitle = 'Parking Not Allowed';
                window.flow.popupBody = scenario === 'daily'
                    ? 'You have reached the max parking duration for today. PRIVATE'
                    : 'Other restriction PRIVATE';
                openPopup();
            });
        }
        document.querySelector('.vehicleDescription').textContent = 'DEMO01 (MA) - Demo Car';
        const shortcut = document.querySelector('#shortcut');
        shortcut.textContent = 'Choose Stay';
        shortcut.onclick = () => show('durationPickerPage');
        document.querySelector('#pickerNext').onclick = () => {
            document.body.innerHTML = '<div class="ui-page-active" id="creditCards"><button class="cardItem">Saved card</button></div>';
            if (scenario === 'extra_card') {
                document.querySelector('.cardItem').after(document.querySelector('.cardItem').cloneNode(true));
            }
            document.querySelector('.cardItem').onclick = () => {
                document.body.innerHTML = confirmation;
                document.querySelector('#demo-submit').onclick = () => {
                    window.submitted = (window.submitted || 0) + 1;
                    document.body.innerHTML = scenario === 'wrong_receipt' ? receipt.replace('$4.55', '$4.56') : receipt;
                };
            };
        };
    }""", [_fixture().replace('class="ui-page-active"', 'id="creditCards" class="ui-page-active"'), receipt(), scenario])

    @contextmanager
    def fixture_session(self):
        yield page

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(auto_pay, "datetime", Clock)
    monkeypatch.setattr(pay_once, "_now", lambda: NOW)
    monkeypatch.setattr(browser_executor.BrowserExecutor, "_open_session", fixture_session)
    monkeypatch.setattr(session_login, "ensure_signed_in", lambda *a, **k: True)
    monkeypatch.setattr(passport, "check_login_status", lambda p: True)
    store = TaskStore(tmp_path / "queue.sqlite")
    base = demo_task()
    if scenario == "cap":
        base = replace(base, max_charge_cents=454)
    if scenario == "unavailable_duration":
        base = replace(base, duration_minutes=15)
        page.evaluate("document.querySelector('#minPlus').addEventListener('click', () => {pickerMinutes = 30; renderDuration()})")
    task = authorize(base)
    store.add(task)
    store.add(replace(demo_task(), vehicle="Unrelated"))
    executor = AutoPayExecutor(store)
    report = run_due(store, executor, NOW)
    if scenario != "paid":
        assert report.failed == 1
        assert executor.history.read()["paidCents"] == 0
        saved = store.get(task.id)
        if scenario in ("daily", "denied"):
            from scheduling.activity import timeline
            daily = scenario == "daily"
            assert saved.execution_note.startswith("DAILY_LIMIT_REACHED:" if daily else "PARKING_NOT_ALLOWED:")
            entries = timeline(*store.activity(task.id))
            assert [e["label"] for e in entries[-3:]] == [
                "Saved vehicle selected",
                "Daily parking limit reached" if daily else "Parking not allowed by Passport",
                "Auto Pay stopped. No payment submitted",
            ]
            message = notification_text(saved)[1]
            assert ("today's parking limit" if daily else "Parking not allowed") in message
            assert "PRIVATE" not in str((message, entries, saved.execution_note))
            assert page.locator("#popupContainer").is_visible()
        if scenario == "wrong_receipt":
            assert page.evaluate("window.submitted") == 1
            assert executor.history.unresolved()
            assert "unknown" in notification_text(saved)[1]
        else:
            assert page.evaluate("window.submitted || 0") == 0
            assert not executor.history.unresolved()
        assert run_due(store, executor, NOW).succeeded == 0
        return
    assert report.succeeded == 1
    assert store.get(task.id).execution_note.startswith("PAID:")
    assert executor.history.read()["paidCents"] == 455
    assert executor.history.unresolved() is None
    assert len(store.list_tasks("pending")) == 1
    assert run_due(store, executor, NOW).succeeded == 0
    assert page.evaluate("window.submitted") == 1
    assert "Payment confirmed" in notification_text(store.get(task.id))[1]


def test_dashboard_daily_limit(tmp_path, browser):
    from scheduling.activity import Step
    from scheduling.executor import ParkingDenied

    with Dashboard(tmp_path / "tasks.sqlite", port=0) as server:
        task = authorize(demo_task())
        server.store.add(task)
        server.store.claim_next(NOW, "auto_pay")
        reason = Step.DAILY_LIMIT_REACHED
        server.store.record_step(task.id, NOW, reason)
        server.store.finish(task.id, status="failed", finished_at=NOW, note=str(ParkingDenied(reason)))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        tab = browser.new_page()
        try:
            tab.goto("http://" + server.address)
            tab.click('[data-filter="history"]')
            expect(tab.locator(".badge.failed")).to_have_text("Daily limit reached")
            tab.click(".row")
            expect(tab.locator("#timeline")).to_contain_text("Daily parking limit reached")
            expect(tab.locator("#timeline")).to_contain_text("Auto Pay stopped. No payment submitted")
            expect(tab.locator("#safetyText")).to_contain_text("No payment submitted")
        finally:
            tab.close()
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("location,valid", [
    ("Test Street (east of Park) (4102)", True),
    ("Test Street (east of Park) (4103)", False),
    ("Test Street (4103) (4102)", False),
    ("Test Street (4102) (east of Park)", False),
    ("Test Street (east of Park (4102)", False),
])
def test_zone_suffix(page, location, valid):
    page.set_content(receipt().replace("Test Street (4102)", location))
    task = parking.ParkingTask("4102", "Demo Car", 120, max_charge_cents=500)
    task.selected_label = "DEMO01 (MA) - Demo Car"
    ref = payment_receipt.read_reference(page, task, Review((), 400, 55, 455, 120), NOW)
    assert ref == ("123456789" if valid else None)


def test_receipt_recheck_does_not_resubmit(tmp_path, page, monkeypatch):
    original = payment_receipt.read_reference
    reads = []

    def delayed(*args):
        reads.append(1)
        return original(*args) if len(reads) > 1 else None

    monkeypatch.setattr(payment_receipt, "read_reference", delayed)
    _execute_flow(tmp_path, page, monkeypatch, "paid")
    assert len(reads) == 2


def test_reconcile_repair_once(tmp_path, page, monkeypatch):
    from scheduling.activity import timeline
    _execute_flow(tmp_path, page, monkeypatch, "wrong_receipt")
    store = TaskStore(tmp_path / "queue.sqlite")
    history = AutoPayExecutor(store).history
    task_id = history.unresolved()["task_id"]
    later = NOW + timedelta(minutes=2)
    assert store.sync_confirmed_payments(later) == 0
    history.reconcile(task_id, total=455, reference="123456789")
    assert store.sync_confirmed_payments(later) == 1
    assert store.sync_confirmed_payments(later) == 0
    task, events = store.activity(task_id)
    assert task.status == "succeeded" and task.execution_note.startswith("PAID:")
    assert [e["label"] for e in timeline(task, events)[-2:]] == [
        "Initial receipt verification inconclusive", "Payment confirmed from the original receipt"
    ]
    assert history.read()["paidCents"] == 455
    assert page.evaluate("window.submitted") == 1
