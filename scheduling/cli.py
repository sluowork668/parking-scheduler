"""Command-line scheduling. This does not open a browser."""

import argparse
import sys
from datetime import datetime, timezone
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
from scheduling.runner import run_due
from scheduling.store import DEFAULT_DATABASE, TaskStore


def main(argv: list[str] | None = None) -> int:
    """Run one task or scheduler command. Return a process exit code."""
    parser = _parser()
    args = parser.parse_args(argv)
    try:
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
            "These commands do not open Passport, sign in, or pay."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)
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
            "Claim each due task and dry-run it. The dry run writes a log. "
            "It does not open Passport, sign in, or pay."
        ),
        epilog=(
            "Example:\n"
            "  python main.py scheduler run --db /tmp/parking-dry-run.sqlite "
            '--now "2030-06-15T22:05:00+00:00"'
        ),
    )
    run.add_argument(
        "--executor",
        default="dry_run",
        help="Execution method. Only dry_run is available, and it does not pay.",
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
    now = datetime.now(timezone.utc) if args.now is None else _parse_clock(args.now)
    store = TaskStore(args.db or DEFAULT_DATABASE)
    run_due(store, build_executor(args.executor), now)
    return 0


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
    store.add(task)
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
    updated = store.cancel(task.id)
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
