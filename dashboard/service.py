"""Manage the per-user Parking Scheduler dashboard LaunchAgent on macOS."""

import argparse
import json
import os
import plistlib
import re
import sys
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path

from dashboard.server import HOST, PORT, SERVICE_LABEL as LABEL
from scheduling.launchd import project_root, run_launchctl, scheduler_python

AGENT = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
DOMAIN = f"gui/{os.getuid()}"
TARGET = f"{DOMAIN}/{LABEL}"


def agent_plist(root):
    return {
        "Label": LABEL,
        "ProgramArguments": [str(scheduler_python(root)), "-m", "dashboard.service", "run"],
        "WorkingDirectory": str(root),
        "LimitLoadToSessionType": "Aqua",
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "Umask": 0o077,
        # Avoid retaining provider text, task labels or credentials in console logs.
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
    }


def health():
    conn = HTTPConnection(HOST, PORT, timeout=2)
    try:
        conn.request("GET", "/api/service")
        response = conn.getresponse()
        if response.status == 200:
            state = json.loads(response.read(2048))
            if isinstance(state, dict) and state.get("name") == LABEL:
                return state
    except (ValueError, HTTPException, OSError):
        pass
    finally:
        conn.close()
    return {}


def running():
    job = run_launchctl(["print", TARGET])
    pid = re.search(r"^\s*pid = (\d+)\s*$", job.stdout, re.M)
    if job.returncode or not pid:
        return False
    state = health()
    return (state.get("pid") == int(pid[1]) and state.get("online") is True
            and state.get("background") is True)


def install():
    root = project_root()
    payload = plistlib.dumps(agent_plist(root))
    if AGENT.is_symlink() or (AGENT.exists() and AGENT.read_bytes() != payload):
        raise RuntimeError("A different dashboard agent already exists. Check its configuration.")
    if running():
        return
    if not run_launchctl(["print", TARGET]).returncode:
        raise RuntimeError("Dashboard agent already loaded. Check service status before reinstalling.")
    (root / "data").mkdir(exist_ok=True)
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    created = not AGENT.exists()
    loaded = False
    try:
        if created:
            with AGENT.open("xb") as file:
                file.write(payload)
        if run_launchctl(["enable", TARGET]).returncode:
            raise RuntimeError("Could not enable the dashboard LaunchAgent.")
        result = run_launchctl(["bootstrap", DOMAIN, str(AGENT)])
        if result.returncode:
            raise RuntimeError("Could not load the dashboard LaunchAgent. " + result.stderr.strip())
        loaded = True
        for _ in range(30):
            if running():
                return
            time.sleep(0.4)
        raise RuntimeError("Dashboard did not start. Check port 8765 and access to the project folder.")
    except BaseException:
        if loaded:
            run_launchctl(["bootout", TARGET])
        if created and AGENT.exists() and AGENT.read_bytes() == payload:
            AGENT.unlink()
        raise


def uninstall():
    if AGENT.is_symlink() or not AGENT.exists() or plistlib.loads(AGENT.read_bytes()) != agent_plist(project_root()):
        raise RuntimeError("No matching agent file found for this project.")
    if not run_launchctl(["print", TARGET]).returncode:
        if run_launchctl(["bootout", TARGET]).returncode:
            raise RuntimeError("Could not unload the dashboard. The agent file was kept.")
    AGENT.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "uninstall", "status", "run", "print-plist"))
    action = parser.parse_args().action
    if action == "run":
        from dashboard.server import main as serve
        return serve(background=True)
    if action == "print-plist":
        print(plistlib.dumps(agent_plist(project_root())).decode())
        return 0
    if sys.platform != "darwin":
        parser.error("The dashboard LaunchAgent requires macOS.")
    try:
        if action == "install":
            install()
            print("Dashboard running in the background. Open http://127.0.0.1:8765/")
        elif action == "uninstall":
            uninstall()
            print("Dashboard agent removed. Saved tasks and receipts were retained.")
        elif running():
            print("Dashboard background service online.")
        else:
            print("Dashboard background service unavailable.")
            return 1
    except (OSError, RuntimeError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
