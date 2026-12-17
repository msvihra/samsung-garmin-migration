"""Synthetic daily totals only. Values and days are invented."""
from datetime import UTC, date, datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fixtures import write
from garmin_migration import privacy
from garmin_migration.daily import collect, encode, test_days
from test_privacy import invoke


def ms(day):
    return int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp() * 1000)


def steps(*rows):
    head = ("com.samsung.shealth.step_daily_trend,6303001,3\n"
            "source_type,count,distance,calorie,deviceuuid,day_time,\n")
    return head + "".join(f"{s},{c},{d},10,x,{ms(day)},\n" for day, s, c, d in rows)


def floors(*rows):
    head = ("com.samsung.shealth.tracker.floors_day_summary,6303001,2\n"
            "floor_count,deviceuuid,day_time,\n")
    return head + "".join(f"{f},x,{ms(day)},\n" for day, f in rows)


def calories(*rows):
    head = ("com.samsung.shealth.calories_burned.details,6303001,2\n"
            "com.samsung.shealth.calories_burned.rest_calorie,"
            "com.samsung.shealth.calories_burned.active_calorie,"
            "com.samsung.shealth.calories_burned.day_time,\n")
    # Real exports write the day as text, older ones in milliseconds.
    return head + "".join(f"{r},{a},{day} 00:00:00.000,\n" for day, r, a in rows)


DAYS = [date(2020, 3, d) for d in range(1, 7)]


def tables(root, extra_steps=(), days=DAYS):
    return [
        write(root / "steps.csv", steps(*[(d, "-2", 8000 + d.day, 6123.4) for d in days],
                                        *[(d, "0", 1, 1) for d in days], *extra_steps)),
        write(root / "floors.csv", floors(*[(d, 7.0 + d.day) for d in days])),
        write(root / "calories.csv", calories(*[(d, 1700.4, 400.2) for d in days])),
        write(root / "other.csv", "com.samsung.shealth.exercise,1,1\na,b\n"),
    ]


class CollectTests(unittest.TestCase):
    def collect(self, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            return collect(tables(Path(tmp), **kwargs), date(2020, 3, 6))

    def test_merged_source_only_and_cutoff(self):
        days, report, held = self.collect()
        self.assertEqual(sorted(days), DAYS[:5])
        self.assertEqual(days[DAYS[0]], {"steps": 8001, "distance": 6123.4, "floors": 8.0,
                                         "calories": 1700.4 + 400.2, "active": 400.2})
        self.assertEqual(report["on or after cutoff"], 3)
        self.assertEqual(held, {})

    def test_conflicting_rows_are_held(self):
        days, _, held = self.collect(extra_steps=[(DAYS[1], "-2", 9999, 1)])
        self.assertNotIn("steps", days[DAYS[1]])
        self.assertIn("floors", days[DAYS[1]])
        self.assertEqual(held, {"step_daily_trend: different values on one day": 1})

    def test_file_layout(self):
        days, _, _ = self.collect()
        data = encode({DAYS[0]: days[DAYS[0]]})
        self.assertEqual(data.decode().split("\n"), [
            "Activities",
            '"Date","Calories Burned","Steps","Distance","Floors","Minutes Sedentary",'
            '"Minutes Lightly Active","Minutes Fairly Active","Minutes Very Active",'
            '"Activity Calories"',
            '"2020-03-01","2101","8001","6.12","8","0","0","0","0","400"',
            ""])

    def test_complete_days(self):
        from collections import Counter
        from garmin_migration.daily import complete
        report = Counter()
        full = {"steps": 1, "distance": 2, "calories": 900, "active": 3}
        kept = complete({DAYS[0]: full, DAYS[1]: {"steps": 1, "distance": 2},
                         DAYS[2]: {"calories": 900, "active": 3, "floors": 4}}, report)
        self.assertEqual(kept, {DAYS[0]: {**full, "floors": 0}})
        self.assertEqual(report, {"floors set to 0": 1, "left out: no calories": 1,
                                  "left out: no steps": 1})

    def test_day_formats(self):
        from garmin_migration.daily import day_of
        self.assertEqual(day_of("2020-03-01 00:00:00.000"), DAYS[0])
        self.assertEqual(day_of(str(ms(DAYS[0]))), DAYS[0])
        for bad in ("2020-03-01 06:00:00.000", str(ms(DAYS[0]) + 1), "2020-03-01T00:00:00+01:00"):
            with self.assertRaises(ValueError):
                day_of(bad)

    def test_test_days_skip_first_day(self):
        days, _, _ = self.collect()
        self.assertEqual(sorted(test_days(days, 3)), DAYS[1:4])


class PrepareTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.source = self.base / "source"
        self.source.mkdir(mode=0o700)
        self.batch = self.base / "batch-daily-test"
        self.prepare = ["--prepare-daily", "--input", str(self.source),
                        "--output", str(self.batch), "--confirm-private-storage",
                        "--cutoff", "2020-03-06"]
        for name, value in (("storage_root", self.source), ("private_base", self.base)):
            replacement = patch.object(privacy, name, return_value=value)
            replacement.start()
            self.addCleanup(replacement.stop)
        tables(self.source)

    def test_test_file(self):
        code, out, err = invoke(self.prepare + ["--test-days", "3"])
        self.assertEqual((code, err), (0, ""))
        self.assertIn('"days": 3', out)
        ready = self.batch / "ready-to-import"
        self.assertEqual([p.name for p in ready.iterdir()], ["daily-test.csv"])
        lines = (ready / "daily-test.csv").read_text().split("\n")
        self.assertEqual([line[:13] for line in lines[2:5]],
                         ['"2020-03-02",', '"2020-03-03",', '"2020-03-04",'])
        report = json.loads((self.batch / "report.json").read_bytes())
        self.assertEqual((report["exported_days"], report["comparison_problems"]), (3, {}))

    def test_all_days(self):
        self.assertEqual(invoke(self.prepare)[0], 0)
        ready = self.batch / "ready-to-import"
        self.assertEqual([p.name for p in ready.iterdir()], ["daily-001.csv"])
        self.assertEqual(len((ready / "daily-001.csv").read_text().split("\n")), 8)

    def test_days_per_file(self):
        self.assertEqual(invoke(self.prepare + ["--days-per-file", "2"])[0], 0)
        ready = self.batch / "ready-to-import"
        self.assertEqual(sorted(p.name for p in ready.iterdir()),
                         ["daily-001.csv", "daily-002.csv", "daily-003.csv"])

    def test_assume_timezone(self):
        dry = ["--dry-run", "--input", str(self.source), "--confirm-private-storage"]
        for zone in ("Nowhere/Town", "CET+1", "Berlin"):
            self.assertEqual(invoke(dry + ["--assume-timezone", zone])[0], 2, zone)
        self.assertIn(invoke(dry + ["--assume-timezone", "Europe/Berlin"])[0], (0, 1))

    def test_arguments(self):
        self.assertEqual(invoke(self.prepare[:-2])[0], 2)
        self.assertEqual(invoke(["--prepare-weight", *self.prepare[1:], "--days-per-file", "5"])[0], 2)
        self.assertEqual(invoke(self.prepare + ["--test-days", "9"])[0], 2)
        weight = ["--prepare-weight", *self.prepare[1:], "--test-days", "3"]
        self.assertEqual(invoke(weight)[0], 2)


class GarminDailyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "ready-to-import").mkdir()
        values = {"steps": 8001, "distance": 6123.4, "floors": 8.0, "calories": 2100.6,
                  "active": 400.2}
        (self.root / "ready-to-import/daily-test.csv").write_bytes(
            encode({DAYS[0]: values, DAYS[1]: {"steps": 12, "distance": 9.0, "floors": 0,
                                               "calories": 1500, "active": 0}}))

    def garmin(self, first, second=None):
        return {"2020-03-01": {"summary status": 200, "steps status": 200, "floors status": 404,
                               "summary": first},
                "2020-03-02": {"summary status": 200, "steps status": 200, "floors status": 404,
                               "summary": second or {"totalSteps": 12,
                                                     "totalDistanceMeters": 9}}}

    def test_same(self):
        from garmin_migration.personal import batch_days, compare_daily
        self.assertEqual(batch_days(self.root), ["2020-03-01", "2020-03-02"])
        statuses, fields = compare_daily(self.root, self.garmin(
            {"totalSteps": 8001, "totalDistanceMeters": 6120, "floorsAscended": 8,
             "totalKilocalories": 2101, "activeKilocalories": 400}))
        self.assertEqual(statuses["floors status"], {"404": 2})
        self.assertEqual({k: v["same"] for k, v in fields.items()},
                         {"Steps": 2, "Distance": 2, "Floors": 1, "Calories Burned": 1,
                          "Activity Calories": 1})
        self.assertEqual(fields["Floors"]["missing in Garmin"], 1)
        self.assertFalse(any(v["differs"] for v in fields.values()))

    def test_miles_and_missing(self):
        from garmin_migration.personal import compare_daily
        _, fields = compare_daily(self.root, self.garmin(
            {"totalSteps": 8001, "totalDistanceMeters": 9855, "floorsAscended": None}))
        self.assertEqual(fields["Distance"]["differs"], 1)
        self.assertEqual(fields["Distance"]["Garmin/file ratio"], 1.61)  # 9855 m / 6.12 km
        self.assertEqual(fields["Floors"]["missing in Garmin"], 2)
        with self.assertRaises(ValueError):
            compare_daily(self.root, {"2020-03-01": {}})

    def test_floor_chart_fallback(self):
        from garmin_migration.personal import compare_daily
        garmin = self.garmin({"totalSteps": 8001, "totalDistanceMeters": 6123})
        garmin["2020-03-01"]["floors"] = 8.0
        _, fields = compare_daily(self.root, garmin)
        self.assertEqual(fields["Floors"]["same"], 1)

    def test_key_shapes(self):
        from garmin_migration.personal import compare_daily, shape
        kinds = shape({"totalSteps": None, "totalDistanceMeters": 5, "userProfileId": 7,
                       "calendarDate": "2020-03-01", "privacyProtected": False})
        self.assertEqual(kinds, {"totalSteps": "empty", "totalDistanceMeters": "number",
                                 "calendarDate": "str"})
        garmin = self.garmin({"totalSteps": None})
        garmin["2020-03-01"]["summary keys"] = kinds
        statuses, _ = compare_daily(self.root, garmin)
        self.assertEqual(statuses["keys"]["summary totalSteps"], {"empty": 1})
