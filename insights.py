#!/usr/bin/env python3
"""lifttrack insights: turn your logged sets into short notes shown in Grafana.

For each person it writes two kinds of note into InfluxDB (measurement "insight"):
  daily   - their most recent session (new e1RM bests, ups and downs vs the last session)
  weekly  - the last 7 days vs the 7 days before (sessions, volume, bests, consistency)

The numbers always come from your data. By default the text is written by plain rules.
Optionally a model can reword it: set LIFT_LLM_CMD (or --llm-cmd) to any command that
reads a prompt on stdin and prints text, for example `claude -p` or `ollama run llama3.2`.
The reworded text is accepted only if every number in it already appears in the facts;
otherwise the plain rule-based text is used.

Environment: INFLUX_URL (default http://127.0.0.1:8086), INFLUX_ORG, INFLUX_BUCKET,
INFLUX_TOKEN. The token needs read and write access to the bucket.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

FLUX = '''from(bucket: "{bucket}")
  |> range(start: -{days}d)
  |> filter(fn: (r) => r._measurement == "lift")
  |> pivot(rowKey: ["_time", "who", "exercise"], columnKey: ["_field"], valueColumn: "_value")
  |> keep(columns: ["_time", "who", "exercise", "weight", "reps", "e1rm", "volume"])
  |> group()
'''


# --------------------------------------------------------------------------- data

def parse_csv(text: str) -> list[dict]:
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        try:
            rows.append({
                "who": r["who"], "exercise": r["exercise"],
                "day": date.fromisoformat(r["_time"][:10]),
                "weight": float(r["weight"]), "reps": int(float(r["reps"])),
                "e1rm": float(r["e1rm"]), "volume": float(r["volume"]),
            })
        except (KeyError, ValueError, TypeError):
            continue
    return rows


def fetch_rows(url: str, org: str, bucket: str, token: str, days: int) -> list[dict]:
    body = json.dumps({"query": FLUX.format(bucket=bucket, days=days), "type": "flux",
                       "dialect": {"header": True, "annotations": [], "delimiter": ","}}).encode()
    req = urllib.request.Request(
        f"{url.rstrip('/')}/api/v2/query?org={urllib.request.quote(org)}", data=body, method="POST",
        headers={"Authorization": f"Token {token}", "Content-Type": "application/json",
                 "Accept": "application/csv"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return parse_csv(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"InfluxDB query failed ({e.code}): {e.read().decode(errors='replace')}") from e


def group_rows(rows: list[dict]) -> dict:
    """who -> day -> exercise -> [rows]"""
    out: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for r in rows:
        out[r["who"]][r["day"]][r["exercise"]].append(r)
    return out


# --------------------------------------------------------------------------- facts

def _best(rows: list[dict]) -> dict:
    return max(rows, key=lambda r: r["e1rm"])


def _fmt_date(d: date) -> str:
    return f"{d.strftime('%b')} {d.day}"


def _name(ex: str) -> str:
    return ex.replace("-", " ")


def daily_facts(days: dict) -> dict:
    d = max(days)
    earlier = sorted(x for x in days if x < d)
    entries = []
    for ex, rs in sorted(days[d].items()):
        top = _best(rs)
        prior = [x for x in earlier if ex in days[x]]
        prev = _best(days[prior[-1]][ex])["e1rm"] if prior else None
        before = max(_best(days[x][ex])["e1rm"] for x in prior) if prior else None
        entries.append({
            "exercise": ex, "best_e1rm": round(top["e1rm"], 1),
            "top_set": f"{top['weight']:g}x{top['reps']}",
            "prev_e1rm": round(prev, 1) if prev is not None else None,
            "delta": round(top["e1rm"] - prev, 1) if prev is not None else None,
            "pr": before is not None and top["e1rm"] > before,
        })
    return {"date": d.isoformat(), "lifts": len(entries),
            "sets": sum(len(rs) for rs in days[d].values()),
            "volume": round(sum(r["volume"] for rs in days[d].values() for r in rs)),
            "entries": entries}


def pick(options: list[str], day: date) -> str:
    """Rotate phrasings by date, so the same day always reads the same."""
    return options[day.toordinal() % len(options)]


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _num(x: float) -> str:
    return f"{x:.1f}".removesuffix(".0")


def daily_text(f: dict) -> str:
    d = date.fromisoformat(f["date"])
    es = f["entries"]
    prs = [e for e in es if e["pr"]]
    ups = sorted((e for e in es if (e["delta"] or 0) > 0), key=lambda e: -e["delta"])
    downs = sorted((e for e in es if (e["delta"] or 0) < 0), key=lambda e: e["delta"])
    lifts = f"{f['lifts']} lift" + ("" if f["lifts"] == 1 else "s")
    sets = f"{f['sets']} set" + ("" if f["sets"] == 1 else "s")
    if len(prs) == 1:
        lift, v = _name(prs[0]["exercise"]), _num(prs[0]["best_e1rm"])
        return pick([f"{_cap(lift)} PR: {v}. Take a bow.", f"New {lift} best: {v}. Big day."], d)
    if prs:
        return pick([f"{len(prs)} PRs in one day. Ridiculous.", f"{len(prs)} new bests. On fire."], d)
    if all(e["prev_e1rm"] is None for e in es):
        return f"First reps on the board: {lifts}."
    if ups and downs:
        return f"{_cap(_name(ups[0]['exercise']))} up, {_name(downs[0]['exercise'])} down. Mixed bag."
    if ups:
        lift, x = _name(ups[0]["exercise"]), _num(ups[0]["delta"])
        return pick([f"{_cap(lift)} up {x}. Keep pushing.", f"{_cap(lift)} climbing: +{x}."], d)
    if downs:
        lift, x = _name(downs[0]["exercise"]), _num(-downs[0]["delta"])
        return pick([f"{_cap(lift)} slid {x}. Win it back.", f"{_cap(lift)} down {x}. Not good enough."], d)
    return pick([f"{lifts}, {sets}. Held the line.", f"{lifts}, {sets}. Now add a rep."], d)


def weekly_facts(days: dict, today: date) -> dict:
    def window(lo: int, hi: int):
        return [x for x in days if today - timedelta(days=hi) <= x <= today - timedelta(days=lo)]

    cur, prev, last28 = window(0, 6), window(7, 13), window(0, 27)
    older = [x for x in days if x < today - timedelta(days=6)]

    def vol(ds):
        return round(sum(r["volume"] for x in ds for rs in days[x].values() for r in rs))

    def best(ds, ex):
        vals = [_best(days[x][ex])["e1rm"] for x in ds if ex in days[x]]
        return max(vals) if vals else None

    entries = []
    for ex in sorted({ex for x in cur for ex in days[x]}):
        b, p, before = best(cur, ex), best(prev, ex), best(older, ex)
        entries.append({"exercise": ex, "best_e1rm": round(b, 1),
                        "prev_week_e1rm": round(p, 1) if p is not None else None,
                        "delta": round(b - p, 1) if p is not None else None,
                        "pr": before is not None and b > before})
    v_cur, v_prev = vol(cur), vol(prev)
    last = max(days)
    return {"today": today.isoformat(), "sessions": len(cur), "sessions_prev": len(prev),
            "training_days_28": len(last28), "volume": v_cur, "volume_prev": v_prev,
            "volume_pct": round((v_cur - v_prev) / v_prev * 100, 1) if v_prev else None,
            "entries": entries, "last_session": last.isoformat(),
            "days_since": (today - last).days}


def weekly_text(f: dict) -> str:
    d = date.fromisoformat(f["today"])
    n, prev = f["sessions"], f["sessions_prev"]
    if n == 0:
        off = f["days_since"]
        return pick([f"{off} days off. The bar misses you.", f"{off} days cold. Get under the bar."], d)
    s = f"{n} session" + ("" if n == 1 else "s")
    prs = sum(1 for e in f["entries"] if e["pr"])
    if prs:
        return f"{prs} PR{'' if prs == 1 else 's'} in {s}. Rolling."
    if not prev:
        return f"Back in it: {s}. Now stack another week."
    if n > prev:
        return pick([f"{s}, up from {prev}. Momentum.", f"{s}, up from {prev}. Keep it going."], d)
    if n < prev:
        return f"{s}, down from {prev}. Tighten up."
    pct = f["volume_pct"] or 0
    if pct > 0:
        return f"{s}, volume up {_num(pct)}%. Stacking."
    if pct < 0:
        return f"{s}, volume down {_num(-pct)}%. Push back."
    return f"{s}, same as last week. Raise the bar."


# --------------------------------------------------------------------------- optional model rewrite

PROMPT_VERSION = "coach-3"  # bump when the prompt changes so cached notes are rewritten

NUM_RE = re.compile(r"\d[\d,]*\.?\d*")


def numbers(text: str) -> set[float]:
    out = set()
    for m in NUM_RE.findall(text):
        try:
            out.add(float(m.replace(",", "").rstrip(".")))
        except ValueError:
            pass
    return out


def numbers_ok(candidate: str, facts: dict, plain: str) -> bool:
    allowed = numbers(plain) | numbers(json.dumps(facts))
    return numbers(candidate) <= allowed


def rewrite(cmd: str, facts: dict, plain: str, sentences: int, warn, who: str = "") -> str:
    about = (f"The note is about the athlete named {who}. " if who else "")
    prompt = (
        "You are a direct, experienced strength coach writing a short note for a lifting log dashboard.\n"
        f"Write at most {sentences} sentences in a coaching voice: confident, plain and personal, like a coach"
        " talking about the athlete in front of the group.\n"
        f"{about}It appears on a dashboard shared by several people, so write in the third person"
        " (use the athlete's name, never \"you\"). Start with the most notable fact, not a generic compliment.\n"
        "Coaching rules:\n"
        "- Praise only what the data supports, and be specific about the lift. A new best (pr is true) earns credit.\n"
        "- Be critical when progress is missing. If there is no new best and no lift is up, or lifts are down, "
        "volume is down, fewer sessions than the previous week, or many days have passed since the last session, "
        "say so plainly and name the lifts and numbers that stalled or slipped. Do not soften it or hide it behind praise.\n"
        "- Do not cheer when the numbers are flat or falling. Missing sessions deserve a straight word about consistency.\n"
        "- You may end with one short, practical nudge tied to the data (for example: add a rep, repeat the weight "
        "and beat it, get the missed session in). Do not put any new number in the nudge.\n"
        "Safety rules: use ONLY facts and numbers from the data; do not invent numbers, records or history; "
        "only say a lift was steady or flat if its change is exactly 0.0; "
        "do not guess causes such as sleep, diet or injury; no medical or injury advice; no insults or "
        "personal remarks; no emojis; output only the note text.\n\n"
        f"Data (JSON): {json.dumps(facts)}\n\nSummary to rewrite: {plain}\n")
    try:
        # Run from an empty temporary folder so a tool like Claude Code finds no project files,
        # hooks or CLAUDE.md to load.
        with tempfile.TemporaryDirectory() as empty:
            res = subprocess.run(shlex.split(cmd), input=prompt, capture_output=True, text=True,
                                 timeout=180, cwd=empty)
    except (OSError, subprocess.TimeoutExpired) as e:
        warn(f"model command failed ({e}); using plain text")
        return plain
    out = " ".join(res.stdout.split())
    if res.returncode != 0 or not out or len(out) > 600:
        warn("model command gave no usable text; using plain text")
        return plain
    if not numbers_ok(out, facts, plain):
        warn("model text contained numbers not in the facts; using plain text")
        return plain
    return out


# --------------------------------------------------------------------------- output

def esc_field(s: str) -> str:
    return " ".join(s.split()).replace("\\", "\\\\").replace('"', '\\"')


def noon_ns(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc).timestamp()) * 1_000_000_000


def line(who: str, period: str, ts: int, text: str) -> str:
    return f'insight,who={who},period={period} text="{esc_field(text)}" {ts}'


def write(lines: list[str], url: str, org: str, bucket: str, token: str) -> None:
    q = f"org={urllib.request.quote(org)}&bucket={urllib.request.quote(bucket)}&precision=ns"
    req = urllib.request.Request(f"{url.rstrip('/')}/api/v2/write?{q}", data="\n".join(lines).encode(),
                                 method="POST", headers={"Authorization": f"Token {token}",
                                                         "Content-Type": "text/plain; charset=utf-8"})
    try:
        urllib.request.urlopen(req, timeout=30).close()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"InfluxDB write failed ({e.code}): {e.read().decode(errors='replace')}") from e


def build_items(grouped: dict, today: date, llm_cmd: str, warn, cache: dict | None = None):
    """Yield (key, facts_hash, line) for every note. Skips model calls when cache says unchanged."""
    cache = cache or {}
    for who_raw, days in sorted(grouped.items()):
        who = re.sub(r"[^a-z0-9]+", "-", who_raw.lower()).strip("-")
        if not who or not days:
            continue
        jobs = [("daily", daily_facts(days), daily_text, noon_ns(max(days)), 2),
                ("weekly", weekly_facts(days, today), weekly_text, noon_ns(today), 3)]
        for period, facts, plain_fn, ts, sentences in jobs:
            key = f"{who}|{period}|{ts}"
            h = hashlib.sha1((PROMPT_VERSION + json.dumps(facts, sort_keys=True)).encode()).hexdigest()
            if cache.get(key) == h:
                continue
            plain = plain_fn(facts)
            text = rewrite(llm_cmd, facts, plain, sentences, warn, who) if llm_cmd else plain
            yield key, h, line(who, period, ts, text)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--push", action="store_true", help="write the notes to InfluxDB (default: print them)")
    ap.add_argument("--days", type=int, default=90, help="how much history to read (default 90)")
    ap.add_argument("--llm-cmd", default=os.environ.get("LIFT_LLM_CMD", ""),
                    help="optional command that rewrites text (prompt on stdin, text on stdout)")
    ap.add_argument("--state", default=os.environ.get(
        "LIFT_STATE", str(Path.home() / ".config" / "lifttrack" / "insights-state.json")))
    args = ap.parse_args(argv)

    def warn(m):
        print(f"insights: {m}", file=sys.stderr)

    env = {k: os.environ.get(k, "") for k in ("INFLUX_ORG", "INFLUX_BUCKET", "INFLUX_TOKEN")}
    missing = [k for k, v in env.items() if not v]
    if missing:
        warn(f"missing environment variables: {', '.join(missing)}")
        return 2
    url = os.environ.get("INFLUX_URL", "http://127.0.0.1:8086")

    rows = fetch_rows(url, env["INFLUX_ORG"], env["INFLUX_BUCKET"], env["INFLUX_TOKEN"], args.days)
    if not rows:
        warn("no sets found")
        return 0

    state_path = Path(args.state)
    try:
        cache = json.loads(state_path.read_text()) if args.push and state_path.exists() else {}
    except (OSError, ValueError):
        cache = {}

    items = list(build_items(group_rows(rows), date.today(), args.llm_cmd, warn, cache))
    if not args.push:
        print("\n".join(l for _, _, l in items))
        return 0
    if not items:
        return 0
    write([l for _, _, l in items], url, env["INFLUX_ORG"], env["INFLUX_BUCKET"], env["INFLUX_TOKEN"])
    cache.update({k: h for k, h, _ in items})
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(cache))
    warn(f"wrote {len(items)} notes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
