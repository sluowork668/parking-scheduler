"""Validate parking history and merge it with verified receipts for reporting only."""

import csv
import hashlib
import io
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from scheduling.model import DEFAULT_TIMEZONE, SchedulingError

EASTERN = ZoneInfo(DEFAULT_TIMEZONE)


def key(reference):
    return "ps_" + hashlib.sha256(reference.encode("utf-8")).hexdigest()


def _money(text):
    if not re.fullmatch(r"\$?\d{1,7}(?:\.\d{1,2})?", text):
        raise ValueError
    return int(Decimal(text.lstrip("$")) * 100)


def _minutes(text):
    if re.fullmatch(r"[0-9]{1,5}", text):
        return int(text)
    match = re.fullmatch(r"(?:(\d{1,4}) hours?)?(?: and )?(?:(\d{1,5}) minutes?)?", text, re.I)
    if not match:
        raise ValueError
    return int(match[1] or 0) * 60 + int(match[2] or 0)


def _date(row):
    if row.get("start"):
        moment = datetime.fromisoformat(row["start"])
    else:
        text = row["date"] + " " + row["entry time"]
        for fmt in ("%m/%d/%y %I:%M %p", "%m/%d/%Y %I:%M %p", "%Y-%m-%d %H:%M"):
            try:
                moment = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            raise ValueError
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=EASTERN)
        if moment.utcoffset() != moment.replace(fold=1).utcoffset():
            raise ValueError
    if moment > datetime.now(timezone.utc) or moment.year < 2000:
        raise ValueError
    return moment.astimezone(timezone.utc).isoformat()


def parse_csv(text):
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
    result = {}
    duplicates = 0
    try:
        headers = [s.strip().lower().rstrip(":") for s in next(reader)]
        if len(headers) != len(set(headers)):
            raise ValueError
        for fields in reader:
            if not any(s.strip() for s in fields):
                continue
            if len(fields) != len(headers):
                raise ValueError
            row = dict(zip(headers, (s.strip() for s in fields)))
            if "status" in row and row["status"].lower() not in {"paid", "settled"}:
                raise ValueError
            if row.get("currency", "USD").upper() != "USD" or _money(row.get("refund") or "0"):
                raise ValueError
            ref = row.get("tran number") or row.get("transaction number") or row.get("transaction id", "")
            if re.fullmatch(r"ps_[a-f0-9]{64}", ref):
                token = ref
            elif re.fullmatch(r"[0-9]{1,32}", ref):
                token = key(ref)
            else:
                raise ValueError
            zone = row["zone"]
            name = row.get("name", "") or row.get("location", "")
            if not re.fullmatch("[0-9]{1,12}", zone) or len(name) > 160 or (name and
                    (not name.isprintable() or name[0] in "=+-@")):
                raise ValueError
            minutes = _minutes(row.get("minutes") or row["duration"])
            fee = _money(row["parking fee"])
            convenience = _money(row["convenience fee"])
            total = _money(row.get("total fee") or row["total"])
            if (not 0 < minutes <= 99999 or total <= 0 or total != fee + convenience
                    or _money(row.get("discounted fee") or "0") != 0):
                raise ValueError
            item = (zone, _date(row), minutes, fee, convenience, total, name)
            if token in result:
                if result[token] != item:
                    raise SchedulingError(f"Conflicting transaction on row {reader.line_num}. No changes saved.")
                duplicates += 1
            result[token] = item
    except (KeyError, StopIteration, ValueError, OverflowError, csv.Error) as exc:
        raise SchedulingError(f"Check row {reader.line_num or 1}, column headers, dates and fees. No changes saved.") from exc
    if not result:
        raise SchedulingError("No parking transactions found.")
    return result, duplicates


def _records(db, tables):
    records = {}
    if "imported_receipts" in tables:
        for token, *data in db.execute("SELECT token,zone,recorded_at,minutes,parking,convenience,cents,name FROM imported_receipts"):
            records[token] = (tuple(data), "Imported")
    if "confirmed_receipts" in tables:
        for ref, *data in db.execute("SELECT reference,zone,recorded_at,minutes,parking,convenience,cents FROM confirmed_receipts"):
            token = key(ref)
            name = records[token][0][-1] if token in records else ""
            records[token] = (tuple(data) + (name,), "Local")
    return records


def paid_rows(db, tables, analytics=False):
    rows = []
    synced = ({r[0] for r in db.execute("SELECT token FROM sync_coverage")}
              if "sync_coverage" in tables else set())
    for token, (item, source) in _records(db, tables).items():
        zone, stamp, minutes, parking, convenience, cents, name = item
        row = dict(zone=zone, recordedAt=stamp, minutes=minutes, parking=parking,
                   convenience=convenience, cents=cents, outcome="paid")
        if analytics:
            local = datetime.fromisoformat(stamp).astimezone(EASTERN)
            row.update(token=token, source=source, name=name, start=local.isoformat(timespec="seconds"))
        elif source == "Imported":
            row["imported"] = True
            row["synced"] = token in synced
        rows.append(row)
    return sorted(rows, key=lambda r: r["recordedAt"], reverse=True)


def import_history(path, text, *, commit=False, synced_at=None):
    """Preview or atomically store only reporting data. Never touch live attempts."""
    parsed, duplicates = parse_csv(text)
    if commit:
        path.parent.mkdir(parents=True, exist_ok=True)
    uri = path.resolve().as_uri() + ("?mode=rwc" if commit else "?mode=ro")
    new = []
    with closing(sqlite3.connect(uri if commit or path.exists() else ":memory:", uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE" if commit else "BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        existing = _records(db, tables)
        insert = []
        for token, item in parsed.items():
            if token in existing:
                old, source = existing[token]
                if (old[0] != item[0] or old[2:6] != item[2:6] or
                        datetime.fromisoformat(old[1]).replace(second=0, microsecond=0) !=
                        datetime.fromisoformat(item[1]).replace(second=0, microsecond=0)):
                    raise SchedulingError("An existing transaction has different details. No changes saved.")
                duplicates += 1
                if source == "Local" and not old[-1] and item[-1]:
                    insert.append((token, *item))
            else:
                new.append(item)
                insert.append((token, *item))
        if commit and insert:
            db.execute("""CREATE TABLE IF NOT EXISTS imported_receipts (
                token TEXT PRIMARY KEY, zone TEXT NOT NULL, recorded_at TEXT NOT NULL,
                minutes INTEGER NOT NULL, parking INTEGER NOT NULL, convenience INTEGER NOT NULL,
                cents INTEGER NOT NULL, name TEXT NOT NULL)""")
            db.executemany("INSERT OR IGNORE INTO imported_receipts VALUES (?,?,?,?,?,?,?,?)", insert)
        if commit and synced_at:
            db.execute("CREATE TABLE IF NOT EXISTS sync_coverage (token TEXT PRIMARY KEY)")
            previous = {row[0] for row in db.execute("SELECT token FROM sync_coverage")}
            if not previous.issubset(parsed):
                raise SchedulingError("Passport returned incomplete history. No changes saved.")
            db.executemany("INSERT OR IGNORE INTO sync_coverage VALUES (?)", ((k,) for k in parsed))
            db.execute("CREATE TABLE IF NOT EXISTS passport_sync (id INTEGER PRIMARY KEY, stamp TEXT NOT NULL)")
            db.execute("INSERT OR REPLACE INTO passport_sync VALUES (1, ?)", (synced_at,))
    return dict(added=len(new), duplicates=duplicates, cents=sum(i[5] for i in new))
