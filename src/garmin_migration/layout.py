"""Describe table and sample structure without values, dates or file names.

The user may choose to share this report. Print a name only if it looks like a
Samsung identifier. Tables outside the migration scope are counted, not named.
"""
import csv
import json
import re
from collections import Counter, defaultdict
from itertools import islice
from pathlib import Path

NAME = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){0,7}", re.I)
TABLE = re.compile(r"com\.(?:samsung|sec)(?:\.[a-z][a-z0-9_]*){1,6}")
SCOPE = re.compile(r"\.(?:exercise|weight|step_daily_trend|pedometer_day_summary|"
                   r"floors_climbed|calories_burned|activity\.day_summary)(?:\.|$)")
# A real header has at least one of these. Otherwise it could be a data row.
COMMON = {"datauuid", "deviceuuid", "pkg_name", "create_time", "update_time",
          "start_time", "day_time"}
LINKS = ("location_data", "live_data")


def safe(name):
    """Withhold names with several digits. They could be dates or identifiers."""
    name = name.strip()
    if len(name) > 80 or not NAME.fullmatch(name) or sum(map(str.isdigit, name)) > 2:
        return "(name withheld)"
    return name


def last(name):
    return name.strip().lower().split(".")[-1]


def open_table(path):
    with path.open("rb") as stream:
        bom = stream.read(2)
    encoding = "utf-16" if bom in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return path.open(encoding=encoding, newline="")


def describe_table(path, links):
    """Return report lines, or None for a table outside the migration scope."""
    with open_table(path) as stream:
        rows = csv.reader(stream)
        title = next(rows, [""])[0].strip()
        if not TABLE.fullmatch(title) or not SCOPE.search(title):
            return None
        header = next(rows, [])
        if not COMMON & {last(name) for name in header}:
            return [f"Table {title}", "  header not recognized"]
        while header and not header[-1].strip():
            header.pop()
        filled = Counter()
        widths = Counter()
        # The inventory merges these and holds workouts where they disagree.
        short = Counter(last(name) for name in header)
        repeated = sum(count for count in short.values() if count > 1)
        if repeated:
            widths["columns sharing a short name"] = repeated
        for values in rows:
            if not values:
                continue
            extra = len(values) - len(header)
            widths["rows" if extra == 0 or (extra == 1 and not values[-1])
                   else "rows with another column count"] += 1
            for index, value in enumerate(values[:len(header)]):
                if value.strip():
                    filled[index] += 1
                    if title.endswith(".exercise") and last(header[index]) in LINKS:
                        links[last(header[index])].append(Path(value.strip()).name)
    lines = [f"Table {title}"]
    lines.extend(f"  {label}: {count}" for label, count in sorted(widths.items()))
    lines.extend(f"    {safe(name)}: {filled[index]}" for index, name in enumerate(header))
    return lines


def describe_samples(kind, names, files):
    totals = Counter()
    fields = Counter()
    for name in names:
        paths = files.get(name, [])
        if len(paths) != 1:
            totals["references without exactly one file"] += 1
            continue
        try:
            data = json.loads(paths[0].read_bytes())
        except (ValueError, RecursionError):
            totals["unreadable files"] += 1
            continue
        if isinstance(data, dict):
            totals["files holding an object"] += 1
            data = data.get("data", [data])
        else:
            totals["files holding a list"] += 1
        for sample in data if isinstance(data, list) else []:
            if isinstance(sample, dict):
                totals["samples"] += 1
                fields.update(safe(str(k)) for k, v in sample.items() if v is not None)
    lines = [f"Samples {kind}"]
    lines.extend(f"  {label}: {count}" for label, count in sorted(totals.items()))
    lines.extend(f"    {name}: {count}" for name, count in sorted(fields.items()))
    return lines


def report(paths):
    files = defaultdict(list)
    links = defaultdict(list)
    sections = []
    other = Counter()
    for path in paths:
        if path.suffix.lower() == ".json":
            files[path.name].append(path)
        elif path.suffix.lower() == ".csv":
            try:
                lines = describe_table(path, links)
            except (ValueError, csv.Error):
                other["unreadable tables"] += 1
                continue
            if lines:
                sections.append(lines)
            else:
                other["tables outside the migration scope"] += 1
    sections.sort(key=lambda lines: lines[0])
    sections.extend(describe_samples(kind, links[kind], files) for kind in LINKS)
    lines = ["Samsung export layout", "Counts are non-empty values. No values, dates or file names."]
    lines.extend(line for section in sections for line in section)
    lines.extend(f"Other {label}: {count}" for label, count in sorted(other.items()))
    return "\n".join(lines)
