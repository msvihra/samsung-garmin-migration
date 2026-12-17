import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from garmin_migration import personal, privacy
from test_privacy import invoke


ROW = dict(activityId=1, startTimeGMT="2025-01-01 10:00:00", elapsedDuration=60,
           activityName="SYNTHETIC_PRIVATE")


class PersonalTests(unittest.TestCase):
    def test_pagination_and_minimization(self):
        replies = [b"token", json.dumps([ROW]).encode(), b"[]"]
        with patch.object(personal, "request", side_effect=replies) as request:
            self.assertEqual(personal.intervals("dummy"), [(1735725600, 1735725660)])
            self.assertEqual(request.call_args_list[0].args, ("POST", personal.TOKEN, "ApiKey dummy"))
            self.assertIn("start=1&", request.call_args.args[1])
            self.assertEqual(request.call_args.args[2], "Bearer token")

    def test_fail_closed(self):
        page = json.dumps([ROW]).encode()
        for replies in ([b"token", page, page], [b"token", b"{}"],
                        [b"token", b'[{"activityId":1}]'], [b"bad\nheader"]):
            with patch.object(personal, "request", side_effect=replies):
                with self.assertRaises((ValueError, KeyError)):
                    personal.intervals("dummy")

    def test_redirect(self):
        with patch.object(personal.http.client, "HTTPSConnection") as https:
            conn = https.return_value
            conn.getresponse.return_value.status = 302
            with self.assertRaises(ValueError):
                personal.intervals("dummy")
            self.assertEqual(https.call_args.args[0], personal.HOST)
            conn.request.assert_called_once()
            conn.close.assert_called_once()

    def test_download_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(privacy.UnsafeStorage):
                privacy.launch(Path(tmp), b"", personal="download")
            result = privacy.launch(privacy.PACKAGE, b"", personal="download")
            self.assertEqual((result.returncode, result.stdout, result.stderr), (5, b"", b""))

    def test_no_source_argument(self):
        self.assertEqual(invoke(["--check-garmin", "--batch", "x", "--input", "x"])[0], 2)
        self.assertEqual(invoke(["--check-garmin", "--batch", "x"])[0], 3)


class ProbeTests(unittest.TestCase):
    ACTIVITY = dict(activityId=7, startTimeGMT="2020-03-02 08:00:00", activityName="SYNTHETIC_PRIVATE",
                    ownerFullName="SYNTHETIC_PRIVATE", activityType=dict(typeKey="running", typeId=1),
                    distance=1234.0, calories=123.0, averageHR=141.0, startLatitude=45.2)
    LATER = dict(ACTIVITY, activityId=8, startTimeGMT="2025-01-16 08:00:00")
    DETAILS = dict(activityId=7, userProfileId=5, summaryDTO=dict(averageRunCadence=83.0,
                   deviceId=9, duration=600.0))
    WEIGHT = dict(dailyWeightSummaries=[dict(summaryDate="2020-03-11", allWeightMetrics=[
        dict(samplePk=1, timestampGMT=1583913600000, weight=77700.0, bodyFat=22.2,
             bodyWater=57.1, muscleMass=33300, bmi=24.8, sourceType="MANUAL")],
        latestWeight=dict(timestampGMT=1583913600000, weight=77700.0))],
        later=[dict(weight=90000.0, timestampGMT=1797408000000)])

    def run_probe(self, replies, cutoff=None):
        from contextlib import redirect_stdout
        import io
        out = io.StringIO()
        with patch.object(personal, "request", side_effect=replies) as request, \
                patch.object(personal.sys, "stdin", io.StringIO(json.dumps(dict(key="dummy", cutoff=cutoff)))), \
                redirect_stdout(out):
            code = personal.probe()
        return code, out.getvalue(), request

    def test_reads_only_the_test_month_and_drops_identifiers(self):
        code, text, request = self.run_probe([
            b"token", json.dumps([self.ACTIVITY, self.LATER]).encode(),
            json.dumps(self.DETAILS).encode(), json.dumps(self.WEIGHT).encode()])
        self.assertEqual(code, 0)
        paths = [call.args[1] for call in request.call_args_list[1:]]
        self.assertIn("startDate=2020-03-01&endDate=2020-03-31", paths[0])
        self.assertEqual(paths[1], personal.DETAILS + "7")
        self.assertEqual(paths[2], personal.WEIGHT + "2020-03-01/2020-03-31?includeAll=true")
        self.assertNotIn("SYNTHETIC_PRIVATE", text)
        self.assertNotIn("2026", text)
        self.assertNotIn("90000", text)
        for hidden in ("activityId", "typeId", "Latitude", "deviceId", "samplePk", "userProfile"):
            self.assertNotIn(hidden, text)
        for shown in ("activities: 1 (Garmin returned 2 for the date range)", "search.activityType.typeKey=running", "search.calories=123.0",
                      "details.summaryDTO.averageRunCadence=83.0", "weigh-ins: 1 (response keys: ['dailyWeightSummaries', 'later'])",
                      "weight=77700.0", "bodyWater=57.1", "sourceType=MANUAL"):
            self.assertIn(shown, text)

    def test_fails_closed(self):
        self.assertEqual(self.run_probe([b"token", b"{}"])[0], 5)
        self.assertEqual(self.run_probe([b"bad\nheader"])[0], 5)

    def test_isolation_and_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(privacy.UnsafeStorage):
                privacy.launch(Path(tmp), b"", personal="probe")
        result = privacy.launch(privacy.PACKAGE, b"", personal="probe")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (5, b"", b""))
        for extra in (["--input", "x"], ["--confirm-private-storage"], ["--batch", "x"]):
            self.assertEqual(invoke(["--probe-garmin", *extra])[0], 2)
        self.assertEqual(invoke(["--probe-garmin"])[0], 2)  # needs an interactive terminal

    def test_piped_key(self):
        import io
        stdin, stdout = io.StringIO("piped-key\n"), io.StringIO()
        stdout.isatty = lambda: True
        with patch.object(personal.sys, "stdin", stdin), patch.object(personal.sys, "stdout", stdout), \
                patch.object(privacy, "launch") as launch:
            launch.return_value.returncode, launch.return_value.stderr = 0, b""
            launch.return_value.stdout = b"activities: 0\n"
            self.assertEqual(personal.probe_check(), 0)
        self.assertEqual(json.loads(launch.call_args.args[1]), dict(key="piped-key", cutoff=None))
        self.assertEqual(launch.call_args.kwargs, {"personal": "probe"})
        self.assertEqual(stdout.getvalue(), "activities: 0\n")

    def test_whole_account_counts_before_cutoff(self):
        empty = json.dumps({"dailyWeightSummaries": []}).encode()
        weights = json.dumps({"dailyWeightSummaries": [
            dict(summaryDate="2024-05-01", allWeightMetrics=[dict(weight=1), dict(weight=2)],
                 latestWeight=dict(weight=2))]}).encode()
        page = json.dumps([dict(activityId=1), dict(activityId=2)]).encode()
        code, text, request = self.run_probe(
            [b"token", b"[]", empty, page, b"[]", weights], cutoff="2025-01-15")
        self.assertEqual(code, 0)
        self.assertTrue(text.endswith("whole account before 2025-01-15: activities 2, weigh-ins 2\n"))
        paths = [call.args[1] for call in request.call_args_list[3:]]
        self.assertIn("startDate=2000-01-01&endDate=2025-01-14", paths[0])
        self.assertIn("start=2&", paths[1])
        self.assertEqual(paths[2], personal.WEIGHT + "2000-01-01/2025-01-14?includeAll=true")
        self.assertNotIn("2024", text)


class GarminWorkoutTests(unittest.TestCase):
    """The acceptance-test workouts, with Garmin's answers from that test."""

    TYPES = ["running", "walking", "indoor_rowing", "other", "treadmill_running", "swimming",
             "cycling", "strength_training", "hiking", "mountain_biking", "indoor_cycling"]

    def setUp(self):
        from datetime import date
        import garmin_probe
        from garmin_migration.batch import stage
        from garmin_migration.inventory import inventory
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "source").mkdir()
        paths = garmin_probe.source(root / "source")
        self.batch = root / "batch"
        self.batch.mkdir()
        cutoff = date(2021, 1, 1)
        stage(inventory(paths, cutoff), paths, cutoff, self.batch, manual=True)
        self.garmin = []
        for kind, row in zip(self.TYPES, garmin_probe.WORKOUTS, strict=True):
            _, _, day, minutes, distance, kcal, mean, top, _, _ = row
            self.garmin.append(dict(
                start=f"2020-03-{day:02} 08:00:00", local=f"2020-03-{day:02} 09:00:00", type=kind,
                timer=minutes * 60.0, elapsed=minutes * 60.0, distance=float(distance or 0) or None,
                calories=float(kcal), mean=float(mean), top=float(top)))
        # A later activity, such as one recorded by the watch, is ignored.
        self.garmin.append(dict(self.garmin[0], start="2025-01-16 08:00:00",
                                local="2025-01-16 09:00:00"))

    def test_all_match(self):
        counts, fields, missing = personal.compare_activities(self.batch, self.garmin)
        self.assertEqual(counts, {"batch": 11, "in Garmin before cutoff": 11, "matched by start": 11,
                                  "missing in Garmin": 0, "duplicated in Garmin": 0,
                                  "matched with shifted start": 0, "extra in Garmin": 0})
        self.assertEqual(missing, [])
        self.assertEqual(fields["sport"]["same"], 11)
        self.assertEqual(fields["distance"]["same"] + fields["distance"]["empty in both"], 11)
        for name in ("timer", "elapsed", "calories", "mean", "top"):
            self.assertEqual(fields[name]["same"], 11, name)

    def test_problems_are_counted(self):
        garmin = self.garmin
        garmin[0]["calories"] = 200.0
        garmin[1]["type"] = "running"
        garmin.append(dict(garmin[2]))
        garmin.append(dict(garmin[2], start="2020-03-04 08:00:30"))
        removed = garmin.pop(5)
        counts, fields, missing = personal.compare_activities(self.batch, garmin)
        self.assertEqual((counts["missing in Garmin"], counts["duplicated in Garmin"],
                          counts["extra in Garmin"]), (1, 1, 1))
        self.assertEqual(fields["calories"]["differs"], 1)
        self.assertEqual(fields["sport"]["differs"], 1)
        self.assertEqual(removed["type"], "swimming")
        self.assertIn("Check ", " ".join(missing))
        gone = [line for line in missing if line.startswith("Missing")]
        self.assertEqual(len(gone), 1)
        self.assertRegex(gone[0], r"^Missing 0[0-9]{2}/00[1-3]: Garmin activity within a minute no$")

    def test_utc_shift_does_not_depend_on_local_dst(self):
        import os
        import time
        try:
            with patch.dict(os.environ, TZ="America/New_York"):
                time.tzset()
                before = personal.utc_seconds("2025-11-02 01:59:59")
                after = personal.utc_seconds("2025-11-02 02:00:00")
                self.assertEqual(after - before, 1)
                self.assertEqual(personal.utc_seconds("1970-01-01 00:00:00"), 0)
        finally:
            time.tzset()

    def test_every_export_sport_has_a_type_key(self):
        from garmin_migration import fit
        self.assertEqual(set(personal.GARMIN_TYPES), set(fit.SPORTS.values()))
        self.assertEqual(personal.GARMIN_TYPES[fit.SPORTS["cardio"]], "indoor_cardio")
        self.assertEqual(personal.GARMIN_TYPES[fit.SPORTS["track running"]], "track_running")

    def test_shifted_start(self):
        # Garmin moved one real hike by 57 s. A single same-sport activity within a
        # minute counts as matched, and its other fields are still compared.
        garmin = self.garmin[:-1]
        garmin[5] = dict(garmin[5], start="2020-03-07 07:59:03", calories=999.0)
        counts, fields, notes = personal.compare_activities(self.batch, garmin)
        self.assertEqual((counts["matched with shifted start"], counts["missing in Garmin"],
                          counts["extra in Garmin"]), (1, 0, 0))
        self.assertIn("Garmin start -57 s from the file", " ".join(notes))
        self.assertEqual(fields["calories"]["differs"], 1)
        # Another sport nearby is not accepted.
        garmin[5] = dict(garmin[5], type="running")
        counts, _, notes = personal.compare_activities(self.batch, garmin)
        self.assertEqual((counts["matched with shifted start"], counts["missing in Garmin"]), (0, 1))
        self.assertIn("type running", " ".join(notes))

    def test_fetch_keeps_only_compared_fields(self):
        item = dict(activityId=1, startTimeGMT="2020-03-02 08:00:00", startTimeLocal="2020-03-02 09:00:00",
                    activityType=dict(typeKey="running"), duration=600.0, elapsedDuration=600.0,
                    distance=1234.0, calories=123.0, averageHR=141.0, maxHR=159.0,
                    activityName="SYNTHETIC_PRIVATE", startLatitude=45.2)
        with patch.object(personal, "request", side_effect=[b"token", json.dumps([item]).encode(), b"[]"]):
            result = personal.fetch_activities("dummy")
        self.assertEqual(result, [dict(start="2020-03-02 08:00:00", local="2020-03-02 09:00:00",
                                       type="running", timer=600.0, elapsed=600.0, distance=1234.0,
                                       calories=123.0, mean=141.0, top=159.0)])
        result = privacy.launch(privacy.PACKAGE, b"", personal="activities")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (5, b"", b""))
        self.assertEqual(invoke(["--check-garmin-workouts", "--batch", "x"])[0], 3)
