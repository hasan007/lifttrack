import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import life  # noqa: E402

TODAY = date(2026, 12, 10)
T = {"pages": 20.0, "steps": 10000.0, "protein": 150.0, "sessions": 4.0}


def days(n, value, end=TODAY):
    return {end - timedelta(days=i): value for i in range(n)}


class ScoreTests(unittest.TestCase):
    def test_perfect_week(self):
        series = {"prayers": days(7, 5), "pages": days(7, 20), "steps": days(7, 10000), "protein": days(7, 150)}
        sessions = {TODAY - timedelta(days=i) for i in (0, 2, 4, 6)}
        s = life.score_day(TODAY, series, sessions, T)
        self.assertEqual((s["mind"], s["body"], s["spirit"]), (10.0, 10.0, 10.0))

    def test_spirit_counts_prayers_of_35(self):
        s = life.score_day(TODAY, {"prayers": days(7, 3)}, set(), T)
        self.assertEqual(s["spirit"], round(10 * 21 / 35, 1))
        self.assertEqual(s["detail"]["prayers"], 21)
        self.assertIsNone(s["mind"])
        self.assertIsNone(s["body"])

    def test_missing_days_count_as_zero(self):
        s = life.score_day(TODAY, {"pages": days(2, 20)}, set(), T)  # 40 of 140 pages
        self.assertEqual(s["mind"], round(10 * 40 / 140, 1))

    def test_prayers_capped_at_five_a_day(self):
        s = life.score_day(TODAY, {"prayers": days(7, 9)}, set(), T)
        self.assertEqual(s["spirit"], 10.0)

    def test_old_data_outside_window_ignored(self):
        old = {TODAY - timedelta(days=10): 20}
        s = life.score_day(TODAY, {"pages": old}, set(), T)
        self.assertEqual(s["mind"], 0.0)  # tracks pages, but nothing in the last 7 days

    def test_body_averages_only_what_is_logged(self):
        sessions = {TODAY, TODAY - timedelta(days=2)}  # 2 of 4 -> 0.5
        s = life.score_day(TODAY, {}, sessions, T)
        self.assertEqual(s["body"], 5.0)
        series = {"steps": days(7, 10000)}  # steps 1.0, sessions 0.5 -> 7.5
        self.assertEqual(life.score_day(TODAY, series, sessions, T)["body"], 7.5)

    def test_nothing_logged_gives_none(self):
        s = life.score_day(TODAY, {}, set(), T)
        self.assertEqual((s["mind"], s["body"], s["spirit"]), (None, None, None))


class TakeawayTests(unittest.TestCase):
    def test_clean_sweep(self):
        series = {"protein": {TODAY: 180}, "creatine": {TODAY: 5}}
        text = life.takeaway_text(TODAY, series, {}, T)
        self.assertEqual(text, life.ins.pick(["Clean sweep, 2 for 2.", "2 for 2. No notes."], TODAY))

    def test_misses(self):
        y = TODAY - timedelta(days=1)
        series = {"protein": {TODAY: 100}, "creatine": {y: 5}}
        text = life.takeaway_text(TODAY, series, {}, T)
        self.assertEqual(text, life.ins.pick(["0 for 2. Wake up.", "0 for 2. Reset tomorrow."], TODAY))

    def test_lines_cover_last_two_days(self):
        daily = {"sam": {"pages": days(5, 20)}}
        lines = life.takeaway_lines(daily, {}, TODAY, T)
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(l.startswith("insight,who=sam,period=takeaway ") for l in lines))


class OutputTests(unittest.TestCase):
    def test_summary_text(self):
        series = {"prayers": days(7, 5), "pages": days(2, 20)}
        s = life.score_day(TODAY, series, {TODAY}, T)
        text = life.summary_text(s, T)
        self.assertIn("Spirit 10.0", text)
        self.assertIn("Mind 2.9", text)
        self.assertIn("35 of 35 prayers", text)
        self.assertIn("40 of 140 pages", text)
        self.assertIn("Lowest:", text)

    def test_no_data_no_text(self):
        self.assertIsNone(life.summary_text(life.score_day(TODAY, {}, set(), T), T))

    def test_lines(self):
        daily = {"sam": {"prayers": days(7, 5)}, "lee": {}}
        results = life.compute(daily, {"sam": {TODAY}}, TODAY, T, history=3)
        self.assertEqual(sorted(results), ["sam"])
        lines = life.to_lines(results, TODAY, T)
        self.assertEqual(len([l for l in lines if l.startswith("lifescore,who=sam ")]), 3)
        self.assertTrue(any(l.startswith("insight,who=sam,period=life text=") for l in lines))
        self.assertIn("spirit=10.0", lines[-2] if lines[-1].startswith("insight") else lines[-1])

    def test_parse_daily(self):
        text = (",result,table,_time,_value,who,_measurement\n"
                ",_result,0,2026-12-10T12:00:00Z,5,sam,prayers\n"
                ",_result,0,2026-12-09T12:00:00Z,4,sam,prayers\n"
                ",_result,1,2026-12-10T12:00:00Z,25,sam,pages\n")
        d = life.parse_daily(text)
        self.assertEqual(d["sam"]["prayers"][date(2026, 12, 9)], 4.0)
        self.assertEqual(d["sam"]["pages"][date(2026, 12, 10)], 25.0)

    def test_query_converts_mixed_types_before_merging(self):
        # int counts (steps, pages, prayers) and float grams (protein) must not collide in one table
        q = life.DAILY_FLUX.format(bucket="lifts", days=30)
        self.assertLess(q.index("toFloat()"), q.index("group()"))

    def test_targets_env(self):
        t = life.targets_from_env({"LIFT_TARGET_PAGES": "30", "LIFT_TARGET_STEPS": "bad"})
        self.assertEqual(t["pages"], 30.0)
        self.assertEqual(t["steps"], 10000.0)


if __name__ == "__main__":
    unittest.main()
