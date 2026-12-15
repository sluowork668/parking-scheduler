"""Wait for the user to lock macOS and run only the offline browser fixture."""

import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path


def locked():
    data = plistlib.loads(subprocess.check_output(["/usr/sbin/ioreg", "-a", "-n", "Root", "-d", "1"]))
    sessions = [s for s in data["IOConsoleUsers"] if s.get("kCGSSessionOnConsoleKey")]
    return len(sessions) == 1 and bool(sessions[0].get("CGSSessionScreenIsLocked"))


def main():
    print("Waiting up to three minutes for screen lock. Offline test only.", flush=True)
    deadline = time.monotonic() + 180
    while not locked():
        if time.monotonic() >= deadline:
            print("No screen lock detected. Test did not run.")
            return 2
        time.sleep(1)
    print("Lock detected. Starting isolated Chromium.", flush=True)
    root = Path(__file__).resolve().parent.parent
    proc = subprocess.Popen(
        [sys.executable, "-m", "pytest", "-q", "--tb=short",
         "tests/test_auto_pay.py::test_full_offline_flow"],
        cwd=root, env=dict(os.environ, PARKING_LOCKED_DEMO="1"))
    stayed_locked = True
    while proc.poll() is None:
        stayed_locked &= locked()
        time.sleep(0.25)
    if not stayed_locked or not locked():
        print("Lock not maintained. Result inconclusive.")
        return 2
    print("Screen stayed locked throughout the test.")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
