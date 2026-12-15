"""Read the Passport confirmation dialog without interacting with payment controls."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from playwright.sync_api import Error

from scheduling.model import format_money
from scheduling.vehicle import matches_vehicle, vehicle_parts

# Extract only the expected line items in one DOM snapshot. Never serialize the
# dialog, form fields, payment method, or a browser handle for the Yes button.
_SNAPSHOT = """
() => {
    const visible = e => e.getClientRects().length && getComputedStyle(e).visibility === 'visible';
    const find = (root, selector) => [...root.querySelectorAll(selector)].filter(visible);
    const one = (root, selector) => {
        const items = find(root, selector);
        return items.length === 1 ? items[0] : null;
    };
    const dialog = one(document, '[role=dialog]');
    const popup = dialog?.closest('.ui-page-active .ui-popup-active');
    if (!popup || find(document, '#sessionParkedZone, #sessionItems, #sessionParkedIn').length)
        return null;
    const header = one(dialog, '#confirmationPopupHeader');
    const list = one(dialog, '.confirmation-items-list');
    if (header?.innerText.trim() !== 'Please Confirm' || !list) return null;
    const actions = find(dialog, 'button, a, [role=button], input, select, textarea');
    if (actions.length !== 2 || actions.some(e => e.tagName !== 'BUTTON' || e.disabled) ||
        actions.map(e => e.innerText.trim()).sort().join('|') !== 'No|Yes') return null;
    const required = ['Zone','License Plate','Start','End','Parking Fee','Convenience Fee','Total Fee'];
    const result = {};
    const seen = new Set();
    for (const row of find(list, '.line-item-sec')) {
        const key = one(row, '.line-item-key')?.innerText.trim().replace(/:$/, '');
        if (!key || seen.has(key)) return null;
        seen.add(key);
        if (['Location','Payment Info','Payments'].includes(key)) continue;
        if (!required.includes(key)) return null;
        const value = one(row, '.line-item-value');
        if (!value || value.querySelector('input,textarea,select,iframe')) return null;
        result[key] = value.innerText.trim();
    }
    return required.every(k => result[k]) ? result : null;
}
"""


@dataclass(frozen=True)
class Review:
    """Only public fee information and fixed diagnostics may leave the inspector."""

    issues: tuple[str, ...]
    parking_cents: int | None = None
    convenience_cents: int | None = None
    total_cents: int | None = None
    minutes: int | None = None

    def summary(self):
        amounts = ""
        if self.total_cents is not None:
            amounts = (f"Parking fee {format_money(self.parking_cents)}. "
                       f"Convenience fee {format_money(self.convenience_cents)}. "
                       f"Total fee {format_money(self.total_cents)}. ")
        checks = " ".join(self.issues) or "Quote matches the task and charge limit."
        return f"{amounts}{checks} Read-only check. No payment authorized."


def _cents(value):
    match = re.fullmatch(r"\$([0-9]{1,9})\.([0-9]{2})", value)
    if not match:
        raise ValueError
    return 100 * int(match[1]) + int(match[2])


def _timestamp(value, reference):
    # Passport omits the year. Require a unique nearby Eastern time, including
    # across New Year. Reject nonexistent and ambiguous daylight-saving times.
    candidates = set()
    for year in range(reference.year - 1, reference.year + 2):
        try:
            wall = datetime.strptime(f"{year} {value}", "%Y %a, %b %d, %I:%M %p")
        except ValueError:
            continue
        if wall.strftime("%a") != value[:3] or abs((wall.date() - reference.date()).days) > 7:
            continue
        for fold in (0, 1):
            utc = wall.replace(tzinfo=reference.tzinfo, fold=fold).astimezone(timezone.utc)
            if utc.astimezone(reference.tzinfo).replace(tzinfo=None) == wall:
                candidates.add(utc)
    if len(candidates) != 1:
        raise ValueError
    return candidates.pop()


def inspect_confirmation(page, task, selected_label, *, now=None):
    """Compare a visible quote to the selected full label. Never authorize payment."""
    try:
        fields = page.evaluate(_SNAPSHOT)
    except Error:
        fields = None
    return review_fields(fields, task, selected_label, now=now)


def review_fields(fields, task, selected_label, *, now=None):
    """Check the same snapshot that the supervised command pins before authorization."""
    if not fields:
        return Review(("Expected one complete Please Confirm dialog with Yes and No.",))
    issues = []
    if fields["Zone"] != task.zone_number:
        issues.append("Zone mismatch.")
    vehicle = vehicle_parts(selected_label or "")
    if (not vehicle or not matches_vehicle(selected_label, task.vehicle)
            or fields["License Plate"] != f"{vehicle['state']} {vehicle['plate']}"):
        issues.append("Vehicle not verified.")
    minutes = None
    try:
        reference = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
        start = _timestamp(fields["Start"], reference)
        end = _timestamp(fields["End"], reference)
        minutes = (end - start) // timedelta(minutes=1)
        if minutes != task.duration_minutes or minutes <= 0:
            issues.append("Duration mismatch.")
        if start != reference.astimezone(timezone.utc).replace(second=0, microsecond=0):
            issues.append("Start time differs from the current minute. Refresh the quote.")
    except ValueError:
        issues.append("Stay times could not be verified.")
    try:
        fee, extra, total = (_cents(fields[key]) for key in ("Parking Fee", "Convenience Fee", "Total Fee"))
    except ValueError:
        return Review(tuple(issues + ["Unrecognized USD fee."]), minutes=minutes)
    if total <= 0 or fee + extra != total:
        issues.append("Fee breakdown does not match a positive total.")
    if type(task.max_charge_cents) is not int or task.max_charge_cents <= 0:
        issues.append("No valid charge limit set.")
    elif total > task.max_charge_cents:
        issues.append(f"Total exceeds the maximum of {format_money(task.max_charge_cents)}.")
    return Review(tuple(issues), fee, extra, total, minutes)
