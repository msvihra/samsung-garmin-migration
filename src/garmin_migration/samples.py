"""Turn one workout's linked Samsung samples into FIT record fields."""
from collections import defaultdict
from datetime import UTC, timedelta
import json
from math import isfinite
from pathlib import Path

from . import fit
from .inventory import key
from .workouts import parse_time

# Samsung may record a few samples just before the workout. A larger gap
# suggests a wrong clock or file, so the workout is held.
EDGE_SECONDS = 10
# Samsung often keeps recording after the end. Cut that tail if at least this
# share of the samples is inside. Otherwise the clock or file may be wrong.
INSIDE_PERCENT = 95
# Readings this close to a GPS point without that reading move onto it.
ALIGN_SECONDS = 5
# More impossible readings than this suggest different units, not bad samples.
IMPOSSIBLE_SHARE = 0.1
# The last sampled distance must be this close to the workout total.
DISTANCE_CM = 2000
# Garmin Connect accepted an import with 14,699 records and rejected ones with
# 15,659 or more. Longer recordings keep fewer readings, see thin().
MAX_RECORDS = 14_700

LATITUDE, LONGITUDE, HEART_RATE, DISTANCE = 0, 1, 3, 5
MAXIMUM = {2: 65534, 3: 254, 4: 254, 5: 2**32 - 2, 6: 65534}


def readings(point, sport):
    """Return usable FIT values and the number of impossible readings."""
    fields = {}
    impossible = 0
    if {"latitude", "longitude"} & point.keys():
        latitude, longitude = (float(point.get(k, "nan")) for k in ("latitude", "longitude"))
        if abs(latitude) <= 90 and abs(longitude) < 180:
            fields[LATITUDE] = round(latitude * 2**31 / 180)
            fields[LONGITUDE] = round(longitude * 2**31 / 180)
        else:
            impossible += 1
    cadence = 0.5 if sport in fit.STEP_SPORTS else 1
    for name, index, scale, offset in (
            ("altitude", 2, 5, 500), ("heart_rate", HEART_RATE, 1, 0),
            ("cadence", 4, cadence, 0), ("distance", DISTANCE, 100, 0),
            ("speed", 6, 1000, 0)):
        if name not in point:
            continue
        value = (float(point[name]) + offset) * scale
        if not isfinite(value) or not 0 <= round(value) <= MAXIMUM[index]:
            impossible += 1
        elif index == DISTANCE:
            fields[index] = value  # Round after adding up steps.
        elif index != HEART_RATE or round(value):
            # A heart rate of zero means the watch had no reading.
            fields[index] = round(value)
    return fields, impossible


def reaches(distance, total):
    """Compare whole centimetres, including the exact 5% boundary."""
    return abs(distance - total) <= max(total // 20, DISTANCE_CM)


def add_up_distance(timed, total):
    """Turn distance steps into a running total if they add up to the workout."""
    steps = [fields for _, fields in timed if DISTANCE in fields]
    if total is None or not steps:
        return
    values = [round(fields[DISTANCE]) for fields in steps]
    if reaches(values[-1], total) and values == sorted(values):
        return
    if reaches(round(sum(fields[DISTANCE] for fields in steps)), total):
        distance = 0
        for fields in steps:
            distance += fields[DISTANCE]
            fields[DISTANCE] = distance


def drop_unreliable_distance(records, total):
    """Require nondecreasing centimetres. A missing total is flagged in the audit."""
    values = [v[DISTANCE] for _, v in sorted(records.items()) if DISTANCE in v]
    if not values:
        return
    rising = all(a <= b for a, b in zip(values, values[1:]))
    if rising and (total is None or reaches(values[-1], total)):
        return
    for stamp in list(records):
        records[stamp].pop(DISTANCE, None)
        if not records[stamp]:
            del records[stamp]


def align(records, times):
    """Match each field once, closest pair first, then earlier reading and GPS."""
    limit = timedelta(seconds=ALIGN_SECONDS)
    gps = {t for t, values in records.items() if LATITUDE in values}
    if not gps:
        return
    moves = []
    for stamp, fields in records.items():
        if stamp in gps:
            continue
        # The second buckets bound the search. Check each field at full precision.
        for target in range(stamp - ALIGN_SECONDS, stamp + ALIGN_SECONDS + 1):
            if target not in gps:
                continue
            for index in fields.keys() - records[target].keys():
                gap = abs(times[stamp, index] - times[target, LATITUDE])
                if gap <= limit:
                    moves.append((gap, stamp, target, index))
    for _, stamp, target, index in sorted(moves):
        if index not in records[stamp] or index in records[target]:
            continue
        # Never move a reading past another one of the same field.
        if any(index in records.get(t, ())
               for t in range(min(stamp, target) + 1, max(stamp, target))):
            continue
        records[target][index] = records[stamp].pop(index)
    for stamp in list(records):
        if not records[stamp]:
            del records[stamp]


def samples_for(w, row, files, links):
    """Merge samples by second. GPS wins over live data, then the earliest value.

    The result is empty if the workout has no usable samples. A missing or
    damaged linked file is an error.
    """
    start, end = w.start.astimezone(UTC), w.end.astimezone(UTC)
    edge = timedelta(seconds=EDGE_SECONDS)
    times = {}
    records = defaultdict(dict)
    usable = impossible = inside = outside = late = 0
    total = round(float(row["distance"]) * 100) if row.get("distance") else None
    for column in ("location_data", "live_data"):
        if not row.get(column):
            continue
        name = Path(row[column]).name
        if len(files[name]) != 1 or len(links[name]) != 1:
            raise ValueError
        path = files[name][0]
        if path.stat().st_size > 32 * 1024 * 1024:
            raise ValueError
        payload = json.loads(path.read_bytes())
        if isinstance(payload, dict):
            payload = payload.get("data", [payload])
        if not isinstance(payload, list) or not payload:
            raise ValueError
        timed = []
        for item in payload:
            if not isinstance(item, dict):
                raise ValueError
            point = {key(k): v for k, v in item.items() if v is not None}
            fields, bad = readings(point, w.sport)
            usable += len(fields)
            impossible += bad
            if not fields:
                continue
            time = parse_time(str(point.get("start_time", point.get("timestamp", ""))), "UTC")
            if time is None:
                raise ValueError
            time = time.astimezone(UTC)
            if time < start - edge:
                raise ValueError
            late += time > end + edge
            if start <= time <= end:
                timed.append((time, fields))
            else:
                outside += 1
        inside += len(timed)
        timed.sort(key=lambda sample: sample[0])
        add_up_distance(timed, total)
        for time, fields in timed:
            stamp = int(time.timestamp()) - fit.EPOCH
            for index, value in fields.items():
                if index not in records[stamp]:
                    records[stamp][index] = round(value)
                    times[stamp, index] = time
    if impossible > IMPOSSIBLE_SHARE * (usable + impossible):
        raise ValueError
    if late and 100 * inside < INSIDE_PERCENT * (inside + outside):
        raise ValueError
    drop_unreliable_distance(records, total)
    align(records, times)
    return thin(dict(records))


def thin(records):
    """Keep readings at least 2 seconds apart, then 3 and so on, until they fit.

    The last reading always stays, so the final distance is kept.
    """
    if len(records) <= MAX_RECORDS:
        return records
    stamps = sorted(records)
    step = 1
    while True:
        step += 1
        kept = [stamps[0]]
        for stamp in stamps[1:]:
            if stamp - kept[-1] >= step:
                kept.append(stamp)
        if kept[-1] != stamps[-1]:
            kept.append(stamps[-1])
        if len(kept) <= MAX_RECORDS:
            return {stamp: records[stamp] for stamp in kept}
