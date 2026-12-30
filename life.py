#!/usr/bin/env python3
"""lifttrack life: Mind, Body and Spirit scores (0 to 10) for the "wheel of life" in Grafana.

For every day, each person gets a score from their last 7 days (that day included):
  Mind   pages read           pages in 7 days / (pages target x 7)
  Spirit prayers prayed       prayers in 7 days / (5 x 7)
  Body   an average of        training days / sessions target, steps / steps target, protein / protein target
A day with nothing logged counts as zero, so the score rewards logging and doing it every day.
Each part is capped at 10 (a week that beats the target is still 10).
A score is skipped for a person who has never logged anything for it (nobody gets a zero for
something they don't track), and Body only averages the parts they do log.

Scores are written to InfluxDB as measurement "lifescore" (fields mind, body, spirit), one point per
person per day, and a plain-text weekly summary is written as an "insight" note (period "life") so it
shows up in the Coach notes table. No model is involved; every number comes from your data.

Targets (environment, all optional):
  LIFT_TARGET_PAGES=20 (per day)  LIFT_TARGET_STEPS=10000 (per day)  LIFT_TARGET_PROTEIN=150 (grams per day)
  LIFT_TARGET_SESSIONS=4 (training days per week)
Plus the InfluxDB variables that insights.py uses.

  python3 life.py            print the latest scores and summary, write nothing
  python3 life.py --push     write them to InfluxDB
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, timedelta

import insights as ins

PRAYERS_PER_DAY = 5
WINDOW = 7
MEASURES = {"steps": "count", "protein": "grams", "creatine": "grams", "pages": "count", "prayers": "count"}

DAILY_FLUX = '''from(bucket: "{bucket}")
  |> range(start: -{days}d)
  |> filter(fn: (r) => (r._measurement == "steps" and r._field == "count") or (r._measurement == "protein" and r._field == "grams") or (r._measurement == "creatine" and r._field == "grams") or (r._measurement == "pages" and r._field == "count") or (r._measurement == "prayers" and r._field == "count"))
  |> toFloat()
  |> keep(columns: ["_time", "_value", "who", "_measurement"])
  |> group()
'''


def targets_from_env(env=None) -> dict:
    env = os.environ if env is None else env

    def num(key, default):
        try:
            v = float(env.get(key, default))
            return v if v > 0 else default
        except (TypeError, ValueError):
            return default

    return {"pages": num("LIFT_TARGET_PAGES", 20.0), "steps": num("LIFT_TARGET_STEPS", 10000.0),
            "protein": num("LIFT_TARGET_PROTEIN", 150.0), "sessions": num("LIFT_TARGET_SESSIONS", 4.0)}


# --------------------------------------------------------------------------- data

def parse_daily(text: str) -> dict:
    """who -> measurement -> day -> value"""
    out: dict = defaultdict(lambda: defaultdict(dict))
    for r in csv.DictReader(io.StringIO(text)):
        try:
            out[r["who"]][r["_measurement"]][date.fromisoformat(r["_time"][:10])] = float(r["_value"])
        except (KeyError, ValueError, TypeError):
            continue
    return out


def fetch_daily(url: str, org: str, bucket: str, token: str, days: int) -> dict:
    body = json.dumps({"query": DAILY_FLUX.format(bucket=bucket, days=days), "type": "flux",
                       "dialect": {"header": True, "annotations": [], "delimiter": ","}}).encode()
    req = urllib.request.Request(
        f"{url.rstrip('/')}/api/v2/query?org={urllib.parse.quote(org)}", data=body, method="POST",
        headers={"Authorization": f"Token {token}", "Content-Type": "application/json",
                 "Accept": "application/csv"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return parse_daily(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"InfluxDB query failed ({e.code}): {e.read().decode(errors='replace')}") from e


# --------------------------------------------------------------------------- scoring

def _clip(x: float) -> float:
    return max(0.0, min(1.0, x))


def window_days(day: date) -> list[date]:
    return [day - timedelta(days=i) for i in range(WINDOW)]


def score_day(day: date, series: dict, sessions: set, targets: dict) -> dict:
    """Scores for the 7 days ending on `day`. series: measurement -> {day: value}; sessions: set of training days.

    Returns {"mind": float|None, "body": float|None, "spirit": float|None, "detail": {...}}.
    """
    ws = window_days(day)

    def total(m):
        return sum(series.get(m, {}).get(d, 0.0) for d in ws)

    out: dict = {"mind": None, "body": None, "spirit": None, "detail": {}}
    det = out["detail"]

    if series.get("pages"):
        pages = total("pages")
        goal = targets["pages"] * WINDOW
        out["mind"] = round(10 * _clip(pages / goal), 1)
        det["pages"], det["pages_goal"] = round(pages), round(goal)

    if series.get("prayers"):
        prayers = sum(min(series["prayers"].get(d, 0.0), PRAYERS_PER_DAY) for d in ws)
        goal = PRAYERS_PER_DAY * WINDOW
        out["spirit"] = round(10 * _clip(prayers / goal), 1)
        det["prayers"], det["prayers_goal"] = round(prayers), goal

    parts = []
    if sessions:
        n = sum(1 for d in ws if d in sessions)
        parts.append(_clip(n / targets["sessions"]))
        det["sessions"], det["sessions_goal"] = n, round(targets["sessions"])
    for m in ("steps", "protein"):
        if series.get(m):
            v = total(m)
            goal = targets[m] * WINDOW
            parts.append(_clip(v / goal))
            det[m], det[m + "_goal"] = round(v), round(goal)
    if parts:
        out["body"] = round(10 * sum(parts) / len(parts), 1)
    return out


def summary_text(scores: dict, targets: dict) -> str | None:
    """One plain-text line for the Coach notes table. None if there is nothing to say."""
    names = [("spirit", "Spirit"), ("mind", "Mind"), ("body", "Body")]
    have = [(k, n) for k, n in names if scores.get(k) is not None]
    if not have:
        return None
    parts = [f"{n} {scores[k]:.1f}" for k, n in have]
    text = "Life scores, last 7 days (out of 10): " + ", ".join(parts) + "."
    det = scores["detail"]
    facts = []
    if scores.get("spirit") is not None:
        facts.append(f"{det['prayers']} of {det['prayers_goal']} prayers")
    if scores.get("mind") is not None:
        facts.append(f"{det['pages']} of {det['pages_goal']} pages")
    if scores.get("body") is not None and "sessions" in det:
        facts.append(f"{det['sessions']} of {det['sessions_goal']} training days")
    if facts:
        text += " " + ", ".join(facts) + "."
    if len(have) > 1:
        lo = min(have, key=lambda kn: scores[kn[0]])
        hi = max(have, key=lambda kn: scores[kn[0]])
        if scores[lo[0]] < scores[hi[0]]:
            text += f" Lowest: {lo[1]}."
    return text


def takeaway_text(day: date, series: dict, days: dict, targets: dict) -> str | None:
    """A short verdict on one day. days: day -> exercise -> rows (lifting). None if nothing was logged.

    A habit counts as missed only if it was logged on this day or in the 6 days before it.
    """
    wins, misses = [], []
    prs = []
    if day in days:
        facts = ins.daily_facts({d: v for d, v in days.items() if d <= day})
        prs = [ins._name(e["exercise"]) for e in facts["entries"] if e["pr"]]
        if prs:
            wins.append("new best on " + (", ".join(prs) if len(prs) <= 2 else f"{len(prs)} lifts"))
        else:
            wins.append(f"{facts['sets']} set{'' if facts['sets'] == 1 else 's'} lifted")

    def tracked(m):
        return any(d in series.get(m, {}) for d in window_days(day))

    for m, label, unit in (("steps", "steps", ""), ("protein", "protein", "g"), ("pages", "pages", ""),
                           ("prayers", "prayers", ""), ("creatine", "creatine", "g")):
        if not tracked(m):
            continue
        v = series[m].get(day)
        goal = PRAYERS_PER_DAY if m == "prayers" else targets.get(m)  # creatine has no target: taken or not
        if v is not None and (goal is None or v >= goal):
            wins.append("creatine taken" if m == "creatine" else
                        f"all {PRAYERS_PER_DAY} prayers" if m == "prayers" else f"{v:,.0f}{unit} {label}")
        elif v is None:
            misses.append(label)
        else:
            misses.append(label)

    if not wins and not misses:
        return None
    won, total = len(wins), len(wins) + len(misses)
    owed = " and ".join(misses) if len(misses) <= 2 else f"{len(misses)} habits"
    if prs:
        head = f"PR on {prs[0]}" if len(prs) == 1 else f"{len(prs)} PRs"
        return head + (f". Still owed: {owed}." if misses else ". Flawless day.")
    if not misses:
        if total == 1:
            return ins.pick(["Box ticked: {}.", "Done: {}."], day).format(wins[0])
        return ins.pick([f"Clean sweep, {won} for {total}.", f"{won} for {total}. No notes."], day)
    if not wins:
        return ins.pick([f"0 for {total}. Wake up.", f"0 for {total}. Reset tomorrow."], day)
    tail = "Solid" if won > len(misses) else "Do better"
    return f"{won} for {total}. {tail}: fix {owed}."


def takeaway_lines(daily: dict, grouped: dict, today: date, targets: dict) -> list[str]:
    """Coach note lines for each person's last two logged days (so late edits to yesterday still show)."""
    lines = []
    for who_raw in sorted(set(daily) | set(grouped)):
        who = re.sub(r"[^a-z0-9]+", "-", who_raw.lower()).strip("-")
        series, days = daily.get(who_raw, {}), grouped.get(who_raw, {})
        logged = {d for v in series.values() for d in v} | set(days)
        for day in sorted(d for d in logged if d <= today)[-2:]:
            text = takeaway_text(day, series, days, targets)
            if who and text:
                lines.append(ins.line(who, "takeaway", ins.noon_ns(day), text))
    return lines


def compute(daily: dict, session_days: dict, today: date, targets: dict, history: int = 60) -> dict:
    """who -> [(day, scores)] for the last `history` days (oldest first)."""
    out = {}
    for who in sorted(set(daily) | set(session_days)):
        series = {m: v for m, v in daily.get(who, {}).items() if v}
        sessions = session_days.get(who, set())
        if not series and not sessions:
            continue
        out[who] = [(today - timedelta(days=i), score_day(today - timedelta(days=i), series, sessions, targets))
                    for i in range(history - 1, -1, -1)]
    return out


def to_lines(results: dict, today: date, targets: dict) -> list[str]:
    lines = []
    for who_raw, days in results.items():
        who = re.sub(r"[^a-z0-9]+", "-", who_raw.lower()).strip("-")
        if not who:
            continue
        for d, sc in days:
            fields = [f"{k}={sc[k]}" for k in ("mind", "body", "spirit") if sc[k] is not None]
            if fields:
                lines.append(f"lifescore,who={who} {','.join(fields)} {ins.noon_ns(d)}")
        text = summary_text(days[-1][1], targets)
        if text:
            lines.append(ins.line(who, "life", ins.noon_ns(today), text))
    return lines


# --------------------------------------------------------------------------- main

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--push", action="store_true", help="write the scores to InfluxDB (default: print them)")
    ap.add_argument("--history", type=int, default=60, help="days of score history to write (default 60)")
    args = ap.parse_args(argv)

    def warn(m):
        print(f"life: {m}", file=sys.stderr)

    env = {k: os.environ.get(k, "") for k in ("INFLUX_ORG", "INFLUX_BUCKET", "INFLUX_TOKEN")}
    missing = [k for k, v in env.items() if not v]
    if missing:
        warn(f"missing environment variables: {', '.join(missing)}")
        return 2
    url = os.environ.get("INFLUX_URL", "http://127.0.0.1:8086")
    span = max(args.history, 1) + WINDOW + 1

    try:
        daily = fetch_daily(url, env["INFLUX_ORG"], env["INFLUX_BUCKET"], env["INFLUX_TOKEN"], span)
        rows = ins.fetch_rows(url, env["INFLUX_ORG"], env["INFLUX_BUCKET"], env["INFLUX_TOKEN"], span)
    except (RuntimeError, OSError) as e:
        warn(str(e))
        return 1
    session_days: dict = defaultdict(set)
    for r in rows:
        session_days[r["who"]].add(r["day"])

    today = date.today()
    targets = targets_from_env()
    results = compute(daily, session_days, today, targets, max(args.history, 1))
    if not results:
        return 0
    lines = to_lines(results, today, targets)
    takeaways = takeaway_lines(daily, ins.group_rows(rows), today, targets)
    lines += takeaways
    if not args.push:
        for who, days in results.items():
            sc = days[-1][1]
            print(f"{who}: mind={sc['mind']} body={sc['body']} spirit={sc['spirit']}  {summary_text(sc, targets) or ''}")
        print("\n".join(takeaways))
        return 0
    try:
        ins.write(lines, url, env["INFLUX_ORG"], env["INFLUX_BUCKET"], env["INFLUX_TOKEN"])
    except (RuntimeError, OSError) as e:
        warn(str(e))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
