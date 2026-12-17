"""Synthetic exports in Samsung's documented layout. Values are invented.

Text times are UTC without a zone, a separate column holds the offset and
samples use epoch milliseconds.
"""
from datetime import UTC, date, datetime
import json
from pathlib import Path
import tempfile
import unittest

from fixtures import write
from garmin_migration import fit, samples
from garmin_migration.batch import stage
from garmin_migration.inventory import inventory

PREFIX = "com.samsung.health.exercise."
UID = "aaaaaaaa-0000-0000-0000-000000000001"
START = int(datetime(2025, 6, 1, 10, tzinfo=UTC).timestamp()) * 1000
FIT_START = START // 1000 - fit.EPOCH


def at(milliseconds, **values):
    return dict(start_time=START + milliseconds, **values)


def live():
    return [at(i * 1000 + 123, heart_rate=140.0, speed=2.5) for i in range(60)]


def route():
    return [at(i * 1000 + 456, latitude=45.0, longitude=-90.0, altitude=150.0,
               accuracy=5.0) for i in range(60)]


class SamsungLayoutTests(unittest.TestCase):
    def convert(self, live=None, route=None, *, start="2025-06-01 10:00:00.000",
                end="2025-06-01 10:01:00.000", offset="UTC+0200", duration="60000", distance="", heart="",
                sport="1002", cutoff=date(2026, 1, 1), missing_file=False, extra=()):
        with tempfile.TemporaryDirectory() as tmp:
            source, out = Path(tmp) / "source", Path(tmp) / "out"
            source.mkdir()
            out.mkdir()
            names = {}
            for kind, samples in (("live_data", live), ("location_data", route)):
                names[kind] = "" if samples is None else f"{UID}.{PREFIX}{kind}.json"
                if samples is not None and not missing_file:
                    write(source / names[kind], json.dumps(samples))
            row = {"total_calorie": "20", PREFIX + "duration": duration,
                   PREFIX + "exercise_type": sport, PREFIX + "start_time": start,
                   PREFIX + "end_time": end, PREFIX + "time_offset": offset,
                   PREFIX + "distance": distance, PREFIX + "mean_heart_rate": heart,
                   PREFIX + "location_data": names["location_data"],
                   PREFIX + "live_data": names["live_data"], PREFIX + "datauuid": UID}
            columns = [*extra, *row.items()]
            write(source / "com.samsung.shealth.exercise.20260101000000.csv",
                  "com.samsung.shealth.exercise,6310007,4\n" +
                  ",".join(name for name, _ in columns) + "\n" +
                  ",".join(value for _, value in columns) + ",\n", "utf-8-sig")
            paths = list(source.iterdir())
            stage(inventory(paths, cutoff), paths, cutoff, out)
            report = json.loads((out / "report.json").read_bytes())
            audits = list(json.loads((out / "reconciliation.json").read_bytes()).values())
            files = [fit.decode(p.read_bytes()) for p in out.glob("*.fit")]
        return report, audits, files

    def exported(self, *args, **options):
        report, audits, files = self.convert(*args, **options)
        self.assertEqual((report["exported"], report["held"]), (1, {}))
        self.assertEqual((audits[0]["status"], audits[0]["differences"]), ("matched", []))
        records = {v[253] - FIT_START: v for kind, v in files[0] if kind == 20}
        return records, dict(files[0])[18], audits[0]["samsung"]["omitted"]

    def assert_held(self, *args, reason="missing or invalid samples or totals", **options):
        report, _, files = self.convert(*args, **options)
        self.assertEqual((report["exported"], report["held"], files), (0, {reason: 1}, []))

    def test_text_times_are_utc(self):
        for offset in ("UTC+0200", "UTC-0700", "7200000"):
            with self.subTest(offset=offset):
                records, session, _ = self.exported(live(), route(), offset=offset)
                self.assertEqual(session[2], FIT_START)
                self.assertEqual(sorted(records), list(range(60)))
                self.assertEqual(records[0][3], 140)
                self.assertEqual(records[0][0], 2**29)

    def test_repeated_short_names_are_merged(self):
        # Plain columns come first here, so file order must not decide.
        for extra in ([("start_time", ""), ("duration", "60000.0")],
                      [("title", "a"), ("app.title", "b")],
                      [("distance", "510"), ("mean_heart_rate", "99")],
                      [(PREFIX + "duration", "60000")]):
            with self.subTest(extra=extra):
                _, session, _ = self.exported(live(), extra=extra)
                self.assertEqual((session[2], session[8]), (FIT_START, 60000))
        self.assertEqual(self.exported(extra=[("distance", "510")])[1][9], 51000)

    def test_conflicting_columns_are_held(self):
        for extra in (("start_time", "2025-06-01 12:00:00.000"), ("duration", "50000"),
                      ("datauuid", "other"), (PREFIX + "exercise_type", "1001")):
            with self.subTest(extra=extra):
                self.assert_held(live(), extra=[extra], reason="conflicting columns")

    def test_offset_sets_the_local_day_for_the_cutoff(self):
        times = dict(start="2025-06-01 22:30:00.000", end="2025-06-01 22:31:00.000")
        self.assert_held(**times, cutoff=date(2025, 6, 2), reason="on or after cutoff")
        report, _, _ = self.convert(**times, cutoff=date(2025, 6, 2), offset="UTC+0000")
        self.assertEqual(report["exported"], 1)

    def test_rows_without_supported_fields_are_skipped(self):
        extra = [at(5500, calorie=1.0), dict(count=3)]
        records, _, omitted = self.exported(live() + extra, route())
        self.assertEqual(len(records), 60)
        self.assertEqual(omitted["unsupported_rows"], 2)

    def test_same_second_keeps_gps_then_the_earliest_value(self):
        late = at(5900, latitude=46.0, longitude=-91.0, altitude=999.0)
        records, _, omitted = self.exported(
            [at(5950, heart_rate=180.0), at(5000, altitude=1.0)] + live(), [late] + route())
        self.assertEqual(records[5][0], 2**29)
        self.assertEqual(records[5][2], (150 + 500) * 5)
        self.assertEqual(records[5][3], 140)
        self.assertEqual(omitted["same_second_values"], 5)

    def test_samples_just_outside_are_trimmed(self):
        edge = samples.EDGE_SECONDS * 1000
        extra = [at(-edge, heart_rate=90.0), at(60_000 + edge, heart_rate=90.0)]
        records, _, omitted = self.exported(live() + extra)
        self.assertEqual(sorted(records), list(range(60)))
        self.assertEqual(omitted["outside_workout"], 2)
        self.assert_held(live() + [at(-edge - 1000, heart_rate=90.0)])

    def test_recording_after_the_end_is_cut(self):
        def tail(count):
            return [at(600_000 + i * 1000, heart_rate=90.0, distance=1.0) for i in range(count)]
        # 60 samples inside and 3 after are just over 95%. Four are not.
        records, session, omitted = self.exported(live() + tail(3))
        self.assertEqual(sorted(records), list(range(60)))
        self.assertEqual(session[253], FIT_START + 60)
        self.assertEqual(omitted["outside_workout"], 3)
        self.assert_held(live() + tail(4))

    def test_distance_steps_become_a_running_total(self):
        steps = [at(i * 500, distance=1.25, heart_rate=99.0) for i in range(119)]
        for rows in (steps, steps[::-1]):
            records, _, omitted = self.exported(rows, distance="150")
            self.assertEqual([records[i][5] for i in (0, 1, 59)], [125, 375, 14875])
            self.assertEqual(omitted["added_up_distance_steps"], 119)
            self.assertEqual(omitted["unreliable_distance_values"], 0)
        # Without a matching total the steps cannot be confirmed.
        records, _, omitted = self.exported(steps, distance="400")
        self.assertFalse(any(5 in r for r in records.values()))
        self.assertEqual(omitted["unreliable_distance_values"], 60)

    def test_only_the_workout_table_holds_workouts(self):
        with tempfile.TemporaryDirectory() as tmp:
            body = "\nstart_time,exercise_type,duration,datauuid\n2025-06-01 10:00:00,1002,60000,a\n"
            for title, kind in (("com.samsung.shealth.exercise", "workouts"),
                                ("com.samsung.shealth.exercise.route", "auxiliary exercise"),
                                ("com.samsung.shealth.goal", "auxiliary exercise"),
                                ("synthetic", "workouts")):
                with self.subTest(title=title):
                    table = write(Path(tmp) / "table.csv", title + ",1,2" + body)
                    self.assertEqual(inventory([table]).counts, {kind: 1})
            # A table without a title line may start with a prefixed column.
            table = write(Path(tmp) / "table.csv", PREFIX + body[1:])
            self.assertEqual(inventory([table]).counts, {"workouts": 1})

    def test_custom_and_swimming_sports(self):
        for code, sport in (("0", 0), ("14001", 5)):
            _, session, _ = self.exported(live(), sport=code)
            self.assertEqual((session[5], session[6]), (sport, 0))

    def test_shifted_clock_is_still_held(self):
        self.assert_held([s | dict(start_time=s["start_time"] + 3_600_000) for s in live()])

    def test_step_cadence_becomes_strides(self):
        samples = [at(0, cadence=170.0), at(1000, cadence=171.0), at(2000, cadence=0.0)]
        for sport in ("1001", "1002", "TRACK_RUNNING", "13001", "15005"):
            with self.subTest(sport=sport):
                records, _, _ = self.exported(samples, sport=sport)
                self.assertEqual([records[i][4] for i in range(3)], [85, 86, 0])
        records, _, _ = self.exported(samples, sport="11007")
        self.assertEqual([records[i][4] for i in range(3)], [170, 171, 0])

    def test_zero_heart_rate_means_no_reading(self):
        rows = [at(i * 1000, heart_rate=140.0 * (i % 2), speed=2.0) for i in range(4)]
        records, session, omitted = self.exported(rows, heart="0.0")
        self.assertEqual([records[i].get(3) for i in range(4)], [None, 140, None, 140])
        self.assertEqual(omitted["zero_heart_rate"], 2)
        self.assertNotIn(16, session)
        records, _, _ = self.exported([at(0, heart_rate=0.0)])
        self.assertEqual(sorted(records), [0, 60])

    def test_distance_must_accumulate_to_the_total(self):
        steps = range(0, 60, 10)
        good = [at(i * 1000, distance=i * 10.0, heart_rate=99.0) for i in steps]
        records, _, omitted = self.exported(good, distance="510")
        self.assertEqual(records[50][5], 50000)
        self.assertEqual(omitted["unreliable_distance_values"], 0)
        increments = [at(i * 1000, distance=10.0, heart_rate=99.0) for i in steps]
        falling = good[:-1] + [at(50_000, distance=390.0, heart_rate=99.0)]
        for rows, total in ((increments, "600"), (falling, "390"), (good, "900")):
            with self.subTest(total=total):
                records, session, omitted = self.exported(rows, distance=total)
                self.assertFalse(any(5 in r for r in records.values()))
                self.assertEqual(records[0][3], 99)
                self.assertEqual(session[9], int(total) * 100)
                self.assertEqual(omitted["unreliable_distance_values"], 6)

    def test_distance_limits_are_inclusive_at_fit_resolution(self):
        for total, last, keep in [
                ("400.40", 420.42, True), ("400.40", 420.43, False),
                ("400.40", 380.38, True), ("400.40", 380.37, False),
                ("100", 120, True), ("100", 120.01, False),
                ("400.41", 420.44, False), ("0", 25, False)]:
            with self.subTest(total=total, last=last):
                rows = [at(0, distance=0), at(1000, distance=last, heart_rate=120)]
                records, _, omitted = self.exported(rows, distance=total)
                self.assertEqual(5 in records[1], keep)
                self.assertEqual(omitted["unreliable_distance_values"], 0 if keep else 2)

    def test_distance_without_total_is_explicitly_unverified(self):
        for values, expected in [([1, 1, 20], "unverified_missing_total"),
                                 ([1, 20, 2], "discarded"), ([], "absent")]:
            with self.subTest(values=values):
                rows = [at(t * 1000, distance=v) for t, v in enumerate(values)]
                report, audits, files = self.convert(rows or None)
                self.assertEqual(report["sampled_distance"], {expected: 1})
                self.assertEqual(audits[0]["samsung"]["sampled_distance_status"], expected)
                self.assertNotIn(9, dict(files[0])[18])
                actual = [v[5] for kind, v in files[0] if kind == 20 and 5 in v]
                self.assertEqual(actual, [100, 100, 2000] if values == [1, 1, 20] else [])

    def test_gps_falls_back_to_nearest_free_point_per_field(self):
        points = [at(0, latitude=45, longitude=-90, heart_rate=111),
                  at(4000, latitude=45, longitude=-90)]
        records, _, omitted = self.exported([at(1000, heart_rate=123, speed=2)], points)
        self.assertEqual(sorted(records), [0, 4])
        self.assertEqual([records[t][3] for t in (0, 4)], [111, 123])
        self.assertEqual(records[0][6], 2000)
        self.assertNotIn(6, records[4])
        self.assertEqual(omitted["moved_to_gps_point"], 2)

    def test_competing_readings_move_once_and_preserve_distance_order(self):
        points = [at(0, latitude=45, longitude=5), at(5000, latitude=45, longitude=5)]
        rows = [at(1000, heart_rate=101, distance=1), at(2000, heart_rate=102, distance=2),
                at(3000, distance=3)]
        records, _, _ = self.exported(rows, points, distance="3")
        self.assertEqual({t: r[3] for t, r in records.items() if 3 in r}, {0: 101, 5: 102})
        self.assertEqual([r[5] for r in records.values() if 5 in r], [100, 200, 300])

    def test_no_reading_passes_another_of_the_same_field(self):
        # The reading at 7 s could reach the GPS point at 4 s only by passing 6 s.
        points = [at(t * 1000, latitude=45, longitude=5) for t in (4, 5)]
        rows = [at(t * 1000, heart_rate=100 + t, cadence=2 * t, speed=t, distance=t)
                for t in (6, 7)]
        records, _, _ = self.exported(rows, points, distance="7")
        for field in (3, 4, 5, 6):
            with self.subTest(field=field):
                values = [records[t][field] for t in sorted(records) if field in records[t]]
                self.assertEqual(len(values), 2)
                self.assertEqual(values, sorted(values))
                self.assertNotIn(field, records[4])

    def test_gps_uses_original_time_of_each_selected_field(self):
        points = [at(250, latitude=45, longitude=5)]
        rows = [at(5250, heart_rate=122), at(5251, speed=2), at(5900, cadence=100)]
        records, _, omitted = self.exported(rows, points)
        self.assertEqual(records[0][3], 122)
        self.assertEqual(records[5][6], 2000)
        self.assertIn(4, records[5])
        self.assertEqual(omitted["moved_to_gps_point"], 1)
        # Two gaps of five whole seconds differ at source precision.
        points.append(at(10001, latitude=45, longitude=5))
        records, _, _ = self.exported([at(5200, heart_rate=121)], points)
        self.assertNotIn(3, records[0])
        self.assertEqual(records[10][3], 121)

    def test_workout_edges_use_exact_instants_before_bucketing(self):
        times = dict(start="2025-06-01 10:00:00.250", end="2025-06-01 10:01:00.250")
        rows = [at(t, heart_rate=120) for t in (-9750, 249, 60251, 70250)]
        rows += [at(250, heart_rate=125), at(60250, heart_rate=135)]
        records, _, omitted = self.exported(rows, **times)
        self.assertEqual(omitted["outside_workout"], 4)
        self.assertEqual([records[t][3] for t in (0, 60)], [125, 135])
        for stamp in (-9751, 70251):
            self.assert_held([at(stamp, heart_rate=130)], **times)

    def test_readings_move_to_the_nearest_gps_point(self):
        points = [at(s * 1000, latitude=45.0, longitude=-90.0) for s in (0, 10, 40)]
        hearts = {1: 101, 4: 104, 5: 105, 9: 109, 11: 111, 20: 120, 40: 140, 41: 141}
        records, _, omitted = self.exported(
            [at(s * 1000, heart_rate=float(v)) for s, v in hearts.items()], points)
        # The closest reading moves, ties go to the earlier one, the rest stay.
        self.assertEqual({s: r.get(3) for s, r in records.items()},
                         {0: 101, 4: 104, 5: 105, 10: 109, 11: 111, 20: 120, 40: 140, 41: 141})
        self.assertEqual(omitted["moved_to_gps_point"], 2)

    def test_gps_and_heart_rate_share_records(self):
        records, _, _ = self.exported(live()[1::10], route()[::2])
        self.assertEqual(len(records), 30)
        self.assertEqual(sum(3 in r for r in records.values()), 6)

    def test_impossible_readings_are_dropped_unless_common(self):
        bad = [at(1000, speed=-1.0), at(2000, cadence=600.0), at(3000, heart_rate=300.0),
               at(4000, heart_rate=float("nan")), at(5000, latitude=95.0, longitude=0.0)]
        records, _, omitted = self.exported(bad + live())
        self.assertEqual(len(records), 60)
        self.assertFalse(any(0 in r for r in records.values()))
        self.assertEqual(omitted["impossible_values"], 5)
        self.assert_held([at(i * 1000, heart_rate=90.0, speed=-1.0) for i in range(10)])

    def test_local_time_is_stored(self):
        for offset, hours in (("UTC+0200", 2), ("-25200000", -7), ("Europe/Berlin", 2)):
            with self.subTest(offset=offset):
                _, _, files = self.convert(live(), offset=offset)
                activity = dict(files[0])[34]
                self.assertEqual(activity[5] - activity[253], hours * 3600)

    def test_timer_rounding(self):
        _, session, _ = self.exported(live(), duration="61000")
        self.assertEqual((session[7], session[8]), (60000, 60000))

    def test_end_before_the_active_time_is_moved(self):
        late = live() + [at(100_000, heart_rate=90.0)]
        for duration, seconds in (("61001", 61), ("120000", 120), ("360000", 360)):
            with self.subTest(duration=duration):
                _, session, _ = self.exported(late, duration=duration)
                self.assertEqual((session[7], session[8]), (int(duration), int(duration)))
                self.assertEqual(session[253], FIT_START + seconds)
        _, audits, _ = self.convert(late, duration="120000")
        self.assertEqual(audits[0]["samsung"]["end_moved_later_ms"], 60_000)
        self.assert_held(live(), duration="360001")

    def test_summary_only_has_no_invented_values(self):
        records, session, _ = self.exported()
        self.assertEqual(records, {0: {253: FIT_START}, 60: {253: FIT_START + 60}})
        self.assertEqual(session[8], 60000)

    def test_missing_or_damaged_sample_files_are_held(self):
        self.assert_held(live(), missing_file=True)
        self.assert_held([])
        self.assert_held([dict(heart_rate=120.0)])
        self.assert_held(None, [at(0, latitude=45.0)])
