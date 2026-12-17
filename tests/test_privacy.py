from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from fixtures import CANARY, populate, write
from garmin_migration import cli, privacy


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.device = self.root.stat().st_dev

    def test_links_permissions_and_mounts(self):
        file = write(self.root / "file", CANARY)
        self.assertEqual(privacy.checked_files(self.root, self.device), [file])
        with self.assertRaises(privacy.UnsafeStorage):
            privacy.checked_files(self.root, self.device + 1)
        file.chmod(0o644)
        with self.assertRaises(privacy.UnsafeStorage):
            privacy.checked_files(self.root, self.device)
        file.chmod(0o600)
        link = self.root / "link"
        link.symlink_to(file)
        with self.assertRaises(privacy.UnsafeStorage):
            privacy.checked_files(self.root, self.device)
        link.unlink()
        os.link(file, link)
        with self.assertRaises(privacy.UnsafeStorage):
            privacy.checked_files(self.root, self.device)

    def test_finder_settings_are_ignored_but_not_links(self):
        record = write(self.root / "record", CANARY)
        finder = write(self.root / ".DS_Store", "view settings")
        finder.chmod(0o644)
        self.assertEqual(privacy.checked_files(self.root, self.device), [record])
        finder.unlink()
        finder.symlink_to(record)
        with self.assertRaises(privacy.UnsafeStorage):
            privacy.checked_files(self.root, self.device)

    def test_reject_outside_path(self):
        with self.assertRaises(privacy.UnsafeStorage):
            privacy.storage_root(str(self.root))

    def test_backup_check_requires_explicit_exclusion(self):
        base = Path("/Users/synthetic/GarminMigration")
        root = base / "source"
        with patch.object(Path, "home", return_value=base.parent), \
                patch.object(Path, "resolve", return_value=base), \
                patch.object(privacy, "private_entry", return_value=True), \
                patch.object(Path, "stat") as stat, \
                patch.object(subprocess, "run") as check:
            stat.return_value.st_dev = 1
            check.return_value = subprocess.CompletedProcess([], 0, b"[Included]  test")
            with self.assertRaises(privacy.UnsafeStorage):
                privacy.storage_root(root)
            check.return_value = subprocess.CompletedProcess([], 0, b"[Excluded]  test")
            self.assertEqual(privacy.storage_root(root), root)

    def test_no_read_if_probe_fails(self):
        with patch.object(privacy, "isolated", return_value=False), \
                patch.object(privacy, "checked_files") as scan:
            self.assertEqual(cli.worker(), 4)
            scan.assert_not_called()


ARGS = ["--dry-run", "--input", CANARY, "--confirm-private-storage"]


def invoke(args):
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(args)
    return code, out.getvalue(), err.getvalue()


class OutputTests(unittest.TestCase):
    def test_invalid_args_and_no_redirects(self):
        for args in ([CANARY], ARGS + ["--cutoff", CANARY], ARGS + ["--local-report"],
                     ARGS + ["--unknown", CANARY], ["upload", "--batch", CANARY]):
            self.assertEqual(invoke(args), (2, "INVALID_ARGUMENTS\n", ""))

    def test_storage_confirmation_required(self):
        with patch.object(privacy, "storage_root") as check:
            with patch.object(sys, "platform", "darwin"):
                self.assertEqual(invoke(ARGS[:-1]), (3, "STORAGE_BLOCKED\n", ""))
            check.assert_not_called()

    def test_errors_and_child_output_are_suppressed(self):
        with patch.object(sys, "platform", "darwin"), \
                patch.object(privacy, "storage_root", return_value=Path(CANARY)), \
                patch.object(privacy, "launch") as launch:
            launch.side_effect = RuntimeError(CANARY)
            self.assertEqual(invoke(ARGS), (4, "ISOLATION_BLOCKED\n", ""))
            launch.side_effect = None
            launch.return_value = subprocess.CompletedProcess([], 0, CANARY.encode(), b"")
            self.assertEqual(invoke(ARGS), (0, "OK\n", ""))
            launch.return_value = subprocess.CompletedProcess([], 1, b"", CANARY.encode())
            self.assertEqual(invoke(ARGS), (4, "ISOLATION_BLOCKED\n", ""))


@unittest.skipUnless(sys.platform == "darwin", "requires macOS sandbox")
class MacIntegrationTests(unittest.TestCase):
    def test_preflight_without_scanning(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            with patch.object(privacy, "private_base", return_value=base):
                self.assertEqual(invoke(["--preflight"]), (3, "STORAGE_BLOCKED\n", ""))
                source = base / "source"
                source.mkdir(mode=0o700)
                (source / "invalid-link").symlink_to(base)
                self.assertEqual(invoke(["--preflight"]), (0, "OK\n", ""))
                self.assertEqual(invoke(["--preflight", "--input", str(source)])[0], 2)

    def test_network_and_writes_denied(self):
        self.assertEqual(invoke(["--check-isolation"]), (0, "OK\n", ""))

    def test_unrelated_data_is_inaccessible(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp).resolve()
            other = write(directory / "other", CANARY)
            root = directory / "input"
            root.mkdir(mode=0o700)
            probe = f"""
try:
    open({str(other)!r}, "rb").close()
except PermissionError:
    raise SystemExit(0)
raise SystemExit(1)
"""
            with patch.object(privacy, "CHILD", probe):
                self.assertEqual(privacy.launch(root, b"").returncode, 0)

    def test_synthetic_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            populate(root)
            before = {p: p.stat().st_mtime_ns for p in root.rglob("*")}
            with patch.object(privacy, "storage_root", return_value=root):
                self.assertEqual(invoke(ARGS), (1, "REVIEW\n", ""))
                self.assertEqual(invoke(ARGS + ["--agent-safe"]), (1, "REVIEW\n", ""))
                with patch("sys.stdin.isatty", return_value=True), \
                        patch.object(
                            sys, "stdout", io.StringIO()) as terminal:
                    terminal.isatty = lambda: True
                    self.assertEqual(cli.main(ARGS + ["--local-report"]), 1)
                    self.assertIn("workouts: 3", terminal.getvalue())
                    self.assertNotIn(CANARY, terminal.getvalue())
            self.assertEqual(before, {p: p.stat().st_mtime_ns for p in root.rglob("*")})
