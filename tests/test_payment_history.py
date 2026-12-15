"""Payment history uses only temporary databases and fictional records."""

from dataclasses import replace
import sqlite3
from threading import Thread

import pytest
from playwright.sync_api import expect, sync_playwright

from dashboard.server import Dashboard
from scheduling.payment_history import PaymentHistory, history_path
from scheduling.payment_simulation import AttemptLog, Outcome, simulate_attempt
from tools.payment_demo import demo_task, DemoCheckout, NOW


def receipt(history, task, **changes):
    fields = dict(reference="private-reference", paid_at=NOW, parking=400, convenience=55, total=455)
    return history.add_confirmed(task, **(fields | changes))


def test_receipts_once_and_only_once(tmp_path):
    file = tmp_path / "history.sqlite"
    history = PaymentHistory(file)
    assert history.read() == dict(paidCents=0, payments=[], simulations=[])
    assert not file.exists()
    task = demo_task()
    assert receipt(history, task)
    assert not receipt(PaymentHistory(file), task)
    for change in [dict(reference="different"), dict(total=456), dict(parking=401, total=456),
                   dict(reference=""), dict(parking=400.0), dict(paid_at=NOW.replace(tzinfo=None))]:
        with pytest.raises(ValueError):
            receipt(history, task, **change)
    with pytest.raises(ValueError):
        receipt(history, replace(task, id="other"))
    assert receipt(history, replace(task, id="other"), reference="another")
    data = PaymentHistory(file).read()
    assert data["paidCents"] == 910
    assert len(data["payments"]) == 2 and not data["simulations"]
    assert all(v not in str(data) for v in ("private-reference", task.id, task.vehicle))


def test_simulations_separate_from_spending(tmp_path):
    file = tmp_path / "attempts.sqlite"
    log = AttemptLog(file)
    task = demo_task()
    for outcome in [Outcome.UNKNOWN, Outcome.SUCCESS, Outcome.DECLINED, Outcome.FAILED, Outcome.BLOCKED]:
        current = replace(task, id=outcome.value)
        assert log.reserve(current, outcome.value, 455, 400, 55)
        if outcome != Outcome.UNKNOWN:
            log.finish(current.id, outcome)
        assert not log.reserve(current, outcome.value, 455, 400, 55)
    data = PaymentHistory(file).read()
    assert not data["payments"] and data["paidCents"] == 0
    assert len(data["simulations"]) == 5
    assert {r["outcome"] for r in data["simulations"]} == {
        "unknown", "success", "declined", "failed", "blocked"
    }
    receipt(PaymentHistory(file), task)
    assert PaymentHistory(file).read()["paidCents"] == 455


def test_dashboard_payment_history(tmp_path):
    database = tmp_path / "tasks.sqlite"
    with Dashboard(database, port=0) as server, sync_playwright() as pw:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = "http://" + server.address
            browser = pw.chromium.launch()
            tab = browser.new_page()
            tab.set_default_timeout(4500)
            tab.goto(url)
            expect(tab.locator("#paidTotal")).to_have_text("$0.00")
            expect(tab.locator("#paymentRows")).to_contain_text("No confirmed payments")
            assert not history_path(database).exists()
            task = demo_task()
            log = AttemptLog(history_path(database))
            checkout = DemoCheckout(browser, "disconnect")
            try:
                assert simulate_attempt(checkout, task, log, NOW) == Outcome.UNKNOWN
            finally:
                checkout.close()
            tab.click("#refresh")
            expect(tab.locator("#simulationCount")).to_have_text("1")
            tab.click('[data-view="simulations"]')
            tab.click(".payment-entry summary")
            rows = tab.locator("#paymentRows")
            for text in ["Zone 4102", "Connection lost", "Unknown", "$4.00", "$0.55", "$4.55", "120 min",
                         "Automatic retry is blocked", "$5.00"]:
                expect(rows).to_contain_text(text)
            expect(tab.locator("#paidTotal")).to_have_text("$0.00")
            for width in [1360, 850, 390, 320]:
                tab.set_viewport_size({"width":width,"height":900})
                assert tab.evaluate("document.documentElement.scrollWidth") <= width
            receipt(server.history, replace(task, id="receipt-only"))
            tab.reload()
            expect(tab.locator("#paidTotal")).to_have_text("$4.55")
            expect(rows).to_contain_text("Paid")
            expect(rows).not_to_contain_text("Unknown")
            expect(tab.locator("#totalCount")).to_have_text("0")
            api = url + "/api/payment-history"
            response = tab.request.get(api)
            assert response.status == 200
            for private in ["DEMO01", "Demo Car", "synthetic-car-1", "private-reference", task.id]:
                assert private not in response.text()
            assert tab.request.post(api, headers={"Origin":url}, data={}).status == 404
            assert not database.exists()
            server.history.path.write_bytes(b"invalid file")
            tab.click("#refresh")
            expect(tab.locator("#paidTotal")).to_have_text("—")
            expect(rows).to_contain_text("unavailable")
            expect(tab.locator("#tasks")).to_contain_text("No tasks")
            browser.close()
        finally:
            server.shutdown()
            thread.join()


def test_receipt_countdown(tmp_path):
    with Dashboard(tmp_path / "tasks.sqlite", port=0) as server, sync_playwright() as pw:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = pw.chromium.launch()
        try:
            tab = browser.new_page(viewport={"width": 360, "height": 800})
            tab.clock.install()
            tab.goto("http://" + server.address)
            expect(tab.locator("#activeStatus")).to_contain_text("No active stay")
            tab.evaluate("""() => {
              const r = {zone:'4102', minutes:15, cents:105, recordedAt:'2026-01-01T04:55:24Z', outcome:'paid'};
              paymentData = {payments:[r,{...r, imported:true},{...r, outcome:'blocked'}]};
              serverState.checkedAt='2026-01-01T05:09:56Z';
              updateSpending();
            }""")
            expect(tab.locator(".stay")).to_have_count(1)
            expect(tab.locator(".stay")).to_contain_text("Zone 4102 · $1.05")
            expect(tab.locator(".stay")).to_contain_text("Jan 1")
            expect(tab.locator(".ending")).to_be_visible()
            tab.clock.fast_forward(5500)
            expect(tab.locator(".stay")).to_have_count(0)
            tab.evaluate("paymentData=null;updateSpending()")
            expect(tab.locator("#activeStatus")).to_contain_text("unavailable")
        finally:
            browser.close()
            server.shutdown()
            thread.join()
