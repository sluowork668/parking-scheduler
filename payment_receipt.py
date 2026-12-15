"""Read only allowlisted active-session rows and match the exact authorized stay."""

import re
from datetime import timezone
from zoneinfo import ZoneInfo

from playwright.sync_api import Error

import passport
from payment_review import _cents, _timestamp
from scheduling.activity import Step, record
from scheduling.vehicle import vehicle_parts, matches_vehicle


_RECEIPT = """origin => {
    if (window !== window.top || location.origin !== origin) return null;
    const visible = e => e.getClientRects().length && getComputedStyle(e).visibility === 'visible';
    const find = (root, selector) => [...root.querySelectorAll(selector)].filter(visible);
    const one = (root, selector) => {
        const nodes = find(root, selector);
        return nodes.length === 1 ? nodes[0] : null;
    };
    const active = one(document, '.ui-page-active');
    if (active?.id !== 'session' ||
        find(active, 'h1').filter(e => e.innerText.trim() === 'Active Session').length !== 1)
        return null;
    const list = one(active, '#sessionItems');
    if (!list) return null;
    const fields = {};
    const keys = ['Transaction Number','License Plate','Zone','Start','End',
                  'Parking Fee','Convenience Fee','Total Fee'];
    for (const row of find(list, '.line-item-sec')) {
        const key = one(row, '.line-item-key')?.innerText.trim().replace(/:$/, '');
        if (['Payment Info','Payments'].includes(key)) continue;
        if (!keys.includes(key) || key in fields) return null;
        const value = one(row, '.line-item-value');
        if (!value || value.querySelector('input,select,textarea,iframe')) return null;
        fields[key] = value.innerText.trim();
    }
    return keys.every(k => fields[k]) ? fields : null;
}"""


def read_reference(page, task, quote, authorized_minute):
    """Return a reference only for a matching receipt. Never log page data."""
    if quote.issues or not task.selected_label or not matches_vehicle(task.selected_label, task.vehicle):
        return None
    vehicle = vehicle_parts(task.selected_label)
    if not vehicle or authorized_minute.tzinfo is None:
        return None
    try:
        fields = page.evaluate(_RECEIPT, passport.PASSPORT_URL)
        if not fields or not re.fullmatch("[0-9]{1,32}", fields["Transaction Number"]):
            return None
        if fields["License Plate"] != f"{vehicle['state']} {vehicle['plate']}":
            return None
        # Street names may include directions in parentheses. Only the final
        # group can be a zone number. Reject ambiguous numeric groups.
        zone = re.fullmatch(r"[^()]+(?:\([^()0-9]+\)[^()]*)*\(([0-9]+)\)", fields["Zone"])
        if not zone or zone[1] != task.zone_number:
            return None
        local = authorized_minute.astimezone(ZoneInfo("America/New_York"))
        start = _timestamp(fields["Start"], local)
        end = _timestamp(fields["End"], local)
        if start != authorized_minute.astimezone(timezone.utc).replace(second=0, microsecond=0):
            return None
        if (end - start).total_seconds() != task.duration_minutes * 60 or task.duration_minutes != quote.minutes:
            return None
        amounts = tuple(_cents(fields[k]) for k in ("Parking Fee", "Convenience Fee", "Total Fee"))
        if (amounts != (quote.parking_cents, quote.convenience_cents, quote.total_cents)
                or amounts[0] + amounts[1] != amounts[2]
                or not 0 < amounts[2] <= (task.max_charge_cents or 0)):
            return None
        return fields["Transaction Number"]
    except (Error, KeyError, TypeError, ValueError):
        return None


def confirm_submission(page, task, quote, instant, history, attempt_id, *, timeout=12000):
    """Recheck the current active session once without navigation or another click."""
    for attempt in range(2):
        try:
            if attempt:
                record(Step.RECHECK)
                page.wait_for_timeout(min(1000, timeout))
            page.wait_for_function(_RECEIPT, arg=passport.PASSPORT_URL, timeout=timeout)
            reference = read_reference(page, task, quote, instant)
        except Error:
            if page.is_closed():
                break
            continue
        if reference:
            try:
                history.reconcile(attempt_id, total=quote.total_cents, reference=reference)
            except ValueError:
                return "unknown"
            return "paid"
    return "unknown"
