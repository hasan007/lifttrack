import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lifttrack as lt  # noqa: E402

NOTE = """sam 2026-12-05 Push
bench 135x8 145x6 155x5
ohp 95x8x3
bw 182
felt strong today
"""


class ParseTests(unittest.TestCase):
    def parse(self, title="sam 2026-12-05 Push", body=NOTE, who=""):
        warnings = []
        return lt.parse_note(title, body, who, warnings.append), warnings

    def test_counts_and_title_line_ignored(self):
        lines, warns = self.parse()
        # 3 bench + 3 ohp (x3 expands) + 1 bodyweight
        self.assertEqual(len(lines), 7)
        self.assertEqual(warns, [])

    def test_line_protocol_shape(self):
        lines, _ = self.parse()
        self.assertTrue(lines[1].startswith("lift,who=sam,exercise=bench weight=145.0,reps=6i,set=2i,e1rm=174.0,volume=870.0 "))

    def test_timestamps_unique_per_exercise(self):
        lines, _ = self.parse()
        keys = [(l.split(" ")[0], l.split(" ")[-1]) for l in lines]
        self.assertEqual(len(keys), len(set(keys)))

    def test_epley(self):
        self.assertEqual(lt.e1rm(100, 1), 100.0)
        self.assertEqual(lt.e1rm(100, 10), 133.3)

    def test_default_who_and_bad_title(self):
        lines, _ = self.parse(title="2026-12-05", body="bench 135x8\n", who="Alex")
        self.assertIn("who=alex", lines[0])
        lines, warns = self.parse(title="Leg day", body="bench 135x8\n")
        self.assertEqual(lines, [])
        self.assertEqual(len(warns), 1)

    def test_no_who_anywhere_skips(self):
        lines, warns = self.parse(title="2026-12-05", body="bench 135x8\n")
        self.assertEqual(lines, [])
        self.assertEqual(len(warns), 1)

    def test_multiword_exercise_and_repeat(self):
        body = "Incline DB 50x10\nIncline DB 50x9\n"
        lines, _ = self.parse(body=body)
        self.assertIn("exercise=incline-db", lines[0])
        self.assertIn("set=2i", lines[1])

    def test_invalid_date(self):
        lines, warns = self.parse(title="sam 2026-13-45", body="bench 135x8\n")
        self.assertEqual(lines, [])
        self.assertEqual(len(warns), 1)

    def test_junk_after_sets_warns(self):
        _, warns = self.parse(body="bench 135x8 felt-easy\n")
        self.assertEqual(len(warns), 1)

    def test_bodyweight_units(self):
        lines, _ = self.parse(body="bw 82.5 kg\n")
        self.assertIn("bodyweight,who=sam weight=82.5 ", lines[0])


    def test_steps_line(self):
        for text in ("steps 8432", "Steps 8,432", "steps: 8432", "steps 8432 steps"):
            lines, warns = self.parse(body=text + "\n")
            self.assertEqual(len(lines), 1, text)
            self.assertTrue(lines[0].startswith("steps,who=sam count=8432i "), lines[0])
            self.assertEqual(warns, [], text)

    def test_walking_format(self):
        for text, n in (("Walking - 10,000 steps", 10000), ("Walking - 12,000 steps", 12000),
                        ("walking 9000", 9000), ("Walk: 7,500 steps", 7500), ("8432 steps", 8432),
                        ("Walking \u2013 6,000 steps", 6000)):
            lines, warns = self.parse(body=text + "\n")
            self.assertEqual(len(lines), 1, text)
            self.assertTrue(lines[0].startswith(f"steps,who=sam count={n}i "), lines[0])
            self.assertEqual(warns, [], text)

    def test_protein_lines(self):
        for text, g in (("Protein 150g", "150.0"), ("protein: 150", "150.0"), ("Protein - 162.5 g", "162.5"),
                        ("150g protein", "150.0"), ("120 grams of protein", "120.0")):
            lines, warns = self.parse(body=text + "\n")
            self.assertEqual(len(lines), 1, text)
            self.assertTrue(lines[0].startswith(f"protein,who=sam grams={g} "), lines[0])
            self.assertEqual(warns, [], text)

    def test_protein_not_confused(self):
        for text in ("protein shake after", "protein bar 20x3 nope", "high protein day"):
            lines, _ = self.parse(body=text + "\n")
            self.assertFalse(any(l.startswith("protein,") for l in lines), text)

    def test_creatine_lines(self):
        for text, g in (("Creatine 5g", "5.0"), ("creatine: 5", "5.0"), ("Creatine - 3.5 g", "3.5"),
                        ("5g creatine", "5.0"), ("5 grams of creatine", "5.0")):
            lines, warns = self.parse(body=text + "\n")
            self.assertEqual(len(lines), 1, text)
            self.assertTrue(lines[0].startswith(f"creatine,who=sam grams={g} "), lines[0])
            self.assertEqual(warns, [], text)

    def test_creatine_not_confused(self):
        for text in ("creatine", "forgot creatine", "creatine after workout"):
            lines, _ = self.parse(body=text + "\n")
            self.assertFalse(any(l.startswith("creatine,") for l in lines), text)

    def test_vo2max_lines(self):
        for text, v in (("vo2max 42", "42.0"), ("VO2 Max: 42.5", "42.5"), ("Vo2 max - 39 ml/kg/min", "39.0"),
                        ("vo2 41.2", "41.2"), ("43 VO2max", "43.0")):
            lines, warns = self.parse(body=text + "\n")
            self.assertEqual(len(lines), 1, text)
            self.assertTrue(lines[0].startswith(f"vo2max,who=sam value={v} "), lines[0])
            self.assertEqual(warns, [], text)

    def test_vo2max_not_confused(self):
        for text in ("vo2 max", "vo2 max intervals today", "vo2 max 4 rounds"):
            lines, _ = self.parse(body=text + "\n")
            self.assertFalse(any(l.startswith("vo2max,") for l in lines), text)

    def test_pages_lines(self):
        for text, n in (("pages 25", 25), ("Pages: 40", 40), ("Reading - 25 pages", 25), ("read 12", 12), ("30 pages", 30)):
            lines, warns = self.parse(body=text + "\n")
            self.assertEqual(len(lines), 1, text)
            self.assertTrue(lines[0].startswith(f"pages,who=sam count={n}i "), lines[0])
            self.assertEqual(warns, [], text)

    def test_pages_not_confused(self):
        for text in ("read 30m", "reading was hard today", "pages of the book were boring", "read 30 minutes"):
            lines, _ = self.parse(body=text + "\n")
            self.assertFalse(any(l.startswith("pages,") for l in lines), text)

    def test_prayers_count_lines(self):
        for text, n in (("prayers 5", 5), ("Prayers: 4/5", 4), ("Prayers - 3", 3), ("5 prayers", 5), ("prayers 0", 0)):
            lines, warns = self.parse(body=text + "\n")
            self.assertEqual(len(lines), 1, text)
            self.assertTrue(lines[0].startswith(f"prayers,who=sam count={n}i "), lines[0])
            self.assertEqual(warns, [], text)

    def test_prayers_by_name(self):
        for text, n in (("prayers fajr dhuhr asr", 3), ("Prayers: Fajr, Zuhr, Asr, Maghrib, Isha", 5),
                        ("prayers fajr fajr", 1)):
            lines, _ = self.parse(body=text + "\n")
            self.assertEqual(len(lines), 1, text)
            self.assertTrue(lines[0].startswith(f"prayers,who=sam count={n}i "), lines[0])

    def test_prayers_not_confused(self):
        for text in ("prayers 6", "prayers were hard today", "prayers fajr and lots of tea", "prayer mat 50x2"):
            lines, _ = self.parse(body=text + "\n")
            self.assertFalse(any(l.startswith("prayers,") for l in lines), text)

    def test_other_text_is_not_steps(self):
        for text in ("Walking to the gym was nice", "felt like 10000 steps", "8432", "bench 135x8 steps"):
            lines, _ = self.parse(body=text + "\n")
            self.assertFalse(any(l.startswith("steps,") for l in lines), text)

    def test_steps_only_day_and_not_confused_with_exercises(self):
        lines, _ = self.parse(body="steps 12000\nstep-ups 25x10\n")
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("steps,who=sam count=12000i "))
        self.assertTrue(lines[1].startswith("lift,who=sam,exercise=step-ups "))

    def test_steps_same_day_same_timestamp(self):
        a, _ = self.parse(body="steps 5000\n")
        b, _ = self.parse(body="steps 7000\n")
        self.assertEqual(a[0].split()[-1], b[0].split()[-1])  # a corrected count overwrites


class MultiSessionTests(unittest.TestCase):
    LOG = """sam 2026-11-06 Legs
bw 184
squat 175x5 185x5
sam 2026-11-09 Push
bench 135x8
squat 200x3
"""

    def test_one_note_many_sessions(self):
        warns = []
        lines = lt.parse_note("workout log", self.LOG, "", warns.append)
        self.assertEqual(warns, [])
        self.assertEqual(len(lines), 5)
        days = {int(l.split(" ")[-1]) // (86400 * 10**9) for l in lines}
        self.assertEqual(len(days), 2)

    def test_default_who_in_headers(self):
        lines = lt.parse_note("log", "2026-11-06 Legs\nsquat 175x5\n", "alex", lambda m: None)
        self.assertIn("who=alex", lines[0])

    def test_same_exercise_in_two_sessions_not_overwritten(self):
        lines = lt.parse_note("log", self.LOG, "", lambda m: None)
        keys = [(l.split(" ")[0], l.split(" ")[-1]) for l in lines]
        self.assertEqual(len(keys), len(set(keys)))

    def test_sets_before_header_warn_once(self):
        warns = []
        lines = lt.parse_note("log", "bench 135x8\nsquat 185x5\n", "sam", warns.append)
        self.assertEqual(lines, [])
        self.assertEqual(len(warns), 1)


if __name__ == "__main__":
    unittest.main()
