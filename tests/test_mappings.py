import unittest

from fixtures import CANARY
from garmin_migration import fit, reconcile
from garmin_migration.inventory import Inventory
from garmin_migration.workouts import LABELS, SPORTS, workout
from test_scale import SPORTS as FIXTURE_TYPES


class MappingTests(unittest.TestCase):
    def test_all_supported_types_are_exercised(self):
        exercised = {workout({"exercise_type": t}).sport for t in FIXTURE_TYPES}
        self.assertEqual(exercised, set(fit.SPORTS))
        self.assertEqual(exercised, LABELS)
        for label in SPORTS.keys() | LABELS:
            with self.subTest(label=label):
                raw = label.upper().replace(" ", "_")
                sport = workout({"exercise_type": raw}).sport
                expected = reconcile.SAMSUNG.get(label, label)
                self.assertEqual(sport, expected)
                self.assertEqual(reconcile.FIT_SPORT[fit.SPORTS[sport]], expected)

    def test_custom_ambiguous_and_unknown_types_remain_held(self):
        for raw in ("10007", "12001", "14010", "99999",
                    "OTHER SPORT", "CIRCUIT_TRAINING", "muay thai", ""):
            with self.subTest(raw=raw):
                w = workout({"exercise_type": raw})
                self.assertIn("unsupported sport", w.flags)
                self.assertNotIn(w.sport, fit.SPORTS)

    def test_local_report_summarizes_without_arbitrary_source_strings(self):
        result = Inventory()
        for value in ("15003", "15003", "MOUNTAIN_BIKING", "14010", CANARY):
            result.add("workouts", {"exercise_type": value}, None)
        report = result.report(None)
        self.assertIn("15003 -> indoor cycling (FIT 2/6): 2", report)
        self.assertIn("mountain biking -> mtb (FIT 2/8): 1", report)
        self.assertIn("14010 -> hold for review: 1", report)
        self.assertNotIn(CANARY.lower(), report.lower())
        self.assertIn("unrecognized label -> hold for review: 1", report)
