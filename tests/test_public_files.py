"""Synthetic index contents for the publication guard."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check_public_files.py"


class PublicFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"PATH": os.environ["PATH"], "HOME": tmp.name,
                    "GIT_CONFIG_NOSYSTEM": "1"}
        self.git("init", "--quiet")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True,
                       capture_output=True)

    def stage(self, name, data):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        self.git("add", "--", name)
        return file

    def guard(self, *args):
        result = subprocess.run([sys.executable, "-IB", SCRIPT, *args],
                                cwd=self.root, env=self.env, capture_output=True)
        self.assertNotIn(b"canary", result.stdout + result.stderr)
        return result.returncode

    def test_reads_index_even_if_worktree_is_cleaned(self):
        file = self.stage("docs/guide.md", b"Bearer " + b"canary" * 6)
        file.write_text("public")
        self.assertEqual(self.guard("--staged"), 1)
        self.assertEqual(self.guard(), 1)
        self.git("add", "docs/guide.md")
        file.write_bytes(b"private local note")
        self.stage("tests/fixtures/__init__.py", b"")
        (self.root / "canary.fit").touch()
        self.assertEqual(self.guard("--staged"), 0)
        self.assertEqual(self.guard(), 0)

    def test_rejects_private_paths_and_links(self):
        for name in ("canary.fit", "docs/status.md", "data/canary.csv", ".env"):
            with self.subTest(name=name):
                self.stage(name, b"canary")
                self.assertEqual(self.guard("--staged"), 1)
                self.git("rm", "--cached", "--", name)
        (self.root / "README.md").symlink_to("canary.fit")
        self.git("add", "README.md")
        self.assertEqual(self.guard(), 1)

    def test_rejects_binary_credentials_and_pasted_csv(self):
        for data in (b"canary\x00", b"\xffcanary", b"ghp_" + b"canary" * 6,
                     b"export GARMIN_API_KEY=" + b"canary" * 6,
                     b"-----BEGIN " + b"OPENSSH PRIVATE KEY-----",
                     b'Activities\n"Date","Calories Burned"\ncanary'):
            self.stage("README.md", data)
            self.assertEqual(self.guard(), 1)
