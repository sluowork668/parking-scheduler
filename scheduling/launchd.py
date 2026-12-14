"""Install the macOS launchd agent that checks for due tasks.

This is a per-user LaunchAgent. It runs only in a logged-in graphical
session. launchd starts it about once a minute while the Mac is awake,
once when the agent loads, and once when the Mac wakes from sleep.
Missed minutes during sleep are coalesced into that one wake-up run.

launchd does not run while the Mac is asleep, and it does not run while
the Mac is powered off. It also does not wake the Mac. The Python command
it starts is a dry run: it reads SQLite and writes a log. It does not open
Passport or pay. Do not add --executor browser to this agent. Browser
preparation is a manual opt-in and is not part of launchd.
"""

import os
import plistlib
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from scheduling.model import SchedulingError

LABEL = "com.parking-agent.scheduler"


@dataclass(frozen=True)
class CommandResult:
    """Output from one launchctl command."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


def project_root() -> Path:
    """Return the project directory."""
    return Path(__file__).resolve().parent.parent


def scheduler_python(root: Path | None = None) -> Path:
    """Return the interpreter launchd should run.

    Prefer the project's virtual environment, and keep its path even when
    that file is a symlink. Resolving the symlink would skip the virtual
    environment's installed packages.
    """
    project = project_root() if root is None else root
    venv_python = project / ".venv" / "bin" / "python"
    if venv_python.exists():
        return venv_python.absolute()
    return Path(sys.executable).absolute()


def plist_path(agents_dir: Path | None = None) -> Path:
    """Return where this user's LaunchAgent file is installed."""
    directory = Path.home() / "Library" / "LaunchAgents" if agents_dir is None else agents_dir
    return directory / f"{LABEL}.plist"


def log_paths(root: Path | None = None) -> tuple[Path, Path]:
    """Return the standard output and error logs, both under data/."""
    project = project_root() if root is None else root
    data = project / "data"
    return data / "scheduler.log", data / "scheduler.err.log"


def agent_plist(root: Path, python: Path) -> dict:
    """Build the launchd agent as a dictionary.

    StartInterval is the wrong timer here: macOS misses that firing when
    the Mac is asleep. A calendar interval is run once on wake, and several
    missed minutes become one run. RunAtLoad covers the next login after
    the Mac was shut down. Nothing runs during the shutdown itself.
    """
    stdout, stderr = log_paths(root)
    return {
        "Label": LABEL,
        "ProgramArguments": [
            str(python),
            str(root / "main.py"),
            "scheduler",
            "run",
            "--db",
            str(root / "data" / "tasks.sqlite"),
        ],
        "WorkingDirectory": str(root),
        "RunAtLoad": True,
        "StartCalendarInterval": [{"Minute": minute} for minute in range(60)],
        "StandardOutPath": str(stdout),
        "StandardErrorPath": str(stderr),
        "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"},
    }


def render_plist(root: Path | None = None, python: Path | None = None) -> str:
    """Return the agent file as XML. This does not install it."""
    project = project_root() if root is None else root
    interpreter = scheduler_python(project) if python is None else python
    text = plistlib.dumps(
        agent_plist(project, interpreter),
        fmt=plistlib.FMT_XML,
        sort_keys=False,
    ).decode("utf-8")
    if not text.endswith("\n"):
        text += "\n"
    return text


def install_summary() -> str:
    """Describe what install will change, before it asks for confirmation."""
    root = project_root()
    stdout, stderr = log_paths(root)
    return "\n".join(
        [
            "Install the Parking Scheduler launch agent for this Mac user.",
            f"  Launch agent: {plist_path()}",
            f"  Python: {scheduler_python(root)}",
            "  Check: every minute while you are logged in and the Mac is awake",
            "  Also checks: when the agent loads, and once when the Mac wakes from sleep",
            f"  Log: {stdout}",
            f"  Errors: {stderr}",
            "This dry-runs due tasks. It does not open Passport or pay.",
            "It does not run browser preparation.",
            "It does not run while the Mac is asleep, and it does not run while the Mac is powered off.",
            "It does not wake the Mac.",
        ]
    )


def uninstall_summary() -> str:
    """Describe what uninstall will remove."""
    return "\n".join(
        [
            "Remove the Parking Scheduler launch agent for this Mac user.",
            f"  Launch agent: {plist_path()}",
            "Saved tasks stay in the database. This does not open Passport.",
        ]
    )


def install_agent(
    *,
    agents_dir: Path | None = None,
    launchctl_run: Callable[[list[str]], CommandResult] | None = None,
    uid: int | None = None,
    root: Path | None = None,
    python: Path | None = None,
) -> str:
    """Write the LaunchAgent and load it into this user's graphical session."""
    project = project_root() if root is None else root
    interpreter = scheduler_python(project) if python is None else python
    path = plist_path(agents_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    (project / "data").mkdir(parents=True, exist_ok=True)
    path.write_text(render_plist(project, interpreter), encoding="utf-8")

    run = run_launchctl if launchctl_run is None else launchctl_run
    user_id = os.getuid() if uid is None else uid
    domain = f"gui/{user_id}"
    loaded = run(["bootstrap", domain, str(path)])
    if loaded.returncode != 0:
        run(["bootout", domain, str(path)])
        loaded = run(["bootstrap", domain, str(path)])
    if loaded.returncode != 0:
        detail = _detail(loaded) or "launchctl bootstrap failed."
        raise SchedulingError(
            f"Could not load the scheduler. The agent file was written to {path}. {detail}"
        )
    enabled = run(["enable", f"{domain}/{LABEL}"])
    if enabled.returncode != 0:
        detail = _detail(enabled) or "launchctl enable failed."
        raise SchedulingError(f"Could not enable the scheduler. {detail}")

    stdout, stderr = log_paths(project)
    return "\n".join(
        [
            "Scheduler installed.",
            f"  Launch agent: {path}",
            f"  Label: {LABEL}",
            "It checks about once a minute while you are logged in and this Mac is awake.",
            "It also checks when it loads, and once when the Mac wakes from sleep.",
            "It does not run while the Mac is asleep or powered off.",
            f"  Log: {stdout}",
            f"  Errors: {stderr}",
            "This does not open Passport or pay.",
            "It does not run browser preparation.",
        ]
    )


def uninstall_agent(
    *,
    agents_dir: Path | None = None,
    launchctl_run: Callable[[list[str]], CommandResult] | None = None,
    uid: int | None = None,
) -> str:
    """Unload the LaunchAgent and delete its file. Saved tasks are kept."""
    path = plist_path(agents_dir)
    run = run_launchctl if launchctl_run is None else launchctl_run
    user_id = os.getuid() if uid is None else uid
    result = run(["bootout", f"gui/{user_id}", str(path)])
    removed = path.exists()
    if removed:
        path.unlink()
    if result.returncode != 0 and not removed:
        detail = _detail(result)
        message = "The scheduler is not installed."
        if detail:
            message = f"{message} {detail}"
        raise SchedulingError(message)
    if result.returncode != 0:
        detail = _detail(result) or "launchctl could not unload the scheduler."
        return f"{detail}\nRemoved {path}"
    return f"Scheduler removed: {path}"


def scheduler_status(
    *,
    launchctl_run: Callable[[list[str]], CommandResult] | None = None,
    uid: int | None = None,
) -> tuple[int, str]:
    """Return whether launchd has loaded this agent, plus text to print."""
    run = run_launchctl if launchctl_run is None else launchctl_run
    user_id = os.getuid() if uid is None else uid
    result = run(["print", f"gui/{user_id}/{LABEL}"])
    if result.returncode != 0:
        detail = _detail(result)
        message = (
            "The scheduler is not loaded. "
            "Install it with: python main.py scheduler install --yes"
        )
        if detail:
            message = f"{message}\n{detail}"
        return 1, message
    if result.stdout.strip():
        return 0, result.stdout
    return 0, "The scheduler is loaded."


def run_launchctl(args: list[str]) -> CommandResult:
    """Run one launchctl command without a shell."""
    completed = subprocess.run(
        ["launchctl", *args],
        check=False,
        capture_output=True,
        text=True,
    )
    return CommandResult(completed.returncode, completed.stdout, completed.stderr)


def _detail(result: CommandResult) -> str:
    return result.stderr.strip() or result.stdout.strip()
