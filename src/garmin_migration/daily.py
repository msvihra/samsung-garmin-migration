"""Samsung daily steps, distance, floors and calories as Garmin import CSV files.

Garmin Connect's Import Data page takes the "Activities" section of a Fitbit
data export. Garmin documents no layout. This one follows two third-party
Samsung converters (FromSamToGarm and samsung-health-to-garmin). The latter
warns that Garmin needs every column and may reject blank numbers, so no cell
is left empty:

- A day without steps or calories is left out. A calorie total of 0 makes
  Garmin derive negative resting calories.
- A day without floors gets 0.
- Activity minutes are 0. Garmin shows them as intensity minutes, and Samsung
  records no intensity.
"""
from collections import Counter, defaultdict
import csv
from datetime import UTC, date, datetime, timedelta
import io
from itertools import islice
import json
import re

from .batch import canonical, digest
from .inventory import key, merge

STEPS = "com.samsung.shealth.step_daily_trend"
FLOORS = "com.samsung.shealth.tracker.floors_day_summary"
CALORIES = "com.samsung.shealth.calories_burned.details"
TABLES = (STEPS, FLOORS, CALORIES)
# step_daily_trend keeps one row per source and day. -2 is Samsung's merged
# total across phone and watch, which is what the Samsung app shows.
MERGED = "-2"
DAY_MS = 86_400_000
# Plausible daily ranges.
LIMITS = {"steps": (0, 200_000), "distance": (0, 500_000), "floors": (0, 2_000),
          "calories": (500, 15_000)}
HEADER = ["Date", "Calories Burned", "Steps", "Distance", "Floors", "Minutes Sedentary",
          "Minutes Lightly Active", "Minutes Fairly Active", "Minutes Very Active",
          "Activity Calories"]
DAYS_PER_FILE = 100
# Columns this conversion reads. Duplicate columns must not disagree on them.
USED = {"day_time", "source_type", "count", "distance", "floor_count", "rest_calorie",
        "active_calorie"}


def encoding_of(path):
    with path.open("rb") as stream:
        bom = stream.read(2)
    return "utf-16" if bom in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"


def read(path):
    """Return the table title and its rows keyed by short column name."""
    encoding = encoding_of(path)
    with path.open(encoding=encoding, newline="") as stream:
        title = stream.readline().split(",", 1)[0].strip().strip('"')
        if title not in TABLES:
            return None, [], 0
        stream.seek(0)
        reader = csv.reader(stream, strict=True)
        for names in islice(reader, 12):
            if "day_time" in {key(n) for n in names}:
                break
        else:
            raise ValueError
        while names and not names[-1].strip():
            names.pop()
        rows, bad = [], 0
        for values in reader:
            if not any(v.strip() for v in values):
                continue
            if len(values) == len(names) + 1 and values[-1] == "":
                values.pop()
            if len(values) != len(names):
                bad += 1
                continue
            row, conflicts = merge(names, values)
            if conflicts & USED:
                bad += 1
                continue
            rows.append(row)
        return title, rows, bad


def number(value):
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError
    return value


def day_of(raw):
    """The local calendar day, as midnight UTC in milliseconds or as midnight text.

    Exports write "YYYY-MM-DD 00:00:00.000". Any other time of day is refused.
    """
    raw = raw.strip()
    if raw.isdecimal():
        stamp = int(raw)
        if stamp % DAY_MS:
            raise ValueError
        return datetime.fromtimestamp(stamp / 1000, UTC).date()
    moment = datetime.fromisoformat(raw)
    if moment.tzinfo or moment.time() != datetime.min.time():
        raise ValueError
    return moment.date()


def values_of(title, row):
    if title == STEPS:
        return {"steps": number(row["count"]), "distance": number(row["distance"])}
    if title == FLOORS:
        return {"floors": number(row["floor_count"])}
    rest, active = number(row["rest_calorie"]), number(row["active_calorie"])
    if rest < 0 or active < 0:
        raise ValueError
    return {"calories": rest + active, "active": active}


def collect(paths, cutoff):
    """Return {day: {metric: value}} before the cutoff and a count report."""
    found = defaultdict(lambda: defaultdict(list))
    held, report = Counter(), Counter()
    tables = Counter()
    for path in sorted(paths):
        if path.suffix.lower() != ".csv":
            continue
        try:
            title, rows, bad = read(path)
        except (ValueError, UnicodeError, csv.Error):
            continue
        if title is None:
            continue
        tables[title] += 1
        held["unreadable rows"] += bad
        for row in rows:
            if title == STEPS and row.get("source_type") != MERGED:
                continue
            try:
                day = day_of(row["day_time"])
                values = values_of(title, row)
            except (KeyError, ValueError, OverflowError):
                held[f"{title.rsplit('.', 1)[-1]}: missing or invalid value"] += 1
                continue
            if day >= cutoff:
                report["on or after cutoff"] += 1
                continue
            found[day][title].append(values)
    if any(count != 1 for count in tables.values()) or len(tables) != len(TABLES):
        raise ValueError("expected each daily table exactly once")
    days = {}
    for day, by_table in found.items():
        merged = {}
        for title, candidates in by_table.items():
            name = title.rsplit(".", 1)[-1]
            if any(c != candidates[0] for c in candidates):
                held[f"{name}: different values on one day"] += 1
                continue
            if len(candidates) > 1:
                report[f"{name}: repeated row"] += 1
            values = candidates[0]
            if any(not LIMITS[m][0] <= v <= LIMITS[m][1]
                   for m, v in values.items() if m in LIMITS):
                held[f"{name}: implausible value"] += 1
                continue
            merged.update(values)
        if merged:
            days[day] = merged
    report.update({f"days with {m}": sum(m in v for v in days.values())
                   for m in ("steps", "floors", "calories")})
    report["days"] = len(days)
    return days, report, +held


REQUIRED = {"steps", "distance", "calories", "active"}


def complete(days, report):
    """Leave out days without steps or calories, and set missing floors to 0."""
    kept = {}
    for day, values in days.items():
        missing = REQUIRED - set(values)
        if missing:
            report["left out: " + ("no steps" if "steps" in missing else "no calories")] += 1
            continue
        if "floors" not in values:
            report["floors set to 0"] += 1
            values = {**values, "floors": 0}
        kept[day] = values
    return kept


def row_of(day, values):
    """One CSV row. Distance in kilometres, activity minutes 0."""
    def whole(name):
        return str(round(values[name]))
    return [day.isoformat(), whole("calories"), whole("steps"),
            f"{values['distance'] / 1000:.2f}", whole("floors"), "0", "0", "0", "0",
            whole("active")]


def encode(days):
    text = io.StringIO()
    text.write("Activities\n")
    writer = csv.writer(text, quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writerow(HEADER)
    for day in sorted(days):
        writer.writerow(row_of(day, days[day]))
    return text.getvalue().encode("utf-8")


def compare(days, data, raw):
    """Read a written file back and check it against raw recomputed totals."""
    lines = data.decode("utf-8").split("\n")
    if lines[0] != "Activities" or lines[-1] != "":
        return ["layout"]
    rows = list(csv.reader(lines[1:-1]))
    if not rows or rows[0] != HEADER or len(rows) - 1 != len(days):
        return ["layout"]
    problems = []
    for expected, cells in zip(sorted(days), rows[1:], strict=True):
        if len(cells) != len(HEADER) or cells[0] != expected.isoformat():
            return ["layout"]
        entry = dict(zip(HEADER, cells))
        day = date.fromisoformat(entry["Date"])
        source = raw.get(day, {})
        checks = (("Steps", "steps", 1, 0.5), ("Distance", "distance", 1000, 5),
                  ("Floors", "floors", 1, 0.5), ("Calories Burned", "calories", 1, 0.5),
                  ("Activity Calories", "active", 1, 0.5))
        for column, name, scale, tolerance in checks:
            want = source.get(name, 0 if name == "floors" else None)
            if want is None or abs(number(entry[column]) * scale - want) > tolerance + 1e-8:
                problems.append(column)
        if any(entry[column] != "0" for column in HEADER[5:9]):
            problems.append("minutes")
    return problems


def recompute(paths, cutoff):
    """An independent read of the raw tables for the comparison."""
    raw = defaultdict(dict)
    for path in paths:
        if path.suffix.lower() != ".csv":
            continue
        with path.open(encoding=encoding_of(path), errors="strict", newline="") as stream:
            title = stream.readline().split(",", 1)[0].strip().strip('"')
            if title not in TABLES:
                continue
            reader = csv.reader(stream, strict=True)
            names = next((fields for fields in islice(reader, 11)
                          if any(key(field) == "day_time" for field in fields)), None)
            if not names:
                continue
            for values in reader:
                short = {}
                for name, value in zip(names, values):
                    if name is not None and value not in (None, ""):
                        short.setdefault(key(name), value.strip())
                if title == STEPS and short.get("source_type") != MERGED:
                    continue
                try:
                    text = short["day_time"]
                    if text.isdigit():
                        day = date(1970, 1, 1) + timedelta(days=int(text) // DAY_MS)
                    else:
                        day = date(int(text[:4]), int(text[5:7]), int(text[8:10]))
                    if day >= cutoff:
                        continue
                    if title == STEPS:
                        raw[day].update(steps=float(short["count"]),
                                        distance=float(short["distance"]))
                    elif title == FLOORS:
                        raw[day]["floors"] = float(short["floor_count"])
                    else:
                        active = float(short["active_calorie"])
                        raw[day].update(calories=float(short["rest_calorie"]) + active,
                                        active=active)
                except (KeyError, ValueError):
                    continue
    return raw


def test_days(days, count):
    """The oldest consecutive days with every metric, after each table's first day."""
    full = sorted(d for d, v in days.items() if {"steps", "distance", "floors", "calories"} <= set(v))
    if not full:
        return {}
    firsts = {min(d for d, v in days.items() if m in v) for m in ("steps", "floors", "calories")}
    for start in full:
        run = [start + timedelta(days=i) for i in range(count)]
        if all(d in days and d in full and d not in firsts for d in run):
            return {d: days[d] for d in run}
    return {}


def verified_rows(root, folder="ready-to-import"):
    """Read only the exact, ordered v1 CSV set recorded during preparation."""
    directory = root / folder
    raw = (root / "manifest.json").read_bytes()
    entries = json.loads(raw)["files"]
    if (not isinstance(entries, list) or not entries
            or raw != canonical(dict(version=1, kind="daily", files=entries))):
        raise ValueError
    expected = {f"daily-{i:03d}.csv" for i in range(1, len(entries) + 1)}
    if len(entries) == 1 and entries[0]["file"] == "daily-test.csv":
        expected = {"daily-test.csv"}
    actual = {p.name for p in directory.iterdir() if p.name != ".DS_Store"}
    if actual != expected:
        raise ValueError
    result = {}
    previous = ""
    for entry in entries:
        name, count = entry["file"], entry["days"]
        if (set(entry) != {"file", "days", "sha256"} or name not in expected
                or type(count) is not int or count < 1):
            raise ValueError
        expected.remove(name)
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError
        data = path.read_bytes()
        if digest(data) != entry["sha256"]:
            raise ValueError
        rows = list(csv.reader(io.StringIO(data.decode("utf-8")), strict=True))
        if len(rows) != count + 2 or rows[:2] != [["Activities"], HEADER]:
            raise ValueError
        for row in rows[2:]:
            if (len(row) != len(HEADER) or row[0] <= previous
                    or date.fromisoformat(row[0]).isoformat() != row[0]
                    or not re.fullmatch(r"[0-9]+[.][0-9]{2}", row[3])
                    or not all(re.fullmatch(r"[0-9]+", row[i]) for i in (1, 2, 4, 9))
                    or row[5:9] != ["0"] * 4 or int(row[9]) > int(row[1])):
                raise ValueError
            previous = row[0]
            result[previous] = dict(zip(HEADER, row))
    return result


def stage(paths, cutoff, output, test=0, per_file=DAYS_PER_FILE, *, local=False):
    days, report, held = collect(paths, cutoff)
    chosen = test_days(days, test) if test else complete(days, report)
    raw = recompute(paths, cutoff)
    pending = output / ".preparing"
    pending.mkdir(mode=0o700)
    ordered = sorted(chosen)
    entries, problems = [], Counter()
    for number_, first in enumerate(range(0, len(ordered), per_file), 1):
        part = {d: chosen[d] for d in ordered[first:first + per_file]}
        data = encode(part)
        name = "daily-test.csv" if test and len(ordered) <= per_file else f"daily-{number_:03d}.csv"
        with (pending / name).open("xb") as stream:
            stream.write(data)
        problems.update(compare(part, (pending / name).read_bytes(), raw))
        entries.append(dict(file=name, days=len(part), sha256=digest(data)))
    report = dict(report)
    report.update(held=held, exported_days=len(chosen), files=len(entries),
                  comparison_problems=+problems, exclusive_cutoff=cutoff.isoformat(),
                  test=bool(test), import_status="unconfirmed")
    with (output / "report.json").open("xb") as stream:
        stream.write(canonical(report))
    with (output / "manifest.json").open("xb") as stream:
        stream.write(canonical(dict(version=1, kind="daily", files=entries)))
    if not entries:
        pending.rmdir()
        return True
    if problems:
        return True
    verified_rows(output, ".preparing")
    pending.rename(output / "ready-to-import")
    if local:
        print(json.dumps({"days": len(chosen), "files": len(entries),
                          "held": sum(held.values()), "comparison problems": 0}))
    return bool(+held)
