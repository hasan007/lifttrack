#!/usr/bin/env python3
"""lifttrack: turn plain-text workout notes into InfluxDB line protocol.

Note format (one note per workout):

    Title:   [who] YYYY-MM-DD [label]        e.g.  "sam 2026-12-05 Push"
    Lines:   exercise  WEIGHTxREPS [WEIGHTxREPS ...]
             WEIGHTxREPSxSETS  means that many identical sets
             bw 182            logs bodyweight
             steps 8432        logs that day's step count (also: Walking - 10,000 steps)
             protein 150g      logs that day's protein in grams (also: Protein - 150g, 150g protein)
             creatine 5g       logs that day's creatine in grams (also: Creatine - 5g, 5g creatine)
             vo2max 42.5       logs that day's VO2 max, e.g. from Apple Watch (also: VO2 Max - 42.5)
             pages 25          logs pages read that day (also: Reading - 25 pages)
             prayers 5         logs prayers prayed that day, 0 to 5 (also: prayers fajr dhuhr asr)

Sources (pick one):
    --notes       read a folder in the macOS Notes app (needs macOS)
    --dir DIR     read *.txt / *.md files; the file name (without extension) is the title
    --file FILE   read one file; the first line is the title
    --stdin       same as --file but from standard input

Output goes to stdout (for Telegraf's exec input), or use --push to POST
directly to InfluxDB v2's write API.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

TITLE_RE = re.compile(r"^\s*(?:([A-Za-z][\w-]*)\s+)?(\d{4}-\d{2}-\d{2})\b\s*(.*)$")
SET_RE = re.compile(r"^(\d+(?:\.\d+)?)[x×](\d+)(?:[x×](\d+))?$", re.IGNORECASE)
BW_RE = re.compile(r"^(?:bw|bodyweight)\s+(\d+(?:\.\d+)?)\s*(?:lbs?|kg)?\s*$", re.IGNORECASE)
_NUM = r"(?P<n>\d{1,3}(?:,\d{3})+|\d+)"
# "steps 8432", "steps: 8,432", "walking 9000", "Walking - 10,000 steps", "8432 steps"
STEPS_RE = re.compile(rf"^(?:steps?|walking|walk)\s*[:=\-\u2013\u2014]?\s*{_NUM}\s*(?:steps)?\s*$", re.IGNORECASE)
STEPS_TRAIL_RE = re.compile(rf"^(?:[A-Za-z][A-Za-z ]*?\s*[:=\-\u2013\u2014]\s*)?{_NUM}\s+steps\s*$", re.IGNORECASE)
_GRAMS = r"(?P<g>\d+(?:\.\d+)?)\s*(?:g|gr|grams?)?"
# "Protein 150g", "protein: 150", "Protein - 150 g", "150g protein"
PROTEIN_RE = re.compile(rf"^protein\s*[:=\-\u2013\u2014]?\s*{_GRAMS}\s*$", re.IGNORECASE)
PROTEIN_TRAIL_RE = re.compile(rf"^(?P<g>\d+(?:\.\d+)?)\s*(?:g|gr|grams?)\s+(?:of\s+)?protein\s*$", re.IGNORECASE)
# "Creatine 5g", "creatine: 5", "Creatine - 5 g", "5g creatine"
CREATINE_RE = re.compile(rf"^creatine\s*[:=\-\u2013\u2014]?\s*{_GRAMS}\s*$", re.IGNORECASE)
CREATINE_TRAIL_RE = re.compile(r"^(?P<g>\d+(?:\.\d+)?)\s*(?:g|gr|grams?)\s+(?:of\s+)?creatine\s*$", re.IGNORECASE)
# "VO2max 42.5", "vo2 max: 42", "VO2 Max - 42.5 ml/kg/min", "42.5 vo2max"
_VO2 = r"(?P<v>\d{2}(?:\.\d+)?)"
VO2_RE = re.compile(rf"^vo[2\u2082]\s*(?:max)?\s*[:=\-\u2013\u2014]?\s*{_VO2}\s*(?:ml/kg/min)?\s*$", re.IGNORECASE)
VO2_TRAIL_RE = re.compile(rf"^{_VO2}\s+vo[2\u2082]\s*(?:max)?\s*$", re.IGNORECASE)
_COUNT = r"(?P<n>\d{1,4})"
# "pages 25", "Reading - 25 pages", "read: 25", "25 pages"
PAGES_RE = re.compile(rf"^(?:pages?|read(?:ing)?)\s*[:=\-\u2013\u2014]?\s*{_COUNT}\s*(?:pages?)?\s*$", re.IGNORECASE)
PAGES_TRAIL_RE = re.compile(rf"^(?:[A-Za-z][A-Za-z ]*?\s*[:=\-\u2013\u2014]\s*)?{_COUNT}\s+pages?\s*$", re.IGNORECASE)
# "prayers 5", "Prayers: 4/5", "5 prayers", or the names: "prayers fajr dhuhr asr"
PRAYERS_RE = re.compile(r"^(?:prayers?|prayed|salah|salat)\s*[:=\-\u2013\u2014]?\s*(?P<n>\d)(?:\s*/\s*5)?\s*$", re.IGNORECASE)
PRAYERS_TRAIL_RE = re.compile(r"^(?P<n>\d)\s+(?:prayers?|salah|salat)\s*$", re.IGNORECASE)
PRAYERS_NAMES_RE = re.compile(r"^(?:prayers?|prayed|salah|salat)\s*[:=\-\u2013\u2014]?\s+(?P<names>[A-Za-z][A-Za-z ,&+/-]*)$", re.IGNORECASE)
PRAYER_NAMES = {"fajr": "fajr", "fajar": "fajr", "subh": "fajr", "dhuhr": "dhuhr", "zuhr": "dhuhr", "duhr": "dhuhr",
                "asr": "asr", "maghrib": "maghrib", "magrib": "maghrib", "isha": "isha", "ishaa": "isha", "esha": "isha"}


def count_prayers(line: str):
    """Return the number of prayers a line logs (0 to 5), or None if the line is not a prayers line."""
    m = PRAYERS_RE.match(line) or PRAYERS_TRAIL_RE.match(line)
    if m:
        n = int(m.group("n"))
        return n if n <= 5 else None
    m = PRAYERS_NAMES_RE.match(line)
    if m:
        words = [w for w in re.split(r"[\s,&+/-]+", m.group("names").lower()) if w]
        if words and all(w in PRAYER_NAMES for w in words):
            return len({PRAYER_NAMES[w] for w in words})
    return None

APPLESCRIPT = r'''
on run argv
    set folderName to item 1 of argv
    set out to ""
    tell application "Notes"
        set matches to every folder whose name is folderName
        if (count of matches) is 0 then
            set AppleScript's text item delimiters to " | "
            set names to (name of every folder) as text
            error "No Notes folder named \"" & folderName & "\". Folders found: " & names
        end if
        repeat with f in matches
            repeat with n in (notes of f)
                set out to out & (name of n) & (character id 31) & (plaintext of n) & (character id 30)
            end repeat
        end repeat
    end tell
    return out
end run
'''


def slug(text: str) -> str:
    """Make a safe InfluxDB tag value: lowercase letters, digits and hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def e1rm(weight: float, reps: int) -> float:
    """Epley estimated one-rep max."""
    return round(weight if reps <= 1 else weight * (1 + reps / 30), 1)


def fmt(x: float) -> str:
    return repr(float(x))


def _open_session(text: str, default_who: str, warn):
    """Turn a header line like 'sam 2026-12-05 Push' into (who, base_ns), or None."""
    m = TITLE_RE.match(text.strip())
    who = slug(m.group(1) or default_who)
    if not who:
        warn(f"skipping session, no name given and no default: {text!r}")
        return None
    try:
        day = datetime.strptime(m.group(2), "%Y-%m-%d").replace(hour=12, tzinfo=timezone.utc)
    except ValueError:
        warn(f"skipping session, invalid date: {text!r}")
        return None
    return who, int(day.timestamp()) * 1_000_000_000


def _is_header(line: str) -> bool:
    """A header has a date up front and no WEIGHTxREPS tokens."""
    return bool(TITLE_RE.match(line)) and not any(SET_RE.match(t) for t in line.split())


def parse_note(title: str, body: str, default_who: str, warn=lambda m: None) -> list[str]:
    """Parse one note into InfluxDB line-protocol lines.

    A note may hold one workout (date in the title) or many (a header line such as
    'sam 2026-12-05 Push' starts each session; the title can be anything).
    """
    title = title.strip()
    title_m = TITLE_RE.match(title)
    fallback_who = default_who or (title_m.group(1) if title_m and title_m.group(1) else "")

    session = None
    skipping = False  # a bad header was seen; ignore its lines quietly
    warned = False
    if title_m:
        session = _open_session(title, default_who, warn)
        skipping = session is None

    lines: list[str] = []
    counters: dict[tuple, int] = {}  # per (athlete, day, exercise) set counter keeps timestamps unique
    for raw in body.replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if _is_header(line):
            if title_m and line == title:
                continue  # the note's own title line, already handled
            session = _open_session(line, fallback_who, warn)
            skipping = session is None
            continue
        bw = BW_RE.match(line)
        st = STEPS_RE.match(line) or STEPS_TRAIL_RE.match(line)
        pr = PROTEIN_RE.match(line) or PROTEIN_TRAIL_RE.match(line)
        cr = CREATINE_RE.match(line) or CREATINE_TRAIL_RE.match(line)
        pg = PAGES_RE.match(line) or PAGES_TRAIL_RE.match(line)
        pray = count_prayers(line)
        vo = VO2_RE.match(line) or VO2_TRAIL_RE.match(line)
        tokens = line.split()
        name_parts, sets, bad = [], [], []
        if not bw and not st and not pr and not cr and not pg and not vo and pray is None:
            for tok in tokens:
                sm = SET_RE.match(tok)
                if sm:
                    sets.append(sm)
                elif sets:
                    bad.append(tok)  # junk after the first set
                else:
                    name_parts.append(tok)
            if not sets:
                continue  # comment / free text
        if session is None:
            if not skipping and not warned:
                warn(f"data found before any dated header in note {title!r}; ignored")
                warned = True
            continue
        who, base_ns = session
        if bw:
            lines.append(f"bodyweight,who={who} weight={fmt(float(bw.group(1)))} {base_ns}")
            continue
        if pray is not None:
            lines.append(f"prayers,who={who} count={pray}i {base_ns}")
            continue
        if vo:
            lines.append(f"vo2max,who={who} value={fmt(float(vo.group('v')))} {base_ns}")
            continue
        if pg:
            lines.append(f"pages,who={who} count={int(pg.group('n'))}i {base_ns}")
            continue
        if pr:
            # one point per athlete per day, like steps
            lines.append(f"protein,who={who} grams={fmt(float(pr.group('g')))} {base_ns}")
            continue
        if cr:
            lines.append(f"creatine,who={who} grams={fmt(float(cr.group('g')))} {base_ns}")
            continue
        if st:
            # one point per athlete per day: re-imports and a corrected number overwrite it
            lines.append(f"steps,who={who} count={int(st.group('n').replace(',', ''))}i {base_ns}")
            continue
        if bad:
            warn(f"ignoring {bad} in line {line!r}")
        exercise = slug(" ".join(name_parts))
        if not exercise:
            warn(f"set data with no exercise name: {line!r}")
            continue
        for sm in sets:
            weight, reps = float(sm.group(1)), int(sm.group(2))
            for _ in range(int(sm.group(3) or 1)):
                key = (who, base_ns, exercise)
                n = counters[key] = counters.get(key, 0) + 1
                ts = base_ns + n * 1_000_000_000
                lines.append(
                    f"lift,who={who},exercise={exercise} "
                    f"weight={fmt(weight)},reps={reps}i,set={n}i,"
                    f"e1rm={fmt(e1rm(weight, reps))},volume={fmt(weight * reps)} {ts}"
                )
    return lines


def read_apple_notes(folder: str) -> list[tuple[str, str]]:
    res = subprocess.run(
        ["osascript", "-e", APPLESCRIPT, folder],
        capture_output=True, text=True, timeout=60,
    )
    if res.returncode != 0:
        raise RuntimeError(f"osascript failed: {res.stderr.strip()}")
    notes = []
    for chunk in res.stdout.split("\x1e"):
        if "\x1f" in chunk:
            title, body = chunk.split("\x1f", 1)
            notes.append((title.strip(), body))
    return notes


def read_dir(path: str) -> list[tuple[str, str]]:
    out = []
    for p in sorted(Path(path).iterdir()):
        if p.suffix.lower() in (".txt", ".md") and p.is_file():
            out.append((p.stem, p.read_text(encoding="utf-8")))
    return out


def read_text(text: str) -> list[tuple[str, str]]:
    first, _, rest = text.partition("\n")
    return [(first.strip(), text)]


def push(lines: list[str], url: str, org: str, bucket: str, token: str) -> None:
    q = urllib.parse.urlencode({"org": org, "bucket": bucket, "precision": "ns"})
    req = urllib.request.Request(
        f"{url.rstrip('/')}/api/v2/write?{q}",
        data="\n".join(lines).encode(),
        headers={"Authorization": f"Token {token}", "Content-Type": "text/plain; charset=utf-8"},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=30).close()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"InfluxDB returned {e.code}: {e.read().decode(errors='replace')}") from e


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--notes", action="store_true", help="read a macOS Notes folder")
    src.add_argument("--dir", help="directory of .txt/.md files")
    src.add_argument("--file", help="single note file")
    src.add_argument("--stdin", action="store_true", help="read one note from stdin")
    ap.add_argument("--folder", default=os.environ.get("LIFT_FOLDER", "Lifting"),
                    help="Notes folder name (default: $LIFT_FOLDER or 'Lifting')")
    ap.add_argument("--who", default=os.environ.get("LIFT_WHO", ""),
                    help="default athlete name if the note title has none (default: $LIFT_WHO)")
    ap.add_argument("--push", action="store_true",
                    help="POST to InfluxDB (uses INFLUX_URL, INFLUX_ORG, INFLUX_BUCKET, INFLUX_TOKEN)")
    args = ap.parse_args(argv)

    def warn(msg: str) -> None:
        print(f"lifttrack: {msg}", file=sys.stderr)

    if args.notes:
        notes = read_apple_notes(args.folder)
    elif args.dir:
        notes = read_dir(args.dir)
    elif args.file:
        notes = read_text(Path(args.file).read_text(encoding="utf-8"))
    else:
        notes = read_text(sys.stdin.read())

    out: list[str] = []
    for title, body in notes:
        out.extend(parse_note(title, body, args.who, warn))

    if args.push:
        if not out:
            warn("nothing to push")
            return 0
        env = {k: os.environ.get(k, "") for k in ("INFLUX_ORG", "INFLUX_BUCKET", "INFLUX_TOKEN")}
        missing = [k for k, v in env.items() if not v]
        if missing:
            warn(f"missing environment variables: {', '.join(missing)}")
            return 2
        push(out, os.environ.get("INFLUX_URL", "http://127.0.0.1:8086"),
             env["INFLUX_ORG"], env["INFLUX_BUCKET"], env["INFLUX_TOKEN"])
        warn(f"pushed {len(out)} points")
    else:
        print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
