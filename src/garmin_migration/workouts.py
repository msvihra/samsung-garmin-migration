"""Classify workout times and duplicate candidates without removing rows."""
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


# Legacy Samsung codes and explicit aliases for named export types.
# Samsung uses 0 for custom or unspecified workouts. Unlisted values stay
# under review.
SPORTS = {
    "0": "other", "14001": "swimming",
    "1001": "walking", "1002": "running", "6002": "tennis",
    "9001": "pilates", "9002": "yoga", "10001": "stretching",
    "11001": "inline skating", "11007": "cycling", "13001": "hiking",
    "13004": "mtb", "14007": "kayaking", "15002": "strength training",
    "15003": "indoor cycling", "15004": "indoor rowing", "15005": "treadmill",
    "15006": "elliptical", "16001": "cross country skiing",
    "16002": "alpine skiing", "16004": "ice skating", "16007": "snowboarding",
    "16008": "alpine skiing",
    "biking": "cycling", "mountain biking": "mtb",
    "weight machine": "strength training", "stationary biking": "indoor cycling",
    "exercise bike": "indoor cycling", "rowing machine": "indoor rowing",
    "elliptical trainer": "elliptical", "cross-country skiing": "cross country skiing",
}
LABELS = {*SPORTS.values(), "cardio", "track running"}


# Active time cannot exceed elapsed time. Samsung sometimes stores the end too
# early, so use start plus active time if the gap is within these limits. A gap
# of a second is rounding and a larger one is left for review.
ROUNDING, LATE_END = timedelta(seconds=1), timedelta(minutes=5)


def source_zone(value):
    if re.fullmatch(r"(?:UTC|GMT)?[+-]\d\d:?\d\d", value):
        suffix = value.removeprefix("UTC").removeprefix("GMT")
        return datetime.fromisoformat("2000-01-01T00:00:00" + suffix).tzinfo
    if re.fullmatch(r"[+-]?\d+", value):
        milliseconds = int(value)
        if milliseconds % 60_000:
            raise ValueError
        return timezone(timedelta(milliseconds=milliseconds))
    return ZoneInfo(value)


def parse_time(value, offset="", fallback=None):
    """Return an instant in source-local time.

    Samsung stores UTC. Text without a zone is UTC, and the separate offset only
    sets the local calendar day. Without an offset that day is unknown.
    """
    if re.fullmatch(r"\d{13}", value):
        instant = datetime.fromtimestamp(int(value) / 1000, UTC)
    elif len(value) <= 10:
        return None
    else:
        instant = datetime.fromisoformat(value)
        if instant.tzinfo:
            return instant
        instant = instant.replace(tzinfo=UTC)
    if not (offset or fallback):
        return None
    return instant.astimezone(source_zone(offset or fallback))


@dataclass
class Workout:
    uid: str
    sport: str
    start: datetime | None = None
    end: datetime | None = None
    duration: timedelta | None = None
    flags: set[str] = field(default_factory=set)

    def period(self, cutoff: date | None):
        if self.start is None or self.end is None:
            return "unresolved"
        if cutoff is None:
            return "cutoff unset"
        if self.start.date() >= cutoff:
            return "on or after cutoff"
        if self.end.date() >= cutoff:
            return "spans cutoff"
        return "before cutoff"


def workout(row, fallback=None):
    raw = row.get("exercise_type", "").lower().replace("_", " ")
    w = Workout(row.get("datauuid") or row.get("exercise_id", ""),
                SPORTS.get(raw, raw if raw in LABELS else "unknown"))
    if w.sport == "unknown":
        w.flags.add("unsupported sport")
    for key in ("start_time", "exercise_type", "duration", "datauuid"):
        if not row.get(key) and not (key == "datauuid" and w.uid):
            w.flags.add("missing " + key)
    if row.get("duration"):
        try:
            milliseconds = int(row["duration"])
            if not 0 < milliseconds <= 86_400_000:
                raise ValueError
            w.duration = timedelta(milliseconds=milliseconds)
        except ValueError:
            w.flags.add("invalid duration")
    offset = row.get("time_offset") or row.get("time_zone", "")
    try:
        w.start = parse_time(row.get("start_time", ""), offset, fallback)
        if w.start and row.get("end_time"):
            w.end = parse_time(row["end_time"], row.get("end_time_offset") or offset,
                               fallback)
        elif w.start and w.duration:
            w.end = (w.start.astimezone(UTC) + w.duration).astimezone(w.start.tzinfo)
        if w.end and w.end.astimezone(UTC) <= w.start.astimezone(UTC):
            w.end = None
        if w.end and w.duration:
            full = w.start.astimezone(UTC) + w.duration
            if ROUNDING < full - w.end.astimezone(UTC) <= LATE_END:
                w.end = full.astimezone(w.end.tzinfo)
    except (ValueError, OverflowError, OSError, ZoneInfoNotFoundError):
        w.end = None
    if not w.end:
        w.flags.add("invalid or ambiguous time")
    return w


def flag_conflicts(workouts):
    """Mark all participants, including the first member of each group."""
    ids = defaultdict(list)
    signatures = defaultdict(list)
    intervals = []
    for w in workouts:
        if w.uid:
            ids[w.uid].append(w)
        if w.start and w.end:
            start, end = w.start.astimezone(UTC), w.end.astimezone(UTC)
            intervals.append((start, end, w))
            if w.sport != "unknown":
                signatures[w.sport, start, w.duration or (end - start)].append(w)
    for group in ids.values():
        if len(group) > 1:
            for w in group:
                w.flags.add("duplicate ID")
    for group in signatures.values():
        if len(group) > 1 and any(not w.uid for w in group):
            for w in group:
                w.flags.add("possible duplicate")
    latest = None
    for start, end, w in sorted(intervals, key=lambda x: x[0]):
        if latest and start < latest[0]:
            latest[1].flags.add("overlap")
            w.flags.add("overlap")
        if not latest or end > latest[0]:
            latest = end, w
