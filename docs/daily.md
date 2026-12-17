# Daily steps, distance, floors and calories

`--prepare-daily` writes Samsung's daily totals as CSV files that Garmin Connect
imports as Fitbit data. This route is still being tested. Garmin documents no
layout, and the import is processed in the background.

## What moves to Garmin

| Samsung table and column | CSV column | Conversion |
| --- | --- | --- |
| `step_daily_trend` `count`, rows with `source_type` −2 | Steps | None. −2 is Samsung's total across phone and watch, as the app shows it. |
| `step_daily_trend` `distance` | Distance | Metres to kilometres, two decimals. |
| `tracker.floors_day_summary` `floor_count` | Floors | Rounded to whole floors. |
| `calories_burned.details` `rest_calorie` + `active_calorie` | Calories Burned | Rounded to whole kilocalories. |
| `calories_burned.details` `active_calorie` | Activity Calories | Rounded. |
| none | Four activity-minute columns | Always 0. See the rules below. |

Each table has one row per day. `day_time` is the local calendar day, written
as midnight. Days on or after the cutoff are left out.

## Rules

- Garmin's importer is reported to reject blank numbers, so no cell is empty.
- A day without steps or without calories is left out. A calorie total of 0
  makes Garmin derive negative resting calories.
- A day without floors gets 0. The phone or watch recorded no floors then.
- Activity minutes are 0. Garmin shows Fitbit activity minutes as intensity
  minutes, and Samsung records walking and running time, not intensity.
- If one table has two different rows for a day, that value is held. Identical
  repeated rows count once.
- Values outside plausible daily ranges are held. Steps 0–200,000, distance up
  to 500 km, floors up to 2,000, calories 500–15,000. Resting and active calories must each be nonnegative.

`report.json` counts the days per metric, the days left out and the values
held. After writing, each file is read back and compared with an independent
reading of the raw tables.

## File format

The first line contains only `Activities`. The header and data follow on separate lines.
This example uses invented totals.

```text
"Date","Calories Burned","Steps","Distance","Floors","Minutes Sedentary","Minutes Lightly Active","Minutes Fairly Active","Minutes Very Active","Activity Calories"
"2020-03-01","2101","8001","6.12","8","0","0","0","0","400"
```

Every field is quoted. Dates are `YYYY-MM-DD`, numbers have no thousands
separators and a decimal point. Each file holds 100 days unless
`--days-per-file` says otherwise. The layout follows two Samsung converters
listed under credits in the [README](../README.md#credits).

## Prepare

Start with a test of three real days:

```sh
.venv/bin/python -B -m garmin_migration --prepare-daily \
  --input ~/GarminMigration/source --cutoff YYYY-MM-DD --test-days 3 \
  --output ~/GarminMigration/batch-daily-test --confirm-private-storage
```

`--test-days` picks the oldest consecutive days with every metric and skips the
first day of each table, which may be partial. The test uses real days because
they are correct even if they cannot be removed. Without `--test-days`, every
day before the cutoff is written.

Preparation returns a status only unless you specify `--local-report` in a
private terminal. A run with no eligible days returns REVIEW without a
ready folder. Keep the report and use a new output name after resolving it.

Verify the batch before each import. Use the same batch name as above.

```sh
.venv/bin/python -B -m garmin_migration --verify-import \
  --batch ~/GarminMigration/batch-daily-test --confirm-private-storage
```

Require OK. Verification checks the exact CSV set, SHA-256 digests, row counts,
layout and chronological dates. Keep the manifest private and unchanged.
Checksums cannot authenticate a manifest changed along with its files.

## Import

1. In Garmin Connect Web, choose **Import Data** and select the CSV file.
2. Garmin recognises it as Fitbit data and asks for units. Choose
   **centimetres, metres, kilometres**, **kilograms**, date format
   **2026-12-31** and number format **1,234.56**. Miles would make every
   distance 1.61 times too long. The dialog appears for every file and does
   not remember the choice, so fewer, larger files save clicks.
3. Garmin processes the file in the background, for up to 24 hours. It shows
   no progress page.

Garmin's dialog states that its own device data wins on days where both exist,
and that importing a day again overwrites it. A wrong import can therefore be
corrected by importing a fixed file.

## Check after import

```sh
.venv/bin/python -B -m garmin_migration --check-garmin-daily \
  --batch ~/GarminMigration/batch-daily-test --confirm-private-storage
```

An offline worker verifies the CSVs before the key prompt. One isolated
worker exchanges the key for a token. Download workers receive the token and
up to five dates each, with a separate timeout per group. No source files
are available to them. Credentials travel through private pipes in memory.
A failed or incomplete download stops the check. The offline comparison
rechecks the batch and compares steps, distance, floors and both calorie values. The
check prints counts only. A difference shows its largest gap and the
Garmin-to-file ratio, so a miles mix-up appears as 1.61. It also lists which
Garmin fields came back and whether they hold numbers, never the values.
`missing in Garmin` on every field means the import has not been processed.

## Garmin test results

- Garmin recognises the file as Fitbit data and accepts it for processing.
- A first test with blank activity-minute cells had produced no data after
  about an hour. The current layout fills every cell. Results are pending.
