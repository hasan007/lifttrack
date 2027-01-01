# lifttrack

Log workouts as plain text in the iPhone Notes app, then chart your progress (and a friend's) with free tools on a Mac: Telegraf, InfluxDB and the InfluxDB web UI.

```
iPhone Notes --iCloud--> Mac Notes --osascript--> lifttrack.py --Telegraf--> InfluxDB --> charts
```

## Note format

One note per workout, in an iCloud Notes folder called `Lifting`.

**Header:** `name YYYY-MM-DD label`, for example `sam 2026-12-05 Push`. The name tags the data, so two people can share one folder. If the name is left out, `$LIFT_WHO` is used.

There are two ways to organize notes:
- **One running log note (easiest):** give the note any title, such as `Workout log`, and put a header line before each session. Everything under a header belongs to that date until the next header.
- **One note per workout:** put the header in the note's title.

**Body:** one exercise per line, then its sets as `weight x reps`.

```
hasan 2026-12-05 Push
bench 135x8 145x6 155x5
ohp 95x8x3          <- weight x reps x number of sets (3 sets of 8 at 95)
incline db 50x10 50x9
bw 182              <- bodyweight
protein 150g        <- that day's protein in grams ("Protein - 150g" works too)
creatine 5g         <- that day's creatine in grams ("Creatine - 5g" works too)
vo2max 42.5         <- VO2 max from Apple Watch ("VO2 Max - 42.5" works too)
pages 25            <- pages read that day ("Reading - 25 pages" works too)
prayers 5           <- prayers prayed that day, 0 to 5 (or: prayers fajr dhuhr asr)
steps 8432          <- that day's step count; "Walking - 10,000 steps" works too (rest days fine)
felt strong today   <- lines with no sets are ignored
```

Each set is stored with its weight, reps, volume (weight x reps) and estimated 1RM (Epley formula). Use whatever unit you like, as long as you're consistent. The tool never converts units.

## Setup (macOS)

```bash
git clone <this repo> && cd lifttrack
python3 -m unittest discover tests      # optional: run the tests
bash scripts/setup.sh                   # installs and configures everything, prints the next steps
```

Requires Python 3.9+ and [Homebrew](https://brew.sh). The setup script installs `influxdb@2` (InfluxDB v2, not the newer v3 that plain `influxdb` now installs), `influxdb-cli` and `telegraf`.

Try the parser without any of that:

```bash
python3 lifttrack.py --file my-note.txt          # prints line protocol
python3 lifttrack.py --notes --who sam           # reads the Notes folder
```

## Charts

Open <http://localhost:8086>, go to Data Explorer, switch to the Script Editor and paste queries from `queries.flux`. Save the ones you like to a dashboard.

## Grafana dashboards (optional, nicer than the InfluxDB UI)

```bash
git pull
bash scripts/setup-grafana.sh
```

This installs Grafana with Homebrew, connects it to your local InfluxDB, and imports a **LiftTrack** dashboard with **Athlete** and **Lift** dropdowns (both default to All): a lift summary table (current and best e1RM, heaviest set and sessions for every athlete and lift), then one e1RM chart and one top-set chart per lift side by side, weekly volume by lift, best e1RM per lift, training days per week, bodyweight, a **step tracker** (miles walked in the last 7 days against a 30 mile goal, average steps per day, and steps per day), a **protein tracker** (average and per day against a 150 g target), a **creatine tracker** (days logged and grams per day), **VO2 max** (latest and over time) and a table of recent sets. Open <http://localhost:3000> (first login `admin` / `admin`, then set a new password).

You need an InfluxDB API token with **read** access to the `lifts` bucket. A separate read-only token is safest. The script asks for it and never stores it in the repo; Grafana keeps it in its own database.

To build your own dashboards, use Dashboards > New. The data source is named "LiftTrack InfluxDB". Edit any LiftTrack panel to copy its Flux query as a starting point. Re-running the script overwrites only the dashboard named LiftTrack, so make a copy (Save as) before customizing it.

After a `git pull` that changes the dashboard, run `bash scripts/update-grafana-dashboard.sh` (asks only for your Grafana password).

**Consistency calendar:** the dashboard has a per-person grid (one row per person, one cell per day: grey = no training, green = trained) plus a "Training days in range" comparison. Set the time picker to **Last 30 days** or **This month so far** for a month view. Both are built in, with no plugin needed.

If the dropdowns come up empty, open the dashboard's Settings > Variables, click a variable, then "Run query" and save.

## Coach notes (daily and 7-day summaries)

`insights.py` reads everyone's sets from InfluxDB and writes short notes back into it: one per person for their latest session (new e1RM bests, ups and downs vs the last session) and a rolling 7-day recap (sessions, volume change, bests, training days out of the last 28). The dashboard's **Coach notes** table shows them and follows the Athlete dropdown.

`life.py` adds a short **takeaway** for each of a person's last two logged days: a verdict, what was won (new bests, targets hit) and what was missed. It is rule-based, with no model.

The background job runs it right after each sync, and `insights.py` only writes when the facts changed. To enable it after pulling this update:

```bash
git pull
bash scripts/install-launchd.sh      # answer Y to keep your saved token and settings
bash scripts/update-grafana-dashboard.sh
```

Try it by hand without writing anything: `set -a; . ~/.config/lifttrack/env; set +a; python3 insights.py`

**Optional: let a model reword the notes.** Set `LIFT_LLM_CMD` in `~/.config/lifttrack/env` to any command that reads a prompt on stdin and prints text. Keep the quotes. The reworded text is kept only if every number in it already appears in the computed facts; otherwise the plain rule-based note is used. The command runs from an empty temporary folder.

*Claude on your Pro plan (via Claude Code):*

```bash
curl -fsSL https://claude.ai/install.sh | bash     # or: brew install --cask claude-code
claude --version                                    # in a NEW terminal window
claude                                              # first run: log in with your Claude account in the browser, then /exit
echo "Say OK" | claude -p --permission-mode dontAsk # should print a reply
echo "LIFT_LLM_CMD=\"$(command -v claude) -p --permission-mode dontAsk\"" >> ~/.config/lifttrack/env
```

- Make sure `ANTHROPIC_API_KEY` is **not** set (`echo $ANTHROPIC_API_KEY` should print nothing), or Claude Code bills API usage instead of your plan.
- Do **not** add `--bare`: bare mode ignores your subscription login and needs an API key.
- `--permission-mode dontAsk` makes unattended runs deny anything that would need approval. The notes need no tools.
- Preview the reworded notes without saving them: `set -a; . ~/.config/lifttrack/env; set +a; python3 insights.py`

*A local model (Ollama):* `LIFT_LLM_CMD="ollama run llama3.2"` (check Ollama's docs for current model names).

## Wheel of life (Mind, Body, Spirit)

`life.py` turns your logs into three scores out of 10, recalculated every 5 minutes from the last 7 days:

| Score | Based on |
|---|---|
| **Mind** | pages read, against `LIFT_TARGET_PAGES` a day (default 20) |
| **Spirit** | prayers prayed, out of 5 a day |
| **Body** | the average of: training days against `LIFT_TARGET_SESSIONS` a week (default 4), steps against `LIFT_TARGET_STEPS` (default 10,000) and protein against `LIFT_TARGET_PROTEIN` (default 150 g) |

A day with nothing logged counts as zero, and each part is capped at 10. Someone who has never logged a thing (say, pages) gets no score for it instead of a zero, and Body only averages the parts they do log. The scores are stored in InfluxDB (`lifescore`), the Grafana dashboard shows a Mind/Body/Spirit gauge per athlete, a trend over time, pages per day and a prayer calendar, and a one-line weekly summary appears in the Coach notes table (period `life`). No model is involved. Targets can be set in `~/.config/lifttrack/env`; the example lines are in the commented block there.

```bash
python3 life.py            # print the latest scores, write nothing
python3 life.py --push     # write them (the background job does this every 5 minutes)
```

## Texting (iMessage)

`notify.py` texts people their coach notes and nudges through the Messages app on the Mac that runs the sync. It runs at the end of every 5-minute sync, after the notes are written, and only messages people listed in `LIFT_NOTIFY`.

| Message | When |
|---|---|
| Session note | once, after someone logs a session (only within a day of the session, so turning this on never sends old history) |
| Weekly recap | once a week, default Sunday from 19:00 |
| Nudge | "no session logged in N days", once per gap, default after 3 days |

Nothing is sent during quiet hours (default 22:00 to 08:00); it waits for the next run. Sent messages are recorded in `~/.config/lifttrack/notify-state.json`, so nobody gets the same text twice, and a failed send is retried on the next run.

Setup:

1. Make sure the Mac is signed in to iMessage (Messages app, Settings, iMessage) and each friend is reachable by iMessage, ideally by the phone number or Apple ID email you list. Get each friend's OK first.
2. Add to `~/.config/lifttrack/env`:
   ```
   LIFT_NOTIFY="hasan=+15551234567,yasin=yasin@example.com"
   # optional
   LIFT_NOTIFY_QUIET=22-8
   LIFT_NOTIFY_WEEKLY=sun@19
   LIFT_NOTIFY_NUDGE_DAYS=3
   ```
   Names must match the names in your notes (`hasan`, `yasin`, ...).
3. Test sending to yourself. macOS will ask whether the app may control Messages; click OK:
   ```bash
   set -a; . ~/.config/lifttrack/env; set +a
   python3 notify.py --test hasan
   ```
4. Preview what the real run would send, without sending: `python3 notify.py --dry-run`.
5. Run `bash scripts/install-launchd.sh` (keep your settings) once so the job includes the notifier.

To stop texting someone, remove them from `LIFT_NOTIFY`. Empty or unset means nothing is sent. Phone numbers stay in the env file on your Mac and never go into the repo.

## Sharing with a friend

1. In Notes, right-click the `Lifting` folder > Share Folder and invite your friend.
2. You each start your note titles with your own name.
3. One Mac runs the stack and reads both people's notes. Every query groups by `who`, so you get one line per person.
4. To show them the dashboard, use [Tailscale](https://tailscale.com) (free personal tier) and have them open `http://<your-mac-tailscale-name>:8086`. Anyone you let into that InfluxDB can see everything in it, so only share with people you trust.

If your friend doesn't use Apple Notes, they can keep `.txt` files (named like the titles above) in a shared folder, and you run `python3 lifttrack.py --dir /path/to/folder`. You can run that alongside `--notes`; add a second `[[inputs.exec]]` block to the Telegraf config.

## Permissions

macOS asks permission the first time something tries to control Notes. Under Telegraf as a background service, the prompt may not appear. If no data shows up, go to System Settings > Privacy & Security > Automation and allow it, or use the fallback below.

**Recommended: background job without Telegraf.** After InfluxDB is set up and you have an API token (Load Data > API Tokens), run:

```bash
bash scripts/install-launchd.sh     # asks for the token, installs a job that runs every 5 minutes
tail -f ~/Library/Logs/lifttrack.log
bash scripts/uninstall-launchd.sh   # to remove it
```

The token is stored in `~/.config/lifttrack/env` (readable only by you), never in the repo.

**Manual run:** run the script yourself with `--push`:

```bash
export INFLUX_ORG=lifting INFLUX_BUCKET=lifts INFLUX_TOKEN=...   # INFLUX_URL defaults to http://127.0.0.1:8086
python3 lifttrack.py --notes --push
```

## Notes

- Re-importing is safe. Each set gets a fixed timestamp (noon UTC on the note's date, plus one second per set of that exercise), so re-reading a note overwrites the same points instead of duplicating them.
- If you edit a note to remove a set, the old point stays in the database. Delete it from the InfluxDB UI or the CLI if that matters.
- Two sets of one exercise in the same note are numbered in order, even across separate lines.
- Everything is local. Nothing leaves your Mac unless you share the dashboard.

## Ideas

- Add Kapacitor for alerts (for example, no workout in 5 days, or e1RM flat for 4 weeks).
- Add a bodyweight-relative score as another field if you want fairer comparisons between lifters.

MIT license.
