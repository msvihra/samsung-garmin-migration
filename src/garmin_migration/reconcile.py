"""Audit decoded FIT data against Samsung values before publishing any file.

Keep the reference mappings and unit conversions separate from the encoder.
Only the header-normalized CSV row and the checked JSON file index are inputs.
"""
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
import json
from itertools import accumulate
from math import isclose, isfinite
from pathlib import Path
import re
from struct import error as StructError
from zoneinfo import ZoneInfo

from . import fit

ORIGIN = datetime(1989, 12, 31, tzinfo=UTC)
# Garmin rejected imports of 15,659 records and accepted 14,699.
GARMIN_RECORDS = 14_700
# Reference limits, kept separate from the encoder like the tables below.
EDGE = 10
NEAR = 5
TIMER_EXCESS = 1000
END_EXCESS = 300_000
# Separate reference table for detecting wrong source and encoder mappings.
SAMSUNG = {
    "0": "other", "14001": "swimming",
    "1001": "walking", "1002": "running", "11007": "cycling",
    "13001": "hiking", "13004": "mtb", "15002": "strength training",
    "15003": "indoor cycling", "15004": "indoor rowing", "15005": "treadmill",
    "15006": "elliptical", "9001": "pilates", "9002": "yoga", "10001": "stretching",
    "6002": "tennis", "11001": "inline skating", "14007": "kayaking",
    "16001": "cross country skiing", "16002": "alpine skiing", "16008": "alpine skiing",
    "16004": "ice skating", "16007": "snowboarding",
    "biking": "cycling", "mountain biking": "mtb", "weight machine": "strength training",
    "exercise bike": "indoor cycling", "stationary biking": "indoor cycling",
    "rowing machine": "indoor rowing", "elliptical trainer": "elliptical",
    "cross-country skiing": "cross country skiing",
}
FIT_SPORT = {
    (0, 0): "other", (5, 0): "swimming",
    (1, 0): "running", (1, 4): "track running", (2, 0): "cycling",
    (2, 6): "indoor cycling", (2, 8): "mtb", (1, 1): "treadmill",
    (4, 14): "indoor rowing", (4, 15): "elliptical", (4, 44): "pilates",
    (8, 0): "tennis", (10, 19): "stretching", (10, 20): "strength training",
    (10, 26): "cardio", (10, 43): "yoga", (11, 0): "walking",
    (12, 0): "cross country skiing", (13, 0): "alpine skiing",
    (14, 0): "snowboarding", (17, 0): "hiking", (30, 0): "inline skating",
    (33, 0): "ice skating", (41, 0): "kayaking",
}

# FIT record field, value of one wire unit, zero point in source units.
SENSORS = {
    "latitude": (0, 180 / 2**31, 0),
    "longitude": (1, 180 / 2**31, 0),
    "altitude": (2, 0.2, -500),
    "heart_rate": (3, 1, 0),
    "cadence": (4, 1, 0),
    "distance": (5, 0.01, 0),
    "speed": (6, 0.001, 0),
}
# Largest wire value for each reading.
LARGEST = {"altitude": 65534, "heart_rate": 254, "cadence": 254,
           "distance": 2**32 - 2, "speed": 65534}
# One FIT cadence unit is two Samsung steps for these sports.
ON_FOOT = {"walking", "running", "track running", "hiking", "treadmill"}
# Samsung column, session field, lap field, wire resolution.
TOTALS = {
    "distance_m": ("distance", 9, 9, 0.01),
    "calories_kcal": ("calorie", 11, 11, 1),
    "average_hr_bpm": ("mean_heart_rate", 16, 15, 1),
    "max_hr_bpm": ("max_heart_rate", 17, 16, 1),
}


def instant(raw):
    """Resolve the source instant independently. Text without a zone is UTC."""
    if re.fullmatch(r"[0-9]{13}", raw):
        return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(raw))
    value = datetime.fromisoformat(raw)
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def local_offset(row, end):
    """Return the source UTC offset in seconds, or None if the fallback applies."""
    embedded = row.get("end_time") or row["start_time"]
    if not embedded.isdigit():
        value = datetime.fromisoformat(embedded)
        if value.tzinfo:
            return value.utcoffset().total_seconds()
    zone = (row.get("end_time") and row.get("end_time_offset")
            or row.get("time_offset") or row.get("time_zone"))
    if not zone:
        return None
    clock = re.fullmatch(r"(?:UTC|GMT)?([+-])(\d\d):?(\d\d)", zone)
    if clock:
        seconds = int(clock[2]) * 3600 + int(clock[3]) * 60
        return -seconds if clock[1] == "-" else seconds
    if re.fullmatch(r"[+-]?\d+", zone):
        return int(zone) / 1000
    return end.astimezone(ZoneInfo(zone)).utcoffset().total_seconds()


def number(value):
    result = float(value)
    if isinstance(value, bool) or not isfinite(result):
        raise ValueError
    return result


def matches(source, decoded, resolution):
    if source is None or decoded is None:
        return source is decoded
    return isclose(source, decoded, rel_tol=0, abs_tol=resolution / 2 + 1e-10)


def unique_object(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError
    return obj


def resolution(name, sport):
    return 2 if name == "cadence" and sport in ON_FOOT else SENSORS[name][1]


def usable(point, sport, omitted):
    """Return the readings FIT can hold, in Samsung units."""
    fields = {k: float(point[k]) for k in SENSORS if k in point}
    if any(isinstance(point[k], bool) for k in fields):
        raise ValueError
    position = [fields.pop(k, None) for k in ("latitude", "longitude")]
    kept = {}
    for name, value in fields.items():
        units = (value - SENSORS[name][2]) / resolution(name, sport)
        if not isfinite(units) or round(units) not in range(LARGEST[name] + 1):
            omitted["impossible_values"] += 1
        elif name == "heart_rate" and round(units) == 0:
            omitted["zero_heart_rate"] += 1
        else:
            kept[name] = value
    if position != [None, None]:
        if None not in position and abs(position[0]) <= 90 and abs(position[1]) < 180:
            kept["latitude"], kept["longitude"] = position
        else:
            omitted["impossible_values"] += 1
    return kept


def near_total(metres, total):
    difference, cm = abs(round(metres * 100) - round(total * 100)), round(total * 100)
    return difference <= 2000 or 100 * difference <= 5 * cm


def running_distance(rows, total, omitted):
    """Samsung often stores each step. Rebuild the running total it implies."""
    series = [values["distance"] for _, values in rows if "distance" in values]
    if total is None or not series:
        return
    cm = [round(value * 100) for value in series]
    if cm == sorted(cm) and near_total(series[-1], total):
        return
    if near_total(sum(series), total):
        omitted["added_up_distance_steps"] += len(series)
        running = accumulate(series)
        for _, values in rows:
            if "distance" in values:
                values["distance"] = next(running)


def check_distance(points, total, omitted):
    """Check the series independently at FIT centimetre resolution."""
    series = [round(points[t]["distance"] * 100) for t in sorted(points)
              if "distance" in points[t]]
    if not series:
        return "absent"
    if series == sorted(series):
        if total is None:
            return "unverified_missing_total"
        if near_total(series[-1] / 100, total):
            return "verified"
    omitted["unreliable_distance_values"] = len(series)
    for values in points.values():
        values.pop("distance", None)
    return "discarded"


def nearest_gps(points, times, omitted):
    """Enumerate possible donors for each GPS gap using original sample times."""
    claims = []
    for target, position in points.items():
        if "latitude" not in position:
            continue
        for stamp in range(target - NEAR, target + NEAR + 1):
            donor = points.get(stamp)
            if not donor or "latitude" in donor:
                continue
            for name in donor:
                if name in position:
                    continue
                gap = abs(times[target, "latitude"] - times[stamp, name])
                if gap <= timedelta(seconds=NEAR):
                    claims.append((gap, stamp, target, name))
    for _, stamp, target, name in sorted(claims):
        if name in points[target] or name not in points[stamp]:
            continue
        left, right = sorted((stamp, target))
        if any(name in points.get(t, {}) for t in range(left + 1, right)):
            continue
        points[target][name] = points[stamp].pop(name)
        omitted["moved_to_gps_point"] += 1


def source_points(row, files, sport, first, last):
    """Read the referenced JSON again. Match by UTC second, never by row order.

    Return the expected points and a count of everything left out or moved.
    """
    candidates = defaultdict(list)
    margin = timedelta(seconds=EDGE)
    omitted = Counter(dict.fromkeys((
        "unsupported_rows", "outside_workout", "same_second_values", "impossible_values",
        "zero_heart_rate", "unreliable_distance_values", "added_up_distance_steps",
        "moved_to_gps_point"), 0))
    total = number(row["distance"]) if row.get("distance") else None
    tail = []
    kept = 0
    for column in ("location_data", "live_data"):
        if not row.get(column):
            continue
        path, = files[Path(row[column]).name]
        if path.stat().st_size > 32 * 1024 * 1024:
            raise ValueError
        data = json.loads(path.read_bytes(), object_pairs_hook=unique_object)
        if isinstance(data, dict):
            data = data.get("data", [data])
        if not isinstance(data, list) or not data:
            raise ValueError
        rows = []
        for item in data:
            if not isinstance(item, dict):
                raise ValueError
            point = unique_object([(k.strip().lower().rsplit(".", 1)[-1], v)
                                   for k, v in item.items() if v is not None])
            if not SENSORS.keys() & point.keys():
                omitted["unsupported_rows"] += 1
                continue
            fields = usable(point, sport, omitted)
            if not fields:
                continue
            time = instant(str(point.get("start_time", point.get("timestamp"))))
            if first <= time <= last:
                rows.append((time, fields))
                continue
            if time < first - margin:
                raise ValueError
            omitted["outside_workout"] += 1
            tail.append(time > last + margin)
        rows.sort(key=lambda item: item[0])
        kept += len(rows)
        running_distance(rows, total, omitted)
        for time, fields in rows:
            stamp = (time - ORIGIN) // timedelta(seconds=1)
            for name, value in fields.items():
                candidates[stamp, name].append(((column != "location_data", time), value))
    # A long tail after the end is cut only if 95% of the samples are inside.
    if any(tail) and len(tail) * 20 > kept + len(tail):
        raise ValueError
    points = defaultdict(dict)
    times = {}
    for (stamp, name), values in candidates.items():
        rank, value = min(values, key=lambda item: item[0])
        times[stamp, name] = rank[1]
        points[stamp][name] = value
        omitted["same_second_values"] += len(values) - 1
    status = check_distance(points, total, omitted)
    nearest_gps(points, times, omitted)
    points = {stamp: values for stamp, values in points.items() if values}
    if len(points) > GARMIN_RECORDS:
        points = spaced(points, omitted)
    # Without samples the file holds bare start and end records.
    if not points:
        points = {(t - ORIGIN) // timedelta(seconds=1): {} for t in (first, last)}
    return points, dict(omitted), status


def spaced(points, omitted):
    """Readings a growing number of seconds apart, ending with the last one."""
    order = sorted(points)
    for gap in range(2, len(order) + 1):
        keep, last = [], None
        for stamp in order:
            if last is None or stamp - last >= gap:
                keep.append(stamp)
                last = stamp
        if keep[-1] != order[-1]:
            keep.append(order[-1])
        if len(keep) <= GARMIN_RECORDS:
            omitted["thinned_records"] = len(order) - len(keep)
            omitted["thinned_seconds"] = gap
            return {stamp: points[stamp] for stamp in keep}
    raise ValueError


def compare_records(records, points, sport, source, decoded, errors):
    expected_counts = Counter(k for values in points.values() for k in values)
    observed_counts = Counter()
    previous = None
    for _, record in records:
        stamp = record[253]
        if previous is not None and stamp <= previous:
            errors.add("sample order")
        previous = stamp
        expected = points.pop(stamp, None)
        if expected is None:
            errors.add("sample timestamps")
            expected = {}
        for name, (field, step, zero) in SENSORS.items():
            step = resolution(name, sport)
            value = None
            if field in record:
                observed_counts[name] += 1
                value = record[field] * step + zero
            if not matches(expected.get(name), value, step):
                errors.add("sample " + name)
    if points:
        errors.add("missing sample timestamps")
    for summary, counts in ((source, expected_counts), (decoded, observed_counts)):
        summary["samples"] = {name: counts[name] for name in SENSORS}
        summary["gps_points"] = counts["latitude"]


def compare(row, files, data, source, decoded, errors):
    messages = fit.decode(data)
    kinds = [kind for kind, _ in messages]
    if (kinds[:2] != [0, 21] or kinds[-4:] != [21, 19, 18, 34]
            or set(kinds[2:-4]) != {20}):
        raise ValueError
    file_id, begin = messages[0][1], messages[1][1]
    stop, lap, session, activity = [values for _, values in messages[-4:]]
    raw = row["exercise_type"].lower().replace("_", " ")
    sport = SAMSUNG.get(raw, raw)
    actual = FIT_SPORT.get((session[5], session[6]))
    if actual != sport or lap[25] != session[5]:
        errors.add("sport")
    start = instant(row["start_time"])
    duration = int(row["duration"])
    end = (instant(row["end_time"])
           if row.get("end_time") else start + timedelta(milliseconds=duration))
    missing = duration - round((end - start) / timedelta(milliseconds=1))
    if TIMER_EXCESS < missing <= END_EXCESS:
        end += timedelta(milliseconds=missing)
        source["end_moved_later_ms"] = missing
    start_s = (start - ORIGIN) // timedelta(seconds=1)
    end_s = (end - ORIGIN) // timedelta(seconds=1)
    elapsed = round((end - start) / timedelta(milliseconds=1))
    source.update(sport=sport, start_utc=start.isoformat(), end_utc=end.isoformat(),
                  timer_ms=duration, elapsed_ms=elapsed)
    decoded.update(sport=actual, timer_ms=session[8], elapsed_ms=session[7],
                   start_utc=(ORIGIN + timedelta(seconds=session[2])).isoformat(),
                   end_utc=(ORIGIN + timedelta(seconds=session[253])).isoformat())
    if {file_id[4], begin[253], lap[2], session[2]} != {start_s}:
        errors.add("start time")
    if {stop[253], lap[253], session[253], activity[253]} != {end_s}:
        errors.add("end time")
    timer = elapsed if elapsed < duration <= elapsed + TIMER_EXCESS else duration
    if {activity[0], lap[8], session[8]} != {timer}:
        errors.add("active duration")
    if {lap[7], session[7]} != {elapsed}:
        errors.add("elapsed duration")
    offset = activity[5] - activity[253]
    decoded["utc_offset_minutes"] = offset / 60
    expected = local_offset(row, end)
    if abs(offset) > 14 * 3600 or expected not in (None, offset):
        errors.add("local time")
    for column, units in (("distance_unit", {"m", "meter", "meters", "metre", "metres"}),
                          ("duration_unit", {"ms", "millisecond", "milliseconds"}),
                          ("calorie_unit", {"kcal", "kilocalorie", "kilocalories"})):
        if row.get(column) and row[column].lower() not in units:
            errors.add(column)
    for metric, (column, field, lap_field, step) in TOTALS.items():
        expected = number(row[column]) if row.get(column) else None
        if metric.endswith("_hr_bpm") and expected is not None and round(expected) == 0:
            expected = None
        source[metric] = expected
        decoded[metric] = session[field] * step if field in session else None
        lap_value = lap[lap_field] * step if lap_field in lap else None
        if not matches(expected, decoded[metric], step) or lap_value != decoded[metric]:
            errors.add(metric)
    points, source["omitted"], source["sampled_distance_status"] = source_points(
        row, files, sport, start, end)
    compare_records(messages[2:-4], points, sport, source, decoded, errors)


def reconcile(row, files, data):
    source, decoded, errors = {}, {}, set()
    try:
        compare(row, files, data, source, decoded, errors)
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError, StructError):
        errors.add("incomplete or invalid comparison")
    return dict(status="held" if errors else "matched", differences=sorted(errors),
                samsung=source, fit=decoded)
