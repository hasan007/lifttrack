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
        lines, _ = self.parse(title="2026-12-05", who="Alex")
        self.assertIn("who=alex", lines[0])
        lines, warns = self.parse(title="Leg day")
        self.assertEqual(lines, [])
        self.assertEqual(len(warns), 1)

    def test_no_who_anywhere_skips(self):
        lines, warns = self.parse(title="2026-12-05")
        self.assertEqual(lines, [])
        self.assertEqual(len(warns), 1)

    def test_multiword_exercise_and_repeat(self):
        body = "Incline DB 50x10\nIncline DB 50x9\n"
        lines, _ = self.parse(body=body)
        self.assertIn("exercise=incline-db", lines[0])
        self.assertIn("set=2i", lines[1])

    def test_invalid_date(self):
        lines, warns = self.parse(title="sam 2026-13-45")
        self.assertEqual(lines, [])
        self.assertEqual(len(warns), 1)

    def test_junk_after_sets_warns(self):
        _, warns = self.parse(body="bench 135x8 felt-easy\n")
        self.assertEqual(len(warns), 1)

    def test_bodyweight_units(self):
        lines, _ = self.parse(body="bw 82.5 kg\n")
        self.assertIn("bodyweight,who=sam weight=82.5 ", lines[0])


if __name__ == "__main__":
    unittest.main()
