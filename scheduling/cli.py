"""Command-line scheduling.

The default run is a dry run and does not open a browser. Browser
preparation runs only when both --executor browser and --allow-browser
are passed, and that path stops before payment.
"""

import argparse
import sys
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from scheduling.executor import build_executor
from scheduling.launchd import (
    install_agent,
    install_summary,
    render_plist,
    scheduler_status,
    uninstall_agent,
    uninstall_summary,
)
from scheduling.model import (
    DEFAULT_TIMEZONE,
    PENDING,
    STATUSES,
    SchedulingError,
    ValidationError,
    format_details,
    format_summary,
    format_when,
    plan_task,
)
from scheduling.notifications import notify_task
from scheduling.runner import run_due
from scheduling.store import DEFAULT_DATABASE, TaskStore


def main(argv: list[str] | None = None) -> int:
    """Run one task or scheduler command. Return a process exit code."""
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "dashboard":
            from dashboard.server import main as dashboard_main

            return dashboard_main()
        if args.command == "scheduler":
            return _scheduler(args)
        if args.command == "task":
            store = TaskStore(args.db or DEFAULT_DATABASE)
            if args.task_command == "create":
                return _create(args, store)
            if args.task_command == "list":
                return _list(args, store)
            if args.task_command == "show":
                return _show(args, store)
            if args.task_command == "cancel":
                return _cancel(args, store)
            parser.error("Choose create, list, show, or cancel.")
    except SchedulingError as error:
        print(error)
        return 1
    parser.error("Choose task or scheduler.")
    return 2


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--db",
        type=Path,
        help="SQLite file to use. The default is data/tasks.sqlite, which Git ignores.",
    )

    parser = argparse.ArgumentParser(
        prog="python main.py",
        description=(
            "Save a local parking task, or dry-run due tasks on this Mac. "
            "Browser preparation is off unless you pass --executor browser --allow-browser. "
            "These commands do not pay."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("dashboard", help="Open the dashboard on this Mac.")
    task = commands.add_parser("task", help="Create, list, show, or cancel a saved task.")
    actions = task.add_subparsers(dest="task_command", required=True)

    create = actions.add_parser(
        "create",
        parents=[common],
        help="Save a new pending task after you confirm it.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Check the details, print a summary, and save only after confirmation.\n"
            "Pass --yes to accept that summary without a prompt."
        ),
        epilog=(
            'Example:\n'
            '  python main.py task create --zone 6840 --vehicle "Blue Car" '
            '--minutes 120 --at "2030-06-15 18:00" --max-charge 12.50 --yes'
        ),
    )
    create.add_argument("--zone", required=True, help="Parking zone number.")
    create.add_argument("--vehicle", required=True, help="Exact saved-vehicle label.")
    create.add_argument("--minutes", required=True, type=int, help="Duration in minutes.")
    create.add_argument("--at", required=True, help='Local date and time, like "2030-06-15 18:00".')
    create.add_argument(
        "--timezone",
        default=DEFAULT_TIMEZONE,
        help=f"IANA timezone. Default: {DEFAULT_TIMEZONE}.",
    )
    create.add_argument(
        "--fold",
        choices=("first", "second"),
        help="Required only when daylight saving time makes the clock time happen twice.",
    )
    create.add_argument(
        "--max-charge",
        help="Optional maximum charge in dollars, such as 12.50. Payment is not run.",
    )
    create.add_argument(
        "--yes",
        action="store_true",
        help="Save after printing the summary, without asking again.",
    )

    listing = actions.add_parser("list", parents=[common], help="List saved tasks.")
    listing.add_argument("--status", choices=STATUSES, help="Show only this status.")

    show = actions.add_parser("show", parents=[common], help="Show one task.")
    show.add_argument("task_id", help="Task id from create or list.")

    cancel = actions.add_parser(
        "cancel",
        parents=[common],
        help="Cancel a pending task after confirmation.",
    )
    cancel.add_argument("--series", action="store_true", help="Stop all future occurrences.")
    cancel.add_argument("task_id", help="Task id to cancel.")
    cancel.add_argument(
        "--yes",
        action="store_true",
        help="Cancel after printing the summary, without asking again.",
    )

    scheduler = commands.add_parser(
        "scheduler",
        help="Dry-run due tasks, or install the macOS launchd agent.",
    )
    scheduler_actions = scheduler.add_subparsers(dest="scheduler_command", required=True)
    run = scheduler_actions.add_parser(
        "run",
        parents=[common],
        help="Run pending tasks whose scheduled time has passed.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Claim each due task and dry-run it. The dry run writes a log and "
            "does not open Passport. Browser preparation requires both "
            "--executor browser and --allow-browser, and it stops before payment."
        ),
        epilog=(
            "Example:\n"
            "  python main.py scheduler run --db /tmp/parking-dry-run.sqlite "
            '--now "2030-06-15T22:05:00+00:00"\n\n'
            "Browser preparation is a separate opt-in. Use a temporary database. "
            "It does not pay, and it is not part of the launchd agent."
        ),
    )
    run.add_argument(
        "--executor",
        default="dry_run",
        help=(
            "Execution method. dry_run is the default and does not open Passport. "
            "browser prepares a session only with --allow-browser, and it does not pay."
        ),
    )
    run.add_argument(
        "--allow-browser",
        action="store_true",
        help="Opt in to browser preparation. This can open Passport and stops before payment.",
    )
    run.add_argument(
        "--allow-profile",
        action="store_true",
        help=(
            "Reuse the saved Passport browser profile. Off by default. "
            "This alone does not type a password."
        ),
    )
    run.add_argument(
        "--auto-login",
        action="store_true",
        help="Restore Passport session, then try Keychain once. Requires --allow-profile.",
    )
    run.add_argument(
        "--allow-saved-tasks",
        action="store_true",
        help=(
            "Let a browser run use data/tasks.sqlite. "
            "Without this flag, point --db at a temporary file."
        ),
    )
    run.add_argument(
        "--notify",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Send macOS task results. On by default for the main database only.",
    )
    run.add_argument(
        "--notification-style",
        choices=("dialog", "banner"),
        default="dialog",
        help="Use a 15-second pop-up or a Notification Center banner.",
    )
    run.add_argument(
        "--now",
        help=(
            'Test clock with a timezone, like "2030-06-15T22:05:00+00:00". '
            "Omit this when launchd runs the scheduler."
        ),
    )
    install = scheduler_actions.add_parser(
        "install",
        help="Install and load the launchd agent for this user.",
    )
    install.add_argument(
        "--yes",
        action="store_true",
        help="Install after printing the summary, without asking again.",
    )
    uninstall = scheduler_actions.add_parser(
        "uninstall",
        help="Unload the launchd agent and delete its file.",
    )
    uninstall.add_argument(
        "--yes",
        action="store_true",
        help="Remove the agent after printing the summary, without asking again.",
    )
    scheduler_actions.add_parser("status", help="Show whether launchd has loaded the agent.")
    scheduler_actions.add_parser(
        "print-plist",
        help="Print the launchd agent file without installing it.",
    )
    return parser


def _scheduler(args) -> int:
    if args.scheduler_command == "run":
        return _run(args)
    if args.scheduler_command == "install":
        return _install(args)
    if args.scheduler_command == "uninstall":
        return _uninstall(args)
    if args.scheduler_command == "status":
        code, message = scheduler_status()
        _print_block(message)
        return code
    if args.scheduler_command == "print-plist":
        print(render_plist(), end="")
        return 0
    return 2


def _run(args) -> int:
    if args.auto_login and (args.executor != "browser" or not args.allow_profile):
        raise SchedulingError("--auto-login requires --executor browser and --allow-profile.")
    if args.executor == "browser":
        _require_browser_opt_in(args)
    now = datetime.now(timezone.utc) if args.now is None else _parse_clock(args.now)
    store = TaskStore(args.db or DEFAULT_DATABASE)
    executor = build_executor(args.executor, allow_profile=args.allow_profile, auto_login=args.auto_login)
    enabled = args.notify if args.notify is not None else store.path.resolve() == DEFAULT_DATABASE.resolve()
    notify = partial(notify_task, banner=args.notification_style == "banner") if enabled else None
    run_due(store, executor, now, notify=notify)
    return 0


def _require_browser_opt_in(args) -> None:
    """Refuse a browser run that was not explicitly allowed.

    This returns before any task is claimed and before Playwright starts.
    The default database stays untouched unless --allow-saved-tasks is set.
    """
    if not args.allow_browser:
        raise SchedulingError(
            "Browser preparation is off. Pass --executor browser --allow-browser to opt in. "
            "It does not pay, and the launchd agent does not use it."
        )
    database = args.db or DEFAULT_DATABASE
    if database.resolve() == DEFAULT_DATABASE.resolve() and not args.allow_saved_tasks:
        raise SchedulingError(
            "Browser preparation will not use the saved task database unless you pass "
            "--allow-saved-tasks. Point --db at a temporary file for a test."
        )


def _install(args) -> int:
    if not _accepted(
        install_summary(),
        "Install the scheduler?",
        args.yes,
        "Scheduler was not installed.",
    ):
        return 1
    print(install_agent())
    return 0


def _uninstall(args) -> int:
    if not _accepted(
        uninstall_summary(),
        "Remove the scheduler?",
        args.yes,
        "Scheduler was not removed.",
    ):
        return 1
    print(uninstall_agent())
    return 0


def _accepted(summary: str, question: str, yes: bool, declined: str) -> bool:
    if yes:
        print(summary)
        return True
    decision = _ask(summary, question)
    if decision == "unavailable":
        print(f"{declined} Pass --yes to continue without a prompt.")
        return False
    if decision != "yes":
        print(declined)
        return False
    return True


def _parse_clock(value: str) -> datetime:
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValidationError(
            'The clock needs to look like "2030-06-15T22:05:00+00:00".'
        ) from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValidationError("The clock needs a timezone.")
    return parsed


def _print_block(message: str) -> None:
    if message.endswith("\n"):
        print(message, end="")
    else:
        print(message)


def _create(args, store: TaskStore) -> int:
    task = plan_task(
        zone_number=args.zone,
        vehicle=args.vehicle,
        duration_minutes=args.minutes,
        when=args.at,
        timezone_name=args.timezone,
        max_charge=args.max_charge,
        fold=args.fold,
        now=datetime.now(timezone.utc),
    )
    summary = format_summary(task)
    if args.yes:
        print(summary)
    else:
        decision = _ask(summary, "Save this task?")
        if decision == "unavailable":
            print("Task was not saved. Pass --yes to save without a prompt.")
            return 1
        if decision != "yes":
            print("Task was not saved.")
            return 1
    store.add(task, prevent_duplicate=True)
    print(f"Task saved: {task.id}")
    print(f"Database: {store.path}")
    return 0


def _list(args, store: TaskStore) -> int:
    tasks = store.list_tasks(args.status)
    if not tasks:
        print("No saved tasks.")
        return 0
    for task in tasks:
        print(f"{task.id}  {task.status:<9} zone {task.zone_number:<6} {format_when(task)}  {task.vehicle}")
    return 0


def _show(args, store: TaskStore) -> int:
    print(format_details(store.get(args.task_id)))
    return 0


def _cancel(args, store: TaskStore) -> int:
    task = store.get(args.task_id)
    if task.status != PENDING:
        print(f"This task is already {task.status}.")
        return 1
    summary = format_details(task) + "\nCanceling does not open Passport."
    if task.repeat_days:
        summary += ("\nThis stops the entire series." if args.series
                    else "\nThis skips one occurrence. Use --series to stop repeating.")
    if args.yes:
        print(summary)
    else:
        decision = _ask(summary, "Cancel this task?")
        if decision == "unavailable":
            print("Task was not canceled. Pass --yes to cancel without a prompt.")
            return 1
        if decision != "yes":
            print("Task was not canceled.")
            return 1
    updated = store.cancel(task.id, stop_series=args.series)
    print(f"Task canceled: {updated.id}")
    return 0


def _ask(summary: str, question: str) -> str:
    """Print the summary and return yes, no, or unavailable."""
    print(summary)
    if not _can_prompt():
        return "unavailable"
    answer = input(f"{question} [y/N] ")
    if answer.strip().lower() in {"y", "yes"}:
        return "yes"
    return "no"


def _can_prompt() -> bool:
    return sys.stdin.isatty()
