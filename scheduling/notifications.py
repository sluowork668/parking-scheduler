"""Local macOS alerts for saved task results. Never forward raw notes or plates."""

import subprocess

from scheduling.executor import INTERRUPTED_NOTE
from scheduling.model import SUCCEEDED, ScheduledTask

_DIALOG = """
on run argv
    activate
    display dialog ((item 1 of argv) & return & (item 2 of argv)) with title "Parking Scheduler" buttons {"OK"} default button 1 giving up after 15
end run
"""

_BANNER = """
on run argv
    display notification (item 2 of argv) with title "Parking Scheduler" subtitle (item 1 of argv)
end run
"""

_FAILURES = {
    "DAILY_LIMIT_REACHED": "Passport reports that today's parking limit has been reached.",
    "PARKING_NOT_ALLOWED": "Parking not allowed by Passport. Check local restrictions.",
    "AUTH_REQUIRED": "Sign-in failed. Check your Passport account.",
    "ZONE_NOT_FOUND": "Could not verify the parking zone. Check the zone number.",
    "VEHICLE_NOT_FOUND": "Could not select the vehicle. Check your saved vehicles.",
    "CHECKOUT_MISMATCH": "Check the zone, duration, and fee. One or more details could not be verified.",
    "PAYMENT_BOUNDARY": "Stopped before payment. Check your parking status.",
    "UNEXPECTED_LAYOUT": "An unexpected page or dialog appeared. Check Passport.",
    "BROWSER_FAILURE": "Browser error. Check your connection and browser.",
    "DUPLICATE_TASK": "Another browser task overlaps this vehicle.",
    "EXPIRED": "The task expired before it could run.",
}


def notification_text(task: ScheduledTask) -> tuple[str, str]:
    """Build a short, allowlisted message suitable for a lock screen."""
    note = task.execution_note or ""
    code = note.partition(":")[0]
    label = f"Zone {task.zone_number} · Scheduled for {task.local_time():%H:%M %Z}"
    if task.executor == "auto_pay" and code == "PAID" and task.status == SUCCEEDED:
        message = f"Payment confirmed. Parking session verified for {task.duration_minutes} minutes."
    elif task.executor == "auto_pay" and code == "PAYMENT_UNKNOWN":
        message = "Payment status unknown. Check Passport. Do not retry."
    elif note == INTERRUPTED_NOTE:
        message = "The previous run was interrupted. No retry was attempted. Check your parking status."
    elif task.executor == "dry_run":
        result = "completed" if task.status == SUCCEEDED else "failed"
        message = f"Dry run {result}. No parking session was started. No payment was made."
    elif task.status != SUCCEEDED:
        message = _FAILURES.get(code, "Task failed. Check the task log.") + " No payment was made."
    elif code == "PAYMENT_NOT_REQUIRED":
        message = "Passport says no payment is required right now. No parking session was started."
    elif code == "PREPARED":
        message = f"Prepared a {task.duration_minutes}-minute task. No parking session was started. No payment was made."
    else:
        message = "Review the task log and confirm your parking status."
    return label, message


def notify_task(task: ScheduledTask, *, banner: bool = False) -> None:
    """Show a temporary dialog or request a macOS notification banner."""
    subprocess.run(
        ["/usr/bin/osascript", "-e", _BANNER if banner else _DIALOG, *notification_text(task)],
        check=True, timeout=5 if banner else 20, capture_output=True,
    )


def notify_low_battery(percent: int) -> None:
    """Show a bounded local alert without interrupting the scheduling loop."""
    try:
        subprocess.run(
            ["/usr/bin/osascript", "-e", _DIALOG, f"Low battery ({percent}%)",
             "Connect power to keep your Mac awake for scheduled tasks."],
            timeout=20, capture_output=True,
        )
    except (OSError, subprocess.SubprocessError):
        pass
