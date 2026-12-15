"""No live pages, accounts, profiles, credentials or payment services."""

import sqlite3
import sys
from datetime import timedelta
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from parking import ParkingTask
from scheduling.payment_history import PaymentHistory
from tools import pay_once
from tools.payment_demo import NOW, _fixture

ORIGIN = "https://checkout.invalid"
ANSWER = "PAY $4.55 ZONE 4102"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def session(browser, tmp_path, monkeypatch):
    context = browser.new_context(offline=True, service_workers="block")
    html = _fixture().replace('class="ui-page-active"', 'id="updateCard" class="ui-page-active"')
    context.route("**/*", lambda route: route.fulfill(status=200, content_type="text/html", body=html))
    page = context.new_page()
    page.clock.set_fixed_time(NOW)
    page.goto(ORIGIN)
    page.evaluate("""() => {
        window.clicks = 0;
        document.querySelector("#demo-submit").onclick = () => window.clicks++;
    }""")
    monkeypatch.setattr(pay_once.passport, "PASSPORT_URL", ORIGIN)
    monkeypatch.setattr(pay_once, "_now", lambda: NOW)
    from payment_receipt import confirm_submission
    monkeypatch.setattr(pay_once, "confirm_submission", lambda *args: confirm_submission(*args, timeout=300))
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda prompt: ANSWER)
    task = ParkingTask("4102", "Demo Car", 120, max_charge_cents=500)
    task.selected_label = "DEMO01 (MA) - Demo Car"
    yield page, task, PaymentHistory(tmp_path / "history.sqlite")
    context.close()


@pytest.mark.parametrize("screen", ["updateCard", "creditCards"])
def test_single_submission_and_restart(session, screen):
    page, task, history = session
    page.locator("#updateCard").evaluate("(el, name) => el.id = name", screen)
    assert pay_once.supervised_submit(*session) == "unknown"
    assert page.evaluate("window.clicks") == 1
    data = history.read()
    assert data["paidCents"] == 0 and data["payments"][0]["outcome"] == "unknown"
    assert "DEMO01" not in str(data)
    assert pay_once.supervised_submit(page, task, PaymentHistory(history.path)) == "conflict"
    assert page.evaluate("window.clicks") == 1


@pytest.mark.parametrize("answer", ["", "Yes", "PAY $4.54 ZONE 4102", "PAY $4.55 ZONE 4103"])
def test_exact_authorization_required(session, monkeypatch, answer):
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    assert pay_once.supervised_submit(*session) == "canceled"
    assert not session[2].path.exists()
    assert session[0].evaluate("window.clicks") == 0


@pytest.mark.parametrize("mutation", [
    "document.querySelector('#updateCard').id = 'creditCards'",
    "document.querySelectorAll('.line-item-value')[6].textContent = '$4.56'",
    "document.querySelector('#demo-submit').disabled = true",
    "document.querySelector('#demo-submit').replaceWith(document.createElement('button'))",
    "document.querySelector('[role=dialog]').setAttribute('data-change','1')",
    "location.hash = 'other'",
    "document.body.insertAdjacentHTML('beforeend','<div id=sessionItems>Active</div>')",
])
def test_replaced_or_changed_dialog(session, monkeypatch, mutation):
    page, _, history = session

    def approve(prompt):
        page.evaluate(mutation)
        return ANSWER

    monkeypatch.setattr("builtins.input", approve)
    assert pay_once.supervised_submit(*session) == "changed"
    assert page.evaluate("window.clicks") == 0
    assert history.read()["payments"][0]["outcome"] == "blocked"


@pytest.mark.parametrize("reason", ["scope", "cap", "plate", "expiry", "clock", "storage", "tty"])
def test_closed_on_preflight_failure(session, monkeypatch, reason):
    page, task, history = session
    if reason == "scope":
        monkeypatch.setattr(pay_once.passport, "PASSPORT_URL", ORIGIN + ".other.invalid")
    elif reason == "cap":
        task.max_charge_cents = 454
    elif reason == "plate":
        task.selected_label = "OTHER (MA) - Demo Car"
    elif reason == "expiry":
        ticks = iter([NOW, NOW + timedelta(minutes=1)])
        monkeypatch.setattr(pay_once, "_now", lambda: next(ticks))
    elif reason == "clock":
        page.clock.set_fixed_time(NOW + timedelta(minutes=1))
    elif reason == "tty":
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
    else:
        def fail(*args):
            raise sqlite3.OperationalError("No write")
        monkeypatch.setattr(history, "reserve_live", fail)
    assert pay_once.supervised_submit(*session) in {"blocked", "expired", "changed"}
    assert page.evaluate("window.clicks") == 0


def test_no_replay_after_lost_reply(session, monkeypatch):
    page, task, history = session
    original = history.reserve_live

    def interrupt(*args):
        saved = original(*args)
        page.close()
        return saved

    monkeypatch.setattr(history, "reserve_live", interrupt)
    assert pay_once.supervised_submit(*session) == "unknown"
    assert history.read()["payments"][0]["outcome"] == "unknown"


def test_reconcile_and_block_overlap(session, monkeypatch):
    from tools.reconcile_payment import reconcile

    page, task, history = session
    assert pay_once.supervised_submit(*session) == "unknown"
    pending = history.unresolved()
    answers = iter(["RECEIPT", "5.00", "RECEIPT", "4.55", "REFERENCE-123"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    reconcile(history)
    assert history.read()["paidCents"] == 0
    reconcile(history)
    assert history.unresolved() is None
    data = history.read()
    assert len(data["payments"]) == 1 and data["paidCents"] == 455
    assert data["payments"][0]["outcome"] == "paid"
    assert "REFERENCE-123" not in str(data)
    with pytest.raises(ValueError):
        history.reconcile(pending["task_id"], total=0)
    monkeypatch.setattr("builtins.input", lambda prompt: ANSWER)
    assert pay_once.supervised_submit(*session) == "conflict"
    assert page.evaluate("window.clicks") == 1


def test_no_charge_needs_explicit_confirmation(session, monkeypatch):
    from tools.reconcile_payment import reconcile

    page, task, history = session
    assert pay_once.supervised_submit(*session) == "unknown"
    answers = iter(["NO CHARGE", "", "NO CHARGE", "VERIFIED DECLINED"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    reconcile(history)
    assert history.unresolved()
    reconcile(history)
    assert history.unresolved() is None
    assert history.read()["payments"][0]["outcome"] == "not_charged"
    assert history.read()["paidCents"] == 0
    assert page.evaluate("window.clicks") == 1


def test_cli_keeps_history_local_and_requires_review(session, tmp_path, monkeypatch):
    page, task, _ = session
    monkeypatch.setattr(pay_once, "DEFAULT_DATABASE", tmp_path / "offline.sqlite")
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(pay_once.passport, "open_passport_site", lambda attempt_login, on_ready: on_ready(page))
    monkeypatch.setattr(pay_once.parking, "_page_id", lambda page: "lengthOfStay")

    def prepare(page, current, maximum):
        current.selected_label = task.selected_label
        return SimpleNamespace(code=pay_once.PAYMENT_BOUNDARY)

    monkeypatch.setattr(pay_once, "run_preparation", prepare)
    answers = iter(["", "REVIEW", ANSWER])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    args = ["--zone", "4102", "--vehicle", "Demo Car", "--minutes", "120", "--max-charge", "5.00"]
    pay_once.main(args)
    assert page.evaluate("window.clicks") == 0
    pay_once.main(args)
    assert page.evaluate("window.clicks") == 1
    monkeypatch.setattr(pay_once.passport, "open_passport_site", lambda **_: pytest.fail("Opened browser"))
    pay_once.main(args)


def test_dashboard_unknown_is_only_a_quote(session, tmp_path):
    from dashboard.server import Dashboard
    from payment_review import Review
    from threading import Thread

    page, task, _ = session
    # Use the real dashboard server on loopback, without opening any remote URL.
    with Dashboard(tmp_path / "ui.sqlite", port=0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        context = page.context.browser.new_context()
        try:
            assert server.history.reserve_live("attempt", task, Review((), 400, 55, 455, 120), NOW)
            tab = context.new_page()
            url = "http://" + server.address
            tab.goto(url)
            tab.wait_for_selector(".payment-entry", timeout=3000)
            tab.click(".payment-entry summary")
            assert tab.inner_text("#paidTotal") == "$0.00"
            assert "Payment status unknown" in tab.inner_text("#paymentHint")
            assert "Quoted total" in tab.inner_text("#paymentRows")
            assert "attempt" not in tab.request.get(url + "/api/payment-history").text()
            server.history.reconcile("attempt", total=455, reference="OFFLINE-123")
            tab.reload()
            tab.wait_for_selector(".payment-entry .succeeded", timeout=3000)
            assert tab.inner_text("#paidTotal") == "$4.55"
            assert tab.locator(".payment-entry").count() == 1
            assert "OFFLINE-123" not in tab.request.get(url + "/api/payment-history").text()
        finally:
            context.close()
            server.shutdown()
            thread.join()
