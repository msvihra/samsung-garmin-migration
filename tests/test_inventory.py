from datetime import UTC, date, datetime
from pathlib import Path
import tempfile
import unittest

from fixtures import CANARY, HEADER, populate, write
from garmin_migration.inventory import inventory
from garmin_migration.workouts import flag_conflicts, parse_time, workout


class InventoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_inventory(self):
        populate(self.root)
        files = [p for p in self.root.rglob("*") if p.is_file()]
        before = {p: p.read_bytes() for p in files}
        result = inventory(files)
        self.assertEqual(result.counts, {
            "workouts": 3, "auxiliary exercise": 1, "daily summaries": 1,
            "body measurements": 3, "archive heart_rate": 1, "sensor files": 1,
            "GPS files": 1,
        })
        self.assertEqual(result.sports, {"walking": 1, "running": 1, "unknown": 1})
        self.assertEqual(result.periods["cutoff unset"], 3)
        for flag in ("malformed rows", "missing weight", "unrecognized weight unit",
                     "unmatched JSON files", "sensor missing heart rate",
                     "unsupported sport", "sparse GPS files", "missing or ambiguous JSON links"):
            self.assertEqual(result.issues[flag], 1, flag)
        self.assertEqual(result.issues["missing GPS reference"], 2)
        self.assertEqual(result.issues["overlap"], 3)
        self.assertEqual(result.issues["duplicate ID"], 2)
        self.assertNotIn(CANARY, result.report(None))
        self.assertIn("Garmin duplicates: unchecked", result.report(None))
        self.assertEqual(before, {p: p.read_bytes() for p in files})

    def test_invalid_and_ambiguous_references(self):
        table = write(self.root / "table.csv", HEADER +
                      "id,mtb,2025-01-05T00:00:00Z,,1000,broken.json,shared.json,\n")
        broken = write(self.root / "broken.json", "{")
        shared = write(self.root / "shared.json", "[]")
        result = inventory([table, broken, shared, shared])
        self.assertEqual(result.issues["invalid JSON files"], 1)
        self.assertEqual(result.issues["missing or ambiguous JSON links"], 1)

    def test_unknown_table_and_missing_values(self):
        other = write(self.root / "unrelated.csv", "a,b\n1,2")
        main = write(self.root / "main.csv", HEADER + "a,mtb,,,,,,\n")
        result = inventory([other, main])
        for issue in ("missing start_time", "missing duration",
                      "unrecognized or incomplete tables", "invalid or ambiguous time"):
            self.assertEqual(result.issues[issue], 1)
        self.assertEqual(result.periods["unresolved"], 1)


def session(start="2025-02-01T23:59:30+01:00", uid="", **extra):
    return workout(dict(start_time=start, exercise_type="1002", duration="60000",
                        datauuid=uid) | extra)


class TimingTests(unittest.TestCase):
    def test_exclusive_cutoff(self):
        cutoff = date(2025, 2, 2)
        self.assertEqual(session().period(cutoff), "spans cutoff")
        self.assertEqual(session(duration="10000").period(cutoff), "before cutoff")
        self.assertEqual(session("2025-02-02T00:00:00+09:00").period(cutoff),
                         "on or after cutoff")
        self.assertEqual(session("2025-02-01T23:10:00-07:00").period(cutoff),
                         "before cutoff")

    def test_text_without_a_zone_is_utc(self):
        # UTC has no DST gap or fold, so these instants are never ambiguous.
        for value, hour in (("2025-03-30 00:59:00", 1), ("2025-03-30 01:00:00", 3),
                            ("2025-10-26 00:30:00", 2), ("2025-10-26 01:30:00", 2),
                            ("2025-01-01 08:00:00", 9)):
            local = parse_time(value, fallback="Europe/Berlin")
            self.assertEqual(local.hour, hour)
            self.assertEqual(local.astimezone(UTC),
                             datetime.fromisoformat(value).replace(tzinfo=UTC))
        self.assertIsNone(parse_time("2025-01-01 08:00:00"))
        self.assertEqual(parse_time("2025-01-01 08:00:00", "UTC+0100").hour, 9)
        self.assertEqual(parse_time("1735689600000", "3600000").hour, 1)
        self.assertIsNone(parse_time("1735689600000"))

    def test_end_time_and_offsets(self):
        w = session(end_time="2025-02-01T23:59:50+01:00", duration="20000")
        self.assertEqual(w.end.second, 50)
        self.assertIsNone(session(duration="-1").end)
        self.assertIsNone(session("broken").end)

    def test_signatures_do_not_collapse_distinct_ids(self):
        a, b = session(uid="a"), session(uid="b")
        flag_conflicts([a, b])
        self.assertNotIn("possible duplicate", a.flags)
        c = session("2025-02-01T22:59:30Z")
        flag_conflicts([a, b, c])
        for item in (a, b, c):
            self.assertIn("possible duplicate", item.flags)
            self.assertNotIn("duplicate ID", item.flags)

    def test_active_duration_can_differ_from_elapsed_time(self):
        a = session(end_time="2025-02-02T00:02:00+01:00")
        b = session(end_time="2025-02-02T00:03:00+01:00")
        flag_conflicts([a, b])
        self.assertIn("possible duplicate", b.flags)
        self.assertIn("invalid duration", session(duration="999999999").flags)

    def test_adjacent_intervals_are_disjoint(self):
        a, b = session(), session("2025-02-02T00:00:30+01:00")
        flag_conflicts([a, b])
        self.assertNotIn("overlap", a.flags)
