"""Write invented FIT files to learn what Garmin Connect accepts. No real data.

Every value is made up and easy to recognize. All dates are in March 2020, so
the files are easy to find and delete, and they stay out of current training
metrics. Run from the project directory:

    .venv/bin/python -B tests/garmin_probe.py
"""
from datetime import date, datetime, timedelta, UTC
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import write  # noqa: E402
from garmin_migration.batch import digest, stage  # noqa: E402
from garmin_migration.inventory import inventory  # noqa: E402
from garmin_migration.weight import stage as stage_weight  # noqa: E402

OUTPUT = Path(__file__).resolve().parent.parent / "build" / "garmin-probe"
OFFSET = "UTC+0100"  # Central European winter time, so 08:00 UTC is 09:00 local

# name, Samsung type, day, minutes, distance m, kcal, mean HR, max HR,
# samples: None, "gps" or "indoor", Samsung cadence in steps or strokes per minute
WORKOUTS = [
    ("P1-run-gps", "1002", 2, 10, 1234, 123, 141, 159, "gps", 166),
    ("P2-walk-gps", "1001", 3, 20, 1500, 88, 101, 112, "gps", 110),
    ("P3-indoor-rowing", "15004", 4, 12, None, 99, 131, 150, "indoor", 26),
    ("P4-other-summary-only", "0", 5, 15, None, 77, 111, 128, None, None),
    ("P5-treadmill", "15005", 6, 15, 2000, 166, 144, 160, "indoor", 168),
    ("P6-swimming-summary-only", "14001", 7, 25, 500, 222, 122, 138, None, None),
    ("P7-cycling-gps", "11007", 8, 30, 9876, 333, 133, 155, "gps", 85),
    ("P8-strength-summary-only", "15002", 9, 30, None, 111, 105, 140, None, None),
    ("P9-hiking-gps", "13001", 14, 40, 2222, 244, 117, 135, "gps", 104),
    ("P10-mtb-gps", "13004", 15, 35, 7777, 355, 138, 166, "gps", 72),
    ("P11-indoor-cycling", "15003", 16, 25, None, 211, 127, 149, "indoor", 92),
]

# name, day, hour UTC, weight, height, fat %, water kg, muscle kg, BMR
WEIGHINS = [
    ("W1-weight-only-no-height", 10, 6, 79.9, "", "", "", "", ""),
    ("W2-full", 11, 6, 77.7, 177, 22.2, 44.4, 33.3, 1666),
    ("W3-full-same-day-evening", 11, 18, 78.8, 177, 23.3, 45.5, 33.4, 1677),
    ("W4-weight-only-earlier-height", 12, 6, 76.6, "", "", "", "", ""),
]


def samples(name, start, minutes, distance, mean, cadence, kind):
    """A reading every 10 seconds. GPS runs north from an invented point."""
    points = []
    steps = minutes * 6
    for index in range(steps + 1):
        point = dict(start_time=int((start + timedelta(seconds=10 * index)).timestamp() * 1000),
                     heart_rate=mean + (index % 7) - 3, cadence=cadence)
        if kind == "gps":
            covered = distance * index / steps
            point.update(latitude=45.9 + covered / 111_320, longitude=6.87, altitude=180,
                         distance=round(covered, 2), speed=round(distance / (minutes * 60), 3))
        points.append(point)
    return points


def source(root):
    rows = ["com.samsung.shealth.exercise,6012008,8",
            "datauuid,exercise_type,start_time,time_offset,duration,distance,calorie,"
            "mean_heart_rate,max_heart_rate,location_data,live_data,"]
    for name, kind, day, minutes, distance, kcal, mean, top, data, cadence in WORKOUTS:
        start = datetime(2020, 3, day, 8, tzinfo=UTC)
        link = ","
        if data:
            write(root / f"{name}.json",
                  json.dumps(samples(name, start, minutes, distance, mean, cadence, data)))
            link = f"{name}.json," if data == "gps" else f",{name}.json"
        rows.append(f"{name},{kind},{start:%Y-%m-%d %H:%M:%S}.000,{OFFSET},"
                    f"{minutes * 60_000},{distance or ''},{kcal},{mean},{top},{link},")
    write(root / "exercise.csv", "\n".join(rows) + "\n")
    rows = ["com.samsung.health.weight,6303001,4",
            "start_time,time_offset,weight,height,body_fat,total_body_water,"
            "skeletal_muscle_mass,basal_metabolic_rate,datauuid,"]
    for name, day, hour, *values in WEIGHINS:
        rows.append(f"2020-03-{day:02} {hour:02}:00:00.000,{OFFSET},"
                    + ",".join(map(str, values)) + f",{name},")
    write(root / "weight.csv", "\n".join(rows) + "\n")
    return [p for p in root.iterdir()]


def collect(batch, kind):
    """Copy each staged file under its probe name. Every file must match."""
    audits = json.loads((batch / "reconciliation.json").read_bytes())
    names = [row[0] for row in (WORKOUTS if kind == "workouts" else WEIGHINS)]
    target = OUTPUT / kind
    target.mkdir(parents=True)
    for name in names:
        audit = audits[digest(name.encode())]
        if audit["status"] != "matched":
            raise RuntimeError(f"{name} did not match its source")
        shutil.copyfile(batch / "ready-to-import" / audit["file"], target / f"{name}.fit")


def main():
    if OUTPUT.exists():
        shutil.rmtree(OUTPUT)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "source").mkdir()
        paths = source(root / "source")
        cutoff = date(2021, 1, 1)
        workouts = root / "batch-workouts"
        workouts.mkdir()
        stage(inventory(paths, cutoff), paths, cutoff, workouts, manual=True)
        collect(workouts, "workouts")
        weights = root / "batch-weight"
        weights.mkdir()
        stage_weight(paths, cutoff, weights)
        collect(weights, "weight")
    for path in sorted(OUTPUT.rglob("*.fit")):
        print(path.relative_to(OUTPUT))


if __name__ == "__main__":
    main()
