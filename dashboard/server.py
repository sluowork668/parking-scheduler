"""Local scheduling UI. Report sync never opens checkout."""

from dataclasses import replace
import json
import os
import sqlite3
import webbrowser
from threading import Event, Thread
from auto_pay import approve_once, serve_payments, validate_terms
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import unquote
from zoneinfo import ZoneInfo

from dashboard import mobile, passport_sync
from dashboard.power import PowerManager
from scheduling.activity import timeline
from scheduling.analytics import import_history
from scheduling.model import DEFAULT_TIMEZONE, SchedulingError, plan_task
from scheduling.payment_history import PaymentHistory, history_path
from scheduling.store import DEFAULT_DATABASE, TaskNotFound, TaskStore

ASSETS = Path(__file__).parent
TYPES = {"analytics.html": "text/html", "analytics.css": "text/css", "analytics.js": "text/javascript",
         "index.html": "text/html", "app.css": "text/css", "app.js": "text/javascript",
         "street.svg": "image/svg+xml", "apple-touch-icon.png": "image/png"}
HOST = "127.0.0.1"
PORT = 8765
SERVICE_LABEL = "com.parking-scheduler.dashboard"


def public_task(task):
    # Keep historical preparation notes readable after removing the review action.
    note = task.execution_note
    if note and note.startswith("PREPARED:"):
        note = note.replace("Manual review required. ", "")
    return dict(keepAwake=task.keep_awake, autoPay=bool(task.payment_approval), repeatDays=task.repeat_days, id=task.id, zone=task.zone_number, vehicle=task.vehicle,
                minutes=task.duration_minutes, scheduled=task.scheduled_at.isoformat(),
                timezone=task.timezone, status=task.status, executor=task.executor,
                note=note, maxCharge=task.max_charge_cents,
                started=task.started_at.isoformat() if task.started_at else None)


class Dashboard(ThreadingHTTPServer):
    @property
    def auto_pay_available(self):
        return self.enable_payments and bool(self.worker and self.worker.is_alive())

    def __init__(self, database=DEFAULT_DATABASE, port=PORT, *, enable_payments=False):
        self.enable_payments = enable_payments
        self.worker = None
        self.bridge = None
        self.background = False
        self.store = TaskStore(database)
        self.history = PaymentHistory(history_path(database))
        self.power = PowerManager(self.store)
        super().__init__((HOST, port), Handler)
        self.address = f"{HOST}:{self.server_port}"


    def service_actions(self):
        if self.background and self.worker is not None and not self.worker.is_alive():
            raise RuntimeError("Dashboard worker exited.")
        self.power.tick()
        if self.bridge:
            self.bridge.refresh()

    def server_close(self):
        if self.bridge:
            self.bridge.close()
        self.power.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    remote = False

    @property
    def desktop(self):
        return self.server

    def log_message(self, *args):
        pass

    def reply(self, status, data, mime="application/json"):
        payload = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if not self.remote and self.headers.get("Host") != self.desktop.address:
            return self.reply(403, {})
        if self.path == "/api/service":
            return self.reply(200, dict(name=SERVICE_LABEL,
                                        pid=os.getpid(), online=self.desktop.auto_pay_available,
                                        background=self.desktop.background))
        if self.path == "/api/power":
            self.desktop.power.tick()
            return self.reply(200, self.desktop.power.snapshot())
        if self.path == "/api/analytics":
            try:
                data = self.desktop.history.read(analytics=True)
                return self.reply(200, dict(remote=self.remote, today=datetime.now(ZoneInfo(DEFAULT_TIMEZONE)).date().isoformat(),
                                            lastSync=passport_sync.last_sync(self.desktop.history.path),
                                            receipts=[r for r in data["payments"] if r["outcome"] == "paid"]))
            except (sqlite3.Error, OSError, ValueError):
                return self.reply(503, {"error": "Analytics unavailable."})
        if self.path == "/api/payment-history":
            try:
                return self.reply(200, self.desktop.history.read())
            except (sqlite3.Error, OSError):
                return self.reply(503, {"error": "Payment history unavailable."})
        if self.path.startswith("/api/activity/"):
            try:
                task, events = self.desktop.store.activity(unquote(self.path[len("/api/activity/"):]))
            except TaskNotFound:
                return self.reply(404, {"error": "Task not found."})
            except sqlite3.Error:
                return self.reply(503, {"error": "Activity log unavailable."})
            return self.reply(200, {"events": timeline(task, events), "status": task.status})
        if self.path == "/api/tasks":
            now = datetime.now(ZoneInfo(DEFAULT_TIMEZONE))
            try:
                tasks = self.desktop.store.list_tasks()
            except sqlite3.Error:
                return self.reply(503, {"error": "Could not load the task database."})
            return self.reply(200, {"remote": self.remote, "tasks": [public_task(t) for t in tasks], "autoPayAvailable": self.desktop.auto_pay_available,
                                    "background": self.desktop.background,
                                    "schedulerOnline": bool(self.desktop.worker and self.desktop.worker.is_alive()),
                                    "checkedAt": now.isoformat(),
                                    "today": now.date().isoformat(), "hour": now.hour})
        name = "index.html" if self.path == "/" else self.path[1:]
        if name in TYPES:
            return self.reply(200, (ASSETS / name).read_bytes(), TYPES[name])
        self.reply(404, {})

    def do_POST(self):
        host = self.desktop.address
        if (self.headers.get_content_type() != "application/json" or
                (not self.remote and (self.headers.get("Host") != host or
                                      self.headers.get("Origin") != "http://" + host))):
            return self.reply(403, {"error": "Open the dashboard on this Mac."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            importing = self.path in ("/api/history/preview", "/api/history/import")
            limit = 65536 if self.remote and self.path == "/api/mobile/finish" else 4096
            if not 0 < length <= (4 * 1024 * 1024 if importing else limit):
                raise ValueError
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
                raise ValueError
            if self.path == "/api/history/sync" and self.desktop.enable_payments:
                return self.reply(200, passport_sync.sync(self.server))
            if importing:
                return self.reply(200, import_history(self.desktop.history.path, data["csv"],
                                                     commit=self.path == "/api/history/import"))
            if self.path == "/api/power":
                self.desktop.power.set_manual(data["mode"], data.get("minutes", ""), data.get("target"))
                self.desktop.power.tick(force=True)
                return self.reply(200, self.desktop.power.snapshot())
            if self.remote and self.path == "/api/mobile/passkey":
                return self.reply(200, self.server.approval.begin())
            if self.remote and self.path == "/api/mobile/finish":
                task = self.server.approval.finish(data)
                if task is None:
                    return self.reply(200, {"verified": True})
                if self.server.current() != self.server.settings or not self.desktop.auto_pay_available:
                    raise SchedulingError("Mobile Auto Pay unavailable. Nothing scheduled.")
                if self.desktop.history.unresolved():
                    raise SchedulingError("Check your unresolved Passport payment before scheduling.")
                self.desktop.power.schedule(task)
                return self.reply(200, public_task(task))
            review = self.remote and self.path == "/api/mobile/review"
            if self.path == "/api/tasks" or review:
                if review and data.get("mode") != "auto_pay":
                    raise SchedulingError("Select Auto Pay before reviewing.")
                pattern = data.get("repeat", "never")
                if pattern == "weekly":
                    days = str(datetime.strptime(data["when"], "%Y-%m-%d %H:%M").weekday())
                elif pattern == "custom":
                    days = data.get("days")
                    if not days:
                        raise SchedulingError("Select at least one day to repeat.")
                else:
                    days = {"never": "", "daily": "0123456", "weekdays": "01234",
                            "saturday": "5"}[pattern]
                task = plan_task(repeat_days=days, zone_number=data["zone"], vehicle=data["vehicle"],
                                 duration_minutes=int(data["minutes"]), when=data["when"],
                                 max_charge=data.get("maxCharge") or None,
                                 fold=data.get("fold") or None, now=datetime.now(timezone.utc))
                if data.get("keepAwake", "false") not in ("true", "false"):
                    raise SchedulingError("Invalid Keep Awake selection.")
                task = replace(task, keep_awake=data.get("keepAwake") == "true")
                if data.get("mode", "dry_run") == "auto_pay":
                    if not self.desktop.auto_pay_available:
                        raise SchedulingError("Auto Pay worker unavailable.")
                    if self.desktop.history.unresolved():
                        raise SchedulingError("Check your unresolved Passport payment before scheduling.")
                    if self.remote:
                        if not review:
                            raise SchedulingError("Review and authorize this task with a passkey first.")
                        validate_terms(task)
                        result = self.server.approval.begin(task)
                        if not result["register"]:
                            result["task"] = public_task(task)
                        return self.reply(200, result)
                    task = approve_once(task)
                elif data.get("mode", "dry_run") != "dry_run":
                    raise SchedulingError("Unknown payment mode.")
                self.desktop.power.schedule(task)
            elif self.path == "/api/cancel":
                task = self.desktop.store.cancel(data["id"], stop_series=data.get("scope") == "series")
                self.desktop.power.tick(force=True)
            else:
                return self.reply(404, {})
        except SchedulingError as error:
            return self.reply(400, {"error": str(error)})
        except (ValueError, KeyError, OverflowError):
            return self.reply(400, {"error": "Check the task details and try again."})
        except sqlite3.Error:
            return self.reply(503, {"error": "Could not save changes. Refresh the task list."})
        self.reply(200, public_task(task))


class PhoneHandler(Handler):
    remote = True

    @property
    def desktop(self):
        return self.server.desktop

    def dispatch(self, method):
        bridge = self.server
        if (bridge.settings != bridge.current() or
                not mobile.allowed(self.headers, self.command, self.path, bridge.settings)):
            return self.reply(403, {"error": "Private access required."})
        return method()

    def do_GET(self):
        self.dispatch(super().do_GET)

    def do_POST(self):
        self.dispatch(super().do_POST)


def main(*, background=False):
    url = f"http://{HOST}:{PORT}/"
    try:
        server = Dashboard(enable_payments=True)
    except OSError:
        if background:
            return 1
        try:
            with urlopen(url, timeout=2) as response:
                if b"<title>Parking Scheduler</title>" in response.read(1024):
                    webbrowser.open(url)
                    return 0
        except OSError:
            pass
        print(f"Port {PORT} is unavailable. Close the other server and try again.")
        return 1
    with server:
        print(f"Parking Scheduler is running at {url}", flush=True)
        server.background = background
        server.bridge = mobile.Bridge(server, PhoneHandler)
        if not background:
            print("Keep this window open. Press Control-C to close the dashboard.")
        stop = Event()
        worker = Thread(target=serve_payments, args=(server.store, stop), daemon=True)
        server.worker = worker
        server.power.tick(force=True)
        worker.start()
        if not background:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            worker.join(timeout=5)
    return 0
