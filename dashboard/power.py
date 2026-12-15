"""Manage one local idle-sleep assertion, independent of browser tabs."""

import os
import re
import sqlite3
import subprocess
import threading
import time

from scheduling.model import PENDING, RUNNING, SchedulingError


def battery_status():
    try:
        result = subprocess.run(
            ["/usr/bin/pmset", "-g", "batt"], capture_output=True, text=True,
            check=True, timeout=2, env={**os.environ, "LC_ALL": "C"},
        )
        return parse_battery(result.stdout)
    except (OSError, subprocess.SubprocessError):
        return parse_battery("")


def parse_battery(text):
    source = re.search(r"drawing from '(AC Power|Battery Power)'", text)
    charge = re.search(r"InternalBattery[^\n]*?\b([0-9]{1,3})%;", text)
    percent = int(charge[1]) if charge and int(charge[1]) <= 100 else None
    return dict(source=source[1] if source else None, percent=percent)


def start_assertion():
    # The PID watch also releases our assertion after an abrupt server exit.
    return subprocess.Popen(
        ["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


class PowerManager:
    def __init__(self, store, *, launch=start_assertion, clock=time.monotonic):
        self.store = store
        self.launch = launch
        self.clock = clock
        self.lock = threading.RLock()
        self.process = None
        self.manual = None
        self.deadline = None
        self.target = None
        self.automatic = set()
        self.closed = False
        self.error = None
        self.next_check = 0
        self.battery = parse_battery("")
        self.next_battery = 0
        self.alert_level = None

    def _start(self):
        if self.closed:
            raise SchedulingError("The dashboard is closing.")
        if self.process is not None and self.process.poll() is None:
            return
        try:
            child = self.launch()
            if child.poll() is not None:
                raise OSError
            self.process = child
        except OSError:
            raise SchedulingError("Could not start Keep Mac Awake on this Mac.") from None

    def _stop_if_unused(self):
        if self.process is None or self.manual or self.automatic:
            return
        child = self.process
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        self.process = None

    def schedule(self, task):
        """Acquire before committing so failure never leaves a surprise task."""
        if not task.keep_awake:
            self.store.add(task, prevent_duplicate=True)
            return
        with self.lock:
            self._start()
            try:
                self.store.add(task, prevent_duplicate=True)
                self.automatic.add(task.id)
            finally:
                self._stop_if_unused()

    def set_manual(self, mode, minutes="", expected=None):
        with self.lock:
            target = deadline = None
            if mode == "next":
                target = next((t.id for t in self.store.list_tasks(PENDING)), None)
                if not target:
                    raise SchedulingError("Schedule a task first or choose another duration.")
                if expected is not None and target != expected:
                    raise SchedulingError("Upcoming tasks changed. Refresh and check the next task.")
            elif mode == "custom":
                if not re.fullmatch(r"[0-9]{1,6}", minutes) or int(minutes) < 1:
                    raise SchedulingError("Enter a positive duration in minutes (up to 999999).")
                deadline = self.clock() + int(minutes) * 60
            elif mode not in ("manual", "off"):
                raise SchedulingError("Choose a Keep Mac Awake duration.")
            if mode != "off":
                self._start()
            self.manual = mode if mode != "off" else None
            self.target, self.deadline = target, deadline
            self._stop_if_unused()
            self.error = None

    def tick(self, force=False):
        """Run from the HTTP service loop, including when no tab is connected."""
        with self.lock:
            now = self.clock()
            if self.closed or (not force and now < self.next_check):
                return
            initial = self.next_check == 0
            self.next_check = now + 2
            if self.deadline is not None and now >= self.deadline:
                self.manual = self.deadline = None
            try:
                if initial or force or self.automatic or self.target or self.error:
                    active = [t for t in self.store.list_tasks() if t.status in (PENDING, RUNNING)]
                    self.automatic = {t.id for t in active if t.keep_awake}
                    if self.target and all(t.id != self.target for t in active):
                        self.manual = self.target = None
                if self.manual or self.automatic:
                    self._start()
                else:
                    self._stop_if_unused()
                self.error = None
            except (sqlite3.Error, SchedulingError, OSError):
                self.error = "Keep Awake could not be verified. Check the local server."
            if now >= self.next_battery:
                self.next_battery = now + 30
                self.battery = battery_status()
            self._warn_if_low()

    def _warn_if_low(self):
        from scheduling.notifications import notify_low_battery
        pct = self.battery["percent"]
        if self.battery["source"] == "AC Power" or (pct is not None and pct > 20):
            self.alert_level = None
        if self.battery["source"] != "Battery Power" or pct is None or pct > 20:
            return
        level = 10 if pct <= 10 else 20
        if (self.manual or self.automatic) and (self.alert_level is None or level < self.alert_level):
            self.alert_level = level
            threading.Thread(target=notify_low_battery, args=(pct,), daemon=True).start()

    def snapshot(self):
        with self.lock:
            return dict(active=self.process is not None and self.process.poll() is None,
                        mode=self.manual, target=self.target, automatic=len(self.automatic),
                        seconds=max(0, int(self.deadline - self.clock())) if self.deadline else None,
                        battery=self.battery, error=self.error)

    def close(self):
        with self.lock:
            self.closed = True
            self.manual = None
            self.automatic.clear()
            self._stop_if_unused()
