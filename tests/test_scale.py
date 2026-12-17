"""Exercise three calendar years, including leap day, in disposable storage."""
from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fixtures import write
from garmin_migration import privacy
from garmin_migration.transfer import validated
from test_privacy import invoke


SPORTS = (
    "1001", "1002", "11007", "13004", "13001", "15002", "cardio",
    "15003", "15004", "15005", "15006", "9001", "9002", "10001",
    "16001", "16008", "16007", "16004", "11001", "14007", "6002", "TRACK_RUNNING",
    "0", "14001",
)
DAYS = (date(2025, 1, 1) - date(2022, 1, 1)).days


def synthetic_batch(base, mode="--convert"):
    source = base / "source"
    source.mkdir(mode=0o700)
    batch = base / "batch-years"
    rows = ["datauuid,exercise_type,start_time,duration,distance,calorie,"
            "mean_heart_rate,max_heart_rate,location_data,live_data"]
    for index in range(DAYS + 1):
        day = date(2022, 1, 1) + timedelta(days=index)
        sport = SPORTS[index % len(SPORTS)]
        indoor = sport in SPORTS[5:14]
        points = []
        for second in (0, 30):
            point = dict(timestamp=f"{day}T10:00:{second:02}Z",
                         heart_rate=110 + second, cadence=88)
            if not indoor:
                point.update(latitude=45, longitude=-90, altitude=120,
                             distance=second * 4, speed=4)
            points.append(point)
        write(source / f"{index}.json", json.dumps(points))
        link = f",{index}.json" if indoor else f"{index}.json,"
        distance = "" if indoor else "120.00"
        rows.append(f"id{index},{sport},{day}T10:00:00Z,60000,{distance},12,125,140,{link}")
    rows.extend([rows[1].replace("id0,", "duplicate,").replace("0.json", "")] * 2)
    # Keep duplicates away from the eligible workout on the same day.
    rows[-2:] = [row.replace("T10:", "T12:") for row in rows[-2:]]
    write(source / "exercise.csv", "\n".join(rows))
    with patch.object(privacy, "storage_root", return_value=source):
        result = invoke([mode, "--cutoff", "2025-01-01", "--input",
                         str(source), "--output", str(batch), "--confirm-private-storage"])
    if result != (1, "REVIEW\n", ""):
        raise RuntimeError("Unexpected conversion status")
    return batch


class ScaleTests(unittest.TestCase):
    def test_three_years(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            batch = synthetic_batch(base)
            report = json.loads((batch / "report.json").read_bytes())
            self.assertEqual(report["held"], {"duplicate ID": 2, "on or after cutoff": 1})
            self.assertEqual(len(validated(batch)), DAYS)
            with patch.object(privacy, "private_base", return_value=base):
                for _ in range(2):
                    self.assertEqual(invoke(["--simulate-upload", "--batch", str(batch),
                                             "--confirm-private-storage"]), (0, "OK\n", ""))
            self.assertEqual(len(list((base / "mock-state").iterdir())), DAYS)
