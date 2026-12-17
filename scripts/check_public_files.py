"""Check Git index entries only. Never open files from the working tree."""
import argparse
import re
import subprocess
import sys


PUBLIC_PATH = re.compile(
    r"(?:AGENTS\.md|README\.md|CONTRIBUTING\.md|CHANGELOG\.md|SECURITY\.md|LICENSE"
    r"|\.gitignore|\.envrc|pyproject\.toml|\.githooks/pre-commit"
    r"|\.github/workflows/[\w-]+\.ya?ml|\.codex/agents/[\w-]+\.toml"
    r"|docs/[\w-]+\.md|(?:src/garmin_migration|tests(?:/fixtures)?|scripts)/[\w-]+\.py)",
    re.ASCII,
)
SENSITIVE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"
    r"|\b(?:gh[pousr]_|github_pat_)[a-zA-Z0-9_]{20,}"
    r"|(?i:\b(?:bearer|apikey)\s+[\w./+=-]{20,})"
    r"|(?im:^\s*(?:export\s+)?[\w-]*(?:api_?key|password|secret|token)"
    r"""\s*[:=]\s*['"]?[\w+-][\w./+=-]{15,}['"]?\s*$)"""
    r"|(?m:^com\.samsung\.health\.(?:exercise|weight)\s*,\d+,)"
    r"|(?m:^Activities\r?\n.?(?:Date|Calories Burned).?,)"
)


def git(*args):
    return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL)


def safe_entry(path, mode, oid):
    if (mode not in (b"100644", b"100755") or path.lower() == "docs/status.md"
            or not PUBLIC_PATH.fullmatch(path)):
        return False
    if int(git("cat-file", "-s", oid)) > 512 * 1024:
        return False
    data = git("cat-file", "blob", oid).decode("utf-8")
    return "\0" not in data and not SENSITIVE.search(data)


def check(staged):
    names = None
    if staged:
        names = set(git("diff", "--cached", "--no-renames", "--name-only",
                        "--diff-filter=ACMT", "-z").split(b"\0"))
    for entry in git("ls-files", "--stage", "-z").split(b"\0"):
        if not entry:
            continue
        meta, name = entry.split(b"\t", 1)
        if names is not None and name not in names:
            continue
        mode, oid, stage = meta.split()
        if stage != b"0" or not safe_entry(name.decode("utf-8"), mode, oid):
            return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true", help="Check only staged changes")
    try:
        if check(parser.parse_args().staged):
            return 0
    except (OSError, ValueError, subprocess.CalledProcessError):
        pass
    print("Public file check failed. Review the index locally against CONTRIBUTING.md.",
          file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
