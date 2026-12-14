"""Exercise the local dashboard without touching saved tasks or Passport."""

from datetime import datetime, timedelta
from threading import Thread
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import sync_playwright, expect

from dashboard.server import Dashboard


@pytest.fixture
def dashboard(tmp_path):
    with Dashboard(tmp_path / "demo.sqlite", port=0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def test_dashboard(dashboard):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        tab = browser.new_page(viewport={"width": 1360, "height": 850})
        url = "http://" + dashboard.address
        errors = []
        tab.on("pageerror", lambda exc: errors.append(str(exc)))
        tab.goto(url)
        expect(tab.locator("#tasks")).to_contain_text("No tasks")
        expect(tab.locator("#totalCount")).to_have_text("0")
        expect(tab.locator("#successRate")).to_have_text("—")
        expect(tab).to_have_title("Parking Scheduler")
        expect(tab.locator(".brand")).to_contain_text("Parking Scheduler")
        expect(tab.locator(".tagline")).to_have_text("Automated Parking Scheduling and Payment Agent")
        assert tab.request.post(url + "/api/tasks", headers={"Origin":"https://example.invalid"}, data={}).status == 403
        assert tab.request.get(url + "/.env").status == 404
        tab.fill("#vehicle", "Blue Car")
        tab.fill("#date", (datetime.now(ZoneInfo("America/New_York")) + timedelta(days=1)).strftime("%Y-%m-%d"))
        tab.get_by_role("button", name="Custom").click()
        tab.fill("#minutes","75")
        tab.click("#save")
        expect(tab.locator(".row")).to_contain_text("75 min")
        expect(tab.locator("#upcomingCount")).to_have_text("1")
        tab.reload()
        tab.click(".row")
        tab.click("#cancel")
        tab.click("#cancel")
        expect(tab.locator(".row")).to_contain_text("Canceled")
        expect(tab.locator("#upcomingCount")).to_have_text("0")
        expect(tab.locator("#totalCount")).to_have_text("1")
        expect(tab.locator("#successRate")).to_have_text("—")
        tab.get_by_role("button", name="Upcoming").click()
        expect(tab.locator("#tasks")).to_contain_text("No tasks")
        tab.get_by_text("History").click()
        tab.click(".row")
        tab.click("#reuse")
        assert tab.input_value("#vehicle") == "Blue Car"
        assert dashboard.store.list_tasks()[0].status == "canceled"
        for width in [1360, 850, 390, 320]:
            tab.set_viewport_size({"width":width, "height":800})
            assert tab.evaluate("document.documentElement.scrollWidth") <= width
        assert not errors
        browser.close()


def test_repeat_form(dashboard):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        tab = browser.new_page(viewport={"width":390, "height":850})
        tab.set_default_timeout(4000)
        tab.goto("http://" + dashboard.address)
        expect(tab.locator("#tasks")).to_contain_text("No tasks")
        tab.fill("#vehicle", "Blue Car")
        tab.fill("#date", "2030-03-04")
        tab.select_option("#repeat", "saturday")
        expect(tab.locator("#preview")).to_contain_text("Mar 9")
        tab.click("#save")
        expect(tab.locator(".row")).to_contain_text("Every Saturday")
        tab.click(".row")
        tab.click("#cancel")
        tab.click("#cancel")
        expect(tab.locator(".day")).to_contain_text("16")
        tab.click(".row")
        tab.click("#stop")
        tab.click("#stop")
        expect(tab.locator("#tasks")).to_contain_text("No tasks")
        tab.select_option("#repeat", "custom")
        tab.click("#save")
        expect(tab.locator("#error")).to_contain_text("at least one day")
        tab.click('[data-day="1"]')
        tab.click('[data-day="3"]')
        tab.click("#save")
        expect(tab.locator(".row")).to_contain_text("Tue, Thu")
        assert tab.evaluate("document.documentElement.scrollWidth") <= 390
        tab.reload()
        expect(tab.locator("#repeat")).to_have_value("never")
        assert dashboard.store.list_tasks("pending")[0].repeat_days == "13"
        browser.close()


def test_statistics_use_all_tasks_and_only_finished_dry_runs_for_rate(dashboard):
    from scheduling.model import plan_task

    store = dashboard.store
    now = datetime(2028, 1, 1, tzinfo=ZoneInfo("UTC"))
    for index, (mode, status) in enumerate([
        ("dry_run", "succeeded"), ("dry_run", "succeeded"), ("dry_run", "failed"),
        ("browser", "succeeded"), ("browser", "failed"), ("dry_run", "running"),
        (None, "canceled"), (None, "pending")
    ], start=1):
        task = plan_task(zone_number="6840", vehicle="Example", duration_minutes=60,
                         when=f"2030-03-0{index} 08:00", now=now)
        store.add(task)
        if mode:
            store.claim_next(task.scheduled_at, mode)
            if status != "running":
                store.finish(task.id, status=status, finished_at=task.scheduled_at, note="Example")
        elif status == "canceled":
            store.cancel(task.id)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        tab = browser.new_page()
        tab.goto("http://" + dashboard.address)
        stats = tab.locator(".metric strong")
        expect(stats).to_have_text(["8", "3", "66.7%", "1"])
        tab.get_by_role("button", name="History").click()
        expect(stats).to_have_text(["8", "3", "66.7%", "1"])
        running, = store.list_tasks("running")
        store.finish(running.id, status="succeeded", finished_at=running.started_at, note="Done")
        tab.click("#refresh")
        expect(stats).to_have_text(["8", "4", "75%", "1"])
        browser.close()


def test_activity_updates_in_open_dialog(dashboard):
    from scheduling.executor import DryRunExecutor
    from scheduling.model import plan_task
    from scheduling.runner import run_due

    task = plan_task(zone_number="6840", vehicle="Private123", duration_minutes=60,
                     when="2030-06-01 08:00", now=datetime(2029, 1, 1, tzinfo=ZoneInfo("UTC")))
    dashboard.store.add(task)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        tab = browser.new_page()
        tab.goto("http://" + dashboard.address)
        tab.click(".row")
        expect(tab.locator("#timeline li")).to_have_count(1)
        run_due(dashboard.store, DryRunExecutor(), task.scheduled_at)
        expect(tab.locator("#timeline li span")).to_have_text([
            "Task created", "Scheduler picked up task",
            "Simulated task without opening Passport", "Dry run completed",
        ], timeout=8000)
        expect(tab.locator("#timeline")).not_to_contain_text("Private123")
        expect(tab.locator("#timeline time").last).to_contain_text("08:00:00 EDT")
        assert tab.request.get("http://" + dashboard.address + "/api/activity/missing").status == 404
        browser.close()


def test_charge_limit_and_duplicate_guard(dashboard):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        tab = browser.new_page()
        tab.set_default_timeout(5000)
        tab.goto("http://" + dashboard.address)
        expect(tab.locator("#tasks")).to_contain_text("No tasks")
        tab.fill("#vehicle", "Blue Car")
        tab.fill("#date", "2030-06-01")
        tab.click("summary")
        tab.fill("#maxCharge", "1.234")
        tab.click("#save")
        expect(tab.locator("#error")).to_contain_text("two decimal places")
        tab.fill("#maxCharge", "12.50")
        tab.select_option("#repeat", "daily")
        tab.click("#save")
        tab.click(".row")
        expect(tab.locator("#detail dl")).to_contain_text("$12.50")
        expect(tab.locator("#safetyText")).to_contain_text("Simulation only")
        tab.click("#reuse")
        assert tab.input_value("#maxCharge") == "12.50"
        tab.fill("#vehicle", " blue  CAR ")
        tab.click("#save")
        expect(tab.locator("#error")).to_contain_text("already has a task")
        task, = dashboard.store.list_tasks()
        dashboard.store.cancel(task.id)
        following, = dashboard.store.list_tasks("pending")
        assert following.max_charge_cents == 1250
        browser.close()


def test_legacy_activity_stays_readable_without_review_controls(dashboard):
    from scheduling.activity import Step
    from scheduling.model import plan_task

    store = dashboard.store
    task = plan_task(zone_number="6840", vehicle="Example", duration_minutes=120,
                     when="2030-06-01 08:00", now=datetime(2029, 1, 1, tzinfo=ZoneInfo("UTC")),
                     max_charge="5.00")
    store.add(task)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        tab = browser.new_page()
        url = "http://" + dashboard.address
        def request():
            return tab.request.post(url+"/api/review", headers={"Origin":url}, data={"id":task.id})
        assert request().status == 404
        store.claim_next(task.scheduled_at, "browser")
        for step in (Step.ZONE_OK, Step.VEHICLE, Step.DURATION, Step.LIMIT_OK, Step.VERIFIED, Step.REVIEW, Step.REVIEWED):
            store.record_step(task.id, task.scheduled_at, step)
        finished = store.finish(task.id, status="succeeded", finished_at=task.scheduled_at,
                                note="PREPARED: Displayed total: $4.50. Manual review required. Payment is disabled.")
        tab.goto(url)
        tab.click(".row")
        expect(tab.locator("#note")).not_to_contain_text("Manual review required")
        expect(tab.locator("#timeline")).to_contain_text("No payment authorized")
        expect(tab.locator("#review")).to_have_count(0)
        assert request().status == 404
        assert store.get(task.id) == finished
        assert store.activity(task.id)[1][-1][1] == Step.REVIEWED
        browser.close()

def test_dashboard_command_routes_without_starting_server(monkeypatch):
    from main import main

    calls = []

    def launch():
        calls.append("dashboard")
        return 0

    monkeypatch.setattr("dashboard.server.main", launch)
    assert main(["dashboard"]) == 0
    assert calls == ["dashboard"]
