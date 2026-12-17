"""Optional synthetic integration check. Downloads only a pinned test wheel."""
from pathlib import Path
import tempfile
import urllib.request
from unittest.mock import patch
from test_scale import synthetic_batch
from garmin_migration import privacy
from garmin_migration.batch import digest

URL = "https://files.pythonhosted.org/packages/7b/7b/75829f9b77b2546f955ec265de10de993939bf3218b5d957ca79803a2d28/fitdecode-0.11.0-py3-none-any.whl"
SHA256 = "a1bdb9b4d1e9ebac0001fc58c22fe07a3f9967ca4e13258c6ef99cdb8d697a78"  # pragma: allowlist secret


def verify():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        wheel = root / "decoder.whl"
        with urllib.request.urlopen(URL, timeout=30) as response:
            data = response.read()
        if digest(data) != SHA256:
            raise ValueError("Unexpected decoder hash")
        wheel.write_bytes(data)
        isolated = root / "check"
        isolated.mkdir(mode=0o700)
        wheel = wheel.rename(isolated / wheel.name)
        synthetic_batch(root).rename(isolated / "batch")
        weight_batch(isolated / "weight")
        child = f"""
import sys
sys.path.insert(0, sys.argv.pop(1))
from garmin_migration import privacy
if not privacy.isolated():
    raise SystemExit(4)
sys.path.insert(0, {str(wheel)!r})
batch = {str(isolated / "batch")!r}
weights = {str(isolated / "weight")!r}
""" + CHECK
        with patch.object(privacy, "CHILD", child):
            result = privacy.launch(isolated, b"")
        if result.stderr or result.returncode:
            raise RuntimeError(result.stderr.decode() or "Isolation failed")
        print(result.stdout.decode().strip())

CHECK = """
from datetime import UTC, datetime, timedelta
from pathlib import Path
import fitdecode

sports = [("walking", "generic"), ("running", "generic"), ("cycling", "generic"),
          ("cycling", "mountain"), ("hiking", "generic"),
          ("training", "strength_training"), ("training", "cardio_training"),
          ("cycling", "indoor_cycling"), ("fitness_equipment", "indoor_rowing"),
          ("running", "treadmill"), ("fitness_equipment", "elliptical"),
          ("fitness_equipment", "pilates"), ("training", "yoga"),
          ("training", "flexibility_training"), ("cross_country_skiing", "generic"),
          ("alpine_skiing", "generic"), ("snowboarding", "generic"),
          ("ice_skating", "generic"), ("inline_skating", "generic"),
          ("kayaking", "generic"), ("tennis", "generic"), ("running", "track"),
          ("generic", "generic"), ("swimming", "generic")]
start = datetime(2022, 1, 1, 10, tzinfo=UTC)
days = set()
for path in Path(batch).glob("*.fit"):
    with fitdecode.FitReader(str(path), check_crc=fitdecode.CrcCheck.RAISE) as reader:
        frames = [m for m in reader if isinstance(m, fitdecode.FitDataMessage)]
    assert [m.name for m in frames] == [
        "file_id", "event", "record", "record", "event", "lap", "session", "activity"]
    session = frames[-2]
    when = session.get_value("start_time")
    index = (when - start).days
    assert when == start + timedelta(days=index)
    assert index not in days
    days.add(index)
    expected = sports[index % len(sports)]
    indoor = (expected[0] in ("training", "fitness_equipment")
              or expected[1] in ("indoor_cycling", "treadmill"))
    assert (session.get_value("sport"), session.get_value("sub_sport")) == expected
    for summary in frames[5:7]:
        assert summary.get_value("start_time") == when
        assert summary.get_value("timestamp") == when + timedelta(seconds=60)
        assert summary.get_value("total_timer_time") == 60
        assert summary.get_value("total_elapsed_time") == 60
        assert summary.get_value("total_calories") == 12
        assert summary.get_value("avg_heart_rate") == 125
        assert summary.get_value("max_heart_rate") == 140
        if not indoor:
            assert summary.get_value("total_distance") == 120
    for record, offset in zip(frames[2:4], (0, 30)):
        assert record.get_value("timestamp") == when + timedelta(seconds=offset)
        assert record.get_value("heart_rate") == 110 + offset
        on_foot = expected[0] in ("walking", "running", "hiking") or expected[1] == "treadmill"
        assert record.get_value("cadence") == (44 if on_foot else 88)
        if not indoor:
            assert record.get_value("position_lat") == 2**29
            assert record.get_value("position_long") == -(2**30)
            assert record.get_value("altitude") == 120
            assert record.get_value("speed") == 4
            assert record.get_value("distance") == 4 * offset
assert days == set(range(1096))
print("Independent FIT checks passed for 1096 synthetic activities")

files = sorted(Path(weights).rglob("*.fit"))
for path in files:
    with fitdecode.FitReader(str(path), check_crc=fitdecode.CrcCheck.RAISE) as reader:
        frames = [m for m in reader if isinstance(m, fitdecode.FitDataMessage)]
    assert [m.name for m in frames] == ["file_id", "weight_scale"]
    assert frames[0].get_value("type") == "weight"
    scale = frames[1]
    if scale.get_value("timestamp") == datetime(2024, 2, 1, 6, 30, tzinfo=UTC):
        assert scale.get_value("weight") == 80
        assert scale.get_value("percent_fat") == 20.5
        assert scale.get_value("percent_hydration") == 55
        assert scale.get_value("muscle_mass") == 36.2
        assert scale.get_value("basal_met") == 1750
        bmi = scale.get_value(13)
        assert bmi in (24.7, 247), bmi
        full = True
    else:
        assert not scale.has_field(1), path.name
assert full and len(files) == 2
print("Independent FIT checks passed for 2 synthetic weigh-ins")
"""


def weight_batch(output):
    """Write a small weight batch from invented values."""
    from datetime import date
    from fixtures import write
    from test_weight import BARE, FULL, HEIGHTS, table
    from garmin_migration.weight import stage
    source = output.parent / "weight-source"
    source.mkdir(mode=0o700)
    output.mkdir(mode=0o700)
    paths = [write(source / "weight.csv", table(FULL, BARE)),
             write(source / "height.csv", HEIGHTS)]
    if stage(paths, date(2025, 1, 1), output):
        raise ValueError("Synthetic weight batch was not clean")


if __name__ == "__main__":
    verify()
