"""One-time dashboard authorizations and a dedicated local payment worker."""

import hashlib
import json
import re
import sqlite3
import subprocess
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

from scheduling.activity import Step, record
from scheduling.executor import ParkingDenied, PaymentBlocked
from scheduling.model import RUNNING, SchedulingError, format_money
from scheduling.payment_history import PaymentHistory, history_path

MAX_DELAY = timedelta(minutes=2)
_DIALOG = """
on run argv
    activate
    set answer to display dialog (item 1 of argv) with title "Parking Scheduler — Real payment" buttons {"Cancel", "Authorize once"} default button "Cancel" cancel button "Cancel" giving up after 60
    if gave up of answer then return "Cancel"
    return button returned of answer
end run
"""


def _binding(task):
    # Detect edits to any authorized term. The local database is trusted.
    terms = ["v1", task.id, task.zone_number, task.vehicle, task.duration_minutes,
             task.scheduled_at.isoformat(), task.timezone, task.max_charge_cents]
    return hashlib.sha256(json.dumps(terms).encode()).hexdigest()


def validate_terms(task):
    if task.repeat_days or task.series_id or not task.max_charge_cents:
        raise SchedulingError("Auto Pay requires a one-time task and a positive maximum charge.")
    if not task.vehicle.isprintable():
        raise SchedulingError("Check the vehicle label.")


def approve_once(task):
    validate_terms(task)
    message = (
        f"Zone {task.zone_number} · {task.vehicle}\n"
        f"{task.local_time():%b %d, %Y at %I:%M %p %Z} · {task.duration_minutes} minutes\n"
        f"Maximum including fees: {format_money(task.max_charge_cents)} USD\n\n"
        "Authorize one real parking payment using the only saved Passport card at execution. "
        "Confirm the vehicle and posted restrictions. There will be no second prompt."
    )
    try:
        result = subprocess.run(["/usr/bin/osascript", "-e", _DIALOG, message],
                                capture_output=True, text=True, timeout=70)
    except (OSError, subprocess.TimeoutExpired):
        raise SchedulingError("Auto Pay authorization unavailable. Nothing scheduled.") from None
    if result.returncode or result.stdout.strip() != "Authorize once":
        raise SchedulingError("Auto Pay canceled. Nothing scheduled.")
    if task.scheduled_at <= datetime.now(timezone.utc):
        raise SchedulingError("Start time has passed. Nothing scheduled.")
    return replace(task, payment_approval=_binding(task))


@dataclass(frozen=True)
class Authorization:
    saved: object

    def valid_for(self, attempt_id, task, now):
        saved = self.saved
        return (
            saved.id == attempt_id and saved.payment_approval == _binding(saved)
            and saved.status == RUNNING and saved.executor == "auto_pay"
            and not saved.repeat_days and not saved.series_id
            and timedelta(0) <= now - saved.scheduled_at <= MAX_DELAY
            and (saved.max_charge_cents or 0) > 0
            and (task.zone_number, task.vehicle, task.duration_minutes, task.max_charge_cents)
            == (saved.zone_number, saved.vehicle, saved.duration_minutes, saved.max_charge_cents)
        )


def _require(condition):
    if not condition:
        raise PaymentBlocked()


def _checkout(page, task):
    """Follow only the observed custom-duration path with one saved card."""
    import parking
    import passport
    from browser_executor import _validate_checkout

    def check(screen):
        _require(page.evaluate("location.origin") == passport.PASSPORT_URL)
        _require(parking._page_id(page) == screen and parking._visible_dialogs(page) == [])
        _require(not parking._session_text(page))

    if parking._page_id(page) == "lengthOfStay":
        check("lengthOfStay")
        _require(parking._page_confirms_zone(page, task.zone_number))
        choice = page.locator("#lengthOfStay.ui-page-active .shortcutButton:visible").filter(
            has_text=re.compile(r"^\s*Choose Stay\s*$"))
        _require(choice.count() == 1)
        choice.click(timeout=3000)
        page.wait_for_selector("#durationPickerPage.ui-page-active #minPlus", timeout=6000)
        check("durationPickerPage")
        _require(parking._set_duration(page, task.duration_minutes))
        record(Step.DURATION)
    check("durationPickerPage")
    _require(_validate_checkout(page, task, None).ok)
    next_button = page.locator("#durationPickerPage.ui-page-active #pickerNext")
    _require(next_button.inner_text(timeout=2000).strip() == "Next")
    next_button.click(timeout=3000)
    cards = page.locator("#creditCards.ui-page-active button.cardItem:visible")
    cards.first.wait_for(timeout=7000)
    check("creditCards")
    _require(cards.count() == 1)
    cards.click(timeout=3000)
    page.wait_for_selector("#creditCards.ui-page-active #confirmationPopupHeader:visible", timeout=8000)


class AutoPayExecutor:
    name = "auto_pay"
    max_lateness = MAX_DELAY

    def __init__(self, store):
        self.store = store
        self.history = PaymentHistory(history_path(store.path))

    def execute(self, saved, started_at):
        import passport
        import session_login
        from browser_executor import BrowserExecutor, _parking_task
        import parking
        from tools.pay_once import submit_checked

        auth = Authorization(saved)
        task = _parking_task(saved)
        task.max_charge_cents = saved.max_charge_cents
        _require(auth.valid_for(saved.id, task, datetime.now(timezone.utc)))
        _require(self.history.unresolved() is None)
        record(Step.AUTHORIZED)
        possible_charge = False
        try:
            with BrowserExecutor(allow_profile=True, auto_login=True)._open_session() as page:
                record(Step.OPENED)
                _require(page.evaluate("location.origin") == passport.PASSPORT_URL)
                _require(session_login.ensure_signed_in(page, allow_pin=True))
                record(Step.SIGNED_IN)
                outcome = parking.prepare_with_result(page, task)
                if outcome.restriction:
                    raise ParkingDenied(outcome.restriction)
                if outcome is parking.PreparationOutcome.PAYMENT_NOT_REQUIRED:
                    record(Step.NO_PAYMENT)
                    return "PAYMENT_NOT_REQUIRED: No payment required now. No session started."
                _require(outcome is parking.PreparationOutcome.DURATION_SCREEN and task.selected_label)
                _checkout(page, task)
                _require(self.store.get(saved.id) == saved)
                possible_charge = True
                result = submit_checked(page, task, self.history, saved.id, authorization=auth)
                if result == "paid":
                    record(Step.RECEIPT)
                    return "PAID: Active session and payment receipt verified. See Payment History."
                if result == "unknown":
                    raise RuntimeError("Payment outcome unresolved.")
                possible_charge = False
                raise PaymentBlocked()
        except ParkingDenied:
            raise
        except Exception:
            if not possible_charge:
                raise PaymentBlocked() from None
            raise


def serve_payments(store, stop):
    """Only the production dashboard process runs the worker, using the real clock."""
    from scheduling.notifications import notify_task
    from scheduling.runner import run_due

    executor = AutoPayExecutor(store)
    sync_needed = True
    while not stop.is_set():
        try:
            now = datetime.now(timezone.utc)
            if sync_needed:
                store.sync_confirmed_payments(now)
                sync_needed = False
            if any(t.payment_approval and t.scheduled_at <= now for t in store.list_tasks("pending")):
                run_due(store, executor, now, notify=notify_task)
        except (OSError, sqlite3.Error, SchedulingError):
            print("Auto Pay worker unavailable. Check the task log.", flush=True)
        stop.wait(5)
