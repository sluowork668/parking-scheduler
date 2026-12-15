"""Read a complete Parker History report without entering checkout."""

import csv
import io
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from threading import Lock
from time import monotonic

import passport
import session_login
from browser_executor import BrowserExecutor
from scheduling.analytics import EASTERN, import_history, parse_csv
from scheduling.model import SchedulingError

FIELDS = ["Tran Number", "Date", "Zone", "Name", "Entry Time", "Duration",
          "Parking Fee", "Convenience Fee:", "Discounted Fee", "Total Fee"]
BUSY = Lock()


def report(page):
    deadline = monotonic() + 90

    def trusted():
        if page.evaluate("location.origin") != passport.PASSPORT_URL or monotonic() > deadline:
            raise ValueError

    trusted()
    page.set_default_timeout(10000)
    page.locator(".ui-page-active .sidemenu_toggle_button:visible").click()
    page.get_by_text("Parker History", exact=True).filter(visible=True).click()
    panel = page.locator("#parkerHistory.ui-page-active")
    panel.wait_for()
    trusted()
    panel.locator("#getReport:visible").wait_for()
    page.wait_for_function("() => !document.querySelector('.ui-page-active.in, .ui-page-active.out') && !window.jQuery?.active", timeout=10000)
    panel.locator("#reportType").select_option(label="Date Range")
    start = min(t.strip() for t in panel.locator("#reportYear option").all_text_contents() if re.fullmatch(r"20\d\d", t.strip()))
    today = datetime.now(EASTERN).strftime("%m/%d/%Y")
    for field, value in [("#reportFrom", "01/01/" + start), ("#reportTo", today)]:
        panel.locator(field).evaluate("""(e,v) => {
            e.value = v;
            e.dispatchEvent(new Event('change', {bubbles:true}));
        }""", value)
    panel.locator("#reportPageSize").select_option(label="40")
    panel.locator("#results").evaluate("t => {for(const r of t.rows) r.dataset.previous = 'true'}")
    panel.locator("#getReport").click()
    panel.locator("#results tr:not([data-previous]) td").first.wait_for()
    if panel.locator("#reportFrom").input_value() != "01/01/" + start or panel.locator("#reportTo").input_value() != today:
        raise ValueError
    return pages(panel, trusted)


def pages(panel, trusted):
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(FIELDS)
    seen = set()
    count = None
    for number in range(1, 101):
        label = panel.locator("#totalParkerHistoryPagesLabel")
        label.filter(has_text=re.compile(rf"^\s*Page {number}/\d+\s*$")).wait_for()
        trusted()
        last = int(label.inner_text().split("/")[-1])
        if not number <= last <= 100 or count not in (None, last):
            raise ValueError
        count = last
        rows = panel.locator("#results").evaluate("""(table, fields) => {
            const headers = Array.from(table.rows[0].cells, c => c.textContent.trim());
            const indices = fields.map(key => headers.indexOf(key));
            if (indices.includes(-1) || new Set(headers).size !== headers.length) return [];
            return Array.from(table.rows).slice(1).map(row =>
                indices.map(i => row.cells[i].innerText.trim()));
        }""", FIELDS)
        if not 1 <= len(rows) <= 40 or (number < last and len(rows) != 40):
            raise ValueError
        for row in rows:
            if row[0] in seen:
                raise ValueError
            seen.add(row[0])
            writer.writerow(row)
        if number == last:
            return stream.getvalue()
        panel.locator("#reportNext").click()
    raise ValueError


def fetch():
    with BrowserExecutor(allow_profile=True, auto_login=True)._open_session() as page:
        if not session_login.ensure_signed_in(page, allow_pin=True):
            raise SchedulingError("Passport sign-in failed. Check the session on this Mac.")
        return report(page)


def last_sync(path):
    if path.exists():
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='passport_sync'").fetchone():
                row = db.execute("SELECT stamp FROM passport_sync WHERE id=1").fetchone()
                return row[0] if row else None


def sync(server):
    if not BUSY.acquire(False):
        raise SchedulingError("Another Passport sync is in progress.")
    try:
        now = datetime.now(timezone.utc)
        if server.history.unresolved() or any(
            t.status == "running" or (t.status == "pending" and
            t.scheduled_at <= now + timedelta(minutes=5)) for t in server.store.list_tasks()
        ):
            raise SchedulingError("Resolve pending payments or wait for upcoming tasks before syncing.")
        try:
            text = fetch()
        except SchedulingError:
            raise
        except Exception:
            raise SchedulingError("Could not verify the full Passport report. No history imported.") from None
        parsed, duplicates = parse_csv(text)
        if duplicates or not parsed:
            raise SchedulingError("Unexpected report pagination. No history imported.")
        return import_history(server.history.path, text, commit=True, synced_at=datetime.now(EASTERN).isoformat())
    finally:
        BUSY.release()
