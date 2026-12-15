"""Resolve one local history entry after checking Passport. Never contact the provider."""

import sqlite3
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from scheduling.model import ValidationError, format_money, parse_charge_cents
from scheduling.payment_history import PaymentHistory, history_path
from scheduling.store import DEFAULT_DATABASE, TaskStore


def reconcile(history):
    row = history.unresolved()
    if not row:
        print("No unresolved payment attempt.")
        return
    when = datetime.fromisoformat(row["recorded_at"]).astimezone(ZoneInfo("America/New_York"))
    print(f"Local attempt at {when:%Y-%m-%d %H:%M %Z}, zone {row['zone']}, "
          f"{row['minutes']} minutes, quoted {format_money(row['cents'])}.")
    print("Check the actual Passport receipt, vehicle and session. If uncertain, press Enter. "
          "Never enter card details. This updates local history only.")
    answer = input("Type RECEIPT for a confirmed payment or NO CHARGE for a verified rejection: ")
    if answer == "RECEIPT":
        total = parse_charge_cents(input("Receipt total in USD: "))
        if total != row["cents"]:
            print("Total mismatch. Attempt remains unresolved.")
            return
        reference = input("Passport receipt reference: ").strip()
        if not reference:
            return
        history.reconcile(row["task_id"], total=total, reference=reference)
        print("Receipt recorded.")
    elif answer == "NO CHARGE":
        print("A missing receipt or a timeout cannot establish that the charge failed.")
        if input("Type VERIFIED DECLINED only if Passport confirmed no charge: ") == "VERIFIED DECLINED":
            history.reconcile(row["task_id"], total=0)
            print("Marked as not charged. No retry was started.")


def main():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return 1
    try:
        reconcile(PaymentHistory(history_path(DEFAULT_DATABASE)))
        TaskStore().sync_confirmed_payments(datetime.now().astimezone())
    except (ValidationError, ValueError, sqlite3.Error, OSError, EOFError, KeyboardInterrupt):
        print("Could not verify the update. Check local history before proceeding.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
