"""Artificial tables with no personal information."""
from pathlib import Path


CANARY = "SYNTHETIC_DO_NOT_PRINT_810"
HEADER = ("datauuid,exercise_type,start_time,time_offset,duration,"
          "location_data,live_data,\n")


def write(path: Path, text: str, encoding="utf-8"):
    path.write_text(text, encoding=encoding)
    path.chmod(0o600)
    return path


def populate(root):
    write(root / "arbitrary.csv", "test,version,123\n" + HEADER +
          f"{CANARY},1001,2025-01-05 12:00:00,UTC+0100,60000,r.json,s.json,\n"
          "b,1002,2025-01-05 12:00:30,UTC+0100,60000,,missing.json,\n"
          "b,9999,2025-01-05 12:00:30,UTC+0100,60000,,,\n"
          "malformed,row\n", "utf-8-sig")
    write(root / "measurements.csv", "weight;unit;day_time\n0;kg;1\n;kg;2\n3;g;3\n",
          "utf-16")
    write(root / "another.csv", "day_time,step_count\n1,42\n")
    write(root / "laps.csv", "exercise_id,lap_index,start_time\nb,1,1\n")
    write(root / "hr.csv", "heart_rate,start_time\n70,1\n")
    folder = root / "json"
    folder.mkdir(mode=0o700)
    write(folder / "r.json", '[{"latitude":0,"longitude":0}]')
    write(folder / "s.json", '[{"speed":1},{"speed":2}]')
    write(folder / "extra.json", "[]")
