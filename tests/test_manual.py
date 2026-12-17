"""Synthetic-only tests for the owner-operated browser handoff."""
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fixtures import write
from garmin_migration import fit, privacy
from garmin_migration.batch import canonical, digest
from garmin_migration.manual import Activity, READY, groups
from test_privacy import invoke
from test_scale import DAYS, synthetic_batch


GPS = frozenset({0, 1})


class GroupTests(unittest.TestCase):
    def test_pilot_fallback_and_boundaries(self):
        start = datetime(2024, 1, 1, tzinfo=UTC)
        activities = [Activity(str(i), start + timedelta(days=i), "running", GPS)
                      for i in range(104)]
        for size, lengths in [(0, []), (1, [1]), (2, [2]), (3, [3]), (4, [3, 1]),
                              (103, [3, 100]), (104, [3, 100, 1])]:
            batches = list(groups(reversed(activities[:size])))
            self.assertEqual([len(items) for _, items in batches], lengths)
            self.assertEqual([a for _, items in batches for a in items], activities[:size])

    def pilot(self, *sports):
        start = datetime(2024, 1, 1, tzinfo=UTC)
        activities = [Activity(str(i), start + timedelta(days=i), sport, fields)
                      for i, (sport, fields) in enumerate(sports)]
        return [int(a.uid) for a in list(groups(activities))[0][1]]

    def test_pilot_covers_each_kind_of_file(self):
        summary, heart = frozenset(), frozenset({3})
        self.assertEqual(self.pilot(
            ("walking", GPS), ("cardio", summary), ("yoga", frozenset({4})),
            ("running", GPS), ("running", GPS | {4}), ("cardio", heart)), [1, 4, 5])
        # Without a run or a summary, use another GPS workout and the earliest.
        self.assertEqual(self.pilot(
            ("cycling", heart), ("tennis", heart), ("walking", GPS), ("cardio", heart)),
            [0, 2, 3])


class ManualTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.source = self.base / "source"
        self.batch = self.base / "batch-years"
        self.ready = self.batch / READY
        self.prepare = ["--prepare-import", "--input", str(self.source),
                        "--output", str(self.batch), "--confirm-private-storage",
                        "--cutoff", "2025-01-01"]
        self.verify = ["--verify-import", "--batch", str(self.batch),
                       "--confirm-private-storage"]
        for name, value in (("storage_root", self.source), ("private_base", self.base)):
            replacement = patch.object(privacy, name, return_value=value)
            replacement.start()
            self.addCleanup(replacement.stop)

    def test_full_rehearsal(self):
        synthetic_batch(self.base, mode="--prepare-import")
        folders = sorted(self.ready.iterdir())
        self.assertEqual(folders[0].name, "000-pilot")
        self.assertEqual([len(list(f.iterdir())) for f in folders], [3] + [100] * 10 + [93])
        self.assertEqual(sorted(f.name for f in folders[0].iterdir()), [
            "001_2022-01-01_100000_Walking.fit",
            "002_2022-01-02_100000_Running.fit",
            "003_2022-01-06_100000_Strength-Training.fit",
        ])
        times = []
        for folder in folders:
            for path in sorted(folder.iterdir()):
                self.assertEqual(path.suffix, ".fit")
                self.assertFalse(path.stat().st_mode & 0o077)
                times.append(dict(fit.decode(path.read_bytes()))[18][2])
        self.assertEqual(times[3:], sorted(times[3:]))
        audits = json.loads((self.batch / "reconciliation.json").read_bytes())
        self.assertEqual(len(audits), DAYS)
        self.assertTrue(all(a["status"] == "matched" for a in audits.values()))
        self.assertEqual({a["file"] for a in audits.values()},
                         {str(p.relative_to(self.ready)) for p in self.ready.rglob("*.fit")})
        self.assertEqual(len(set(times)), DAYS)
        self.assertEqual(len(times), DAYS)
        self.assertEqual((self.batch / "checklist.md").read_text().count("[ ]"), 12)
        self.assertEqual(invoke(self.verify), (0, "OK\n", ""))
        self.assertEqual(invoke(self.prepare)[0], 3)
        for folder in (self.source, self.batch, self.ready, folders[0]):
            write(folder / ".DS_Store", "Finder view settings").chmod(0o644)
        self.assertEqual(invoke(self.verify), (0, "OK\n", ""))
        extra = write(folders[0] / "extra.fit", "unexpected")
        self.assertEqual(invoke(self.verify), (5, "PROCESSING_FAILED\n", ""))
        extra.unlink()
        (folders[0] / "linked.fit").symlink_to(self.source / "exercise.csv")
        self.assertEqual(invoke(self.verify), (3, "STORAGE_BLOCKED\n", ""))
        (folders[0] / "linked.fit").unlink()
        file = next(folders[-1].iterdir())
        file.write_bytes(b"synthetic damage")
        self.assertEqual(invoke(self.verify), (5, "PROCESSING_FAILED\n", ""))

    def test_no_eligible_activities(self):
        self.source.mkdir(mode=0o700)
        write(self.source / "empty.csv", "datauuid,exercise_type,start_time,duration\n")
        self.assertEqual(invoke(self.prepare), (1, "REVIEW\n", ""))
        self.assertFalse(self.ready.exists())
        self.assertFalse((self.batch / ".preparing").exists())
        self.assertEqual(json.loads((self.batch / "report.json").read_bytes())["exported"], 0)

    def test_requires_cutoff_and_private_destination(self):
        self.assertEqual(invoke(self.prepare[:-2])[0], 2)
        args = [str(self.source) if v == str(self.batch) else v for v in self.prepare]
        self.assertEqual(invoke(args)[0], 3)
        self.assertFalse(self.batch.exists())

    def test_manifest_escape(self):
        self.batch.mkdir(mode=0o700)
        records = [dict(id="0" * 64, file="../outside.fit", format="FIT",
                        status="validated", sha256="0" * 64)]
        manifest = dict(version=2, records=records, batch=digest(canonical(records)))
        write(self.batch / "manifest.json", canonical(manifest).decode())
        self.assertEqual(invoke(self.verify), (5, "PROCESSING_FAILED\n", ""))
