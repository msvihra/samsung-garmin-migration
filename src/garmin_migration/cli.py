"""Keep user data, argparse errors and worker diagnostics off the agent channel."""
import argparse
from datetime import date
from zoneinfo import ZoneInfo
import json
import os
from pathlib import Path
import sys

from . import privacy
from .inventory import inventory


STATUS = {
    0: "OK", 1: "REVIEW", 2: "INVALID_ARGUMENTS", 3: "STORAGE_BLOCKED",
    4: "ISOLATION_BLOCKED", 5: "PROCESSING_FAILED",
}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError


def arguments(argv):
    parser = Parser(allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--check-isolation", action="store_true")
    mode.add_argument("--preflight", action="store_true",
                      help="Check private directories and isolation without scanning records")
    mode.add_argument("--convert", action="store_true")
    mode.add_argument("--prepare-import", action="store_true",
                      help="Prepare offline FIT folders for manual upload")
    mode.add_argument("--prepare-weight", action="store_true",
                      help="Prepare offline FIT weight files for manual upload")
    mode.add_argument("--verify-import", action="store_true",
                      help="Verify prepared folders offline against their manifest")
    mode.add_argument("--check-garmin", action="store_true",
                      help="Read Garmin activity summaries and flag batch overlaps")
    mode.add_argument("--simulate-upload", action="store_true")
    mode.add_argument("--check-garmin-daily", action="store_true",
                      help="Compare Garmin daily totals with a daily batch, counts only")
    mode.add_argument("--check-garmin-workouts", action="store_true",
                      help="Compare Garmin activities with a workout batch, counts only")
    mode.add_argument("--prepare-daily", action="store_true",
                      help="Prepare daily steps, distance, floors and calories as CSV")
    mode.add_argument("--check-garmin-weight", action="store_true",
                      help="Compare Garmin weigh-ins with a weight batch, counts only")
    mode.add_argument("--probe-garmin", action="store_true",
                      help="Read back the invented March 2020 test files from Garmin")
    parser.add_argument("--output")
    parser.add_argument("--batch")
    parser.add_argument("--input", help="Path to the private source directory")
    parser.add_argument("--cutoff", type=date.fromisoformat, metavar="YYYY-MM-DD")
    parser.add_argument("--test-days", type=int, choices=range(1, 8), metavar="1-7",
                        help="With --prepare-daily: only the oldest complete days")
    parser.add_argument("--days-per-file", type=int, choices=range(1, 5001), metavar="1-5000",
                        help="With --prepare-daily: days in each CSV file (default 100)")
    parser.add_argument("--assume-timezone", type=timezone, metavar="ZONE",
                        help="IANA zone, such as Europe/Berlin, used only where the "
                             "export has no zone")
    parser.add_argument("--confirm-private-storage", action="store_true",
                        help="Confirm local storage has no sharing, cloud sync or backups")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--agent-safe", action="store_true", help="Status only (default)")
    output.add_argument("--local-report", action="store_true", help="Interactive terminal only")
    output.add_argument("--layout-report", action="store_true",
                        help="Column names and counts only, interactive terminal only")
    args = parser.parse_args(argv)
    converting = args.convert or args.prepare_import or args.prepare_weight or args.prepare_daily
    uses_batch = (args.simulate_upload or args.check_garmin or args.verify_import
                  or args.check_garmin_weight or args.check_garmin_workouts
                  or args.check_garmin_daily)
    if args.agent_safe and (args.probe_garmin or args.check_garmin_weight
                            or args.check_garmin_workouts or args.check_garmin_daily):
        raise ValueError
    if args.probe_garmin:
        if args.output or args.batch or args.input:
            raise ValueError
    elif (converting != bool(args.output) or (converting and not args.cutoff)
            or uses_batch != bool(args.batch)
            or (uses_batch and (args.cutoff or args.assume_timezone))
            or (args.dry_run or converting) != bool(args.input)):
        raise ValueError
    if args.probe_garmin and (args.assume_timezone
                              or args.confirm_private_storage or args.local_report):
        raise ValueError
    if (args.prepare_weight or args.prepare_daily) and args.assume_timezone:
        raise ValueError
    if (args.test_days or args.days_per_file) and not args.prepare_daily:
        raise ValueError
    if args.local_report and not (args.dry_run or args.check_garmin or args.prepare_daily):
        raise ValueError
    if args.layout_report and (not args.dry_run or args.cutoff or args.assume_timezone):
        raise ValueError
    if ((args.local_report or args.layout_report)
            and not (sys.stdout.isatty() and sys.stdin.isatty())):
        raise ValueError
    return args


def timezone(name):
    """An IANA zone name, checked against the system database."""
    if "/" not in name:
        raise argparse.ArgumentTypeError("use an IANA zone such as Europe/Berlin")
    try:
        ZoneInfo(name)
    except Exception:
        raise argparse.ArgumentTypeError("unknown time zone") from None
    return name


def converting_mode(args):
    return args.convert or args.prepare_import or args.prepare_weight or args.prepare_daily


def worker():
    """Called only by the restricted interpreter. Never emit raw exception text."""
    try:
        if not privacy.isolated():
            return 4
        options = json.load(sys.stdin)
        if not options:
            return 0
        root = Path(options["root"])
        device = Path("/System/Volumes/Data").stat().st_dev
        paths = privacy.checked_files(root, device)
        os.umask(0o077)
        if options.get("verify"):
            from .manual import READY, verify
            manifest = json.loads((root / "manifest.json").read_bytes())
            if manifest.get("kind") == "daily":
                from .daily import verified_rows
                verified_rows(root)
            else:
                verify(root, root / READY)
            return 0
        if options.get("simulate"):
            from .transfer import MockTransport, rehearse
            state = Path(options["output"])
            privacy.checked_files(state, device)
            return rehearse(root, state, MockTransport())
        if options["layout"]:
            from .layout import report
            print(report(paths))
            return 0
        cutoff = date.fromisoformat(options["cutoff"]) if options["cutoff"] else None
        if options.get("daily"):
            from .daily import stage
            output = Path(options["output"])
            if privacy.checked_files(output, device):
                return 3
            return int(stage(paths, cutoff, output, options.get("test_days") or 0,
                             options.get("days_per_file") or 100, local=options["local"]))
        if options.get("weight"):
            from .weight import stage
            output = Path(options["output"])
            if privacy.checked_files(output, device):
                return 3
            return int(stage(paths, cutoff, output))
        result = inventory(paths, cutoff, options["fallback"])
        if options.get("output"):
            from .batch import stage
            output = Path(options["output"])
            if privacy.checked_files(output, device):
                return 3
            return int(stage(result, paths, cutoff, output,
                             manual=options.get("manual", False)))
        if options["local"]:
            print(result.report(cutoff))
        return 1 if result.issues or result.periods["spans cutoff"] else 0
    except (privacy.UnsafeStorage, OSError):
        return 3
    except Exception:
        return 5


def run(args):
    if sys.platform != "darwin":
        return 4
    options = {}
    root = privacy.PACKAGE
    output = None
    if args.probe_garmin:
        from .personal import probe_check
        return probe_check(args.cutoff)
    if args.check_garmin_daily:
        if not args.confirm_private_storage:
            return 3
        from .personal import check_daily
        return check_daily(args)
    if args.check_garmin_weight or args.check_garmin_workouts:
        if not args.confirm_private_storage:
            return 3
        from .personal import check_activities, check_weight
        return (check_weight if args.check_garmin_weight else check_activities)(args)
    if args.check_garmin:
        if not args.confirm_private_storage:
            return 3
        from .personal import check
        return check(args)
    if args.preflight:
        try:
            source = privacy.private_base() / "source"
            if not privacy.private_entry(source, Path("/System/Volumes/Data").stat().st_dev):
                return 3
        except Exception:
            return 3
    if args.input or args.batch:
        if not args.confirm_private_storage:
            return 3
        try:
            if args.verify_import:
                root = privacy.batch_path(args.batch, privacy.private_base() / "source")
            elif args.simulate_upload:
                base = privacy.private_base()
                root = privacy.batch_path(args.batch, base / "source")
                output = base / "mock-state"
                output.mkdir(mode=0o700, exist_ok=True)
                device = Path("/System/Volumes/Data").stat().st_dev
                if not all(privacy.private_entry(p, device) for p in (root, output)):
                    return 3
            else:
                root = privacy.storage_root(args.input)
                if converting_mode(args):
                    output = privacy.batch_path(args.output, root)
                    output.mkdir(mode=0o700)
        except Exception:
            return 3
        options = dict(root=str(root), local=args.local_report,
                       layout=args.layout_report, manual=args.prepare_import, verify=args.verify_import,
                       weight=args.prepare_weight, daily=args.prepare_daily,
                       test_days=args.test_days, days_per_file=args.days_per_file,
                       cutoff=args.cutoff.isoformat() if args.cutoff else None,
                       fallback=args.assume_timezone)
    try:
        if output is not None:
            options.update(output=str(output), simulate=args.simulate_upload)
            process = privacy.launch(root, json.dumps(options).encode(), output)
        else:
            process = privacy.launch(root, json.dumps(options).encode())
    except Exception:
        return 4
    if process.stderr or process.returncode not in {0, 1, 3, 4, 5}:
        return 4
    if ((args.local_report or args.layout_report)
            and process.returncode in (0, 1)):
        print(process.stdout.decode("utf-8"))
    return process.returncode


def main(argv=None):
    try:
        code = run(arguments(argv))
    except ValueError:
        code = 2
    except (Exception, KeyboardInterrupt):
        code = 5
    print(STATUS[code])
    return code
