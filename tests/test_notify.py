import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import insights as ins  # noqa: E402
import notify as nt  # noqa: E402


def grouped(last_day, who="sam"):
    rows = [{"who": who, "exercise": "bench-press", "day": last_day, "weight": 100.0, "reps": 5,
             "e1rm": 116.7, "volume": 500.0}]
    return ins.group_rows(rows)


REC = {"sam": "+15551234567"}


class SettingsTests(unittest.TestCase):
    def test_recipients(self):
        warns = []
        r = nt.parse_recipients("Sam=+1 (555) 123-4567, lee=lee@example.com; bad=hello, nohandle, =+15550000000", warns.append)
        self.assertEqual(r, {"sam": "+15551234567", "lee": "lee@example.com"})
        self.assertEqual(len(warns), 3)

    def test_empty_recipients(self):
        self.assertEqual(nt.parse_recipients(""), {})

    def test_quiet_hours(self):
        self.assertTrue(nt.in_quiet(23, 22, 8))
        self.assertTrue(nt.in_quiet(3, 22, 8))
        self.assertFalse(nt.in_quiet(8, 22, 8))
        self.assertFalse(nt.in_quiet(12, 22, 8))
        self.assertTrue(nt.in_quiet(13, 12, 14))
        self.assertEqual(nt.parse_quiet("junk"), (22, 8))
        self.assertEqual(nt.parse_quiet("23-7"), (23, 7))

    def test_weekly_setting(self):
        self.assertEqual(nt.parse_weekly("sun@19"), (6, 19))
        self.assertEqual(nt.parse_weekly("Friday@18"), (4, 18))
        self.assertEqual(nt.parse_weekly("nonsense"), (6, 19))


class PlanTests(unittest.TestCase):
    NOON = datetime(2026, 12, 9, 12, 0)  # a Wednesday

    def test_daily_sent_once(self):
        g = grouped(date(2026, 12, 9))
        notes = {("sam", "daily"): (date(2026, 12, 9), "Sam hit a new best.")}
        todo = nt.plan(g, notes, self.NOON, REC, {})
        self.assertEqual([m["text"] for m in todo], ["Sam hit a new best."])
        self.assertEqual(todo[0]["handle"], "+15551234567")
        again = nt.plan(g, notes, self.NOON, REC, {todo[0]["key"]: "x"})
        self.assertEqual(again, [])

    def test_stale_or_old_daily_not_sent(self):
        g = grouped(date(2026, 12, 4))  # 5 days old: no daily, but a nudge
        notes = {("sam", "daily"): (date(2026, 12, 4), "Old note.")}
        todo = nt.plan(g, notes, self.NOON, REC, {})
        self.assertEqual([m["key"].split("|")[1] for m in todo], ["nudge"])
        # the note must be for the latest session
        g2 = grouped(date(2026, 12, 9))
        self.assertEqual(nt.plan(g2, {("sam", "daily"): (date(2026, 12, 8), "n")}, self.NOON, REC, {}), [])

    def test_unlisted_person_ignored(self):
        g = grouped(date(2026, 12, 9), who="yasin")
        notes = {("yasin", "daily"): (date(2026, 12, 9), "n")}
        self.assertEqual(nt.plan(g, notes, self.NOON, REC, {}), [])

    def test_quiet_hours_hold_everything(self):
        g = grouped(date(2026, 12, 9))
        notes = {("sam", "daily"): (date(2026, 12, 9), "n")}
        self.assertEqual(nt.plan(g, notes, datetime(2026, 12, 9, 23, 30), REC, {}), [])
        self.assertEqual(len(nt.plan(g, notes, datetime(2026, 12, 10, 8, 5), REC, {})), 1)  # next morning

    def test_weekly_only_on_the_day_and_hour(self):
        g = grouped(date(2026, 12, 12))
        notes = {("sam", "weekly"): (date(2026, 12, 13), "Last 7 days: 3 sessions.")}
        sunday_18 = datetime(2026, 12, 13, 18, 0)
        sunday_19 = datetime(2026, 12, 13, 19, 0)
        self.assertEqual(nt.plan(g, notes, sunday_18, REC, {}), [])
        todo = nt.plan(g, notes, sunday_19, REC, {})
        self.assertEqual(len(todo), 1)
        self.assertEqual(todo[0]["key"], "sam|weekly|2026-W50")
        self.assertEqual(nt.plan(g, notes, datetime(2026, 12, 13, 20, 0), REC, {todo[0]["key"]: "x"}), [])
        # a recap written on an earlier day is not sent
        old = {("sam", "weekly"): (date(2026, 12, 12), "old")}
        self.assertEqual(nt.plan(g, old, sunday_19, REC, {}), [])

    def test_nudge_once_per_gap(self):
        g = grouped(date(2026, 12, 5))
        todo = nt.plan(g, {}, self.NOON, REC, {})
        self.assertEqual(len(todo), 1)
        self.assertIn("4 days", todo[0]["text"])
        self.assertIn("Sam,", todo[0]["text"])
        self.assertEqual(nt.plan(g, {}, self.NOON, REC, {todo[0]["key"]: "x"}), [])
        self.assertEqual(nt.plan(g, {}, self.NOON, REC, {}, nudge_days=0), [])
        self.assertEqual(nt.plan(grouped(date(2026, 12, 8)), {}, self.NOON, REC, {}), [])  # only 1 day

    def test_prune(self):
        sent = {"a": "2026-12-01T10:00:00", "b": "2025-01-01T10:00:00"}
        self.assertEqual(nt.prune(sent, date(2026, 12, 9)), {"a": "2026-12-01T10:00:00"})


class NotesCsvTests(unittest.TestCase):
    def test_parse_notes(self):
        text = (",result,table,_time,_value,who,period\n"
                ",_result,0,2026-12-09T12:00:00Z,Sam hit a best.,sam,daily\n"
                ",_result,1,2026-12-09T12:00:00Z,Recap.,sam,weekly\n")
        n = nt.parse_notes(text)
        self.assertEqual(n[("sam", "daily")], (date(2026, 12, 9), "Sam hit a best."))
        self.assertEqual(n[("sam", "weekly")][1], "Recap.")


class MainTests(unittest.TestCase):
    ENV = {"INFLUX_ORG": "o", "INFLUX_BUCKET": "b", "INFLUX_TOKEN": "t", "LIFT_NOTIFY": "sam=+15551234567"}

    def run_main(self, state, args, send, now="2026-12-09T12:00"):
        rows = [{"who": "sam", "exercise": "bench-press", "day": date(2026, 12, 9), "weight": 100.0, "reps": 5,
                 "e1rm": 116.7, "volume": 500.0}]
        notes = {("sam", "daily"): (date(2026, 12, 9), "Sam hit a new best.")}
        with mock.patch.dict(os.environ, self.ENV, clear=False), \
                mock.patch.object(ins, "fetch_rows", return_value=rows), \
                mock.patch.object(nt, "fetch_notes", return_value=notes):
            return nt.main(["--state", state, "--now", now] + args, send=send)

    def test_sends_once_and_records(self):
        with tempfile.TemporaryDirectory() as d:
            state = os.path.join(d, "s.json")
            calls = []
            send = lambda h, t: (calls.append((h, t)) or (True, ""))  # noqa: E731
            self.assertEqual(self.run_main(state, [], send), 0)
            self.assertEqual(calls, [("+15551234567", "Sam hit a new best.")])
            self.assertEqual(self.run_main(state, [], send), 0)
            self.assertEqual(len(calls), 1)  # second run: nothing new

    def test_dry_run_sends_and_records_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            state = os.path.join(d, "s.json")
            calls = []
            send = lambda h, t: (calls.append(h) or (True, ""))  # noqa: E731
            self.run_main(state, ["--dry-run"], send)
            self.assertEqual(calls, [])
            self.assertFalse(os.path.exists(state))

    def test_failed_send_is_retried_next_run(self):
        with tempfile.TemporaryDirectory() as d:
            state = os.path.join(d, "s.json")
            self.assertEqual(self.run_main(state, [], lambda h, t: (False, "denied")), 1)
            calls = []
            self.run_main(state, [], lambda h, t: (calls.append(h) or (True, "")))
            self.assertEqual(len(calls), 1)

    def test_not_configured_is_silent(self):
        env = dict(self.ENV, LIFT_NOTIFY="")
        with mock.patch.dict(os.environ, env, clear=False):
            self.assertEqual(nt.main(["--state", "/nonexistent/x"], send=lambda h, t: (True, "")), 0)

    def test_test_message(self):
        calls = []
        with mock.patch.dict(os.environ, self.ENV, clear=False):
            rc = nt.main(["--test", "Sam"], send=lambda h, t: (calls.append((h, t)) or (True, "")))
            self.assertEqual(rc, 0)
            self.assertEqual(calls[0][0], "+15551234567")
            self.assertEqual(nt.main(["--test", "nobody"], send=lambda h, t: (True, "")), 2)


if __name__ == "__main__":
    unittest.main()
