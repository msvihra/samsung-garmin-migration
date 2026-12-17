"""The shareable layout report must describe structure and leak no values."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from fixtures import CANARY, write
from garmin_migration import cli, privacy
from garmin_migration.layout import report, safe
from test_privacy import ARGS, invoke

PREFIX = "com.samsung.health.exercise."


def populate(root):
    sample = f"{CANARY}.live_data.json"
    write(root / f"{CANARY}.csv", (
        "com.samsung.shealth.exercise,6310007,4\n"
        f"title,vo2_max,{PREFIX}start_time,{PREFIX}live_data,{PREFIX}datauuid,bad name 810\n"
        f"{CANARY},41.5,2025-06-01 10:00:00.000,{sample},{CANARY},x,\n"
        f",,2025-06-02 10:00:00.000,absent.json,{CANARY},,\n"
        "short,row\n"), "utf-8-sig")
    write(root / "weight.csv", "com.samsung.health.weight,1,2\n" + f"{CANARY},72.5\n")
    write(root / "cycle.csv", f"com.samsung.health.{CANARY.lower()},1,2\nstart_time,x\n1,2\n")
    write(root / "broken.csv", b"\xff\xfea".decode("latin-1"), "latin-1")
    write(root / sample, json.dumps([
        {"start_time": 1748772000123, "heart_rate": 141.5, "speed": None},
        {"start_time": 1748772001123, CANARY: 1}]))


class LayoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        populate(self.root)

    def assert_private(self, text):
        for value in (CANARY, CANARY.lower(), "2025", "1748772", "141", "41.5", "72.5",
                      "absent", "bad name", ".json", ".csv", str(self.root)):
            self.assertNotIn(value, text)

    def test_structure_without_values(self):
        text = report(sorted(self.root.iterdir()))
        self.assert_private(text)
        lines = text.splitlines()
        for line in ("Table com.samsung.shealth.exercise", "  rows: 2", "    title: 2",
                     "  rows with another column count: 1", "    vo2_max: 2",
                     f"    {PREFIX}start_time: 2", "    (name withheld): 1",
                     "Table com.samsung.health.weight", "  header not recognized",
                     "Samples live_data", "  samples: 2", "  files holding a list: 1",
                     "  references without exactly one file: 1", "    start_time: 2",
                     "    heart_rate: 1", "Other tables outside the migration scope: 1",
                     "Other unreadable tables: 1"):
            self.assertIn(line, lines)
        self.assertNotIn("    speed: 0", lines)

    def test_repeated_short_names_are_counted(self):
        path = write(self.root / "repeat.csv", "com.samsung.shealth.exercise,1,2\n"
                     f"start_time,{PREFIX}start_time,title\n1,2,3\n")
        self.assertIn("  columns sharing a short name: 2", report([path]).splitlines())

    def test_names_that_could_be_data_are_withheld(self):
        for name in ("a1b2c3d4", "2025-06-01", "Jane Doe", "a@example.org", "x" * 81, ""):
            self.assertEqual(safe(name), "(name withheld)")
        for name in ("vo2_max", "spo2", PREFIX + "start_time"):
            self.assertEqual(safe(name), name)

    def test_interactive_terminal_only(self):
        args = ARGS + ["--layout-report"]
        self.assertEqual(invoke(args), (2, "INVALID_ARGUMENTS\n", ""))
        for extra in (["--local-report"], ["--cutoff", "2025-01-01"]):
            with patch("sys.stdin.isatty", return_value=True), \
                    patch.object(sys, "stdout", io.StringIO()) as terminal:
                terminal.isatty = lambda: True
                self.assertEqual(cli.main(args + extra), 2)

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS sandbox")
    def test_sandboxed_run(self):
        with patch.object(privacy, "storage_root", return_value=self.root), \
                patch("sys.stdin.isatty", return_value=True), \
                patch.object(sys, "stdout", io.StringIO()) as terminal:
            terminal.isatty = lambda: True
            self.assertEqual(cli.main(ARGS + ["--layout-report"]), 0)
        self.assertIn("Table com.samsung.shealth.exercise", terminal.getvalue())
        self.assert_private(terminal.getvalue())
