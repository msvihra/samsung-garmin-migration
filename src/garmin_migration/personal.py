"""Local read-only Garmin check. Only the isolated downloader receives the key."""
from bisect import bisect_left
from collections import Counter
from datetime import UTC, date, datetime, timedelta
import getpass
import re
import http.client
import json
import math
from pathlib import Path
import ssl
import sys
import warnings

from . import fit, privacy
from .batch import digest
from .transfer import validated


HOST = "personal.connectapi.garmin.com"
TOKEN = "/personalapitoken-service/personal-api/personal-api-key/token"
SEARCH = "/activitylist-service/activities/search/activities"
DETAILS = "/activity-service/activity/"
WEIGHT = "/weight-service/weight/range/"
# The acceptance test files are all dated in this month. Nothing else is read.
PROBE_MONTH = "2020-03"
# Never print values under keys like these, even for test entries.
PRIVATE = re.compile(r"(?i)(id|pk|uuid|owner|user|profile|name|device|serial|image|url|"
                     r"uri|mail|location|lat|lon|polyline|privacy|comment|description)")
TEXT = {"typeKey", "startTimeLocal", "startTimeGMT", "calendarDate", "sourceType",
        "summaryDate"}


def request(method, path, auth):
    connection = http.client.HTTPSConnection(
        HOST, timeout=30, context=ssl.create_default_context())
    try:
        connection.request(method, path, headers={"Authorization": auth})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError
        limit = 65536 if method == "POST" else 8 * 1024 * 1024
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError
        return data
    finally:
        connection.close()


def credential(value):
    if not value or not all(33 <= ord(c) <= 126 for c in value):
        raise ValueError
    return value


def intervals(key):
    raw = request("POST", TOKEN, "ApiKey " + credential(key))
    bearer = "Bearer " + credential(raw.decode("ascii").strip())
    seen = set()
    result = []
    for _ in range(2000):
        path = f"{SEARCH}?start={len(seen)}&limit=99&excludeChildren=false"
        page = json.loads(request("GET", path, bearer))
        if not isinstance(page, list) or len(page) > 99:
            raise ValueError
        if not page:
            return result
        for item in page:
            uid = item["activityId"]
            if type(uid) is not int or uid in seen:
                raise ValueError
            seen.add(uid)
            start = datetime.strptime(item["startTimeGMT"], "%Y-%m-%d %H:%M:%S")
            stamp = int(start.replace(tzinfo=UTC).timestamp())
            duration = item["elapsedDuration"]
            if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
                raise ValueError
            result.append((stamp, stamp + duration))
    raise ValueError


def conflicts(root, windows):
    starts = []
    ends = []
    for start, end in sorted(windows):
        starts.append(start)
        ends.append(max(end, ends[-1]) if ends else end)
    matches = []
    for entry in validated(root):
        data = (root / entry["file"]).read_bytes()
        if digest(data) != entry["sha256"]:
            raise ValueError
        session = dict(fit.decode(data))[18]
        start = session[2] + fit.EPOCH
        end = max(session[253] + fit.EPOCH, start + session[7] / 1000)
        index = bisect_left(starts, end)
        if index and ends[index - 1] > start:
            matches.append(entry["id"])
    return matches


def safe(value, prefix=""):
    """Flatten a response to measurement fields. Identifying keys are dropped."""
    lines = []
    if isinstance(value, dict):
        for key, item in sorted(value.items()):
            if PRIVATE.search(key) and key != "typeKey":
                continue
            lines.extend(safe(item, f"{prefix}{key}."))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            lines.extend(safe(item, f"{prefix}{index}."))
    elif isinstance(value, bool) or (isinstance(value, (int, float))
                                     and math.isfinite(value)):
        lines.append(f"{prefix[:-1]}={value}")
    elif isinstance(value, str) and prefix[:-1].rsplit(".", 1)[-1] in TEXT:
        if re.fullmatch(r"[A-Za-z0-9_:. -]{1,40}", value):
            lines.append(f"{prefix[:-1]}={value}")
    return lines


def in_month(text):
    return isinstance(text, str) and text.startswith(PROBE_MONTH)


def weigh_ins(value):
    """Every weigh-in dated in the test month, wherever the response nests it.

    Each day also repeats its latest weigh-in, so read only the full lists.
    """
    if isinstance(value, dict) and "dailyWeightSummaries" in value:
        days = value["dailyWeightSummaries"]
        return weigh_ins([day.get("allWeightMetrics", []) for day in days])
    if isinstance(value, list):
        return [w for item in value for w in weigh_ins(item)]
    if not isinstance(value, dict):
        return []
    if "weight" in value and not isinstance(value["weight"], (dict, list)):
        stamp = value.get("timestampGMT", value.get("date"))
        when = (datetime.fromtimestamp(stamp / 1000, UTC).strftime("%Y-%m")
                if type(stamp) is int else value.get("calendarDate"))
        return [value] if in_month(when) else []
    return [w for item in value.values() for w in weigh_ins(item)]


def before(cutoff, bearer):
    """Count every activity and weigh-in before the cutoff. Counts only."""
    first, last = "2000-01-01", (cutoff - timedelta(days=1)).isoformat()
    edge = cutoff.isoformat()
    seen = set()
    for _ in range(2000):
        page = json.loads(request("GET", f"{SEARCH}?start={len(seen)}&limit=99"
                                  f"&startDate={first}&endDate={last}", bearer))
        if not isinstance(page, list):
            raise ValueError
        if not page:
            break
        for item in page:
            uid = item["activityId"]
            if type(uid) is not int or uid in seen:
                raise ValueError
            seen.add(uid)
    else:
        raise ValueError
    activities = len(seen)
    response = json.loads(request("GET", f"{WEIGHT}{first}/{last}?includeAll=true", bearer))
    weights = 0
    for day in response.get("dailyWeightSummaries", []):
        weights += sum(1 for w in day.get("allWeightMetrics", [])
                       if str(day.get("summaryDate", "")) < edge)
    return activities, weights


def probe():
    """Print what Garmin stored for the invented March 2020 test files."""
    try:
        options = json.loads(sys.stdin.read())
        raw = request("POST", TOKEN, "ApiKey " + credential(options["key"]))
        bearer = "Bearer " + credential(raw.decode("ascii").strip())
        first, last = PROBE_MONTH + "-01", PROBE_MONTH + "-31"
        page = json.loads(request(
            "GET", f"{SEARCH}?start=0&limit=99&startDate={first}&endDate={last}", bearer))
        if not isinstance(page, list):
            raise ValueError
        found = sorted((a for a in page if in_month(a.get("startTimeGMT"))),
                       key=lambda a: a["startTimeGMT"])
        print(f"activities: {len(found)} (Garmin returned {len(page)} for the date range)")
        for number, item in enumerate(found, 1):
            uid = item["activityId"]
            if type(uid) is not int:
                raise ValueError
            details = json.loads(request("GET", f"{DETAILS}{uid}", bearer))
            print(f"\n## activity {number}")
            print("\n".join(safe(item, "search.") + safe(details, "details.")))
        response = json.loads(request("GET", f"{WEIGHT}{first}/{last}?includeAll=true", bearer))
        weights = weigh_ins(response)
        # Key names only, to show where weigh-ins sit if none are found.
        shape = sorted(response) if isinstance(response, dict) else type(response).__name__
        print(f"\nweigh-ins: {len(weights)} (response keys: {shape})")
        for number, item in enumerate(weights, 1):
            print(f"\n## weigh-in {number}")
            print("\n".join(safe(item)))
        if options.get("cutoff"):
            cutoff = date.fromisoformat(options["cutoff"])
            activities, weights = before(cutoff, bearer)
            print(f"\nwhole account before {cutoff}: activities {activities}, weigh-ins {weights}")
        return 0
    except Exception:
        return 5


def probe_check(cutoff=None):
    """Read the key at a hidden prompt, or from a pipe such as the Bitwarden CLI."""
    if not sys.stdout.isatty():
        return 2
    if sys.stdin.isatty():
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            key = getpass.getpass("Garmin Personal API key (hidden): ")
    else:
        key = sys.stdin.read(4096).strip()
    request_body = json.dumps(dict(key=key, cutoff=cutoff and cutoff.isoformat())).encode()
    del key
    result = privacy.launch(privacy.PACKAGE, request_body, personal="probe")
    del request_body
    if result.returncode or result.stderr:
        return 5
    print(result.stdout.decode(), end="")
    return 0


# Garmin field -> Samsung value recorded in reconciliation.json, unit factor and
# tolerance. FIT rounds to 0.01 (BMI 0.1) and Garmin stores grams as floats.
# Garmin keeps body fat and body water to one decimal, so they may move by 0.05.
WEIGHT_FIELDS = {
    "weight": ("weight", 1000, 0.007),
    "bmi": ("bmi", 1, 0.06),
    "bodyFat": ("body_fat", 1, 0.056),
    "bodyWater": ("total_body_water", 1, 0.056),
    "muscleMass": ("skeletal_muscle_mass", 1000, 0.007),
}


def fetch_weights(key):
    """Every Garmin weigh-in, reduced to its time, day and compared fields."""
    raw = request("POST", TOKEN, "ApiKey " + credential(key))
    bearer = "Bearer " + credential(raw.decode("ascii").strip())
    last = datetime.now(UTC).date() + timedelta(days=1)
    response = json.loads(request(
        "GET", f"{WEIGHT}2000-01-01/{last.isoformat()}?includeAll=true", bearer))
    result = []
    for day in response["dailyWeightSummaries"]:
        for item in day["allWeightMetrics"]:
            entry = {k: item.get(k) for k in ("timestampGMT", "calendarDate", *WEIGHT_FIELDS)}
            if type(entry["timestampGMT"]) is not int or not isinstance(entry["calendarDate"], str):
                raise ValueError
            result.append(entry)
    return result


def compare_weights(root, garmin):
    """Match Garmin weigh-ins to the batch by time. Return counts only."""
    from .manual import READY, verify
    verify(root, root / READY)
    cutoff = json.loads((root / "report.json").read_bytes())["exclusive_cutoff"]
    audits = json.loads((root / "reconciliation.json").read_bytes())
    records = json.loads((root / "manifest.json").read_bytes())["records"]
    stored = {}
    for item in garmin:
        if item["calendarDate"] < cutoff:
            stored.setdefault(item["timestampGMT"], []).append(item)
    counts = {"batch": len(records), "in Garmin before cutoff": sum(map(len, stored.values())),
              "matched by time": 0, "missing in Garmin": 0,
              "duplicated in Garmin": sum(len(v) - 1 for v in stored.values() if len(v) > 1)}
    fields = {name: {"same": 0, "differs": 0, "missing in Garmin": 0, "unexpected in Garmin": 0,
                     "empty in both": 0, "largest difference": 0} for name in WEIGHT_FIELDS}
    times = {}
    for entry in records:
        data = (root / READY / entry["file"]).read_bytes()
        times[(dict(fit.decode(data))[30][253] + fit.EPOCH) * 1000] = entry["file"]
    missing = []
    for entry in records:
        data = (root / READY / entry["file"]).read_bytes()
        stamp = (dict(fit.decode(data))[30][253] + fit.EPOCH) * 1000
        if stamp not in stored:
            counts["missing in Garmin"] += 1
            # Folder and file number only, no date. Say what lies within a minute.
            folder, name = entry["file"].split("/")
            near_batch = any(0 < abs(t - stamp) <= 60_000 for t in times)
            near_garmin = any(abs(t - stamp) <= 60_000 for t in stored)
            missing.append(f"{folder[:3]}/{name[:3]}: other weigh-in in the batch within a minute "
                           f"{'yes' if near_batch else 'no'}, Garmin weigh-in within a minute "
                           f"{'yes' if near_garmin else 'no'}")
            continue
        counts["matched by time"] += 1
        samsung = audits[entry["id"]]["samsung"]
        item = stored[stamp][0]
        for name, (source, factor, tolerance) in WEIGHT_FIELDS.items():
            value, expected = item.get(name), samsung.get(source)
            if value is None or expected is None:
                state = ("empty in both" if value is None and expected is None else
                         "missing in Garmin" if value is None else "unexpected in Garmin")
            else:
                gap = abs(value / factor - expected)
                fields[name]["largest difference"] = max(fields[name]["largest difference"],
                                                         round(gap, 3))
                state = "same" if gap <= tolerance else "differs"
            fields[name][state] += 1
    counts["extra in Garmin"] = sum(len(v) for t, v in stored.items() if t not in times)
    return counts, fields, missing


def weight_worker(network):
    try:
        if network:
            print(json.dumps(fetch_weights(sys.stdin.read())))
            return 0
        if not privacy.isolated():
            return 4
        options = json.load(sys.stdin)
        root = Path(options["batch"])
        privacy.checked_files(root, Path("/System/Volumes/Data").stat().st_dev)
        counts, fields, missing = compare_weights(root, options["weights"])
        print("Weigh-ins:", ", ".join(f"{k} {v}" for k, v in counts.items()))
        for line in missing:
            print("Missing", line)
        for name, states in fields.items():
            print(f"{name}:", ", ".join(f"{k} {v}" for k, v in states.items() if v))
        problems = (counts["missing in Garmin"] or counts["duplicated in Garmin"]
                    or counts["extra in Garmin"]
                    or any(s["differs"] or s["missing in Garmin"] or s["unexpected in Garmin"]
                           for s in fields.values()))
        return 1 if problems else 0
    except Exception:
        return 5


# First eleven observed on import. The remaining type keys are expected
# mappings. Report a different key for review rather than silently accepting it.
GARMIN_TYPES = {
    (1, 0): "running", (1, 1): "treadmill_running", (11, 0): "walking", (17, 0): "hiking",
    (2, 0): "cycling", (2, 8): "mountain_biking", (2, 6): "indoor_cycling",
    (4, 14): "indoor_rowing", (5, 0): "swimming", (10, 20): "strength_training",
    (0, 0): "other",
    (1, 4): "track_running", (10, 26): "indoor_cardio", (4, 15): "elliptical",
    (10, 19): "flexibility_training", (10, 43): "yoga", (4, 44): "pilates",
    (12, 0): "cross_country_skiing", (13, 0): "resort_skiing",
    (14, 0): "resort_snowboarding", (33, 0): "skating", (30, 0): "inline_skating",
    (41, 0): "kayaking", (8, 0): "tennis",
}


def utc_seconds(text):
    """Garmin's startTimeGMT and FIT start strings are UTC even without a suffix."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).timestamp()


def fetch_activities(key):
    """Every Garmin activity summary, reduced to the compared fields."""
    raw = request("POST", TOKEN, "ApiKey " + credential(key))
    bearer = "Bearer " + credential(raw.decode("ascii").strip())
    seen, result = set(), []
    for _ in range(2000):
        page = json.loads(request("GET", f"{SEARCH}?start={len(seen)}&limit=99"
                                  "&excludeChildren=false", bearer))
        if not isinstance(page, list):
            raise ValueError
        if not page:
            return result
        for item in page:
            uid = item["activityId"]
            if type(uid) is not int or uid in seen:
                raise ValueError
            seen.add(uid)
            result.append(dict(
                start=item["startTimeGMT"], local=item["startTimeLocal"],
                type=item["activityType"]["typeKey"], timer=item.get("duration"),
                elapsed=item.get("elapsedDuration"), distance=item.get("distance"),
                calories=item.get("calories"), mean=item.get("averageHR"),
                top=item.get("maxHR")))
    raise ValueError


def compare_activities(root, garmin):
    """Match Garmin activities to the batch by start time. Return counts only."""
    from .manual import READY, verify
    verify(root, root / READY)
    cutoff = json.loads((root / "report.json").read_bytes())["exclusive_cutoff"]
    records = json.loads((root / "manifest.json").read_bytes())["records"]
    stored = {}
    for item in garmin:
        if item["local"][:10] < cutoff:
            stored.setdefault(item["start"], []).append(item)
    counts = {"batch": len(records), "in Garmin before cutoff": sum(map(len, stored.values())),
              "matched by start": 0, "missing in Garmin": 0,
              "duplicated in Garmin": sum(len(v) - 1 for v in stored.values() if len(v) > 1)}
    fields = {name: {"same": 0, "differs": 0, "missing in Garmin": 0, "unexpected in Garmin": 0,
                     "calculated by Garmin": 0, "empty in both": 0, "largest difference": 0}
              for name in ("sport", "timer", "elapsed", "distance", "calories", "mean", "top")}
    starts = {}
    sessions = []
    heart = set()
    for entry in records:
        messages = fit.decode((root / READY / entry["file"]).read_bytes())
        session = dict(messages)[18]
        start = datetime.fromtimestamp(session[2] + fit.EPOCH, UTC).strftime("%Y-%m-%d %H:%M:%S")
        starts[start] = entry["file"]
        sessions.append((entry["file"], start, session))
        if any(number == 20 and 3 in values for number, values in messages):
            heart.add(entry["file"])
    stamps = {utc_seconds(s): s for s in stored
              if s not in starts}
    missing = []
    counts["matched with shifted start"] = 0
    for name, start, session in sessions:
        folder, file = name.split("/")
        label = f"{folder[:3]}/{file[:3]}"
        if start not in stored:
            # Garmin moved one hike's start by 57 s and kept its durations. Accept
            # a single unmatched activity of the same sport within a minute.
            moment = utc_seconds(start)
            kind = GARMIN_TYPES.get((session[5], session[6]))
            near = [t for t in stamps if abs(t - moment) <= 60
                    and stored[stamps[t]][0]["type"] == kind]
            if len(near) == 1:
                shifted = stamps.pop(near[0])
                counts["matched with shifted start"] += 1
                missing.append(f"Shifted {label}: Garmin start {near[0] - moment:+.0f} s from the file")
                start = shifted
                starts[shifted] = name
        if start not in stored:
            counts["missing in Garmin"] += 1
            moment = utc_seconds(start)
            near = [t for t in stamps if abs(t - moment) <= 60]
            line = f"Missing {label}: Garmin activity within a minute {'yes' if near else 'no'}"
            if near:
                # Offset in seconds and the nearby activity's summary, not its values.
                other = stored[stamps[min(near, key=lambda t: abs(t - moment))]][0]
                offset = min(near, key=lambda t: abs(t - moment)) - moment
                line += (f", starts {offset:+.0f} s from the file, type {other['type']}, "
                         f"timer differs by {abs((other['timer'] or 0) - session[8] / 1000):.0f} s, "
                         f"elapsed differs by {abs((other['elapsed'] or 0) - session[7] / 1000):.0f} s")
            missing.append(line)
            continue
        counts["matched by start"] += 1
        item = stored[start][0]
        expected = {
            "timer": session[8] / 1000, "elapsed": session[7] / 1000,
            "distance": session[9] / 100 if 9 in session else None,
            "calories": session.get(11), "mean": session.get(16), "top": session.get(17),
        }
        kind = GARMIN_TYPES.get((session[5], session[6]))
        if kind == item["type"]:
            fields["sport"]["same"] += 1
        else:
            fields["sport"]["differs"] += 1
            missing.append(f"Check {label}: sport differs")
        # Seconds, metres, kcal and bpm. Garmin rounds time and distance slightly.
        for field, tolerance in (("timer", 1), ("elapsed", 1), ("distance", 1),
                                 ("calories", 1), ("mean", 1), ("top", 1)):
            value, want = item[field], expected[field]
            if value in (None, 0) and want in (None, 0):
                state = "empty in both"
            elif value is None:
                state = "missing in Garmin"
            elif want is None:
                # Without a Samsung summary Garmin averages the heart rate readings.
                state = ("calculated by Garmin" if field in ("mean", "top") and name in heart
                         else "unexpected in Garmin")
            else:
                gap = abs(value - want)
                fields[field]["largest difference"] = max(fields[field]["largest difference"],
                                                          round(gap, 3))
                state = "same" if gap <= tolerance else "differs"
            fields[field][state] += 1
            if state in ("differs", "missing in Garmin", "unexpected in Garmin"):
                missing.append(f"Check {label}: {field} {state}")
    counts["extra in Garmin"] = sum(len(v) for s, v in stored.items() if s not in starts)
    return counts, fields, missing


def activity_worker(network):
    try:
        if network:
            print(json.dumps(fetch_activities(sys.stdin.read())))
            return 0
        if not privacy.isolated():
            return 4
        options = json.load(sys.stdin)
        root = Path(options["batch"])
        privacy.checked_files(root, Path("/System/Volumes/Data").stat().st_dev)
        counts, fields, missing = compare_activities(root, options["activities"])
        print("Workouts:", ", ".join(f"{k} {v}" for k, v in counts.items()))
        for line in missing:
            print(line)
        for name, states in fields.items():
            print(f"{name}:", ", ".join(f"{k} {v}" for k, v in states.items() if v))
        problems = (counts["missing in Garmin"] or counts["duplicated in Garmin"]
                    or counts["extra in Garmin"]
                    or any(s["differs"] or s["missing in Garmin"] or s["unexpected in Garmin"]
                           for s in fields.values()))
        return 1 if problems else 0
    except Exception:
        return 5


def dispatch(mode):
    if mode == "probe":
        return probe()
    if mode in ("activities", "activity-compare"):
        return activity_worker(mode == "activities")
    if mode in ("daily-auth", "daily", "daily-days", "daily-compare"):
        return daily_worker(mode)
    if mode in ("weights", "weight-compare"):
        return weight_worker(mode == "weights")
    return worker(mode == "download")


def check_batch(args, network, compare, label):
    """Download from Garmin in one worker, compare offline in another."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return 2
    try:
        base = privacy.private_base()
        root = privacy.batch_path(args.batch, base / "source")
        if not privacy.private_entry(root, Path("/System/Volumes/Data").stat().st_dev):
            return 3
    except Exception:
        return 3
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("Garmin Personal API key (hidden): ")
    download = privacy.launch(privacy.PACKAGE, key.encode(), personal=network)
    del key
    if download.returncode or download.stderr:
        return 5
    options = {"batch": str(root), label: json.loads(download.stdout)}
    result = privacy.launch(root, json.dumps(options).encode(), personal=compare)
    if result.stderr or result.returncode not in (0, 1, 3, 4, 5):
        return 5
    print(result.stdout.decode(), end="")
    return result.returncode


def check_weight(args):
    return check_batch(args, "weights", "weight-compare", "weights")


def check_activities(args):
    return check_batch(args, "activities", "activity-compare", "activities")


def worker(download):
    try:
        if download:
            print(json.dumps(intervals(sys.stdin.read())))
        else:
            if not privacy.isolated():
                return 4
            options = json.load(sys.stdin)
            root = Path(options["batch"])
            privacy.checked_files(root, Path("/System/Volumes/Data").stat().st_dev)
            matches = conflicts(root, options["windows"])
            if matches:
                if options["local"]:
                    for uid in matches:
                        print("Possible overlap:", uid + ".fit")
                return 1
        return 0
    except Exception:
        return 5


def check(args):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return 2
    try:
        base = privacy.private_base()
        root = privacy.batch_path(args.batch, base / "source")
        if not privacy.private_entry(root, Path("/System/Volumes/Data").stat().st_dev):
            return 3
    except Exception:
        return 3
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("Garmin Personal API key (hidden): ")
    download = privacy.launch(privacy.PACKAGE, key.encode(), personal="download")
    del key
    if download.returncode or download.stderr:
        return 5
    options = dict(batch=str(root), windows=json.loads(download.stdout),
                   local=args.local_report)
    result = privacy.launch(root, json.dumps(options).encode(), personal="compare")
    if result.stderr or result.returncode not in (0, 1, 3, 4, 5):
        return 5
    if args.local_report and result.returncode == 1:
        print(result.stdout.decode(), end="")
    return result.returncode


# Daily totals. Garmin documents none of these for the Personal API, so the
# check tries the daily summary first and two narrower endpoints after it.
SUMMARY = "/usersummary-service/usersummary/daily?calendarDate="
STEP_STATS = "/usersummary-service/stats/steps/daily/"
FLOOR_CHART = "/wellness-service/wellness/floorsChartData/daily/"
# CSV column -> Garmin daily summary key, and the tolerance in Garmin units.
# Key names (never values) shown to diagnose an empty answer.
DAILY_KEYS = re.compile(r"(?i)(step|distance|floor|calor|kilocal|date|source|includes|"
                        r"wellness|duration)")
DAILY_FIELDS = {"Steps": ("totalSteps", 1, 0.5), "Distance": ("totalDistanceMeters", 1000, 6),
                "Floors": ("floorsAscended", 1, 0.6),
                "Calories Burned": ("totalKilocalories", 1, 1.5),
                "Activity Calories": ("activeKilocalories", 1, 1.5)}


def status_get(path, bearer):
    """GET returning (status, parsed JSON or None). Stop on expired tokens, throttling or server errors."""
    connection = http.client.HTTPSConnection(
        HOST, timeout=30, context=ssl.create_default_context())
    try:
        connection.request("GET", path, headers={"Authorization": bearer})
        response = connection.getresponse()
        if response.status in (401, 429) or response.status >= 500:
            raise ValueError
        data = response.read(2 * 1024 * 1024 + 1)
        if response.status != 200 or len(data) > 2 * 1024 * 1024 or not data.strip():
            return response.status, None
        return 200, json.loads(data)
    finally:
        connection.close()


# Each sandbox has a separate 600 s deadline. Five days require at most
# 15 GETs with 30 s socket timeouts. Exchange the key only once per check.
DAILY_CHUNK = 5


def fetch_daily(request_text):
    """Garmin's totals for the given days, reduced to the compared numbers."""
    options = json.loads(request_text)
    days = [date.fromisoformat(d).isoformat() for d in options["days"]]
    if not 0 < len(days) <= DAILY_CHUNK or len(set(days)) != len(days):
        raise ValueError
    bearer = "Bearer " + credential(options["token"])
    result = {}
    for day in days:
        entry = {}
        status, summary = status_get(SUMMARY + day, bearer)
        entry["summary status"] = status
        if isinstance(summary, dict):
            entry["summary"] = {key: summary.get(key) for key, _, _ in DAILY_FIELDS.values()}
            entry["summary keys"] = shape(summary)
        status, steps = status_get(f"{STEP_STATS}{day}/{day}", bearer)
        entry["steps status"] = status
        entry["steps keys"] = (shape(steps[0]) if isinstance(steps, list) and steps
                               and isinstance(steps[0], dict) else type(steps).__name__)
        if isinstance(steps, list) and steps and isinstance(steps[0], dict):
            entry["steps"] = {"totalSteps": steps[0].get("totalSteps"),
                              "totalDistanceMeters": steps[0].get("totalDistance")}
        status, chart = status_get(FLOOR_CHART + day, bearer)
        entry["floors status"] = status
        if isinstance(chart, dict) and isinstance(chart.get("floorValuesArray"), list):
            entry["floors"] = sum(row[2] for row in chart["floorValuesArray"]
                                  if isinstance(row, list) and len(row) > 2
                                  and isinstance(row[2], (int, float)))
        result[day] = entry
    return result


def shape(value):
    """Relevant key names with the kind of value they hold, never the value."""
    kinds = {}
    for name, item in value.items():
        if DAILY_KEYS.search(name) and not PRIVATE.search(name.replace("Date", "")):
            kinds[name] = (str(item).lower() if isinstance(item, bool)
                           else "number" if isinstance(item, (int, float))
                           else "empty" if item in (None, "", [], {}) else type(item).__name__)
    return kinds


def batch_days(root):
    """The days in a daily batch, read offline. Returned to the parent, never printed."""
    from .daily import verified_rows
    return list(verified_rows(root))


def compare_daily(root, garmin):
    """Compare only verified CSV values. Recheck after the network requests."""
    from .daily import verified_rows
    statuses = {}
    fields = {column: {"same": 0, "differs": 0, "missing in Garmin": 0,
                       "largest difference": 0, "Garmin/file ratio": None}
              for column in DAILY_FIELDS}
    source = verified_rows(root)
    if set(source) != set(garmin):
        raise ValueError
    shapes = {}
    for day, entry in garmin.items():
        for name in ("summary keys", "steps keys"):
            found_shape = entry.get(name)
            if isinstance(found_shape, dict):
                for key, kind in found_shape.items():
                    shapes.setdefault(f"{name[:-5]} {key}", Counter())[kind] += 1
            elif found_shape is not None:
                shapes.setdefault(f"{name[:-5]} answer", Counter())[found_shape] += 1
        for name in ("summary status", "steps status", "floors status"):
            statuses.setdefault(name, {}).setdefault(str(entry[name]), 0)
            statuses[name][str(entry[name])] += 1
        found = dict(entry.get("summary") or {})
        for key, value in (entry.get("steps") or {}).items():
            if found.get(key) is None:
                found[key] = value
        if found.get("floorsAscended") is None and entry.get("floors") is not None:
            found["floorsAscended"] = entry["floors"]
        for column, (key, scale, tolerance) in DAILY_FIELDS.items():
            state = fields[column]
            text = source[day][column]
            want = float(text) * scale
            value = found.get(key)
            if not isinstance(value, (int, float)):
                state["missing in Garmin"] += 1
                continue
            gap = abs(value - want)
            state["largest difference"] = round(max(state["largest difference"], gap), 3)
            state["same" if gap <= tolerance else "differs"] += 1
            if gap > tolerance and want:
                state["Garmin/file ratio"] = round(value / want, 3)
    statuses["keys"] = {k: dict(v) for k, v in sorted(shapes.items())}
    return statuses, fields


def daily_worker(mode):
    try:
        if mode == "daily-auth":
            raw = request("POST", TOKEN, "ApiKey " + credential(sys.stdin.read()))
            print(credential(raw.decode("ascii").strip()))
            return 0
        if mode == "daily":
            print(json.dumps(fetch_daily(sys.stdin.read())))
            return 0
        if not privacy.isolated():
            return 4
        options = json.load(sys.stdin)
        root = Path(options["batch"])
        privacy.checked_files(root, Path("/System/Volumes/Data").stat().st_dev)
        if mode == "daily-days":
            print(json.dumps(batch_days(root)))
            return 0
        statuses, fields = compare_daily(root, options["daily"])
        keys = statuses.pop("keys", {})
        print("Endpoints:", "; ".join(f"{k} " + ", ".join(f"{s}: {n}" for s, n in v.items())
                                      for k, v in statuses.items()))
        for name, kinds in keys.items():
            print("Key", name + ":", ", ".join(f"{k} {n}" for k, n in kinds.items()))
        for name, states in fields.items():
            print(f"{name}:", ", ".join(f"{k} {v}" for k, v in states.items()
                                        if v not in (0, None)))
        problems = any(s["differs"] or s["missing in Garmin"] for s in fields.values())
        return 1 if problems else 0
    except Exception:
        return 5


def check_daily(args):
    """Read the days offline, download Garmin's totals, compare offline."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return 2
    try:
        base = privacy.private_base()
        root = privacy.batch_path(args.batch, base / "source")
        if not privacy.private_entry(root, Path("/System/Volumes/Data").stat().st_dev):
            return 3
    except Exception:
        return 3
    listing = privacy.launch(root, json.dumps({"batch": str(root)}).encode(),
                             personal="daily-days")
    if listing.returncode or listing.stderr:
        return 5
    days = json.loads(listing.stdout)
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("Garmin Personal API key (hidden): ")
    try:
        # Keep the bearer token in private pipes and memory. Never pass it to
        # either offline worker or include it in the comparison result.
        auth = privacy.launch(privacy.PACKAGE, key.encode(), personal="daily-auth")
        del key
        if auth.returncode or auth.stderr:
            return 5
        daily = download_days(days, credential(auth.stdout.decode("ascii").strip()))
        del auth
    except (ValueError, KeyError, TypeError):
        return 5
    options = {"batch": str(root), "daily": daily}
    result = privacy.launch(root, json.dumps(options).encode(), personal="daily-compare")
    if result.stderr or result.returncode not in (0, 1, 3, 4, 5):
        return 5
    print(result.stdout.decode(), end="")
    return result.returncode


def download_days(days, token):
    """Accumulate complete chunks or fail without reporting partial matches."""
    if not days or len(set(days)) != len(days):
        raise ValueError
    results = {}
    for first in range(0, len(days), DAILY_CHUNK):
        chunk = days[first:first + DAILY_CHUNK]
        body = json.dumps({"token": token, "days": chunk}).encode()
        response = privacy.launch(privacy.PACKAGE, body, personal="daily")
        if response.returncode or response.stderr:
            raise ValueError
        values = json.loads(response.stdout)
        if not isinstance(values, dict) or set(values) != set(chunk):
            raise ValueError
        results.update(values)
    return results
