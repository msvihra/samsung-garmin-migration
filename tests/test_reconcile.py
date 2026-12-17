"""Source reconciliation must catch semantic errors even with valid FIT CRCs."""
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fixtures import CANARY, write
from garmin_migration import fit, privacy
from garmin_migration.batch import stage
from garmin_migration.inventory import inventory
from garmin_migration.reconcile import reconcile
from garmin_migration.samples import samples_for
from test_privacy import invoke


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.source = base / "source"
        self.source.mkdir(mode=0o700)
        self.out = base / "batch-audit"
        self.csv = write(self.source / "exercise.csv", (
            "datauuid,exercise_type,start_time,end_time,time_offset,duration,"
            "distance,calorie,mean_heart_rate,max_heart_rate,location_data,live_data\n"
            f"{CANARY},1002,2025-01-01 10:00:00.250,2025-01-01 10:01:10.250,"
            "UTC+0100,60000,123.456,0,120,125,gps.json,hr.json\n"))
        self.gps = write(self.source / "gps.json", json.dumps({"data": [
            dict(timestamp=1735725600250, latitude=45.123456, longitude=5.4,
                 altitude=100.49, distance=0, speed=1.2345),
            dict(timestamp=1735725630250, latitude=45.2, longitude=5.5,
                 altitude=110.03, distance=120.123, speed=2.3456),
        ]}))
        self.hr = write(self.source / "hr.json", json.dumps([
            dict(start_time="2025-01-01T10:00:30.250Z", heart_rate=125, cadence=87),
            dict(start_time="2025-01-01T10:00:00.250Z", heart_rate=115, cadence=85),
        ]))
        self.files = {p.name: [p] for p in (self.gps, self.hr)}
        self.paths = list(self.source.iterdir())
        self.cutoff = date(2025, 2, 1)
        self.inv = inventory(self.paths, self.cutoff)
        self.row = self.inv.source_rows[0]
        samples = samples_for(self.inv.workouts[0], self.row, self.files, self.inv.links)
        self.data = fit.activity(self.inv.workouts[0], self.row, samples, 123)

    def test_rounding_pauses_and_merged_samples(self):
        audit = reconcile(self.row, self.files, self.data)
        self.assertEqual(audit["differences"], [])
        self.assertEqual(audit["status"], "matched")
        self.assertEqual(audit["samsung"]["distance_m"], 123.456)
        self.assertAlmostEqual(audit["fit"]["distance_m"], 123.46)
        for side in ("samsung", "fit"):
            self.assertEqual(audit[side]["timer_ms"], 60000)
            self.assertEqual(audit[side]["elapsed_ms"], 70000)
            self.assertEqual(audit[side]["gps_points"], 2)
            self.assertEqual(audit[side]["samples"]["heart_rate"], 2)
            self.assertEqual(audit[side]["calories_kcal"], 0)

    def test_valid_crc_wrong_values(self):
        for index, field, reason in [
                (-2, 5, "sport"), (-2, 2, "start time"), (-3, 253, "end time"),
                (-1, 0, "active duration"), (-1, 5, "local time"), (-3, 7, "elapsed duration"),
                (-2, 9, "distance_m"), (-2, 16, "average_hr_bpm"),
                (-3, 16, "max_hr_bpm"), (2, 0, "sample latitude"),
                (2, 1, "sample longitude"), (2, 2, "sample altitude"),
                (2, 4, "sample cadence"), (2, 5, "sample distance"),
                (2, 6, "sample speed"), (3, 253, "sample timestamps")]:
            with self.subTest(reason=reason):
                messages = fit.decode(self.data)
                messages[index][1][field] += 2
                audit = reconcile(self.row, self.files, fit.encode(messages))
                self.assertIn(reason, audit["differences"])
                self.assertEqual(audit["status"], "held")

    def test_missing_is_distinct_from_zero(self):
        audit = reconcile(self.row | {"calorie": ""}, self.files, self.data)
        self.assertIn("calories_kcal", audit["differences"])

    def test_rereads_source_samples(self):
        points = json.loads(self.hr.read_bytes())
        points[0]["heart_rate"] = 130
        write(self.hr, json.dumps(points))
        audit = reconcile(self.row, self.files, self.data)
        self.assertIn("sample heart_rate", audit["differences"])

    def test_dropped_sample_never_published(self):
        messages = fit.decode(self.data)
        del messages[2][1][3]
        self.out.mkdir(mode=0o700)
        with patch.object(fit, "activity", return_value=fit.encode(messages)):
            self.assertTrue(stage(self.inv, self.paths, self.cutoff, self.out, manual=True))
        self.assertFalse((self.out / "ready-to-import").exists())
        self.assertFalse(list(self.out.rglob("*.fit")))
        self.assertEqual(json.loads((self.out / "manifest.json").read_bytes())["records"], [])
        audit, = json.loads((self.out / "reconciliation.json").read_bytes()).values()
        self.assertEqual(audit["samsung"]["samples"]["heart_rate"], 2)
        self.assertEqual(audit["fit"]["samples"]["heart_rate"], 1)
        self.assertEqual(audit["differences"], ["sample heart_rate"])
        self.assertNotIn("file", audit)

    def test_sandbox_holds_wrong_units_and_keeps_good_file(self):
        header, row = self.csv.read_text().splitlines()
        write(self.csv, header + ",distance_unit\n" + row + ",km\n" +
              "other,walking,2025-01-02T10:00:00Z,,,60000,,,,,,walk.json,\n")
        write(self.source / "walk.json", json.dumps([
            dict(timestamp="2025-01-02T10:00:00Z", heart_rate=105)]))
        with patch.object(privacy, "storage_root", return_value=self.source):
            self.assertEqual(invoke(["--prepare-import", "--cutoff", "2025-02-01",
                                     "--input", str(self.source), "--output", str(self.out),
                                     "--confirm-private-storage"]), (1, "REVIEW\n", ""))
        path = self.out / "reconciliation.json"
        self.assertFalse(path.stat().st_mode & 0o077)
        text = path.read_text()
        self.assertNotIn(CANARY, text)
        self.assertNotIn("45.123456", text)
        audits = {a["status"]: a for a in json.loads(text).values()}
        self.assertEqual(audits["held"]["differences"], ["distance_unit"])
        files = list(self.out.rglob("*.fit"))
        self.assertEqual(files, [self.out / "ready-to-import" / audits["matched"]["file"]])


class LongRecordingTests(unittest.TestCase):
    """Garmin rejects very long files, so they keep fewer readings."""

    def build(self, seconds):
        from datetime import date, datetime, timedelta, UTC
        import tempfile
        from fixtures import write
        from garmin_migration import fit
        from garmin_migration.batch import stage
        from garmin_migration.inventory import inventory
        start = datetime(2024, 6, 1, 6, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "source").mkdir()
            points = [dict(start_time=int((start + timedelta(seconds=s)).timestamp() * 1000),
                           latitude=46 + s / 1e6, longitude=14.5, altitude=500 + s % 50,
                           heart_rate=100 + s % 40, distance=round(s * 0.9, 2), speed=0.9)
                      for s in range(seconds + 1)]
            write(root / "source" / "hike.json", json.dumps(points))
            write(root / "source" / "exercise.csv",
                  "com.samsung.shealth.exercise,1,1\n"
                  "datauuid,exercise_type,start_time,time_offset,duration,distance,calorie,"
                  "mean_heart_rate,max_heart_rate,location_data,live_data,\n"
                  f"hike,13001,2024-06-01 06:00:00.000,UTC+0200,{seconds * 1000},"
                  f"{seconds * 0.9:.2f},900,120,139,hike.json,,\n")
            paths = list((root / "source").iterdir())
            batch = root / "batch"
            batch.mkdir()
            cutoff = date(2025, 1, 1)
            stage(inventory(paths, cutoff), paths, cutoff, batch, manual=True)
            audit = next(iter(json.loads((batch / "reconciliation.json").read_bytes()).values()))
            files = list((batch / "ready-to-import").rglob("*.fit"))
            records = [f for n, f in fit.decode(files[0].read_bytes()) if n == 20] if files else []
            return audit, records

    def test_long_recording_is_thinned_and_still_matches(self):
        audit, records = self.build(5 * 3600)
        self.assertEqual(audit["status"], "matched", audit["differences"])
        self.assertLessEqual(len(records), 14_700)
        stamps = [r[253] for r in records]
        gaps = {b - a for a, b in zip(stamps, stamps[1:])}
        self.assertEqual(gaps, {2})
        self.assertEqual(audit["samsung"]["omitted"]["thinned_seconds"], 2)
        self.assertEqual(audit["samsung"]["omitted"]["thinned_records"], 18_001 - len(records))
        # The final distance is kept.
        self.assertEqual(records[-1][5], 5 * 3600 * 90)

    def test_short_recording_keeps_every_second(self):
        audit, records = self.build(3600)
        self.assertEqual(audit["status"], "matched", audit["differences"])
        self.assertEqual(len(records), 3601)
        self.assertNotIn("thinned_records", audit["samsung"]["omitted"])
