"""Optional private phone access through a dedicated Tailscale Serve proxy."""

import argparse
import json
import os
import re
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from dashboard.phone_approval import PhoneApproval
from scheduling.store import DEFAULT_DATABASE

CONFIG = DEFAULT_DATABASE.parent / "mobile.json"
PORT = 8766
WRITES = {"/api/mobile/passkey", "/api/mobile/review", "/api/mobile/finish",
          "/api/tasks", "/api/cancel", "/api/power"}
READS = {"/", "/index.html", "/app.css", "/app.js", "/street.svg", "/apple-touch-icon.png",
         "/analytics.html", "/analytics.css", "/analytics.js",
         "/api/tasks", "/api/payment-history", "/api/power", "/api/analytics"}


def policy(host, login):
    if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+\.ts\.net(?::8443)?", host):
        raise ValueError("Use the full private .ts.net hostname with optional port 8443.")
    if not re.fullmatch(r"[A-Za-z0-9._+@-]{1,254}", login):
        raise ValueError("Enter the exact Tailscale login for one user.")
    return {"host": host, "login": login}


def allowed(headers, method, path, settings):
    # Trust Serve's sanitized identity header only on this dedicated loopback listener.
    if headers.get_all("Tailscale-User-Login") != [settings["login"]]:
        return False
    if headers.get_all("Host") != [settings["host"]]:
        return False
    origin = headers.get_all("Origin")
    if origin and origin != ["https://" + settings["host"]]:
        return False
    if headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
        return False
    if method == "GET":
        return path in READS or bool(re.fullmatch(r"/api/activity/[a-zA-Z0-9_-]+", path))
    return method == "POST" and bool(origin) and path in WRITES


class Bridge:
    """Keep the scheduler independent of optional mobile configuration errors."""

    def __init__(self, dashboard, handler, config=CONFIG, port=PORT):
        self.dashboard, self.handler = dashboard, handler
        self.config, self.port = config, port
        self.listener = None

    def settings(self):
        try:
            if self.config.is_symlink() or self.config.stat().st_mode & 0o077:
                return None
            data = json.loads(self.config.read_text())
            return policy(data["host"], data["login"])
        except (OSError, ValueError, TypeError, KeyError):
            return None

    def refresh(self):
        settings = self.settings()
        if self.listener and self.listener.settings != settings:
            self.close()
        if not settings or self.listener:
            return
        try:
            listener = ThreadingHTTPServer(("127.0.0.1", self.port), self.handler)
        except OSError:
            return
        listener.approval = PhoneApproval(self.config, settings)
        listener.desktop = self.dashboard
        listener.settings = settings
        listener.current = self.settings
        try:
            Thread(target=listener.serve_forever, args=(0.15,), daemon=True).start()
        except RuntimeError:
            listener.server_close()
            return
        self.listener = listener

    def close(self):
        if self.listener:
            self.listener.shutdown()
            self.listener.server_close()
            self.listener = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    enable = sub.add_parser("enable")
    enable.add_argument("host")
    enable.add_argument("login")
    sub.add_parser("disable")
    sub.add_parser("status")
    args = parser.parse_args()
    if args.action == "enable":
        try:
            settings = policy(args.host, args.login)
            CONFIG.parent.mkdir(parents=True, exist_ok=True)
            with os.fdopen(os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                json.dump(settings, f)
        except FileExistsError:
            parser.error("Disable the previous configuration before enabling a new one.")
        except ValueError as exc:
            parser.error(str(exc))
        print("Phone access configured. Check the dashboard service before starting Serve.")
    elif args.action == "disable":
        CONFIG.unlink(missing_ok=True)
        print("Mobile access disabled. Remove the corresponding Serve route separately.")
    else:
        print("Configuration present." if CONFIG.exists() else "Disabled.")


if __name__ == "__main__":
    main()
