"""Render portfolio images using a temporary database and synthetic tasks only."""

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

from dashboard.server import Dashboard
from scheduling.executor import DryRunExecutor
from scheduling.model import plan_task
from scheduling.runner import run_due
from scheduling.payment_history import PaymentHistory, history_path

OUTPUT = Path(__file__).resolve().parents[1] / "docs" / "images"
DEMO_NOW = datetime(2030, 6, 12, 10, 30, tzinfo=ZoneInfo("America/New_York"))


def seed(store):
    """Seed a disposable demo store with fictional receipts and scheduled tasks."""
    examples = [
        ("4102", "City Hatchback", 60, "2030-06-08 09:00", ""),
        ("7210", "Blue Sedan", 90, "2030-06-10 14:00", ""),
        ("5360", "City Hatchback", 60, "2030-06-11 13:00", ""),
        ("7210", "Blue Sedan", 120, "2030-06-12 08:00", ""),
        ("4102", "City Hatchback", 60, "2030-06-13 09:00", "01234"),
        ("7210", "Blue Sedan", 120, "2030-06-15 08:00", "5"),
        ("5360", "City Hatchback", 30, "2030-06-17 15:00", ""),
    ]
    for index, (zone, vehicle, minutes, when, days) in enumerate(examples):
        task = plan_task(
            zone_number=zone, vehicle=vehicle, duration_minutes=minutes, when=when,
            repeat_days=days, max_charge="8.00", now=DEMO_NOW - timedelta(days=6),
        )
        if index in (0, 2):
            task = replace(task, payment_approval="demo-only")
            store.add(task)
            store.claim_next(task.scheduled_at, "auto_pay")
            PaymentHistory(history_path(store.path)).add_confirmed(
                task, reference=f"demo-{index}", paid_at=task.scheduled_at,
                parking=200, convenience=55, total=255,
            )
            store.finish(task.id, status="succeeded", finished_at=task.scheduled_at, note="PAID: Demo receipt.")
            continue
        store.add(task)
        if index == 1:
            store.cancel(task.id)
        elif task.scheduled_at < DEMO_NOW:
            run_due(store, DryRunExecutor(), task.scheduled_at + timedelta(seconds=3))


def capture(server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": 1280, "height": 980}, device_scale_factor=1.5, locale="en-US"
        )
        page.goto("http://" + server.address)
        page.wait_for_selector(".row")
        page.wait_for_selector("#powerOpen:enabled")
        page.fill("#vehicle", "Blue Sedan")
        page.fill("#maxCharge", "8.00")
        page.get_by_role("button", name="Upcoming").click()
        page.screenshot(path=OUTPUT / "dashboard.png", full_page=True)
        page.get_by_role("button", name="History").click()
        page.locator(".row").first.click()
        page.wait_for_selector("#timeline .success")
        page.locator("#detail").screenshot(path=OUTPUT / "activity.png")
        page.goto("http://" + server.address + "/analytics.html")
        page.wait_for_selector("#transactions tr")
        page.select_option("#range", "7")
        page.screenshot(path=OUTPUT / "analytics.png", full_page=True)
        browser.close()


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as directory, Dashboard(Path(directory) / "demo.sqlite", 0, enable_payments=True) as server:
        seed(server.store)
        server.power.battery = dict(source="AC Power", percent=86)
        server.power.next_battery = float("inf")
        server.worker = Mock()
        server.worker.is_alive.return_value = True
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch("dashboard.server.datetime") as clock:
                clock.now.return_value = DEMO_NOW
                capture(server)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
