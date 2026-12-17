"""Samsung weigh-ins as FIT weight files, one per weigh-in, for manual import."""
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import islice
import json

from . import fit
from .batch import canonical, digest
from .inventory import key, merge
from .manual import Activity, READY, organize, verify
from .workouts import parse_time

WEIGHTS = "com.samsung.health.weight"
HEIGHTS = "com.samsung.health.height"
# Samsung column -> FIT weight_scale field, scale and plausible range.
# Samsung stores body water in kilograms. FIT wants it as a share of weight,
# so its range is a percentage.
FIELDS = {
    "weight": (0, 100, 20, 300),
    "body_fat": (1, 100, 2, 75),
    "total_body_water": (2, 100, 20, 80),
    "skeletal_muscle_mass": (5, 100, 5, 100),
    "basal_metabolic_rate": (7, 4, 500, 5000),
}
HEIGHT = 100, 250  # centimetres
BMI = 13, 10
# Columns this conversion reads. Duplicate columns must not disagree on them.
USED = {"datauuid", "start_time", "time_offset", "height", "unit", *FIELDS}


@dataclass
class Weighin:
    uid: str
    time: datetime  # local time of the weigh-in
    row: dict
    height: float | None  # centimetres, from this weigh-in or an earlier record
    values: dict  # FIT weight_scale field -> wire value


def read(path):
    """Return the table title, its rows keyed by short column name, and bad rows."""
    with path.open("rb") as stream:
        bom = stream.read(2)
    encoding = "utf-16" if bom in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    with path.open(encoding=encoding, newline="") as stream:
        title = stream.readline().split(",", 1)[0].strip().strip('"')
        if title not in (WEIGHTS, HEIGHTS):
            return None, [], 0
        stream.seek(0)
        reader = csv.reader(stream, strict=True)
        for names in islice(reader, 12):
            if "start_time" in {key(n) for n in names}:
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
            rows.append(merge(names, values))
        return title, rows, bad


def number(value):
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError
    return value


def fit_values(row, height):
    """Return FIT wire values for a weigh-in, or the reason to hold it."""
    weight = number(row["weight"])
    values = {}
    for name, (field, scale, low, high) in FIELDS.items():
        if not row.get(name):
            continue
        value = number(row[name])
        if name == "total_body_water":
            value = value / weight * 100
        if not low <= value <= high:
            return "implausible weight" if name == "weight" else "implausible body composition"
        values[field] = round(value * scale)
    muscle = row.get("skeletal_muscle_mass")
    if muscle and number(muscle) >= weight:
        return "implausible body composition"
    if height:
        field, scale = BMI
        values[field] = round(weight / (height / 100) ** 2 * scale)
    return values


def collect(paths, cutoff):
    """Read every weigh-in before the cutoff. Return them and the report counts."""
    held, excluded, tables = Counter(), Counter(), Counter()
    weights, heights = [], []
    for path in paths:
        if path.suffix.lower() != ".csv":
            continue
        try:
            title, rows, bad = read(path)
        except (ValueError, csv.Error, UnicodeError):
            continue
        if not title:
            continue
        tables[title] += 1
        if bad:
            held["malformed rows"] += bad
        for row, conflicts in rows:
            try:
                time = parse_time(row.get("start_time", ""), row.get("time_offset", ""))
            except (ValueError, OverflowError, OSError):
                time = None
            if title == WEIGHTS:
                weights.append((row, conflicts, time))
            elif time and row.get("height") and not conflicts & {"height", "start_time"}:
                heights.append((time.astimezone(UTC), row["height"]))
    for row, conflicts, time in weights:
        if time and row.get("height") and not conflicts & {"height", "start_time"}:
            heights.append((time.astimezone(UTC), row["height"]))
    known = []
    for instant, value in heights:
        try:
            value = number(value)
        except ValueError:
            continue
        if HEIGHT[0] <= value <= HEIGHT[1]:
            known.append((instant, value))
    known.sort()

    ids = Counter(row.get("datauuid") for row, _, _ in weights)
    found, heights_used = [], Counter()
    for row, conflicts, time in weights:
        if conflicts & USED:
            held["conflicting columns"] += 1
        elif not row.get("datauuid"):
            held["missing ID"] += 1
        elif ids[row["datauuid"]] > 1:
            held["duplicate ID"] += 1
        elif time is None:
            held["missing or invalid time"] += 1
        elif cutoff and time.date() >= cutoff:
            excluded["on or after cutoff"] += 1
        elif row.get("unit", "kg").lower() not in ("", "kg"):
            held["unrecognized weight unit"] += 1
        elif not row.get("weight"):
            held["missing weight"] += 1
        else:
            instant = time.astimezone(UTC)
            height, source = None, "none"
            try:
                if row.get("height"):
                    height, source = number(row["height"]), "same weigh-in"
                    if not HEIGHT[0] <= height <= HEIGHT[1]:
                        held["implausible height"] += 1
                        continue
                else:
                    earlier = [v for t, v in known if t <= instant]
                    if earlier:
                        height, source = earlier[-1], "earlier record"
                values = fit_values(row, height)
            except ValueError:
                held["invalid number"] += 1
                continue
            if isinstance(values, str):
                held[values] += 1
                continue
            heights_used[source] += 1
            found.append(Weighin(row["datauuid"], time, row, height, values))

    # Two weigh-ins in the same FIT second: keep one copy if they agree.
    seconds = defaultdict(list)
    for w in found:
        seconds[int(w.time.timestamp())].append(w)
    kept = []
    for group in seconds.values():
        if len({tuple(sorted(w.values.items())) for w in group}) > 1:
            held["different weigh-ins in one second"] += len(group)
            continue
        if len(group) > 1:
            excluded["repeated weigh-in"] += len(group) - 1
        kept.append(min(group, key=lambda w: w.uid))
    report = dict(tables=tables, weigh_ins=len(weights), held=held, excluded=excluded,
                  bmi_height=heights_used)
    return sorted(kept, key=lambda w: (w.time.timestamp(), w.uid)), report


def encode(w):
    stamp = int(w.time.timestamp()) - fit.EPOCH
    if stamp < 0x10000000:
        raise ValueError
    serial = int(digest(w.uid.encode())[:8], 16) or 1
    return fit.encode([(0, {0: 9, 1: 255, 2: 1, 3: serial, 4: stamp}),
                       (30, {253: stamp, **w.values})])


def compare(row, height, data):
    """Check the decoded FIT file against the Samsung row, value by value."""
    differences = []
    messages = fit.decode(data)
    if [n for n, _ in messages] != [0, 30] or messages[0][1][0] != 9:
        return dict(status="held", differences=["unexpected messages"])
    scale = messages[1][1]
    raw = row["start_time"]
    if raw.isdecimal():
        when = datetime.fromtimestamp(int(raw) / 1000, UTC)
    else:
        when = datetime.fromisoformat(raw)
    if not when.tzinfo:
        when = when.replace(tzinfo=UTC)
    if scale[253] != int(when.timestamp()) - fit.EPOCH or messages[0][1][4] != scale[253]:
        differences.append("time")
    weight = float(row["weight"])
    source = {"weight": weight}
    for name in ("body_fat", "skeletal_muscle_mass", "basal_metabolic_rate"):
        if row.get(name):
            source[name] = float(row[name])
    if row.get("total_body_water"):
        source["total_body_water"] = float(row["total_body_water"]) * 100 / weight
    if height:
        source["bmi"] = weight / (height * height) * 10_000
    wire = {"weight": (0, 100), "body_fat": (1, 100), "total_body_water": (2, 100),
            "skeletal_muscle_mass": (5, 100), "basal_metabolic_rate": (7, 4), "bmi": (13, 10)}
    result = {}
    for name, (field, factor) in wire.items():
        if (name in source) != (field in scale):
            differences.append(name)
        elif name in source:
            result[name] = scale[field] / factor
            if abs(result[name] - source[name]) > 0.5 / factor + 1e-9:
                differences.append(name)
    if set(scale) - {253, *(field for field, _ in wire.values())}:
        differences.append("unexpected fields")
    return dict(status="held" if differences else "matched", differences=differences,
                samsung={k: round(v, 3) for k, v in source.items()}, fit=result)


def pilot(ordered):
    """A full weigh-in, another weigh-in that day, and one with weight only."""
    days = Counter(a.start.date() for a in ordered)
    full = [a for a in ordered if {1, 2, 5, 7} <= a.fields]
    first = next((a for a in full if days[a.start.date()] > 1), full[0] if full else None)
    same_day = first and next((a for a in ordered if a is not first
                               and a.start.date() == first.start.date()), None)
    bare = next((a for a in ordered if 1 not in a.fields and a is not same_day), None)
    chosen = []
    for a in (first, bare, same_day, *ordered):
        if a and a not in chosen and len(chosen) < 3:
            chosen.append(a)
    return chosen


def stage(paths, cutoff, output):
    pending = output / ".preparing"
    pending.mkdir(mode=0o700)
    weighins, report = collect(paths, cutoff)
    held = report["held"]
    entries, items, audits = [], [], {}
    for w in weighins:
        uid = digest(w.uid.encode())
        try:
            data = encode(w)
            audit = compare(w.row, w.height, data)
        except (ValueError, KeyError, OverflowError):
            held["could not encode"] += 1
            continue
        audits[uid] = audit
        if audit["status"] != "matched":
            held["source comparison failed"] += 1
            continue
        with (pending / (uid + ".fit")).open("xb") as stream:
            stream.write(data)
        entries.append(dict(id=uid, file=uid + ".fit", sha256=digest(data),
                            format="FIT", status="validated"))
        items.append(Activity(uid, w.time, "weight", frozenset(w.values)))
    entries.sort(key=lambda entry: entry["id"])
    if entries:
        organize(output, entries, items, pilot, "weigh-ins")
    for entry in entries:
        audits[entry["id"]]["file"] = entry["file"]
    fields = Counter(name for a in audits.values() if a["status"] == "matched"
                     for name in a["fit"])
    report.update(held=+held, exported=len(entries), with_field=fields,
                  exclusive_cutoff=cutoff.isoformat(), import_status="unconfirmed",
                  garmin_duplicates="unchecked")
    with (output / "reconciliation.json").open("x", encoding="utf-8") as stream:
        json.dump(audits, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")
    with (output / "report.json").open("xb") as stream:
        stream.write(canonical(report))
    manifest = dict(version=2, batch=digest(canonical(entries)), records=entries)
    with (output / "manifest.json").open("xb") as stream:
        stream.write(canonical(manifest))
    if entries:
        verify(output, pending)
        pending.rename(output / READY)
    else:
        pending.rmdir()
    return bool(+held or not entries)
