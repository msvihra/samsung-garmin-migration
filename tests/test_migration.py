import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from fixtures import write
from garmin_migration import fit, privacy
from garmin_migration.batch import canonical, digest
from garmin_migration.transfer import rehearse, validated
from test_privacy import invoke


class MigrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        source = base / "source"
        source.mkdir(mode=0o700)
        self.batch = base / "batch-demo"
        self.state = base / "mock-state"
        self.state.mkdir(mode=0o700)
        self.source = source
        write(source / "exercise.csv", (
            "datauuid,exercise_type,start_time,duration,distance,calorie,"
            "location_data,live_data\n"
            "one,running,2025-01-01T10:00:00Z,60000,123.45,12,g.json,h.json\n"
            "two,strength training,2025-01-01T11:00:00Z,60000,,8,,s.json\n"
            "three,walking,2025-02-01T10:00:00Z,60000,,,,\n"))
        for name, hour, values in [
                ("g", 10, dict(latitude=45, longitude=-90, altitude=120)),
                ("h", 10, dict(heart_rate=135, cadence=88)),
                ("s", 11, dict(heart_rate=112))]:
            write(source / (name + ".json"), json.dumps([
                dict(timestamp=f"2025-01-01T{hour}:00:{sec:02}Z", **values)
                for sec in (0, 30)]))
        self.args = ["--convert", "--cutoff", "2025-02-01", "--input",
                     str(source), "--output", str(self.batch), "--confirm-private-storage"]
        with patch.object(privacy, "storage_root", return_value=source):
            self.assertEqual(invoke(self.args), (1, "REVIEW\n", ""))
        self.entries = validated(self.batch)
        self.assertEqual(len(self.entries), 2)

    def test_roundtrip(self):
        activities = {}
        for entry in self.entries:
            blob = (self.batch / entry["file"]).read_bytes()
            messages = fit.decode(blob)
            session = dict(messages)[18]
            activities[session[5]] = messages
            self.assertEqual(session[8], 60000)
            self.assertEqual(session[253] - session[2], 60)
            with self.assertRaises(ValueError):
                fit.decode(blob[:-1] + bytes([blob[-1] ^ 1]))
        running = activities[1]
        self.assertEqual(running[2][1], {253: 1735725600 - fit.EPOCH,
                         0: 2**29, 1: -(2**30), 2: 3100, 3: 135, 4: 44})
        self.assertEqual(dict(running)[18][9], 12345)
        self.assertEqual(dict(running)[18][11], 12)
        self.assertEqual(dict(activities[10])[18][6], 20)
        self.assertEqual(activities[10][2][1][3], 112)
        report = json.loads((self.batch / "report.json").read_bytes())
        self.assertEqual(report["held"], {"on or after cutoff": 1})
        with patch.object(privacy, "storage_root", return_value=self.source), \
                patch.object(privacy, "private_base", return_value=self.batch.parent):
            self.assertEqual(invoke(self.args)[0], 3)
            args = ["--simulate-upload", "--batch", str(self.batch),
                    "--confirm-private-storage"]
            for _ in range(2):
                self.assertEqual(invoke(args), (0, "OK\n", ""))
        self.assertEqual(len(list(self.state.iterdir())), 2)

    def test_checksum_before_any_send(self):
        transport = Mock()
        (self.batch / self.entries[-1]["file"]).write_bytes(b"bad")
        with self.assertRaises(ValueError):
            rehearse(self.batch, self.state, transport)
        transport.send.assert_not_called()

    def test_resume_and_reconcile(self):
        transport = Mock()
        transport.send.side_effect = ["confirmed", TimeoutError()]
        for _ in range(2):
            self.assertEqual(rehearse(self.batch, self.state, transport), 1)
        self.assertEqual(transport.send.call_count, 2)
        last = self.entries[-1]
        (self.state / last["id"]).write_text("confirmed " + last["sha256"])
        self.assertEqual(rehearse(self.batch, self.state, transport), 0)
        self.assertEqual(transport.send.call_count, 2)

    def test_rejections(self):
        transport = Mock()
        with self.assertRaises(ValueError):
            rehearse(self.batch, self.state, transport, "https://example.org")
        for change in (dict(file="../x"), dict(format="CSV"), dict(extra=True)):
            entries = [self.entries[0] | change]
            (self.batch / "manifest.json").write_bytes(canonical(dict(
                version=1, batch=digest(canonical(entries)), records=entries)))
            with self.assertRaises(ValueError):
                rehearse(self.batch, self.state, transport)
        transport.send.assert_not_called()

    def test_auth_and_redirect(self):
        transport = Mock()
        transport.send.side_effect = [PermissionError(), "redirect"]
        for i in range(2):
            state = self.state / str(i)
            state.mkdir()
            self.assertEqual(rehearse(self.batch, state, transport), 1)
            self.assertEqual(rehearse(self.batch, state, transport), 1)
        self.assertEqual(transport.send.call_count, 2)

    def test_transfer_sandbox(self):
        probe = f"""
from pathlib import Path
try:
    Path({str(self.source / "exercise.csv")!r}).read_bytes()
except PermissionError:
    raise SystemExit(0)
raise SystemExit(1)
"""
        with patch.object(privacy, "CHILD", probe):
            self.assertEqual(privacy.launch(self.batch, b"", self.state).returncode, 0)

    def test_repeat_conversion(self):
        second = self.batch.with_name("batch-repeat")
        args = [str(second) if v == str(self.batch) else v for v in self.args]
        with patch.object(privacy, "storage_root", return_value=self.source):
            self.assertEqual(invoke(args)[0], 1)
        self.assertEqual(validated(second), self.entries)
        self.assertEqual(fit.crc(b"123456789"), 0xbb3d)

    def test_hold_missing_and_duplicate(self):
        write(self.source / "more.csv", (
            "datauuid,exercise_type,start_time,duration,live_data\n"
            "one,running,2025-01-02T10:00:00Z,60000,\n"
            "four,walking,2025-01-03T10:00:00Z,60000,absent.json\n"))
        second = self.batch.with_name("batch-hold")
        args = [str(second) if v == str(self.batch) else v for v in self.args]
        with patch.object(privacy, "storage_root", return_value=self.source):
            self.assertEqual(invoke(args)[0], 1)
        self.assertEqual(len(validated(second)), 1)
        report = json.loads((second / "report.json").read_bytes())
        self.assertEqual(report["held"]["duplicate ID"], 2)
        self.assertEqual(report["held"]["missing or invalid samples or totals"], 1)
        self.assertEqual(sum(report["held"].values()) + report["exported"], 5)

    def test_garmin_comparison(self):
        start = 1735725600
        for windows, expected in [
            ([], 0), ([(start - 60, start), (start + 60, start + 120)], 0),
            ([(start - 60, start + 10)], 1), ([(start + 3600, start + 3610)], 1),
        ]:
            options = dict(batch=str(self.batch), windows=windows, local=False)
            result = privacy.launch(self.batch, canonical(options), personal="compare")
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (expected, b"", b""))
