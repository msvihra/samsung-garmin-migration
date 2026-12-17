"""macOS launcher and read-only file checks for the isolated process."""
import errno
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys


# Finder writes this view-settings file, readable by others, into any folder it
# opens. It holds no records, so skip it without opening it.
FINDER = ".DS_Store"
PACKAGE = Path(__file__).resolve().parent
PROFILE = """
(version 1)
(deny default (with no-log))
(allow process-exec)
(allow sysctl-read)
(allow file-read-metadata)
(allow file-read*
    (literal "/") (literal "/dev/urandom") (literal "/dev/random")
    (literal "/dev/null") (subpath "/usr") (subpath "/System")
    (subpath "/opt/homebrew") (subpath "/private/var/db/timezone")
    (subpath "/Library/Apple")
    (literal (param "SRC")) (subpath (param "PACKAGE")) (subpath (param "INPUT")))
"""
CHILD = """
import sys
sys.path.insert(0, sys.argv.pop(1))
from garmin_migration.cli import worker
raise SystemExit(worker())
"""


class UnsafeStorage(Exception):
    pass


def private_entry(path, device):
    info = path.lstat()
    if (info.st_uid != os.getuid() or info.st_mode & 0o077
            or info.st_dev != device or stat.S_ISLNK(info.st_mode)):
        raise UnsafeStorage
    if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
        return False
    if stat.S_ISDIR(info.st_mode):
        return True
    raise UnsafeStorage


def checked_files(root, device):
    """Check the whole tree first. Never follow links or skip traversal errors."""
    pending = [root]
    files = []
    while pending:
        directory = pending.pop()
        if not private_entry(directory, device):
            raise UnsafeStorage
        for path in directory.iterdir():
            if path.name == FINDER and stat.S_ISREG(path.lstat().st_mode):
                continue
            if private_entry(path, device):
                pending.append(path)
            else:
                files.append(path)
    return files


def private_base():
    home = Path.home()
    base = home / "GarminMigration"
    if (home.parent != Path("/Users")
            or base.resolve(strict=True) != base or PACKAGE.is_relative_to(base)):
        raise UnsafeStorage
    device = Path("/System/Volumes/Data").stat().st_dev
    if not private_entry(base, device):
        raise UnsafeStorage
    check = subprocess.run(
        ["/usr/bin/tmutil", "isexcluded", str(base)], capture_output=True,
        env={"LC_ALL": "C"}, timeout=10,
    )
    if check.returncode or not check.stdout.startswith(b"[Excluded]"):
        raise UnsafeStorage
    return base


def storage_root(value):
    root = Path.home() / "GarminMigration" / "source"
    if Path(value) != root:
        raise UnsafeStorage
    private_base()
    return root


def isolated():
    """Require OS permission errors, not an unreachable host or closed port."""
    try:
        with socket.socket() as sock:
            sock.settimeout(1)
            result = sock.connect_ex(("127.0.0.1", 1))
    except OSError as exc:
        result = exc.errno
    if result not in (errno.EPERM, errno.EACCES):
        return False
    try:
        # Never create or truncate a file, even if the sandbox is absent.
        fd = os.open(__file__, os.O_WRONLY)
    except OSError as exc:
        return exc.errno in (errno.EPERM, errno.EACCES)
    os.close(fd)
    return False


def batch_path(value, source):
    path = Path(value)
    if (path.parent != source.parent or not re.fullmatch(
            r"batch-[a-z0-9-]{1,48}", path.name)):
        raise UnsafeStorage
    return path


# Garmin workers that may reach the network. They get no access to user files.
NETWORK = ("download", "probe", "weights", "activities", "daily-auth", "daily")


def launch(root, request, output=None, *, personal=None):
    """No shell, inherited secrets, user packages, bytecode writes or child logs."""
    command = [
        "/usr/bin/sandbox-exec", "-D", f"PACKAGE={PACKAGE}",
        "-D", f"SRC={PACKAGE.parent}", "-D", f"INPUT={root}",
    ]
    profile = PROFILE
    child = CHILD
    if personal:
        if output is not None or personal not in (*NETWORK, "compare", "weight-compare",
                                                       "activity-compare", "daily-days",
                                                       "daily-compare"):
            raise UnsafeStorage
        if personal in NETWORK:
            if root != PACKAGE:
                raise UnsafeStorage
            profile += """
(allow network-outbound (remote tcp "*:443"))
(allow network-outbound (literal "/private/var/run/mDNSResponder"))
(allow mach-lookup (global-name "com.apple.dnssd.service"))
(allow file-read* (subpath "/private/etc/ssl") (literal "/private/etc/hosts")
                  (literal "/private/etc/resolv.conf"))
"""
        child = f"""
import sys
sys.path.insert(0, sys.argv.pop(1))
from garmin_migration.personal import dispatch
raise SystemExit(dispatch({personal!r}))
"""
    if output is not None:
        command.extend(["-D", f"OUTPUT={output}"])
        profile += '(allow file-read* file-write* (subpath (param "OUTPUT")))'
    command.extend([
        "-p", profile,
        os.path.realpath(sys.executable), "-I", "-B", "-S", "-c", child,
        str(PACKAGE.parent),
    ])
    return subprocess.run(command, input=request, capture_output=True,
                          env={"LC_ALL": "C"}, cwd="/", timeout=600)
