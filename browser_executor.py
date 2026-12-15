"""Prepare one saved task in a browser, then stop before payment.

Only explicit auto_login permits restoring a session or using Keychain.
No payment controls are clicked. Unresolved login stops with AUTH_REQUIRED.
The saved browser profile requires allow_profile.

A run more than 15 minutes late is not executed. The scheduler reads
max_lateness from this executor and applies it before opening a browser.
There is no command-line override, so the launchd agent cannot widen it.
Change the window by editing MAX_BROWSER_LATENESS. Success covers preparation
and an explicit notice that no payment is needed. It does not mean parking was purchased.
"""

import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

from playwright.sync_api import Error, sync_playwright

import parking
import passport
from scheduling.activity import Step, record
from scheduling.executor import describe_timing, format_execution_log
from scheduling.model import SUCCEEDED, ScheduledTask, format_money

PREPARED = "PREPARED"
PAYMENT_NOT_REQUIRED = parking.PreparationOutcome.PAYMENT_NOT_REQUIRED.value
AUTH_REQUIRED = "AUTH_REQUIRED"
ZONE_NOT_FOUND = "ZONE_NOT_FOUND"
VEHICLE_NOT_FOUND = "VEHICLE_NOT_FOUND"
CHECKOUT_MISMATCH = "CHECKOUT_MISMATCH"
UNEXPECTED_LAYOUT = "UNEXPECTED_LAYOUT"
BROWSER_FAILURE = "BROWSER_FAILURE"
PAYMENT_BOUNDARY = "PAYMENT_BOUNDARY"

# Fifteen minutes covers a manual start that is a few minutes late.
# A longer delay, such as after sleep or shutdown, must not open Passport
# when the scheduled time has passed. The dry run does not use this limit.
# Edit this constant to change it. The runner reads BrowserExecutor.max_lateness.
MAX_BROWSER_LATENESS = timedelta(minutes=15)

_ZONE_SCREENS = {"zoneEntry", "zoneSelect", "zoneInfoPage"}
_FEE_AMOUNT = re.compile(r"(?<![A-Za-z0-9+.-])\$([0-9]{1,9}(?:\.[0-9]{2})?)(?![\w.,])")
_TOTAL_LABEL = re.compile(r"^(?:grand total|total(?: due| charge| amount| cost)?|amount due)\s*:?\s*", re.I)
_ZONE_MENTION = re.compile(r"\bzone\b[^0-9]{0,20}(\d+)", re.IGNORECASE)


class PreparationError(Exception):
    """The browser run stopped before a parking session was purchased."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(f"{code}: {detail}")


@dataclass(frozen=True)
class PreparationReport:
    """Result of preparing one page. ok covers PREPARED and PAYMENT_NOT_REQUIRED."""

    ok: bool
    code: str
    detail: str


class BrowserExecutor:
    """Open Passport, prepare one task, and stop before payment.

    session_factory is for tests. A real run opens a new browser window
    and only reads .browser-profile with allow_profile.
    """

    name = "browser"
    max_lateness = MAX_BROWSER_LATENESS

    def __init__(
        self, *, allow_profile: bool = False, auto_login: bool = False,
        session_factory=None, log=print,
    ) -> None:
        if auto_login and not allow_profile:
            raise ValueError("Auto-login requires the saved browser profile.")
        self.auto_login = auto_login
        self.allow_profile = allow_profile
        self._session_factory = session_factory
        self._log = log

    def execute(self, task: ScheduledTask, started_at: datetime) -> str:
        """Prepare the task and return the stored note. Raise when it cannot."""
        try:
            with self._open_session() as page:
                record(Step.OPENED)
                record(Step.AUTH)
                if self.auto_login:
                    import session_login

                    if not session_login.ensure_signed_in(page, allow_pin=True):
                        raise PreparationError(AUTH_REQUIRED, "Sign-in needs manual attention. No retry.")
                report = run_preparation(
                    page,
                    _parking_task(task),
                    task.max_charge_cents,
                )
        except PreparationError:
            raise
        except Exception:
            raise PreparationError(
                BROWSER_FAILURE,
                "The browser could not finish preparation.",
            ) from None
        if not report.ok:
            raise PreparationError(report.code, report.detail)
        note = f"{report.code}: {report.detail} {describe_timing(task, started_at)}"
        self._log(format_execution_log(task, started_at, SUCCEEDED, note))
        return note

    @contextmanager
    def _open_session(self):
        if self._session_factory is not None:
            with self._session_factory() as page:
                yield page
            return

        playwright = None
        browser = None
        context = None
        try:
            playwright = sync_playwright().start()
            if self.allow_profile:
                context = playwright.chromium.launch_persistent_context(
                    user_data_dir=str(passport.PROFILE_DIR),
                    headless=False,
                )
                page = context.pages[0] if context.pages else context.new_page()
            else:
                browser = playwright.chromium.launch(headless=False)
                context = browser.new_context()
                page = context.new_page()
            page.goto(passport.PASSPORT_URL, wait_until="domcontentloaded", timeout=30000)
            try:
                page.wait_for_selector("div.ui-page-active", timeout=15000)
            except Error:
                pass
            yield page
        finally:
            for closer in (context, browser):
                if closer is None:
                    continue
                try:
                    closer.close()
                except Exception:
                    pass
            if playwright is not None:
                try:
                    playwright.stop()
                except Exception:
                    pass


def run_preparation(page, task: parking.ParkingTask, max_charge_cents: int | None = None) -> PreparationReport:
    """Select the zone, vehicle, and duration on an open page.

    This does not type a password and does not click a payment control.
    """
    try:
        status = passport.check_login_status(page)
    except Exception:
        return _failed(BROWSER_FAILURE, "The browser could not finish preparation.")
    if status is False:
        return _failed(AUTH_REQUIRED, "Sign-in is required. No password was entered.")
    if status is not True:
        return _failed(UNEXPECTED_LAYOUT, "The page layout was not recognized.")
    try:
        record(Step.SIGNED_IN)
        outcome = parking.prepare_with_result(page, task)
    except Exception:
        return _failed(BROWSER_FAILURE, "The browser could not finish preparation.")
    if outcome is parking.PreparationOutcome.PAYMENT_NOT_REQUIRED:
        record(Step.NO_PAYMENT)
        return PreparationReport(True, PAYMENT_NOT_REQUIRED, parking.NO_PAYMENT_MESSAGE)
    if outcome.restriction:
        return _failed(outcome.value, outcome.restriction.value + ".")
    if outcome is not parking.PreparationOutcome.DURATION_SCREEN:
        return _classify_failure(page)
    return _validate_checkout(page, task, max_charge_cents)


def _parking_task(task: ScheduledTask) -> parking.ParkingTask:
    return parking.ParkingTask(
        zone_number=task.zone_number,
        vehicle=task.vehicle,
        duration_minutes=task.duration_minutes,
    )


def _failed(code: str, detail: str) -> PreparationReport:
    return PreparationReport(False, code, detail)


def _classify_failure(page) -> PreparationReport:
    """Map the screen left open by preparation to a stop code."""
    try:
        page_id = parking._page_id(page)
        dialogs = parking._visible_dialogs(page)
    except Exception:
        return _failed(BROWSER_FAILURE, "The browser could not finish preparation.")
    if page_id in parking.PAYMENT_PAGE_IDS or page_id == "session":
        return _failed(PAYMENT_BOUNDARY, "Stopped on a payment or active-session screen.")
    if dialogs is None or dialogs:
        return _failed(UNEXPECTED_LAYOUT, "A message is open, so preparation stopped.")
    if page_id == "vehicleManagement":
        return _failed(VEHICLE_NOT_FOUND, "The configured vehicle was not selected.")
    if page_id in _ZONE_SCREENS:
        return _failed(ZONE_NOT_FOUND, "The configured zone was not selected.")
    if page_id == "spaceEntry":
        return _failed(
            UNEXPECTED_LAYOUT,
            "This zone asks for a space number, which this task does not set.",
        )
    return _failed(UNEXPECTED_LAYOUT, "The page layout was not recognized.")


def _validate_checkout(
    page,
    task: parking.ParkingTask,
    max_charge_cents: int | None,
) -> PreparationReport:
    """Read the duration screen. Do not continue into payment."""
    try:
        dialogs = parking._visible_dialogs(page)
    except Exception:
        return _failed(BROWSER_FAILURE, "The browser could not finish preparation.")
    if dialogs is None or dialogs:
        return _failed(UNEXPECTED_LAYOUT, "The screen could not be checked safely.")
    page_id = parking._page_id(page)
    if parking._session_text(page):
        return _failed(PAYMENT_BOUNDARY, "An active session is visible. Preparation stopped.")
    if page_id == "lengthOfStay":
        # parking.py returns success here after leaving the shortcuts unclicked.
        # The scheduled run fails instead: the duration was not set, and choosing
        # a shortcut can move toward payment. PREPARED is only the duration picker.
        return _failed(
            PAYMENT_BOUNDARY,
            "Duration choices were left unclicked because selecting one can move toward payment.",
        )
    if page_id in parking.PAYMENT_PAGE_IDS or page_id == "session":
        return _failed(PAYMENT_BOUNDARY, "Stopped on a payment or active-session screen.")
    if page_id != "durationPickerPage":
        return _failed(UNEXPECTED_LAYOUT, "Preparation did not end on the duration screen.")
    try:
        picker_minutes = parking._picker_minutes(page)
        shown = parking._visible_text(page, "#durationPickerPage.ui-page-active #durationShow")
        fee_text = parking._visible_text(
            page,
            "#durationPickerPage.ui-page-active #convenienceFeeBreakMessageDuration",
        )
        screen = page.locator("#durationPickerPage.ui-page-active")
        page_text = screen.inner_text()
        vehicles = screen.locator(".vehicleDescription, #selectedVehicle, #checkoutVehicle")
        for index in range(vehicles.count()):
            vehicle = vehicles.nth(index)
            if vehicle.is_visible() and not parking._same_text(vehicle.inner_text(), task.vehicle):
                return _failed(CHECKOUT_MISMATCH, "The displayed vehicle does not match the task.")
    except Exception:
        return _failed(BROWSER_FAILURE, "The browser could not finish preparation.")

    shown_minutes = _parse_duration(shown)
    if picker_minutes != task.duration_minutes:
        return _failed(CHECKOUT_MISMATCH, "The duration on screen does not match the task.")
    if shown and shown_minutes != task.duration_minutes:
        return _failed(CHECKOUT_MISMATCH, "The duration summary does not match the task.")

    mentions = _ZONE_MENTION.findall(page_text)
    if any(number != task.zone_number for number in mentions):
        return _failed(CHECKOUT_MISMATCH, "The zone on the duration screen does not match the task.")

    fee_state, amounts = _parse_fees(fee_text)
    if fee_state == "unparsed":
        return _failed(CHECKOUT_MISMATCH, "A fee was shown but it could not be checked.")
    if fee_state == "ok" and len(amounts) > 1:
        return _failed(CHECKOUT_MISMATCH, "More than one fee was shown, so the total was not confirmed.")
    if fee_state == "ok" and max_charge_cents is not None and amounts[0] > max_charge_cents:
        shown_fee = format_money(amounts[0])
        maximum = format_money(max_charge_cents)
        return _failed(
            CHECKOUT_MISMATCH,
            f"The displayed fee of {shown_fee} is above the maximum of {maximum}.",
        )

    # A convenience fee alone cannot establish the total payable amount.
    try:
        total = _displayed_total(page_text)
    except ValueError:
        return _failed(CHECKOUT_MISMATCH, "The displayed total is ambiguous or unreadable.")
    if total is not None and amounts and total < amounts[0]:
        return _failed(CHECKOUT_MISMATCH, "The displayed total is below the listed fee.")
    if max_charge_cents is not None:
        if total is None or total <= 0:
            return _failed(CHECKOUT_MISMATCH, "No positive total was confirmed. Check the price manually.")
        if total > max_charge_cents:
            return _failed(CHECKOUT_MISMATCH,
                           f"Total {format_money(total)} exceeds the maximum of {format_money(max_charge_cents)}.")
        record(Step.LIMIT_OK)

    parts = [f"Duration is {task.duration_minutes} minutes."]
    if not mentions:
        parts.append("The duration screen did not repeat the zone.")
    if total is not None:
        parts.append(f"Displayed total: {format_money(total)}.")
    elif not amounts:
        parts.append("No fee was shown on the duration screen.")
    else:
        parts.append(f"Listed fee: {format_money(amounts[0])}. Total unverified.")
    if max_charge_cents is None:
        parts.append("No charge limit set.")
    else:
        parts.append(f"Total within the maximum of {format_money(max_charge_cents)}.")
    parts.append("Stopped before payment. Payment is disabled.")
    record(Step.VERIFIED)
    return PreparationReport(True, PREPARED, " ".join(parts))


def _displayed_total(text: str) -> int | None:
    """Accept one explicitly labeled USD total on its own line."""
    total = None
    for line in text.splitlines():
        line = line.strip()
        label = _TOTAL_LABEL.match(line)
        if not label:
            continue
        value = line[label.end():].strip()
        state, cents = _parse_fees(value)
        if total is not None or state != "ok" or not _FEE_AMOUNT.fullmatch(value):
            raise ValueError("Unknown total")
        total = cents[0]
    return total


def _parse_duration(text: str) -> int | None:
    """Read a visible duration such as '2 hours' or '120 minutes'."""
    if not text:
        return None
    if not re.fullmatch(r"(?:[0-9]+\s*hours?\s*)?(?:[0-9]+\s*minutes?)?", text.strip(), re.I):
        return None
    hours = re.search(r"(\d+)\s*hours?", text, re.IGNORECASE)
    minutes = re.search(r"(\d+)\s*minutes?", text, re.IGNORECASE)
    if hours is None and minutes is None:
        return None
    total = 0
    if hours is not None:
        total += int(hours.group(1)) * 60
    if minutes is not None:
        total += int(minutes.group(1))
    return total


def _parse_fees(text: str) -> tuple[str, list[int]]:
    """Return absent, unparsed, or ok, plus amounts in cents.

    The raw text is not returned. A card number or other page text stays out
    of the stored note.
    """
    if not text or "$" not in text:
        return "absent", []
    raw_amounts = _FEE_AMOUNT.findall(text)
    if not raw_amounts or len(raw_amounts) != text.count("$"):
        return "unparsed", []
    cents = []
    for amount in raw_amounts:
        if "." in amount:
            dollars, fraction = amount.split(".", 1)
            if len(fraction) != 2:
                return "unparsed", []
            cents.append(int(dollars) * 100 + int(fraction))
        else:
            cents.append(int(amount) * 100)
    return "ok", cents
