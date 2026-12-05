import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import insights as ins  # noqa: E402

TODAY = date(2026, 12, 5)


def row(who, ex, day, weight, reps):
    return {"who": who, "exercise": ex, "day": day, "weight": float(weight), "reps": reps,
            "e1rm": round(weight * (1 + reps / 30), 1) if reps > 1 else float(weight),
            "volume": float(weight * reps)}


def sample():
    rows = []
    # two sessions in the previous week (Nov 26, Nov 28), two in the last 7 days (Dec 1, Dec 4)
    for d, w in [(date(2026, 11, 26), 115), (date(2026, 11, 28), 120), (date(2026, 12, 1), 125), (date(2026, 12, 4), 130)]:
        rows += [row("sam", "bench-press", d, w, 8), row("sam", "bench-press", d, w + 5, 5),
                 row("sam", "squats", d, w + 50, 5)]
    rows += [row("lee", "bench-press", date(2026, 11, 20), 100, 5)]
    return ins.group_rows(rows)


class CsvTests(unittest.TestCase):
    def test_parse_csv(self):
        text = (",result,table,_time,who,exercise,weight,reps,e1rm,volume\n"
                ",_result,0,2026-11-06T12:00:01Z,sam,squats,175,5,204.2,875\n"
                ",_result,0,2026-11-06T12:00:02Z,sam,squats,185,5,,925\n")  # second row has a missing value
        rows = ins.parse_csv(text)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["day"], date(2026, 11, 6))
        self.assertEqual(rows[0]["reps"], 5)


class FactsTests(unittest.TestCase):
    def test_daily_pr_and_delta(self):
        g = sample()["sam"]
        f = ins.daily_facts(g)
        self.assertEqual(f["date"], "2026-12-04")
        bench = next(e for e in f["entries"] if e["exercise"] == "bench-press")
        self.assertTrue(bench["pr"])
        self.assertGreater(bench["delta"], 0)
        self.assertIn("New e1RM best", ins.daily_text(f))
        self.assertIn("bench press", ins.daily_text(f))  # names are readable

    def test_first_session_text(self):
        g = ins.group_rows([row("lee", "squats", date(2026, 12, 4), 100, 5)])["lee"]
        self.assertIn("First time logging", ins.daily_text(ins.daily_facts(g)))

    def test_daily_plural(self):
        g = ins.group_rows([row("x", "squats", TODAY, 100, 5)])["x"]
        self.assertIn("1 lift, 1 set,", ins.daily_text(ins.daily_facts(g)))

    def test_weekly_counts(self):
        f = ins.weekly_facts(sample()["sam"], TODAY)
        self.assertEqual(f["sessions"], 2)
        self.assertEqual(f["sessions_prev"], 2)
        self.assertEqual(f["training_days_28"], 4)
        self.assertIsNotNone(f["volume_pct"])
        t = ins.weekly_text(f)
        self.assertIn("2 sessions", t)
        self.assertIn("of the last 28 days", t)

    def test_weekly_inactive(self):
        f = ins.weekly_facts(sample()["lee"], TODAY)
        t = ins.weekly_text(f)
        self.assertIn("No sessions in the last 7 days", t)
        self.assertIn("Nov 20", t)
        self.assertIn("15 days ago", t)

    def test_single_session_grammar(self):
        g = ins.group_rows([row("x", "squats", TODAY, 100, 5)])["x"]
        self.assertIn("1 session ", ins.weekly_text(ins.weekly_facts(g, TODAY)))


class OutputTests(unittest.TestCase):
    def test_line_protocol_escaping(self):
        l = ins.line("sam", "daily", 123, 'Said "hi" \\ ok\nnext')
        self.assertEqual(l, 'insight,who=sam,period=daily text="Said \\"hi\\" \\\\ ok next" 123')

    def test_items_and_cache(self):
        warns = []
        items = list(ins.build_items(sample(), TODAY, "", warns.append))
        self.assertEqual(len(items), 4)  # 2 people x (daily + weekly)
        cache = {k: h for k, h, _ in items}
        self.assertEqual(list(ins.build_items(sample(), TODAY, "", warns.append, cache)), [])

    def test_number_check(self):
        facts = {"a": 130.0}
        plain = "Bench 130.0 up 5.0"
        self.assertTrue(ins.numbers_ok("Nice, bench reached 130 this week, up 5.", facts, plain))
        self.assertFalse(ins.numbers_ok("Bench reached 135.", facts, plain))

    def test_rewrite_accepts_good_and_rejects_bad(self):
        facts, plain, warns = {"v": 12}, "Volume 12", []
        good = ins.rewrite("python3 -c \"print('Volume was 12 today, nice work.')\"", facts, plain, 2, warns.append)
        self.assertEqual(good, "Volume was 12 today, nice work.")
        bad = ins.rewrite("python3 -c \"print('Volume was 99.')\"", facts, plain, 2, warns.append)
        self.assertEqual(bad, plain)
        broken = ins.rewrite("definitely-not-a-command-xyz", facts, plain, 2, warns.append)
        self.assertEqual(broken, plain)
        failing = ins.rewrite("python3 -c \"import sys; sys.exit(3)\"", facts, plain, 2, warns.append)
        self.assertEqual(failing, plain)
        self.assertEqual(len(warns), 3)

    def test_prompt_is_a_critical_coach(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "prompt.txt")
            cmd = f"python3 -c \"import sys; open(r'{out}','w').write(sys.stdin.read()); print('ok 12')\""
            ins.rewrite(cmd, {"v": 12}, "Volume 12", 2, lambda m: None, "hasan")
            with open(out) as fh:
                prompt = fh.read()
        self.assertIn("strength coach", prompt)
        self.assertIn("critical when progress is missing", prompt)
        self.assertIn("hasan", prompt)
        self.assertIn("never \"you\"", prompt)

    def test_cache_key_changes_with_prompt_version(self):
        days = {date(2026, 12, 1): {"bench-press": [{"weight": 100.0, "reps": 5, "e1rm": 116.7, "volume": 500.0}]}}
        a = list(ins.build_items({"hasan": days}, date(2026, 12, 5), "", lambda m: None))
        h1 = a[0][1]
        old = ins.PROMPT_VERSION
        try:
            ins.PROMPT_VERSION = "other"
            h2 = list(ins.build_items({"hasan": days}, date(2026, 12, 5), "", lambda m: None))[0][1]
        finally:
            ins.PROMPT_VERSION = old
        self.assertNotEqual(h1, h2)


if __name__ == "__main__":
    unittest.main()
