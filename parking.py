"""Prepare a Passport parking session and stop before payment.

Pass a ParkingTask, or run this file with a vehicle label. Zone 6840 and
120 minutes are example defaults for a local test. A General Message that
only reminds you to verify the license plate and state can be continued
once. Nothing here clicks Start Parking, Pay, Purchase, or the duration
picker's Next button.
"""

import argparse
import re
from enum import Enum

from playwright.sync_api import Error

import passport
from scheduling.activity import Step, record
from scheduling.vehicle import matches_vehicle
from scheduling.model import ValidationError, parse_charge_cents

EXAMPLE_ZONE_NUMBER = "6840"
EXAMPLE_DURATION_MINUTES = 120

PAYMENT_PAGE_IDS = {
    "paymentMethod",
    "creditCard",
    "updateCard",
    "creditCards",
    "citationPayment",
    "zoneCashPurchase",
    "walletPaymentMethod",
}
PAYMENT_LABELS = ("start parking", "pay for parking", "pay now", "purchase")
PLATE_REMINDER_TITLE = "General Message"
REGISTRATION_REMINDER = (
    "Please make sure that your license plate is entered correctly, as it reads on your "
    "vehicle registration. If the information is not entered correctly, it may result in "
    "a ticket being issued. Be sure to include the correct state, any stacked characters, "
    "and the following special characters if they are present: hyphen (-), plus sign (+), or slash (/)."
)


class ParkingTask:
    """What to prepare. Date and payment time are kept for a later step."""

    def __init__(
        self,
        zone_number: str,
        vehicle: str,
        duration_minutes: int,
        parking_date: str | None = None,
        payment_time: str | None = None,
        max_charge_cents: int | None = None,
    ) -> None:
        self.zone_number = zone_number.strip()
        self.vehicle = vehicle.strip()
        self.duration_minutes = duration_minutes
        self.parking_date = parking_date
        self.payment_time = payment_time
        self.max_charge_cents = max_charge_cents
        self.selected_label = None
        self.inspect_confirmation = False


def prepare_parking_session(page, task: ParkingTask) -> bool:
    """Select the zone, vehicle, and duration. Do not pay or start parking."""
    return prepare_with_result(page, task) is PreparationOutcome.DURATION_SCREEN


class PreparationOutcome(Enum):
    STOPPED = "STOPPED"
    DURATION_SCREEN = "DURATION_SCREEN"
    PAYMENT_NOT_REQUIRED = "PAYMENT_NOT_REQUIRED"
    PARKING_NOT_ALLOWED = "PARKING_NOT_ALLOWED"
    DAILY_LIMIT_REACHED = "DAILY_LIMIT_REACHED"

    @property
    def restriction(self):
        return {
            PreparationOutcome.PARKING_NOT_ALLOWED: Step.PARKING_NOT_ALLOWED,
            PreparationOutcome.DAILY_LIMIT_REACHED: Step.DAILY_LIMIT_REACHED,
        }.get(self)


NO_PAYMENT_MESSAGE = "Passport says no payment is required right now. No parking session was started."


def prepare_with_result(page, task: ParkingTask) -> PreparationOutcome:
    task.selected_label = None
    print(f"Preparing zone {task.zone_number} for {task.duration_minutes} minutes.")
    if task.parking_date or task.payment_time:
        print("Date and payment time are saved for a later step and were not used.")
    try:
        outcome = _prepare(page, task)
        if outcome.restriction:
            record(outcome.restriction)
            print(outcome.restriction.value + ". No payment submitted.")
        return outcome
    except Error:
        print("Parking preparation stopped because the page changed unexpectedly.")
        return PreparationOutcome.STOPPED


def _prepare(page, task: ParkingTask) -> PreparationOutcome:
    if passport.check_login_status(page) is not True:
        print("Parking preparation requires a signed-in screen.")
        return PreparationOutcome.STOPPED
    if _known_plate_reminder(page) is not None:
        print("The license-plate reminder is open before a zone was selected.")
        print("Manual intervention is required.")
        return PreparationOutcome.STOPPED
    if _stop_for_safety(page):
        return PreparationOutcome.STOPPED
    if not _go_to_zone_entry(page):
        return PreparationOutcome.STOPPED

    submitted_zone = False
    selected_vehicle = False
    plate_reminder_dismissed = False
    for _ in range(8):
        if _known_plate_reminder(page) is not None:
            if plate_reminder_dismissed:
                print("The license-plate reminder stayed open. Manual intervention is required.")
                return PreparationOutcome.STOPPED
            previous_id = _page_id(page)
            if not _acknowledge_plate_reminder(page):
                return PreparationOutcome.STOPPED
            record(Step.REMINDER)
            plate_reminder_dismissed = True
            _wait_for_reminder_to_close(page)
            if _page_id(page) == previous_id:
                _wait_for_next(page, previous_id)
            continue
        # Only accept a response to this task's zone submission.
        if submitted_zone:
            restriction = _parking_restriction(page)
            if restriction:
                return restriction
        if submitted_zone and _payment_not_required(page):
            print(NO_PAYMENT_MESSAGE)
            return PreparationOutcome.PAYMENT_NOT_REQUIRED
        if _stop_for_safety(page):
            return PreparationOutcome.STOPPED
        page_id = _page_id(page)

        if page_id == "zoneEntry":
            if submitted_zone:
                followup = _wait_for_zone_followup(page)
                if followup == "no-payment":
                    print(NO_PAYMENT_MESSAGE)
                    return PreparationOutcome.PAYMENT_NOT_REQUIRED
                if followup in ("reminder", "moved"):
                    continue
                if followup == "restriction":
                    return _parking_restriction(page) or PreparationOutcome.STOPPED
                if followup == "other-popup":
                    print(f"A message is open. {_describe_open_message(page)}")
                    print("Manual intervention is required.")
                    return PreparationOutcome.STOPPED
                print("The zone could not be verified. Manual intervention is required.")
                return PreparationOutcome.STOPPED
            if not _submit_zone(page, task.zone_number):
                return PreparationOutcome.STOPPED
            record(Step.ZONE_SENT)
            submitted_zone = True
            _wait_for_next(page, "zoneEntry")
            continue

        if page_id == "zoneSelect":
            if not _choose_listed_zone(page, task.zone_number):
                return PreparationOutcome.STOPPED
            _wait_for_next(page, "zoneSelect")
            continue

        if page_id == "zoneInfoPage":
            _print_zone_details(page)
            if not _zone_is_shown(page, task.zone_number):
                print("The zone on screen does not match the requested zone.")
                return PreparationOutcome.STOPPED
            if not _click_select_zone(page):
                return PreparationOutcome.STOPPED
            _wait_for_next(page, "zoneInfoPage")
            continue

        if page_id == "vehicleManagement":
            if selected_vehicle:
                print("The vehicle screen stayed open. Manual intervention is required.")
                return PreparationOutcome.STOPPED
            if not _page_confirms_zone(page, task.zone_number):
                print("The zone was not confirmed before vehicle selection.")
                return PreparationOutcome.STOPPED
            record(Step.ZONE_OK)
            restriction = _element_text(page, "#vehicleManagement.ui-page-active .zoneInfoLabel")
            if restriction:
                print(f"Restriction: {restriction}")
            if not _select_vehicle(page, task.vehicle, task):
                return PreparationOutcome.STOPPED
            record(Step.VEHICLE)
            selected_vehicle = True
            _wait_for_next(page, "vehicleManagement")
            continue

        if page_id == "spaceEntry":
            print("This zone asks for a space number. That is not part of this task.")
            return PreparationOutcome.STOPPED

        if page_id == "lengthOfStay":
            if not _page_confirms_zone(page, task.zone_number):
                print("The zone was not confirmed on the length-of-stay screen.")
                return PreparationOutcome.STOPPED
            _print_stay_options(page, task)
            print("Stopped before payment. No length-of-stay choice was clicked.")
            return PreparationOutcome.DURATION_SCREEN

        if page_id == "durationPickerPage":
            if not submitted_zone or not selected_vehicle:
                print("Zone and vehicle selection could not be verified. Stopped.")
                return PreparationOutcome.STOPPED
            if not _set_duration(page, task.duration_minutes):
                return PreparationOutcome.STOPPED
            record(Step.DURATION)
            _print_picker_summary(page)
            print("Stopped before payment. Next was not clicked.")
            return PreparationOutcome.DURATION_SCREEN

        print("An unexpected screen is open. Manual intervention is required.")
        return PreparationOutcome.STOPPED

    print("Parking preparation did not reach a summary. Manual intervention is required.")
    return PreparationOutcome.STOPPED


def _submit_zone(page, zone_number: str) -> bool:
    zone_box = page.locator("#zoneEntry.ui-page-active #zoneNumber")
    continue_button = page.locator("#zoneEntry.ui-page-active #zoneNext")
    try:
        zone_box.wait_for(state="visible", timeout=10000)
        zone_box.fill(zone_number)
        if zone_box.input_value().strip() != zone_number:
            print("The zone field did not keep the requested zone number.")
            return False
        if not _click(continue_button, f"Continued with zone {zone_number}."):
            return False
    except Error:
        print("The zone form is not available. Manual intervention is required.")
        return False
    return True


def _choose_listed_zone(page, zone_number: str) -> bool:
    buttons = page.locator("#zoneSelect.ui-page-active .selectZone")
    matches = []
    try:
        count = buttons.count()
        for index in range(count):
            description = buttons.nth(index).locator(".zoneDescription").inner_text()
            if _contains_zone(zone_number, description):
                matches.append(index)
    except Error:
        print("The zone list could not be read.")
        return False
    if len(matches) != 1:
        print("The zone list does not contain one exact match.")
        return False
    return _click(buttons.nth(matches[0]), f"Selected zone {zone_number}.")


def _click_select_zone(page) -> bool:
    button = page.locator("#zoneInfoPage.ui-page-active #zi_selectZone")
    try:
        if button.count() != 1 or not button.is_visible():
            print("Select Zone is not available. Manual intervention is required.")
            return False
    except Error:
        print("Select Zone is not available. Manual intervention is required.")
        return False
    return _click(button, "Selected the verified zone.")


def _select_vehicle(page, vehicle: str, task: ParkingTask | None = None) -> bool:
    buttons = page.locator("#vehicleManagement.ui-page-active .selectVehicle")
    matches = []
    try:
        for index in range(buttons.count()):
            description = buttons.nth(index).locator(".vehicleDescription").inner_text()
            if matches_vehicle(description, vehicle):
                matches.append((index, description))
    except Error:
        print("The vehicle list could not be read.")
        return False
    if len(matches) != 1:
        print("No saved vehicle exactly matches the configured vehicle.")
        return False
    index, description = matches[0]
    if not _click(buttons.nth(index), "Selected the matching vehicle."):
        return False
    if task is not None:
        task.selected_label = description
    return True


def _set_duration(page, duration_minutes: int) -> bool:
    """Move the duration picker. Do not click its Next button."""
    try:
        current = _picker_minutes(page)
    except Error:
        print("The duration picker is not available.")
        return False
    if current is None:
        print("The duration picker is not available.")
        return False

    for _ in range(duration_minutes + 5):
        if _page_id(page) != "durationPickerPage" or _stop_for_safety(page):
            return False
        if current == duration_minutes:
            print(f"Duration is set to {duration_minutes} minutes.")
            return True
        if current > duration_minutes:
            print("The duration picker passed the requested time.")
            return False
        button_id = "#hourPlus" if duration_minutes - current >= 60 else "#minPlus"
        before = current
        button = page.locator(f"#durationPickerPage.ui-page-active {button_id}")
        if not _click(button, ""):
            return False
        page.wait_for_timeout(300)
        try:
            current = _picker_minutes(page)
        except Error:
            print("The duration could not be read after it changed.")
            return False
        if current is None or current == before:
            print("The duration cannot be increased further.")
            return False
    print("The requested duration was not available.")
    return False


def _picker_minutes(page) -> int | None:
    days = _picker_value(page, "#dayTimeText")
    hours = _picker_value(page, "#hourTimeText")
    minutes = _picker_value(page, "#minTimeText")
    if None in (days, hours, minutes):
        return None
    return days * 24 * 60 + hours * 60 + minutes


def _picker_value(page, selector: str) -> int | None:
    text = page.locator(f"#durationPickerPage.ui-page-active {selector} .timepickerTimeValue").inner_text()
    digits = re.sub(r"\D", "", text)
    if digits == "":
        return None
    return int(digits)


def _print_zone_details(page) -> None:
    print("Zone details:")
    for label, selector in (
        ("Name", "#zi_zoneName"),
        ("Zone", "#zi_zoneno"),
        ("Info", "#zi_freeform_info"),
        ("Extra", ".zoneExtraDetails"),
    ):
        text = _visible_text(page, f"#zoneInfoPage.ui-page-active {selector}")
        if text:
            print(f"  {label}: {text}")


def _print_stay_options(page, task: ParkingTask) -> None:
    print("Length of stay choices:")
    buttons = page.locator("#lengthOfStay.ui-page-active .shortcutButton")
    labels = []
    try:
        for index in range(buttons.count()):
            if buttons.nth(index).is_visible():
                labels.append(re.sub(r"\s+", " ", buttons.nth(index).inner_text()).strip())
    except Error:
        labels = []
    if not labels:
        print("  No duration choices were shown.")
    for label in labels:
        print(f"  {label}")
    fee = _visible_text(page, "#lengthOfStay.ui-page-active #convenienceFeeBreakMessage")
    warning = _visible_text(page, "#lengthOfStay.ui-page-active #zoneWarningMessage")
    if fee:
        print(f"Fee note: {fee}")
    if warning:
        print(f"Restriction: {warning}")
    requested = _duration_words(task.duration_minutes)
    listed = any(requested.lower() in label.lower() or str(task.duration_minutes) in label for label in labels)
    if listed:
        print(f"The requested duration ({requested}) is listed and was not selected.")
    else:
        print(f"The requested duration ({requested}) was not selected.")


def _print_picker_summary(page) -> None:
    summary = _visible_text(page, "#durationPickerPage.ui-page-active #durationShow")
    fee = _visible_text(page, "#durationPickerPage.ui-page-active #convenienceFeeBreakMessageDuration")
    if summary:
        print(f"Duration summary: {summary}")
    if fee:
        print(f"Fee note: {fee}")


def _go_to_zone_entry(page) -> bool:
    if _page_id(page) == "zoneEntry":
        return True
    enter_zone = page.locator("div.ui-page-active").get_by_role(
        "link",
        name="Enter Zone",
        exact=True,
    )
    try:
        if enter_zone.count() == 1 and enter_zone.is_visible():
            return _click(enter_zone, "Opened Enter Zone.")
    except Error:
        pass
    print("Enter Zone is not open. Manual intervention is required.")
    return False


def _reminder_body_matches(body: str) -> bool:
    """Return True when the body is the license-plate reminder and not a payment."""
    normalized = _clean_text(body).lower()
    has_plate = "license plate" in normalized or "licence plate" in normalized
    has_state = re.search(r"\bstate\b", normalized) is not None
    has_verify = "verif" in normalized or normalized == REGISTRATION_REMINDER.lower()
    if not (has_plate and has_state and has_verify):
        return False
    if re.search(r"\b(pay|payment|purchase|card)\b", normalized):
        return False
    return not any(phrase in normalized for phrase in PAYMENT_LABELS)


def _public_label(text: str) -> str:
    """Return a short label made of words, with account data left out."""
    cleaned = _clean_text(text)
    if re.fullmatch(r"[A-Za-z][A-Za-z ]{0,40}", cleaned):
        return cleaned
    return "unrecognized"


# Passport draws Cancel and Continue as links inside a popup container.
# The container and the message can both be dialogs at the same time.
_POPUP_SELECTOR = "[role='dialog'], .ui-popup-active, .confirmationPopupIdentify"
_CONTROL_SELECTOR = "a.ui-btn, button, [role='button'], input[type='button'], input[type='submit']"
_TITLE_SELECTOR = "h1, h2, h3, h4, h5, h6, [role='heading'], .ui-title"
_IGNORED_POPUP_LABELS = {"close", "x", "×"}


def _visible_locators(locator) -> list | None:
    try:
        visible = []
        for index in range(locator.count()):
            item = locator.nth(index)
            if item.is_visible():
                visible.append(item)
    except Error:
        return None
    return visible


def _visible_popups(page) -> list | None:
    return _visible_locators(page.locator(".ui-popup-active"))


def _same_node(left, right) -> bool | None:
    try:
        handle = right.element_handle()
        if handle is None:
            return None
        try:
            return bool(left.evaluate("(node, other) => node === other", handle))
        finally:
            handle.dispose()
    except Error:
        return None


def _node_contains(outer, inner) -> bool | None:
    try:
        handle = inner.element_handle()
        if handle is None:
            return None
        try:
            return bool(
                outer.evaluate(
                    "(node, other) => Boolean(other) && node !== other && node.contains(other)",
                    handle,
                )
            )
        finally:
            handle.dispose()
    except Error:
        return None


def _deduped_visible(nodes: list) -> list | None:
    unique = []
    for node in nodes:
        for existing in unique:
            same = _same_node(node, existing)
            if same is None:
                return None
            if same:
                break
        else:
            unique.append(node)
    return unique


def _only_innermost(nodes: list):
    """Return the one popup that does not contain another popup."""
    inner = []
    for node in nodes:
        for other in nodes:
            contains = _node_contains(node, other)
            if contains is None:
                return None
            if contains:
                break
        else:
            inner.append(node)
    if len(inner) != 1:
        return None
    return inner[0]


def _visible_dialogs(page) -> list | None:
    """Return every visible popup layer, including a nested message."""
    found = _visible_locators(page.locator(_POPUP_SELECTOR))
    if found is None:
        return None
    return _deduped_visible(found)


def _control_label(control) -> str:
    try:
        label_node = control.locator(".popup-anchor-text, .ui-btn-text")
        if label_node.count() > 0:
            label = _clean_text(label_node.first.inner_text())
            if label:
                return label
        return _clean_text(control.inner_text())
    except Error:
        return ""


def _labeled_control(popup, label: str):
    """Return the one visible popup control with this exact label."""
    matches = []
    try:
        nodes = popup.locator(_CONTROL_SELECTOR)
        for index in range(nodes.count()):
            node = nodes.nth(index)
            if node.is_visible() and _same_text(_control_label(node), label):
                matches.append(node)
    except Error:
        return None
    if len(matches) != 1:
        return None
    return matches[0]


def _action_labels(labels: list[str]) -> list[str]:
    """Drop a generic close icon. Every other label still has to match."""
    action = []
    for label in labels:
        cleaned = _clean_text(label)
        if cleaned.lower() in _IGNORED_POPUP_LABELS:
            continue
        action.append(cleaned)
    return action


def _popup_details(popup) -> dict | None:
    """Read the visible title, reminder text, and button labels."""
    try:
        title = ""
        headings = popup.locator(_TITLE_SELECTOR)
        for index in range(headings.count()):
            heading = headings.nth(index)
            if heading.is_visible():
                title = _clean_text(heading.inner_text())
                if title:
                    break
        buttons = []
        button_nodes = popup.locator(_CONTROL_SELECTOR)
        for index in range(button_nodes.count()):
            button = button_nodes.nth(index)
            if not button.is_visible():
                continue
            label = _control_label(button)
            if label:
                buttons.append(label)
        body = _clean_text(popup.inner_text())
    except Error:
        return None
    if title:
        body = _clean_text(body.replace(title, "", 1))
    for label in buttons:
        body = _clean_text(body.replace(label, "", 1))
    return {"title": title, "body": body, "buttons": buttons}


def _details_match_plate_reminder(details: dict) -> bool:
    return (
        details["title"].lower() == PLATE_REMINDER_TITLE.lower()
        and sorted(_action_labels(details["buttons"])) == ["Cancel", "Continue"]
        and _reminder_body_matches(details["body"])
    )


def _known_plate_reminder(page):
    """Return the inner dialog only when every visible layer is the reminder."""
    dialogs = _visible_dialogs(page)
    if not dialogs:
        return None
    matches = []
    for dialog in dialogs:
        details = _popup_details(dialog)
        if details is None or not _details_match_plate_reminder(details):
            return None
        matches.append(dialog)
    return _only_innermost(matches)


def _describe_open_message(page) -> str:
    """Explain which popup check failed, without the message body."""
    dialogs = _visible_dialogs(page)
    if not dialogs:
        return "The popup could not be read."
    inner = []
    for node in dialogs:
        contains_other = False
        for other in dialogs:
            contains = _node_contains(node, other)
            if contains is None:
                return "The popup could not be read."
            if contains:
                contains_other = True
                break
        if not contains_other:
            inner.append(node)
    if len(inner) != 1:
        return f"{len(inner)} dialogs are visible."
    details = _popup_details(inner[0])
    if details is None:
        return "The popup could not be read."
    if details["title"].lower() != PLATE_REMINDER_TITLE.lower():
        return f"The title is '{_public_label(details['title'])}'."
    if sorted(_action_labels(details["buttons"])) != ["Cancel", "Continue"]:
        labels = ", ".join(_public_label(label) for label in _action_labels(details["buttons"])) or "none"
        return f"The buttons are {labels}."
    if not _reminder_body_matches(details["body"]):
        normalized = _clean_text(details["body"]).lower()
        if re.search(r"\b(pay|payment|purchase|card)\b", normalized) or any(
            phrase in normalized for phrase in PAYMENT_LABELS
        ):
            return "The message includes payment wording."
        return "The reminder text does not mention verifying the license plate and state."
    return "The popup did not match the license-plate reminder."


def _acknowledge_plate_reminder(page) -> bool:
    """Click Continue once. Zone and vehicle are checked on the next screen."""
    popup = _known_plate_reminder(page)
    if popup is None:
        print(f"A message is open. {_describe_open_message(page)}")
        print("Manual intervention is required.")
        return False
    print("License-plate reminder recognized.")
    continue_button = _labeled_control(popup, "Continue")
    if continue_button is None:
        print("The Continue button is not available. Manual intervention is required.")
        return False
    return _click(continue_button, "Continued past the license-plate reminder.")


def _parking_restriction(page):
    """Classify a single refusal without retaining the message or clicking it."""
    popup = _only_innermost(_visible_dialogs(page) or [])
    details = _popup_details(popup) if popup is not None else None
    if not details or details["title"].casefold() != "parking not allowed":
        return None
    if re.search(r"\byou(?: have|'ve|’ve) reached the max(?:imum)? parking duration for today\b",
                 details["body"], re.I):
        return PreparationOutcome.DAILY_LIMIT_REACHED
    return PreparationOutcome.PARKING_NOT_ALLOWED


def _payment_not_required(page) -> bool:
    if _page_id(page) != "zoneEntry" or _session_text(page):
        return False
    popup = _only_innermost(_visible_dialogs(page) or [])
    details = _popup_details(popup) if popup is not None else None
    return details is not None and details["title"].casefold() == "payment not required"


def _wait_for_zone_followup(page) -> str:
    """Wait until the zone screen moves, or the license-plate reminder opens."""
    saw_popup = False
    for _ in range(30):
        if _known_plate_reminder(page) is not None:
            return "reminder"
        if _page_id(page) not in ("", "zoneEntry"):
            return "moved"
        popups = _visible_popups(page)
        if popups is None:
            return "other-popup"
        if popups:
            if _parking_restriction(page):
                return "restriction"
            if _payment_not_required(page):
                return "no-payment"
            saw_popup = True
        try:
            page.wait_for_timeout(500)
        except Error:
            return "same"
    if saw_popup:
        return "other-popup"
    return "same"


def _wait_for_reminder_to_close(page) -> None:
    """Wait until the recognized reminder is gone.

    The active class and the confirmation class are often on different
    elements, so one combined CSS selector does not see the open popup.
    """
    for _ in range(20):
        if _known_plate_reminder(page) is None:
            return
        try:
            page.wait_for_timeout(100)
        except Error:
            return


def _stop_for_safety(page) -> bool:
    """Return True when preparation must stop before any payment click."""
    page_id = _page_id(page)
    if page_id == "session" or _session_text(page):
        print("An active parking session is already open. Stopped to avoid a conflict.")
        return True
    if page_id in PAYMENT_PAGE_IDS:
        print("A payment screen is open. Stopped before payment.")
        return True
    if _visible_dialogs(page) is None:
        print("A message is open. The popup could not be read.")
        print("Manual intervention is required.")
        return True
    if _visible_dialogs(page) and _known_plate_reminder(page) is None:
        print(f"A message is open. {_describe_open_message(page)}")
        print("Manual intervention is required.")
        return True
    return False


def _session_text(page) -> str:
    """Read session text only when it is visible.

    Inactive screens stay in the page, so hidden session text must not
    block preparation.
    """
    for selector in ("#sessionParkedZone", "#sessionItems", "#sessionParkedIn"):
        text = _visible_text(page, selector)
        if text:
            return text
    return ""


def _click(locator, message: str) -> bool:
    try:
        label = re.sub(r"\s+", " ", locator.inner_text()).strip().lower()
    except Error:
        label = ""
    try:
        element_id = locator.get_attribute("id") or ""
    except Error:
        element_id = ""
    try:
        accessible = " ".join(locator.get_attribute(key) or "" for key in ("aria-label", "title", "value"))
    except Error:
        return False
    label = (label + " " + accessible).lower()
    words = set(re.findall(r"[a-z]+", label))
    if element_id.lower() in {"pickernext", "startparking", "paynow", "purchase"}:
        print("Stopped before payment. Next was not clicked.")
        return False
    if words & {"pay", "payment", "purchase", "card", "yes", "confirm"} or any(
        phrase in label for phrase in PAYMENT_LABELS
    ):
        print("Stopped before payment.")
        return False
    try:
        locator.click()
    except Error:
        print("The screen control could not be used. Manual intervention is required.")
        return False
    if message:
        print(message)
    return True


def _wait_for_next(page, previous_id: str) -> None:
    try:
        page.wait_for_function(
            """(previousId) => {
                const active = document.querySelector("div.ui-page-active");
                const popup = document.querySelector(".ui-popup-active");
                const popupOpen = popup && popup.getAttribute("class").includes("ui-popup-active");
                return popupOpen || (active && active.id && active.id !== previousId);
            }""",
            arg=previous_id,
            timeout=15000,
        )
    except Error:
        pass


def _page_id(page) -> str:
    try:
        active = page.locator("div.ui-page-active")
        if active.count() == 0:
            return ""
        return active.first.get_attribute("id") or ""
    except Error:
        return ""


def _visible_text(page, selector: str) -> str:
    locator = page.locator(selector)
    try:
        if locator.count() == 0 or not locator.first.is_visible():
            return ""
        return _clean_text(locator.first.inner_text())
    except Error:
        return ""


def _element_text(page, selector: str) -> str:
    locator = page.locator(selector)
    try:
        if locator.count() == 0:
            return ""
        return _clean_text(locator.first.text_content() or "")
    except Error:
        return ""


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _zone_is_shown(page, zone_number: str) -> bool:
    return _page_confirms_zone(page, zone_number)


def _page_confirms_zone(page, zone_number: str) -> bool:
    """Look for the zone number in the site's own labels, not the typed field."""
    page_id = _page_id(page)
    selectors = (
        f"#{page_id}.ui-page-active #zi_zoneno",
        f"#{page_id}.ui-page-active #zi_zoneName",
        f"#{page_id}.ui-page-active #selectVehicleLabel",
        f"#{page_id}.ui-page-active .zoneInfoLabel",
        f"#{page_id}.ui-page-active #lengthOfStayDesc",
        f"#{page_id}.ui-page-active .zoneDescription",
    )
    labels = [_visible_text(page, selector) for selector in selectors]
    if labels[0] and not _contains_zone(zone_number, labels[0]):
        return False
    for label in labels:
        for shown in re.findall(r"\bzone(?: number)?[ #:-]*([0-9]+)", label, re.I):
            if shown != zone_number:
                return False
    return any(_contains_zone(zone_number, label) for label in labels)


def _contains_zone(zone_number: str, text: str) -> bool:
    return re.search(rf"(?<!\d){re.escape(zone_number)}(?!\d)", text) is not None


def _same_text(left: str, right: str) -> bool:
    return re.sub(r"\s+", " ", left).strip() == re.sub(r"\s+", " ", right).strip()


def _duration_words(minutes: int) -> str:
    hours, remainder = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append("1 hour" if hours == 1 else f"{hours} hours")
    if remainder:
        parts.append("1 minute" if remainder == 1 else f"{remainder} minutes")
    return " ".join(parts) or "0 minutes"


def _task_from_arguments(argv: list[str]) -> ParkingTask | None:
    parser = argparse.ArgumentParser(
        description="Prepare a parking session and stop before payment."
    )
    parser.add_argument("--zone", default=EXAMPLE_ZONE_NUMBER, help="Zone number.")
    parser.add_argument("--vehicle", required=True, help="Exact saved-vehicle label.")
    parser.add_argument(
        "--minutes",
        type=int,
        default=EXAMPLE_DURATION_MINUTES,
        help="Requested duration in minutes.",
    )
    parser.add_argument("--max-charge", help="Maximum total in USD, including fees.")
    parser.add_argument("--inspect-confirmation", action="store_true",
                        help="Pause for one read-only check of a manually opened quote.")
    parser.add_argument("--date", default=None, help="Kept for a later step.")
    parser.add_argument("--payment-time", default=None, help="Kept for a later step.")
    args = parser.parse_args(argv)
    try:
        limit = parse_charge_cents(args.max_charge) if args.max_charge is not None else None
    except ValidationError as error:
        print(error)
        return None
    if not re.fullmatch(r"\d+", args.zone):
        print("The zone number needs to be digits.")
        return None
    if args.minutes <= 0:
        print("The duration needs to be more than zero minutes.")
        return None
    if not args.vehicle.strip():
        print("A vehicle label is required.")
        return None
    task = ParkingTask(
        zone_number=args.zone,
        vehicle=args.vehicle,
        duration_minutes=args.minutes,
        parking_date=args.date,
        payment_time=args.payment_time,
        max_charge_cents=limit,
    )
    task.inspect_confirmation = args.inspect_confirmation
    return task


def main() -> None:
    """Sign in with the existing flow, then prepare one parking task."""
    import sys

    task = _task_from_arguments(sys.argv[1:])
    if task is None:
        return

    def after_sign_in(page) -> None:
        from browser_executor import run_preparation

        report = run_preparation(page, task, task.max_charge_cents)
        print(report.code, report.detail)
        if (task.inspect_confirmation and task.selected_label and
                _page_id(page) in {"lengthOfStay", "durationPickerPage"} and
                report.code in {"PREPARED", "PAYMENT_BOUNDARY", "CHECKOUT_MISMATCH"}):
            from payment_review import inspect_confirmation

            try:
                input("If Please Confirm is visible, do not click Yes. Press Enter for a read-only check. ")
            except (EOFError, KeyboardInterrupt):
                return
            print(inspect_confirmation(page, task, task.selected_label).summary())

    passport.open_passport_site(attempt_login=True, on_ready=after_sign_in)


if __name__ == "__main__":
    main()
