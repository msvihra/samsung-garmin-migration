"""Read Samsung-style tables by header and link only indexed JSON files."""
import csv
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path

from . import fit
from .workouts import LABELS, SPORTS, flag_conflicts, workout


def key(name):
    return name.strip().lower().split(".")[-1]


# Other Samsung tables, such as routes and goals, also have exercise columns.
WORKOUTS = "com.samsung.shealth.exercise"
# Workout fields that conversion reads. Columns must not disagree on these.
USED = {"datauuid", "exercise_id", "exercise_type", "start_time", "end_time", "time_offset",
        "end_time_offset", "time_zone", "duration", "distance", "calorie",
        "mean_heart_rate", "max_heart_rate", "location_data", "live_data",
        "distance_unit", "duration_unit", "calorie_unit"}


def same(a, b):
    try:
        return a == b or float(a) == float(b)
    except ValueError:
        return False


def merge(header, values):
    """Combine columns with one short name. Return the row and any conflicts.

    Documented com.samsung.health columns win and the others fill empty values.
    """
    row = {}
    conflicts = set()
    cells = zip(header, map(str.strip, values))
    for name, value in sorted(cells, key=lambda cell: not cell[0].strip().lower()
                              .startswith("com.samsung.health.")):
        short = key(name)
        if not row.get(short):
            row[short] = value
        elif value and not same(row[short], value):
            conflicts.add(short)
    return row, conflicts


def category(fields):
    if fields & {"segment_index", "lap_index", "lap_number", "sample_time",
                 "split_index", "segment_type"}:
        return "auxiliary exercise"
    if "exercise_type" in fields and fields & {"start_time", "duration", "end_time"}:
        return "workouts"
    if fields & {"weight", "body_fat", "body_fat_percentage", "bmi"}:
        return "body measurements"
    if (fields & {"day_time", "day", "date", "date_time"} and
            fields & {"count", "step_count", "steps", "floors", "calorie",
                      "active_time", "distance", "calories"}):
        return "daily summaries"
    if fields & {"exercise_id", "exercise_uuid", "exercise_type"}:
        return "auxiliary exercise"
    for metric in ("sleep_stage", "sleep_score", "sleep_duration", "heart_rate", "hrv", "stress",
                   "spo2", "muscle_mass", "body_water"):
        if metric in fields:
            return "archive " + metric
    return None


def table(stream):
    prefix = list(islice(stream, 12))
    for index, line in enumerate(prefix):
        for delimiter in (",", ";", "\t"):
            header = next(csv.reader([line], delimiter=delimiter), [])
            names = [key(n) for n in header]
            kind = category(set(names))
            if kind and len(names) >= 2:
                while names and not names[-1]:
                    names.pop()
                if "" in names:
                    raise ValueError
                title = prefix[0].split(",")[0].strip().strip('"')
                if (kind == "workouts" and index and title != WORKOUTS
                        and title.startswith("com.samsung.")):
                    kind = "auxiliary exercise"
                stream.seek(0)
                for _ in range(index + 1):
                    next(stream)
                return kind, header[:len(names)], csv.reader(stream, delimiter=delimiter, strict=True)
    raise ValueError


@dataclass
class Inventory:
    counts: Counter = field(default_factory=Counter)
    sports: Counter = field(default_factory=Counter)
    issues: Counter = field(default_factory=Counter)
    periods: Counter = field(default_factory=Counter)
    workouts: list = field(default_factory=list)
    source_rows: list = field(default_factory=list, repr=False)
    links: dict = field(default_factory=lambda: defaultdict(list))

    def add(self, kind, row, fallback, conflicts=frozenset()):
        self.counts[kind] += 1
        if kind == "daily summaries":
            if not any(row.get(k) for k in ("day_time", "date_time", "date", "day")):
                self.issues["missing summary date"] += 1
        if kind == "body measurements":
            if row.get("weight") and row.get("unit", "").lower() not in ("", "kg", "lb"):
                self.issues["unrecognized weight unit"] += 1
            if not row.get("weight"):
                self.issues["missing weight"] += 1
        if kind != "workouts":
            return
        w = workout(row, fallback)
        if conflicts & USED:
            w.flags.add("conflicting columns")
        self.workouts.append(w)
        self.source_rows.append(row)
        self.sports[w.sport] += 1
        for column, label in (("location_data", "GPS"), ("live_data", "sensor")):
            reference = row.get(column)
            if reference:
                # A CSV value is only a lookup key, never a path to open.
                self.links[Path(reference).name].append(label)
            elif label != "sensor" or not row.get("mean_heart_rate"):
                w.flags.add("missing " + label + " reference")

    def read_csv(self, path, fallback):
        with path.open("rb") as stream:
            bom = stream.read(2)
        encoding = "utf-16" if bom in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        try:
            with path.open(encoding=encoding, newline="") as stream:
                kind, names, rows = table(stream)
                for values in rows:
                    if not values:
                        continue
                    if len(values) == len(names) + 1 and values[-1] == "":
                        values.pop()
                    if len(names) != len(values):
                        self.issues["malformed rows"] += 1
                        continue
                    row, conflicts = merge(names, values)
                    self.add(kind, row, fallback, conflicts)
        except (ValueError, csv.Error):
            self.issues["unrecognized or incomplete tables"] += 1

    def inspect_links(self, files):
        for name, labels in self.links.items():
            paths = files.pop(name, [])
            if len(paths) != 1:
                self.issues["missing or ambiguous JSON links"] += len(labels)
                continue
            path = paths[0]
            if path.stat().st_size > 32 * 1024 * 1024:
                self.issues["oversize JSON files"] += 1
                continue
            try:
                payload = json.loads(path.read_bytes())
                if isinstance(payload, dict):
                    payload = payload.get("data", [payload])
                if not isinstance(payload, list) or not payload:
                    raise ValueError
                fields = set()
                points = 0
                for sample in payload:
                    if not isinstance(sample, dict):
                        continue
                    present = {key(k) for k, v in sample.items() if v is not None}
                    fields.update(present)
                    if {"latitude", "longitude"} <= present:
                        points += 1
                if not fields:
                    raise ValueError
            except (ValueError, RecursionError):
                self.issues["invalid JSON files"] += 1
                continue
            for label in set(labels):
                self.counts[label + " files"] += 1
                if label == "GPS" and not points:
                    self.issues["route missing coordinates"] += 1
                if label == "sensor" and "heart_rate" not in fields:
                    self.issues["sensor missing heart rate"] += 1
                sample_count = points if label == "GPS" else len(payload)
                if sample_count < 2:
                    self.issues["sparse " + label + " files"] += 1
        if files:
            self.issues["unmatched JSON files"] += sum(map(len, files.values()))

    def report(self, cutoff):
        lines = ["Samsung Health inventory", "Cutoff: " + (str(cutoff) if cutoff else "unset")]
        for label, totals in (("Records and linked files", self.counts),
                              ("Sports", self.sports), ("Workout dates", self.periods),
                              ("Review flags (may overlap)", self.issues)):
            lines.append(label)
            lines.extend(f"  {k}: {v}" for k, v in sorted(totals.items()))
            if not totals:
                lines.append("  none")
        mappings = Counter()
        for row, w in zip(self.source_rows, self.workouts, strict=True):
            raw = row.get("exercise_type", "").lower().replace("_", " ")
            # Avoid displaying arbitrary source text or identifiers.
            if raw not in LABELS and raw not in SPORTS:
                if not (raw.isascii() and raw.isdecimal() and len(raw) <= 6):
                    raw = "unrecognized label" if raw else "missing"
            target = "hold for review"
            if w.sport in fit.SPORTS:
                sport, sub = fit.SPORTS[w.sport]
                target = f"{w.sport} (FIT {sport}/{sub})"
            mappings[f"{raw} -> {target}"] += 1
        lines.append("Samsung -> FIT mappings (before other eligibility checks)")
        lines.extend(f"  {k}: {v}" for k, v in sorted(mappings.items()))
        lines.extend(["Garmin duplicates: unchecked", "Dry run only. No files or uploads."])
        return "\n".join(lines)


def inventory(paths, cutoff=None, fallback=None):
    result = Inventory()
    files = defaultdict(list)
    for path in paths:
        if path.suffix.lower() == ".csv":
            result.read_csv(path, fallback)
        elif path.suffix.lower() == ".json":
            files[path.name].append(path)
        else:
            result.issues["other files"] += 1
    result.inspect_links(files)
    flag_conflicts(result.workouts)
    for w in result.workouts:
        result.periods[w.period(cutoff)] += 1
        result.issues.update(w.flags)
    if not result.workouts:
        result.issues["no exercise rows detected"] += 1
    return result
