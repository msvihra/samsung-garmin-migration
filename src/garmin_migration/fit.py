"""Small FIT 1.0 activity and weight subset. All field values are in FIT wire units."""
from struct import pack, unpack_from

EPOCH = 631065600
# Active time may exceed elapsed time by rounding only.
TIMER_EXCESS_MS = 1000
SPORTS = {
    "walking": (11, 0), "running": (1, 0), "track running": (1, 4),
    "cycling": (2, 0), "mtb": (2, 8), "hiking": (17, 0),
    "strength training": (10, 20), "cardio": (10, 26),
    "indoor cycling": (2, 6), "indoor rowing": (4, 14), "treadmill": (1, 1),
    "elliptical": (4, 15), "stretching": (10, 19), "yoga": (10, 43),
    "pilates": (4, 44), "cross country skiing": (12, 0), "alpine skiing": (13, 0),
    "snowboarding": (14, 0), "ice skating": (33, 0), "inline skating": (30, 0),
    "kayaking": (41, 0), "tennis": (8, 0),
    "swimming": (5, 0), "other": (0, 0),
}
# Samsung counts steps per minute on foot. FIT counts strides, two steps each.
STEP_SPORTS = {"walking", "running", "track running", "hiking", "treadmill"}

# Global message -> field number -> FIT base type.
ENUM, BYTE, SHORT, LONG, SIGNED, SERIAL = 0, 2, 132, 134, 133, 140
TYPES = {ENUM: "B", BYTE: "B", SHORT: "H", LONG: "I", SIGNED: "i", SERIAL: "I"}
TOTALS = {253: LONG, 2: LONG, 7: LONG, 8: LONG, 9: LONG, 11: SHORT,
          254: SHORT, 0: ENUM, 1: ENUM}
SCHEMA = {
    0: {0: ENUM, 1: SHORT, 2: SHORT, 3: SERIAL, 4: LONG},
    21: {253: LONG, 0: ENUM, 1: ENUM},
    20: {253: LONG, 0: SIGNED, 1: SIGNED, 2: SHORT, 3: BYTE, 4: BYTE,
         5: LONG, 6: SHORT},
    19: {**TOTALS, 25: ENUM, 15: BYTE, 16: BYTE},
    18: {**TOTALS, 5: ENUM, 6: ENUM, 16: BYTE, 17: BYTE, 25: SHORT, 26: SHORT},
    34: {253: LONG, 0: LONG, 1: SHORT, 2: ENUM, 3: ENUM, 4: ENUM, 5: LONG},
    # weight_scale: weight, fat %, water %, muscle mass, basal metabolism, BMI
    30: {253: LONG, 0: SHORT, 1: SHORT, 2: SHORT, 5: SHORT, 7: SHORT, 13: SHORT},
}
SIZE = {"B": 1, "H": 2, "I": 4, "i": 4}


def crc(data):
    value = 0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
    return value


def definition(number, keys):
    result = bytearray(pack("<BBHB", 0, 0, number, len(keys)))
    for key in keys:
        kind = SCHEMA[number][key]
        result.extend((key, SIZE[TYPES[kind]], kind))
    return result


def encode(messages):
    data = bytearray()
    last = None
    for number, fields in messages:
        layout = definition(number, fields)
        if last != layout:
            data.append(0x40)
            data.extend(layout)
            last = layout
        data.append(0)
        for key, value in fields.items():
            kind = SCHEMA[number][key]
            fmt = TYPES[kind]
            limit = 1 << (8 * SIZE[fmt] - int(kind == SIGNED))
            if kind == SERIAL:
                valid = 0 < value < limit
            else:
                valid = (-limit if kind == SIGNED else 0) <= value < limit - 1
            if not valid:
                raise ValueError
            data.extend(pack("<" + fmt, value))
    header = pack("<BBHI4s", 14, 16, 2100, len(data), b".FIT")
    output = header + pack("<H", crc(header)) + data
    output += pack("<H", crc(output))
    if decode(output) != messages:
        raise ValueError
    return output


def decode(blob):
    """Parse definitions and data independently, accepting only our subset."""
    if (len(blob) < 16 or blob[:2] != b"\x0e\x10" or blob[8:12] != b".FIT"
            or unpack_from("<I", blob, 4)[0] != len(blob) - 16
            or crc(blob[:14]) or crc(blob)):
        raise ValueError
    pos = 14
    fields = {}
    messages = []
    while pos < len(blob) - 2:
        tag = blob[pos]
        pos += 1
        if tag == 64:
            reserved, endian, number, count = unpack_from("<BBHB", blob, pos)
            pos += 5
            if reserved or endian or not count or number not in SCHEMA:
                raise ValueError
            fields = {}
            for _ in range(count):
                key, size, kind = unpack_from("BBB", blob, pos)
                pos += 3
                if (key in fields or SCHEMA[number].get(key) != kind
                        or SIZE[TYPES[kind]] != size):
                    raise ValueError
                fields[key] = TYPES[kind]
        elif tag == 0 and fields:
            values = {}
            for key, fmt in fields.items():
                values[key] = unpack_from("<" + fmt, blob, pos)[0]
                pos += SIZE[fmt]
            messages.append((number, values))
        else:
            raise ValueError
    if pos != len(blob) - 2 or not messages:
        raise ValueError
    return messages


def activity(w, row, samples, serial):
    sport, sub = SPORTS[w.sport]
    start, end = [int(t.timestamp()) - EPOCH for t in (w.start, w.end)]
    elapsed = round((w.end.timestamp() - w.start.timestamp()) * 1000)
    timer = round(w.duration.total_seconds() * 1000)
    if start < 0x10000000 or end <= start or timer > elapsed + TIMER_EXCESS_MS:
        raise ValueError
    timer = min(timer, elapsed)
    totals = {253: end, 254: 0, 0: 9, 1: 1, 2: start, 7: elapsed, 8: timer}
    for name, key, scale in (("distance", 9, 100), ("calorie", 11, 1)):
        if row.get(name):
            totals[key] = round(float(row[name]) * scale)
    lap = {**totals, 25: sport}
    session = {**totals, 0: 8, 5: sport, 6: sub, 25: 0, 26: 1}
    for key, name in enumerate(("mean_heart_rate", "max_heart_rate"), 15):
        # Zero means no reading.
        if row.get(name) and round(float(row[name])):
            lap[key] = session[key + 1] = round(float(row[name]))
    messages = [
        (0, {0: 4, 1: 255, 2: 1, 3: serial, 4: start}),
        (21, {253: start, 0: 0, 1: 0}),
    ]
    records = []
    for stamp, values in sorted(samples.items()):
        if not start <= stamp <= end:
            raise ValueError
        records.append((20, {253: stamp, **values}))
    # Summary-only workouts get two bare timestamps and no sensor values.
    messages.extend(records or [(20, {253: start}), (20, {253: end})])
    messages.extend([
        (21, {253: end, 0: 0, 1: 4}),
        (19, lap), (18, session),
        (34, {253: end, 0: timer, 1: 1, 2: 0, 3: 26, 4: 1,
              5: end + int(w.end.utcoffset().total_seconds())}),
    ])
    return encode(messages)
