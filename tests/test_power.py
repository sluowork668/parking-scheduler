"""Use disposable task stores and fake assertions. Never submit a parking payment."""

from dataclasses import replace
from datetime import datetime, timezone
from threading import Thread

import pytest
from playwright.sync_api import expect, sync_playwright

from dashboard.power import PowerManager, parse_battery
from dashboard.server import Dashboard
from scheduling.model import SchedulingError, plan_task
from scheduling.store import TaskStore


class Assertion:
    stopped = False

    def poll(self):
        return 0 if self.stopped else None

    def terminate(self):
        self.stopped = True

    def wait(self, timeout=None):
        assert self.stopped


def task(when="2030-03-01 09:00", repeat_days=""):
    planned = plan_task(zone_number="4102", vehicle="Demo", duration_minutes=15,
                        when=when, repeat_days=repeat_days, now=datetime(2029, 1, 1, tzinfo=timezone.utc))
    return replace(planned, keep_awake=True)


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr("dashboard.power.battery_status", lambda: dict(percent=66, source="Battery Power"))
    now = [1]
    power = PowerManager(TaskStore(tmp_path / "tasks.sqlite"), launch=Assertion, clock=lambda: now[0])
    power.tick()
    yield power, now
    power.close()


def test_battery():
    assert parse_battery("Now drawing from 'AC Power'\n -InternalBattery-0 (id=123) 69%; discharging;") == dict(source="AC Power", percent=69)
    assert parse_battery("Now drawing from 'Battery Power'\n -InternalBattery-0 9%;") == dict(source="Battery Power", percent=9)
    assert parse_battery("unavailable") == dict(source=None, percent=None)


def test_manual_timer_and_overlap(manager):
    power, now = manager
    with pytest.raises(SchedulingError):
        power.set_manual("next")
    for value in ("0", "-1", "abc", "1.5", "1000000"):
        with pytest.raises(SchedulingError):
            power.set_manual("custom", value)
    power.set_manual("custom", "20")
    child = power.process
    one, two = task(), task("2030-03-02 09:00")
    power.schedule(one)
    power.schedule(two)
    now[0] += 1201
    power.tick()
    assert power.snapshot()["mode"] is None
    assert power.snapshot()["automatic"] == 2
    power.store.cancel(one.id)
    power.tick(force=True)
    assert not child.stopped and power.process is child
    power.set_manual("manual")
    power.set_manual("off")
    assert not child.stopped
    power.store.cancel(two.id)
    power.tick(force=True)
    assert child.stopped and not power.snapshot()["active"]


def test_next_follows_original_task_until_finished(manager):
    power, now = manager
    one = replace(task(), keep_awake=False)
    power.schedule(one)
    power.set_manual("next")
    child = power.process
    assert power.snapshot()["target"] == one.id
    power.store.claim_next(one.scheduled_at, "dry_run")
    power.tick(force=True)
    assert not child.stopped
    power.store.finish(one.id, status="failed", finished_at=one.scheduled_at, note="Example")
    now[0] += 3
    power.tick()
    assert child.stopped and not power.snapshot()["mode"]


def test_restore_first_occurrence_only(manager):
    power, _ = manager
    first = task(repeat_days="0123456")
    power.schedule(first)
    child = power.process
    power.close()
    assert child.stopped
    restored = PowerManager(power.store, launch=Assertion)
    restored.tick()
    assert restored.snapshot()["active"]
    restored.process.terminate()
    restored.tick(force=True)
    assert restored.snapshot()["active"]
    power.store.claim_next(first.scheduled_at, "dry_run")
    following, = power.store.list_tasks("pending")
    assert not following.keep_awake
    power.store.finish(first.id, status="succeeded", finished_at=first.scheduled_at, note="Example")
    restored.tick(force=True)
    assert not restored.snapshot()["active"]
    restored.close()


def test_failure_before_save(manager):
    power, _ = manager
    power.launch = lambda: (_ for _ in ()).throw(OSError())
    with pytest.raises(SchedulingError):
        power.schedule(task())
    assert not power.store.list_tasks()


def test_power_controls(tmp_path, monkeypatch):
    monkeypatch.setattr("dashboard.power.battery_status", lambda: dict(percent=15, source="Battery Power"))
    monkeypatch.setattr("scheduling.notifications.notify_low_battery", lambda pct: None)
    with Dashboard(tmp_path / "tasks.sqlite", port=0) as server, sync_playwright() as pw:
        server.power.launch = Assertion
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            page.set_default_timeout(4000)
            url = "http://" + server.address
            page.goto(url)
            expect(page.locator("#powerWarning")).to_contain_text("Low battery")
            expect(page.locator("#batteryText")).to_contain_text("15%")
            page.click("#powerOpen")
            expect(page.locator("#powerMode option")).to_have_count(3)
            page.select_option("#powerMode", "next")
            expect(page.locator("#powerStart")).to_be_disabled()
            page.select_option("#powerMode", "custom")
            page.fill("#powerHours", "0")
            page.fill("#powerMinutes", "7")
            page.click("#powerStart")
            expect(page.locator("#powerState")).to_have_text("On")
            page.reload()
            expect(page.locator("#powerSummary")).to_contain_text("7m left")
            page.click("#powerOpen")
            page.select_option("#powerMode", "manual")
            page.click("#powerStart")
            expect(page.locator("#powerDialog")).not_to_be_visible()
            page.fill("#vehicle", "Example")
            page.fill("#date", "2030-05-01")
            page.check("#keepAwake")
            page.click("#save")
            expect(page.locator("#powerSummary")).to_contain_text("Automatic for 1 task")
            expect(page.locator("#keepAwake")).not_to_be_checked()
            page.click("#powerOpen")
            page.click("#powerStop")
            expect(page.locator("#powerState")).to_have_text("On")
            page.click(".row")
            page.click("#cancel")
            page.click("#cancel")
            expect(page.locator("#powerState")).to_have_text("Off")
            assert page.request.post(url+"/api/power", headers={"Origin":"https://example.invalid"},
                                     data={"mode":"manual"}).status == 403
            for width in [1280, 1024, 390, 320]:
                page.set_viewport_size({"width": width, "height": 840})
                assert page.evaluate("document.documentElement.scrollWidth") <= width
        finally:
            browser.close()
            server.shutdown()
            thread.join()


def test_custom_expiration_without_tab_and_changed_target(manager):
    power, now = manager
    power.set_manual("custom", "1")
    child = power.process
    now[0] += 61
    power.tick()
    assert child.stopped and not power.snapshot()["active"]
    future = replace(task(), keep_awake=False)
    power.schedule(future)
    with pytest.raises(SchedulingError):
        power.set_manual("next", expected="outdated")
    assert not power.snapshot()["active"]
    power.set_manual("next", expected=future.id)
    power.store.cancel(future.id)
    power.tick(force=True)
    assert not power.snapshot()["active"]


def test_battery_thresholds(manager, monkeypatch):
    from threading import Event

    power, _ = manager
    calls = []
    alerted = Event()

    def notify(pct):
        calls.append(pct)
        alerted.set()

    monkeypatch.setattr("scheduling.notifications.notify_low_battery", notify)
    power.set_manual("manual")
    power.battery = dict(percent=20, source="Battery Power")
    power.tick(force=True)
    assert alerted.wait(1)
    alerted.clear()
    power.tick(force=True)
    power.battery["percent"] = 10
    power.tick(force=True)
    assert alerted.wait(1)
    assert calls == [20, 10]
