"""Local scheduling UI. No Passport, credentials or payment endpoints."""

import json
import sqlite3
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import unquote
from zoneinfo import ZoneInfo

from scheduling.activity import timeline
from scheduling.model import DEFAULT_TIMEZONE, SchedulingError, plan_task
from scheduling.store import DEFAULT_DATABASE, TaskNotFound, TaskStore

ASSETS = Path(__file__).parent
TYPES = {"index.html": "text/html", "app.css": "text/css", "app.js": "text/javascript",
         "street.svg": "image/svg+xml"}
HOST = "127.0.0.1"
PORT = 8765


def public_task(task):
    # Keep historical preparation notes readable after removing the review action.
    note = task.execution_note
    if note and note.startswith("PREPARED:"):
        note = note.replace("Manual review required. ", "")
    return dict(repeatDays=task.repeat_days, id=task.id, zone=task.zone_number, vehicle=task.vehicle,
                minutes=task.duration_minutes, scheduled=task.scheduled_at.isoformat(),
                timezone=task.timezone, status=task.status, executor=task.executor,
                note=note, maxCharge=task.max_charge_cents,
                started=task.started_at.isoformat() if task.started_at else None)


class Dashboard(ThreadingHTTPServer):
    def __init__(self, database=DEFAULT_DATABASE, port=PORT):
        self.store = TaskStore(database)
        super().__init__((HOST, port), Handler)
        self.address = f"{HOST}:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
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
        if self.headers.get("Host") != self.server.address:
            return self.reply(403, {})
        if self.path.startswith("/api/activity/"):
            try:
                task, events = self.server.store.activity(unquote(self.path[len("/api/activity/"):]))
            except TaskNotFound:
                return self.reply(404, {"error": "Task not found."})
            except sqlite3.Error:
                return self.reply(503, {"error": "Activity log unavailable."})
            return self.reply(200, {"events": timeline(task, events), "status": task.status})
        if self.path == "/api/tasks":
            now = datetime.now(ZoneInfo(DEFAULT_TIMEZONE))
            try:
                tasks = self.server.store.list_tasks()
            except sqlite3.Error:
                return self.reply(503, {"error": "Could not load the task database."})
            return self.reply(200, {"tasks": [public_task(t) for t in tasks],
                                    "today": now.date().isoformat(), "hour": now.hour})
        name = "index.html" if self.path == "/" else self.path[1:]
        if name in TYPES:
            return self.reply(200, (ASSETS / name).read_bytes(), TYPES[name])
        self.reply(404, {})

    def do_POST(self):
        host = self.server.address
        if (self.headers.get("Host") != host or self.headers.get("Origin") != "http://" + host
                or self.headers.get_content_type() != "application/json"):
            return self.reply(403, {"error": "Open the dashboard on this Mac."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
                raise ValueError
            if self.path == "/api/tasks":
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
                self.server.store.add(task, prevent_duplicate=True)
            elif self.path == "/api/cancel":
                task = self.server.store.cancel(data["id"], stop_series=data.get("scope") == "series")
            else:
                return self.reply(404, {})
        except SchedulingError as error:
            return self.reply(400, {"error": str(error)})
        except (ValueError, KeyError, OverflowError):
            return self.reply(400, {"error": "Check the task details and try again."})
        except sqlite3.Error:
            return self.reply(503, {"error": "Could not save changes. Refresh the task list."})
        self.reply(200, public_task(task))


def main():
    url = f"http://{HOST}:{PORT}/"
    try:
        server = Dashboard()
    except OSError:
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
        print("Keep this window open. Press Control-C to close the dashboard.")
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
