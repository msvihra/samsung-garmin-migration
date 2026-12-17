"""Synthetic weigh-ins only. Values and times are invented."""
from datetime import UTC, date, datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fixtures import write
from garmin_migration import fit, privacy
from garmin_migration.manual import READY
from garmin_migration.weight import collect, pilot
from garmin_migration.manual import Activity
from test_privacy import invoke

HEADER = ("com.samsung.health.weight,6303001,4\n"
          "start_time,time_offset,weight,height,body_fat,total_body_water,"
          "skeletal_muscle_mass,basal_metabolic_rate,bmi,com.samsung.health.weight.datauuid,\n")
HEIGHTS = ("com.samsung.health.height,6303001,2\n"
           "start_time,time_offset,height,datauuid,\n"
           "2024-01-01 08:00:00.000,UTC+0100,180,h1,\n")


def table(*rows):
    return HEADER + "".join(",".join(map(str, r)) + ",\n" for r in rows)


FULL = ("2024-02-01 06:30:00.000", "UTC+0100", 80, 180, 20.5, 44, 36.2, 1750, "", "a")
SAME_DAY = ("2024-02-01 18:00:00.000", "UTC+0100", 81, "", 21, 44.5, 36, 1760, "", "b")
BARE = ("2024-02-03 06:30:00.000", "UTC+0100", 79.95, "", "", "", "", "", "", "c")


class CollectTests(unittest.TestCase):
    def collect(self, *rows, heights=HEIGHTS, cutoff=date(2025, 1, 1)):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = [write(root / "weight.csv", table(*rows)),
                     write(root / "other.csv", "com.samsung.shealth.exercise,1,1\na,b\n")]
            if heights:
                paths.append(write(root / "height.csv", heights))
            return collect(paths, cutoff)

    def test_values_and_bmi(self):
        found, report = self.collect(FULL, SAME_DAY, BARE)
        self.assertEqual([w.uid for w in found], ["a", "b", "c"])
        full, same_day, bare = (w.values for w in found)
        # Water 44 kg of 80 kg is 55 percent. BMI 80 / 1.8 ** 2 = 24.69.
        self.assertEqual(full, {0: 8000, 1: 2050, 2: 5500, 5: 3620, 7: 7000, 13: 247})
        # Height falls back to the latest earlier record.
        self.assertEqual(same_day[13], 250)
        self.assertEqual(bare, {0: 7995, 13: 247})
        self.assertEqual(report["bmi_height"], {"same weigh-in": 1, "earlier record": 2})
        self.assertEqual(report["tables"], {"com.samsung.health.weight": 1,
                                            "com.samsung.health.height": 1})

    def test_no_earlier_height_means_no_bmi(self):
        found, report = self.collect(BARE, heights=None)
        self.assertEqual(found[0].values, {0: 7995})
        self.assertEqual(report["bmi_height"], {"none": 1})

    def test_local_day_decides_the_cutoff(self):
        # 23:30 UTC on 31 December is already 1 January in UTC+0100.
        late = ("2024-12-31 23:30:00.000", "UTC+0100", 80, "", "", "", "", "", "", "d")
        found, report = self.collect(BARE, late)
        self.assertEqual([w.uid for w in found], ["c"])
        self.assertEqual(report["excluded"], {"on or after cutoff": 1})

    def test_held_rows(self):
        rows = [
            ("2024-03-01 06:00:00.000", "UTC+0100", 900, "", "", "", "", "", "", "e"),
            ("2024-03-02 06:00:00.000", "UTC+0100", 80, "", 95, "", "", "", "", "f"),
            ("2024-03-03 06:00:00.000", "", 80, "", "", "", "", "", "", "g"),
            ("2024-03-04 06:00:00.000", "UTC+0100", 80, "", "", "", "", "", "", ""),
            ("2024-03-05 06:00:00.000", "UTC+0100", 80, "", "", "", "", "", "", "h"),
            ("2024-03-06 06:00:00.000", "UTC+0100", 80, "", "", "", "", "", "", "h"),
            ("2024-03-07 06:00:00.000", "UTC+0100", 80, "", "", "", 85, "", "", "i"),
            ("2024-03-08 06:00:00.000", "UTC+0100", "x", "", "", "", "", "", "", "j"),
            ("2024-03-09 06:00:00.000", "UTC+0100", 80, 30, "", "", "", "", "", "k"),
        ]
        found, report = self.collect(*rows)
        self.assertEqual(found, [])
        self.assertEqual(report["held"], {
            "implausible weight": 1, "implausible body composition": 2,
            "missing or invalid time": 1, "missing ID": 1, "duplicate ID": 2,
            "invalid number": 1, "implausible height": 1})

    def test_same_second(self):
        twin = ("2024-02-03 06:30:00.400", *BARE[1:-1], "z")
        found, report = self.collect(BARE, twin)
        self.assertEqual([w.uid for w in found], ["c"])
        self.assertEqual(report["excluded"], {"repeated weigh-in": 1})
        other = ("2024-02-03 06:30:00.400", "UTC+0100", 70, *BARE[3:-1], "z")
        found, report = self.collect(BARE, other)
        self.assertEqual(found, [])
        self.assertEqual(report["held"], {"different weigh-ins in one second": 2})

    def test_pilot(self):
        start = datetime(2024, 1, 1, 6, tzinfo=UTC)
        full = frozenset({0, 1, 2, 5, 7, 13})
        items = [Activity(str(i), start.replace(day=d, hour=h), "weight", f)
                 for i, (d, h, f) in enumerate([(1, 6, full), (2, 6, full), (2, 9, full),
                                                (3, 6, frozenset({0})), (4, 6, full)])]
        self.assertEqual([a.uid for a in pilot(items)], ["1", "3", "2"])
        self.assertEqual([a.uid for a in pilot(items[:1])], ["0"])


class PrepareTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.source = self.base / "source"
        self.source.mkdir(mode=0o700)
        self.batch = self.base / "batch-weight-test"
        self.prepare = ["--prepare-weight", "--input", str(self.source),
                        "--output", str(self.batch), "--confirm-private-storage",
                        "--cutoff", "2025-01-01"]
        for name, value in (("storage_root", self.source), ("private_base", self.base)):
            replacement = patch.object(privacy, name, return_value=value)
            replacement.start()
            self.addCleanup(replacement.stop)

    def test_prepare_and_verify(self):
        rows = [FULL, SAME_DAY, BARE]
        rows += [(f"2024-{m:02}-{d:02} 06:00:00.000", "UTC+0100", 80 + d / 10,
                  "", 20, "", "", "", "", f"r{m}-{d}") for m in (5, 6, 7, 8) for d in range(1, 29)]
        write(self.source / "weight.csv", table(*rows))
        write(self.source / "height.csv", HEIGHTS)
        self.assertEqual(invoke(self.prepare), (0, "OK\n", ""))
        ready = self.batch / READY
        folders = sorted(p.name for p in ready.iterdir())
        self.assertEqual(folders, ["000-pilot", "001-2024-05-to-2024-08", "002-2024-08-to-2024-08"])
        self.assertEqual(sorted(p.name for p in (ready / "000-pilot").iterdir()), [
            "001_2024-02-01_073000_Weight.fit", "002_2024-02-01_190000_Weight.fit",
            "003_2024-02-03_073000_Weight.fit"])
        files = list(ready.rglob("*.fit"))
        self.assertEqual(len(files), len(rows))
        messages = fit.decode((ready / "000-pilot/001_2024-02-01_073000_Weight.fit").read_bytes())
        stamp = int(datetime(2024, 2, 1, 6, 30, tzinfo=UTC).timestamp()) - fit.EPOCH
        self.assertEqual(messages[1], (30, {253: stamp, 0: 8000, 1: 2050, 2: 5500, 5: 3620,
                                             7: 7000, 13: 247}))
        report = json.loads((self.batch / "report.json").read_bytes())
        self.assertEqual(report["exported"], len(rows))
        self.assertEqual(report["held"], {})
        audits = json.loads((self.batch / "reconciliation.json").read_bytes())
        self.assertTrue(all(a["status"] == "matched" for a in audits.values()))
        self.assertIn("weigh-ins", (self.batch / "checklist.md").read_text())
        verify = ["--verify-import", "--batch", str(self.batch), "--confirm-private-storage"]
        self.assertEqual(invoke(verify), (0, "OK\n", ""))

    def test_nothing_to_export(self):
        write(self.source / "weight.csv", table())
        self.assertEqual(invoke(self.prepare), (1, "REVIEW\n", ""))
        self.assertFalse((self.batch / READY).exists())

    def test_arguments(self):
        self.assertEqual(invoke(self.prepare[:-2])[0], 2)
        self.assertEqual(invoke(self.prepare + ["--assume-timezone", "Europe/Berlin"])[0], 2)


class GarminWeightTests(unittest.TestCase):
    """Compare invented Garmin answers with an invented weight batch."""

    def setUp(self):
        from garmin_migration.weight import stage
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        paths = [write(root / "weight.csv", table(FULL, SAME_DAY, BARE)),
                 write(root / "height.csv", HEIGHTS)]
        self.batch = root / "batch"
        self.batch.mkdir()
        self.assertFalse(stage(paths, date(2025, 1, 1), self.batch))

    def garmin(self):
        """What Garmin returned in the acceptance test, for these three weigh-ins."""
        return [
            dict(timestampGMT=1706769000000, calendarDate="2024-02-01", weight=79999.0,
                 bmi=24.700000762939453, bodyFat=20.5, bodyWater=55.0, muscleMass=36199),
            dict(timestampGMT=1706810400000, calendarDate="2024-02-01", weight=81000.0,
                 bmi=25.0, bodyFat=21.0, bodyWater=54.94, muscleMass=36000),
            dict(timestampGMT=1706941800000, calendarDate="2024-02-03", weight=79950.0,
                 bmi=24.7, bodyFat=None, bodyWater=None, muscleMass=None),
            # A weigh-in on or after the cutoff is ignored.
            dict(timestampGMT=1767225600000, calendarDate="2025-01-01", weight=90000.0,
                 bmi=None, bodyFat=None, bodyWater=None, muscleMass=None),
        ]

    def test_all_match(self):
        from garmin_migration.personal import compare_weights
        counts, fields, missing = compare_weights(self.batch, self.garmin())
        self.assertEqual(missing, [])
        self.assertEqual(counts, {"batch": 3, "in Garmin before cutoff": 3, "matched by time": 3,
                                  "missing in Garmin": 0, "duplicated in Garmin": 0,
                                  "extra in Garmin": 0})
        self.assertEqual(fields["weight"]["same"], 3)
        self.assertEqual(fields["bodyFat"], {"same": 2, "differs": 0, "missing in Garmin": 0,
                                             "unexpected in Garmin": 0, "empty in both": 1,
                                             "largest difference": 0})
        # Garmin keeps one decimal: 54.94 percent comes back as 54.9.
        garmin = self.garmin()
        garmin[1]["bodyWater"] = 54.9
        self.assertEqual(compare_weights(self.batch, garmin)[1]["bodyWater"]["same"], 2)

    def test_problems_are_counted(self):
        from garmin_migration.personal import compare_weights
        garmin = self.garmin()
        garmin[0]["weight"] = 80100.0
        garmin[1]["bodyWater"] = None
        garmin[2]["bodyFat"] = 0.0
        garmin.append(dict(garmin[0]))
        garmin.append(dict(garmin[0], timestampGMT=1706769001000))
        counts, fields, _ = compare_weights(self.batch, garmin)
        self.assertEqual((counts["duplicated in Garmin"], counts["extra in Garmin"]), (1, 1))
        self.assertEqual(fields["weight"]["differs"], 1)
        self.assertEqual(fields["bodyWater"]["missing in Garmin"], 1)
        self.assertEqual(fields["bodyFat"]["unexpected in Garmin"], 1)
        counts, _, missing = compare_weights(self.batch, garmin[1:3])
        self.assertEqual(counts["missing in Garmin"], 1)
        self.assertEqual(len(missing), 1)
        self.assertRegex(missing[0], r"^000/00[1-3]: other weigh-in in the batch within a minute no, "
                                     r"Garmin weigh-in within a minute no$")

    def test_fetch_keeps_only_compared_fields(self):
        from garmin_migration import personal
        reply = json.dumps({"dailyWeightSummaries": [{"summaryDate": "2024-02-03", "allWeightMetrics": [
            dict(samplePk=9, timestampGMT=1706941800000, calendarDate="2024-02-03",
                 weight=79950.0, sourceType="SYNTHETIC_PRIVATE")],
            "latestWeight": dict(weight=1)}]}).encode()
        with patch.object(personal, "request", side_effect=[b"token", reply]) as request:
            self.assertEqual(personal.fetch_weights("dummy"), [dict(
                timestampGMT=1706941800000, calendarDate="2024-02-03", weight=79950.0,
                bmi=None, bodyFat=None, bodyWater=None, muscleMass=None)])
        self.assertTrue(request.call_args.args[1].startswith(personal.WEIGHT + "2000-01-01/"))
        with self.assertRaises(privacy.UnsafeStorage):
            privacy.launch(self.batch, b"", personal="weights")
        result = privacy.launch(privacy.PACKAGE, b"", personal="weights")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (5, b"", b""))

    def test_arguments(self):
        for args in (["--check-garmin-weight"], ["--check-garmin-weight", "--batch", "x", "--cutoff",
                                                 "2025-01-01", "--confirm-private-storage"]):
            self.assertEqual(invoke(args)[0], 2)
        self.assertEqual(invoke(["--check-garmin-weight", "--batch", "x"])[0], 3)
