"""Supervised one-time Passport checkout. Never invoked by scheduled tasks."""

import argparse
import re
import sqlite3
import sys
from datetime import datetime, timezone
from uuid import uuid4

from playwright.sync_api import Error

import parking
import passport
from browser_executor import PAYMENT_BOUNDARY, PREPARED, run_preparation
from payment_review import _SNAPSHOT, review_fields
from payment_receipt import confirm_submission
from scheduling.model import ValidationError, format_money, parse_charge_cents
from scheduling.payment_history import PaymentHistory, history_path
from scheduling.store import DEFAULT_DATABASE

# Pin the original dialog and button. A navigation destroys this handle. Changes
# to the dialog (including payment-method rows) invalidate it without extracting
# any card information. Do the last checks and dispatch in a single JS turn.
_PIN = """origin => {
    const snapshot = (""" + _SNAPSHOT + """);
    const validOrigin = () => window === window.top && location.origin === origin;
    if (!validOrigin()) return null;
    const fields = snapshot();
    if (!fields) return null;
    const visible = e => e.getClientRects().length && getComputedStyle(e).visibility === 'visible';
    const dialogs = () => [...document.querySelectorAll('[role=dialog]')].filter(visible);
    const dialog = dialogs()[0];
    const screen = dialog.closest('#updateCard.ui-page-active, #creditCards.ui-page-active');
    const screenId = screen?.id;
    if (!screen ||
        !dialog.querySelector('.confirmation-items-list')) return null;
    const yes = [...dialog.querySelectorAll('button')].find(
        e => visible(e) && e.innerText.trim() === 'Yes');
    if (!yes || yes.matches(':disabled, [aria-disabled=true]')) return null;
    const url = location.href;
    let changed = false;
    const observer = new MutationObserver(() => { changed = true; });
    observer.observe(dialog, {childList:true, subtree:true, attributes:true, characterData:true});
    return {
        fields,
        close() { observer.disconnect(); changed = true; },
        submit(minute) {
            const invalid = changed || observer.takeRecords().length;
            this.close();
            if (invalid || !validOrigin() || location.href !== url ||
                Math.floor(Date.now()/60000) !== minute || dialogs()[0] !== dialog ||
                dialog.closest('.ui-page-active') !== screen || screen.id !== screenId ||
                !yes.isConnected || !visible(yes) || !dialog.contains(yes) ||
                yes.matches(':disabled, [aria-disabled=true]') || yes.innerText.trim() !== 'Yes' ||
                JSON.stringify(snapshot()) !== JSON.stringify(fields)) return false;
            yes.click();
            return true;
        }
    };
}"""


def _now():
    return datetime.now(timezone.utc)


def supervised_submit(page, task, history):
    """Require an exact terminal authorization for the supervised entry point."""
    if not sys.stdin.isatty() or not task.selected_label or not task.max_charge_cents:
        return "blocked"
    return submit_checked(page, task, history, uuid4().hex)


def submit_checked(page, task, history, attempt_id, *, authorization=None):
    """One guarded submission, either interactive or for one approved occurrence."""
    from scheduling.activity import Step, record
    handle = None
    reserved = False
    try:
        handle = page.evaluate_handle(_PIN, passport.PASSPORT_URL)
        fields = handle.evaluate("pin => pin?.fields")
        instant = _now().replace(second=0, microsecond=0)
        quote = review_fields(fields, task, task.selected_label, now=instant)
        if quote.issues:
            print(" ".join(quote.issues))
            return "blocked"
        if authorization is None:
            total = format_money(quote.total_cents)
            print(f"REAL PAYMENT. Zone {task.zone_number}, {quote.minutes} minutes. "
                  f"Parking {format_money(quote.parking_cents)}, convenience "
                  f"{format_money(quote.convenience_cents)}, total {total}.")
            print("Verify the vehicle, payment method and local restrictions in Passport. "
                  "Do not click Yes yourself.")
            phrase = f"PAY {total} ZONE {task.zone_number}"
            if input(f'Type "{phrase}" to authorize this one charge, or Enter to cancel: ') != phrase:
                return "canceled"
        now = _now()
        if now.replace(second=0, microsecond=0) != instant:
            return "expired"
        if authorization is not None:
            if not authorization.valid_for(attempt_id, task, now):
                return "blocked"
            if parking._page_id(page) != "creditCards":
                return "blocked"
        if not history.reserve_live(attempt_id, task, quote, now):
            return "conflict"
        reserved = True
        record(Step.LIMIT_OK)
        record(Step.SUBMITTING)
        try:
            sent = handle.evaluate("(pin, minute) => pin.submit(minute)", int(instant.timestamp()) // 60)
        except Error:
            # Navigation may have interrupted the browser response after dispatch.
            # Only inspect the session. Never call submit again.
            return confirm_submission(page, task, quote, instant, history, attempt_id)
        if sent is False:
            history.mark_unsubmitted(attempt_id)
            return "changed"
        return confirm_submission(page, task, quote, instant, history, attempt_id)
    except (EOFError, KeyboardInterrupt, Error, OSError, sqlite3.Error):
        return "unknown" if reserved else "blocked"
    finally:
        if handle is not None:
            try:
                handle.evaluate("pin => pin?.close()")
                handle.dispose()
            except Error:
                pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zone", required=True)
    parser.add_argument("--vehicle", required=True)
    parser.add_argument("--minutes", required=True, type=int)
    parser.add_argument("--max-charge", required=True)
    args = parser.parse_args(argv)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("A local interactive terminal is required.")
    if not re.fullmatch("[0-9]+", args.zone) or not args.vehicle.strip() or args.minutes <= 0:
        parser.error("Check zone, vehicle and duration.")
    try:
        limit = parse_charge_cents(args.max_charge)
    except ValidationError as exc:
        parser.error(str(exc))
    task = parking.ParkingTask(args.zone, args.vehicle, args.minutes, max_charge_cents=limit)
    history = PaymentHistory(history_path(DEFAULT_DATABASE))

    try:
        if history.unresolved():
            print("Unresolved payment. Check Passport before starting another attempt.")
            return
    except (ValueError, OSError, sqlite3.Error):
        print("Payment history unavailable. No browser opened.")
        return

    def prepare(page):
        # The duration picker may have no price. Enforce the cap at confirmation.
        result = run_preparation(page, task, None)
        if not task.selected_label or not (
            (result.code == PAYMENT_BOUNDARY and parking._page_id(page) == "lengthOfStay")
            or (result.code == PREPARED and parking._page_id(page) == "durationPickerPage")
        ):
            print("Stopped before checkout.", result.detail)
            return
        try:
            answer = input("If you reach Please Confirm, leave it open and type REVIEW here. "
                           "Do not click Yes. Enter alone cancels: ")
        except (EOFError, KeyboardInterrupt):
            return
        if answer != "REVIEW":
            return
        result = supervised_submit(page, task, history)
        if result == "paid":
            print("Active session and receipt verified. Payment recorded.")
        elif result == "unknown":
            print("Payment status unknown. Check the Passport session and receipt. Do not retry.")
        elif result == "conflict":
            print("Blocked by an unresolved attempt or overlapping receipt. Check Passport.")
        else:
            print(f"Stopped before submission ({result}).")

    passport.open_passport_site(attempt_login=True, on_ready=prepare)


if __name__ == "__main__":
    main()
