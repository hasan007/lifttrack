#!/usr/bin/env python3
"""lifttrack notify: text people their coach notes and nudges through iMessage (macOS Messages app).

What gets sent, only to people listed in LIFT_NOTIFY:
  daily   - the coach note for a session, once, within a day of the session
  weekly  - the 7-day recap, once a week (default Sunday, from 19:00)
  nudge   - "no session logged in N days", once per gap in training (default 3 days)
Nothing is sent during quiet hours (default 22:00 to 08:00); it waits for the next run.
Every message is recorded in a state file, so nobody gets the same text twice.

Settings (environment, normally ~/.config/lifttrack/env):
  LIFT_NOTIFY              recipients: name=phone-or-Apple-ID-email, comma separated.
                           e.g. LIFT_NOTIFY="hasan=+15551234567,yasin=yasin@example.com"
                           Empty or unset: nothing is sent. This list is also the allowlist.
  LIFT_NOTIFY_QUIET        quiet hours as start-end, 24h clock (default 22-8)
  LIFT_NOTIFY_WEEKLY       weekday and hour for the recap, e.g. sun@19 (default sun@19)
  LIFT_NOTIFY_NUDGE_DAYS   days without a session before a nudge (default 3, 0 turns nudges off)
Plus the InfluxDB variables that insights.py uses.

Try it safely:
  python3 notify.py --dry-run          print what would be sent, send nothing
  python3 notify.py --test hasan       send one test message to a listed person
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

import insights as ins

DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
MAX_LEN = 600
PREFIX = "LiftTrack: "

APPLESCRIPT = r'''
on run argv
    set theHandle to item 1 of argv
    set theText to item 2 of argv
    tell application "Messages"
        set targetService to 1st service whose service type = iMessage
        try
            set targetBuddy to buddy theHandle of targetService
        on error
            set targetBuddy to participant theHandle of targetService
        end try
        send theText to targetBuddy
    end tell
end run
'''

PHONE_RE = re.compile(r"^\+?[\d\s().-]{7,20}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# --------------------------------------------------------------------------- settings

def clean_handle(raw: str) -> str | None:
    raw = raw.strip()
    if EMAIL_RE.match(raw):
        return raw
    if PHONE_RE.match(raw):
        digits = re.sub(r"[^\d+]", "", raw)
        if digits.count("+") <= 1 and ("+" not in digits or digits.startswith("+")):
            return digits
    return None


def parse_recipients(text: str, warn=lambda m: None) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in re.split(r"[,;\n]+", text or ""):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            warn(f"ignoring recipient {part!r}: expected name=phone-or-email")
            continue
        name, handle = part.split("=", 1)
        who = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        h = clean_handle(handle)
        if not who or not h:
            warn(f"ignoring recipient {name.strip()!r}: not a valid phone number or email")
            continue
        out[who] = h
    return out


def parse_quiet(text: str) -> tuple[int, int]:
    m = re.match(r"^\s*(\d{1,2})\s*-\s*(\d{1,2})\s*$", text or "")
    if not m:
        return 22, 8
    a, b = int(m.group(1)) % 24, int(m.group(2)) % 24
    return a, b


def parse_weekly(text: str) -> tuple[int, int]:
    m = re.match(r"^\s*([a-z]{3})[a-z]*\s*@\s*(\d{1,2})\s*$", (text or "").lower())
    if not m or m.group(1) not in DAYS:
        return 6, 19
    return DAYS[m.group(1)], int(m.group(2)) % 24


def in_quiet(hour: int, start: int, end: int) -> bool:
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


# --------------------------------------------------------------------------- decide what to send

def plan(grouped: dict, notes: dict, now: datetime, recipients: dict[str, str], sent: dict,
         quiet: tuple[int, int] = (22, 8), weekly: tuple[int, int] = (6, 19), nudge_days: int = 3) -> list[dict]:
    """Return messages still to send: [{key, who, handle, text}]. Pure function, no I/O."""
    if in_quiet(now.hour, *quiet):
        return []
    today = now.date()
    out = []
    for who_raw, days in sorted(grouped.items()):
        who = re.sub(r"[^a-z0-9]+", "-", who_raw.lower()).strip("-")
        handle = recipients.get(who)
        if not handle or not days:
            continue
        last = max(days)

        note = notes.get((who, "daily"))
        key = f"{who}|daily|{last.isoformat()}"
        if note and note[0] == last and last >= today - timedelta(days=1) and key not in sent:
            out.append({"key": key, "who": who, "handle": handle, "text": note[1]})

        wd, wh = weekly
        iso = today.isocalendar()
        key = f"{who}|weekly|{iso[0]}-W{iso[1]:02d}"
        note = notes.get((who, "weekly"))
        if now.weekday() == wd and now.hour >= wh and note and note[0] == today and key not in sent:
            out.append({"key": key, "who": who, "handle": handle, "text": note[1]})

        since = (today - last).days
        key = f"{who}|nudge|{last.isoformat()}"
        if nudge_days > 0 and since >= nudge_days and key not in sent:
            name = who_raw.capitalize()
            out.append({"key": key, "who": who, "handle": handle,
                        "text": f"{name}, no session logged in {since} days (last one {ins._fmt_date(last)}). "
                                "Get one in and log it."})
    return out


def prune(sent: dict, today: date, keep_days: int = 120) -> dict:
    cutoff = (today - timedelta(days=keep_days)).isoformat()
    return {k: v for k, v in sent.items() if str(v)[:10] >= cutoff}


# --------------------------------------------------------------------------- data

NOTES_FLUX = '''from(bucket: "{bucket}")
  |> range(start: -{days}d)
  |> filter(fn: (r) => r._measurement == "insight" and r._field == "text")
  |> group(columns: ["who", "period"])
  |> last()
  |> keep(columns: ["_time", "_value", "who", "period"])
'''


def parse_notes(text: str) -> dict:
    out = {}
    for r in csv.DictReader(io.StringIO(text)):
        try:
            out[(r["who"], r["period"])] = (date.fromisoformat(r["_time"][:10]), r["_value"])
        except (KeyError, ValueError, TypeError):
            continue
    return out


def fetch_notes(url: str, org: str, bucket: str, token: str, days: int = 14) -> dict:
    body = json.dumps({"query": NOTES_FLUX.format(bucket=bucket, days=days), "type": "flux",
                       "dialect": {"header": True, "annotations": [], "delimiter": ","}}).encode()
    req = urllib.request.Request(
        f"{url.rstrip('/')}/api/v2/query?org={urllib.parse.quote(org)}", data=body, method="POST",
        headers={"Authorization": f"Token {token}", "Content-Type": "application/json",
                 "Accept": "application/csv"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return parse_notes(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"InfluxDB query failed ({e.code}): {e.read().decode(errors='replace')}") from e


# --------------------------------------------------------------------------- sending

def send_imessage(handle: str, text: str) -> tuple[bool, str]:
    msg = " ".join((PREFIX + text).split())[:MAX_LEN]
    try:
        res = subprocess.run(["osascript", "-e", APPLESCRIPT, handle, msg],
                             capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout).strip()[:300]
    return True, ""


def load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
        return data.get("sent", {}) if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path: Path, sent: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"sent": sent}))
    tmp.replace(path)


# --------------------------------------------------------------------------- main

def main(argv=None, send=send_imessage) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print what would be sent; send nothing, record nothing")
    ap.add_argument("--test", metavar="NAME", help="send one test message to a person in LIFT_NOTIFY and exit")
    ap.add_argument("--state", default=os.environ.get(
        "LIFT_NOTIFY_STATE", str(Path.home() / ".config" / "lifttrack" / "notify-state.json")))
    ap.add_argument("--now", help=argparse.SUPPRESS)  # YYYY-MM-DDTHH:MM, for testing
    args = ap.parse_args(argv)

    def warn(m):
        print(f"notify: {m}", file=sys.stderr)

    recipients = parse_recipients(os.environ.get("LIFT_NOTIFY", ""), warn)
    if not recipients:
        if args.test or args.dry_run:
            warn("LIFT_NOTIFY is empty: add recipients like LIFT_NOTIFY=\"hasan=+15551234567\" to your env file")
            return 2
        return 0  # not configured: stay quiet

    if args.test:
        who = re.sub(r"[^a-z0-9]+", "-", args.test.lower()).strip("-")
        if who not in recipients:
            warn(f"{args.test!r} is not in LIFT_NOTIFY (have: {', '.join(sorted(recipients))})")
            return 2
        ok, err = send(recipients[who], "Test message. If you can read this, texting works.")
        if not ok:
            warn(f"send failed: {err}")
            return 1
        print(f"notify: test message sent to {who}")
        return 0

    env = {k: os.environ.get(k, "") for k in ("INFLUX_ORG", "INFLUX_BUCKET", "INFLUX_TOKEN")}
    missing = [k for k, v in env.items() if not v]
    if missing:
        warn(f"missing environment variables: {', '.join(missing)}")
        return 2
    url = os.environ.get("INFLUX_URL", "http://127.0.0.1:8086")
    now = datetime.fromisoformat(args.now) if args.now else datetime.now()

    try:
        rows = ins.fetch_rows(url, env["INFLUX_ORG"], env["INFLUX_BUCKET"], env["INFLUX_TOKEN"], 90)
        notes = fetch_notes(url, env["INFLUX_ORG"], env["INFLUX_BUCKET"], env["INFLUX_TOKEN"])
    except (RuntimeError, OSError) as e:
        warn(str(e))
        return 1
    if not rows:
        return 0

    try:
        nudge_days = int(os.environ.get("LIFT_NOTIFY_NUDGE_DAYS", "3"))
    except ValueError:
        nudge_days = 3
    state_path = Path(args.state)
    sent = load_state(state_path)
    todo = plan(ins.group_rows(rows), notes, now, recipients, sent,
                parse_quiet(os.environ.get("LIFT_NOTIFY_QUIET", "")),
                parse_weekly(os.environ.get("LIFT_NOTIFY_WEEKLY", "")), nudge_days)
    if not todo:
        return 0

    failures = 0
    for m in todo:
        if args.dry_run:
            print(f"would text {m['who']} ({m['handle']}): {PREFIX}{m['text']}")
            continue
        ok, err = send(m["handle"], m["text"])
        if ok:
            sent[m["key"]] = now.isoformat(timespec="seconds")
            save_state(state_path, prune(sent, now.date()))  # saved after each send: a crash never re-sends
            warn(f"sent {m['key']}")
        else:
            failures += 1
            warn(f"could not text {m['who']}: {err}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
