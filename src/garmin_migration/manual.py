"""Prepare FIT-only folders for a user-managed Garmin Connect import."""
from dataclasses import dataclass
from datetime import datetime
import json
import re

from . import fit
from .privacy import FINDER
from .batch import canonical, digest

BATCH_SIZE = 100
PILOT_SIZE = 3
READY = "ready-to-import"


@dataclass(frozen=True)
class Activity:
    uid: str
    start: datetime
    sport: str
    fields: frozenset  # FIT record fields with at least one reading

    @property
    def gps(self):
        return 0 in self.fields

    @property
    def indoor(self):
        return not self.gps and self.sport in {
            "strength training", "cardio", "indoor cycling", "indoor rowing",
            "treadmill", "elliptical", "yoga", "pilates", "stretching",
        }


# One slot per line, best match first. Field 3 is heart rate and 4 is cadence.
PILOT = (
    (lambda a: a.gps and "running" in a.sport and 4 in a.fields,
     lambda a: a.gps and "running" in a.sport, lambda a: a.gps),
    (lambda a: a.indoor and 3 in a.fields, lambda a: a.indoor and a.fields),
    (lambda a: not a.fields,),
)


def pilot_for(ordered):
    """Cover a GPS run, an indoor workout with heart rate and a summary only."""
    pilot = []
    for choices in (*PILOT, *[(lambda a: True,)] * PILOT_SIZE):
        match = next((a for wanted in choices for a in ordered
                      if a not in pilot and wanted(a)), None)
        if match and len(pilot) < PILOT_SIZE:
            pilot.append(match)
    return pilot


def groups(activities, pick=pilot_for):
    """Select the pilot once, then partition the remaining timeline."""
    ordered = sorted(activities, key=lambda a: (a.start.timestamp(), a.uid))
    if not ordered:
        return
    pilot = pick(ordered)
    yield "000-pilot", sorted(pilot, key=lambda a: a.start.timestamp())
    remaining = [a for a in ordered if a not in pilot]
    for offset in range(0, len(remaining), BATCH_SIZE):
        chunk = remaining[offset:offset + BATCH_SIZE]
        months = [a.start.strftime("%Y-%m") for a in chunk]
        number = offset // BATCH_SIZE + 1
        yield f"{number:03}-{min(months)}-to-{max(months)}", chunk


def organize(output, entries, activities, pick=pilot_for, noun="activities"):
    pending = output / ".preparing"
    by_id = {entry["id"]: entry for entry in entries}
    lines = [
        "# Garmin import checklist", "",
        "Only select FIT files from one numbered folder at a time.",
        "Check the pilot in Garmin Connect before continuing.",
        f"Mark a folder complete only after confirming all {noun}.",
        "On partial success, record exceptions here and retry only confirmed failures.",
        "",
    ]
    for folder, items in groups(activities, pick):
        directory = pending / folder
        directory.mkdir(mode=0o700)
        lines.append(f"- [ ] {folder} ({len(items)} {noun})")
        for index, item in enumerate(items, 1):
            entry = by_id[item.uid]
            source = pending / entry["file"]
            sport = item.sport.title().replace(" ", "-")
            name = f"{index:03}_{item.start:%Y-%m-%d_%H%M%S}_{sport}.fit"
            source.rename(directory / name)
            entry["file"] = f"{folder}/{name}"
    with (output / "checklist.md").open("x", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")


def verify(output, directory):
    """Match the complete folder contents to the private v2 manifest."""
    raw = (output / "manifest.json").read_bytes()
    entries = json.loads(raw)["records"]
    expected = dict(version=2, batch=digest(canonical(entries)), records=entries)
    if not isinstance(entries, list) or not entries or raw != canonical(expected):
        raise ValueError
    seen = set()
    files = set()
    for entry in entries:
        uid = entry["id"]
        name = entry["file"]
        if (not re.fullmatch(r"[a-f0-9]{64}", uid) or uid in seen or name in files
                or not re.fullmatch(r"[0-9]{3,}-(?:pilot|[0-9-]+-to-[0-9-]+)/"
                                    r"[0-9_-]+[A-Za-z-]+\.fit", name)
                or entry != dict(id=uid, file=name, format="FIT",
                                 status="validated", sha256=entry["sha256"])):
            raise ValueError
        seen.add(uid)
        files.add(name)
    if not (directory / "000-pilot").is_dir():
        raise ValueError
    actual = set()
    for folder in directory.iterdir():
        if folder.name == FINDER:
            continue
        if not folder.is_dir():
            raise ValueError
        paths = [p for p in folder.iterdir() if p.name != FINDER]
        limit = PILOT_SIZE if folder.name == "000-pilot" else BATCH_SIZE
        if not 1 <= len(paths) <= limit:
            raise ValueError
        for path in paths:
            actual.add(str(path.relative_to(directory)))
    if actual != files:
        raise ValueError
    for entry in entries:
        data = (directory / entry["file"]).read_bytes()
        if digest(data) != entry["sha256"]:
            raise ValueError
        fit.decode(data)
