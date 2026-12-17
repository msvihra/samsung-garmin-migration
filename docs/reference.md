# Reference

Details behind the [README](../README.md) steps. You do not need this page for a
normal migration.

## Recreate the environment

Use Homebrew Python 3.11+ on Apple silicon macOS. This checkout was tested with Python 3.15.3. Run from the project directory. The local path file exposes the source package without installing dependencies.

```sh
python3 -m venv --without-pip .venv
site_dir="$(.venv/bin/python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
printf '%s\n' "$PWD/src" > "$site_dir/garmin_migration.pth"
source .venv/bin/activate
```

For automatic activation, review `.envrc` and the parent workspace file before running `direnv allow .`. The project inherits the Private environment. The offline worker receives only a locale setting.

## Project agents

Open this checkout in Codex and ask for `garmin_offline` for inventory and conversion or `garmin_transfer` for compatibility, upload safeguards and reconciliation. The [six-phase guide](phases.md) includes example prompts and handoff requirements. Both agents use synthetic data for development and tests.

## Interpret the inventory

The local report previews the [24 supported activity mappings](activities.md)
by Samsung code or recognized label. Review these before conversion. Codes with
no verified match are held. No Garmin account access is needed for this check.

- Supply `--cutoff YYYY-MM-DD` only once you know the first local day of Garmin use. It is exclusive. Workouts ending at or across that midnight need review. The inventory still counts every recognized row. The cutoff classifies workouts only.
- Text timestamps without a zone are read as UTC, following Samsung's [field definitions](https://developer.samsung.com/health/android/data/api-reference/com/samsung/android/sdk/healthdata/HealthConstants.Exercise.html). The separate offset only sets the local calendar day used for the cutoff and file names. An embedded zone takes precedence. Use `--assume-timezone ZONE` to set that local day when the offset is missing. No fallback is applied by default. Confirm one workout with a known start time before relying on this.
- Repeated IDs, possible matches by sport, start and duration, and overlapping intervals are separate flags. Counts can overlap. No sessions are discarded. Garmin duplicates remain unchecked.
- The parser looks for recognized headers within the first 12 lines of UTF-8 or BOM-marked UTF-16 tables. It supports comma, semicolon and tab delimiters. If columns differ only by prefix, the `com.samsung.health.` column wins and the others fill empty values. A workout is held as `conflicting columns` if they disagree on a field used for conversion. It checks explicit JSON references by basename, skips ambiguous matches and flags linked files over 32 MiB. Unsupported tables or broken encodings can leave totals incomplete.
- Numeric sport mappings and millisecond durations follow Samsung's [exercise types](https://developer.samsung.com/health/android/data/api-reference/EXERCISE_TYPE.html) and [exercise fields](https://developer.samsung.com/health/android/data/api-reference/com/samsung/android/sdk/healthdata/HealthConstants.Exercise.html). Export layouts can vary. Unknown sports stay under review. Archive categories are counted only.

See [AGENTS.md](../AGENTS.md) for privacy rules and the separate conversion and upload milestones. A successful inventory does not establish Garmin compatibility.

## Samsung and FIT reconciliation

Both `--prepare-import` and `--convert` automatically compare each generated
FIT payload before writing it. This runs offline, with no additional command
or package. Rebuild older batches to get this check. Do not reimport activities
that have already succeeded.

Read the private `reconciliation.json` beside `report.json`. Each hashed
source ID has a `samsung` and a `fit` summary, a status and a list of
differences. Matched entries include the relative FIT filename. Held entries
have no upload file. The report contains health information and timestamps.
Keep it private and out of the upload selection. Workouts excluded before
encoding, including duplicates and cutoff exclusions, are counted separately
in `report.json`. REVIEW can indicate these exclusions even if all generated
files matched.

The check reads the header-normalized Samsung row, independently interprets
its sport and times, and reopens the referenced sensor JSON. It uses the
built-in FIT decoder with separate reference mappings. It checks start and
end in UTC, elapsed and active milliseconds, lap and session totals, calories,
distance and average and maximum heart rate. It compares GPS coordinates,
altitude, heart rate, cadence, distance and speed at each recorded second.
Sample counts appear in the report. Raw routes and individual readings do not.

FIT timestamps drop fractional seconds. Numeric readings may differ by up
to half a FIT unit of precision, such as 0.005 m for distance and 0.1 m for
altitude. Samsung cadence for walking, running, hiking and treadmill is in
steps per minute. FIT stores strides, so it is halved and may differ by one
step. Other sports keep their cadence. A missing value differs from zero. A mismatch or incomplete check
holds that workout while the remaining workouts proceed.

This covers the supported fields only. Explicit incompatible CSV units in
`distance_unit`, `duration_unit` or `calorie_unit` trigger review. Missing
unit metadata still requires checking the export layout. The independent
third-party decoder test uses synthetic fixtures only. `--verify-import`
checks stored files and hashes without reopening the Samsung source.
Garmin acceptance still requires the pilot.

## Conversion rules

The reasons are in [data handling](data-handling.md#why-records-are-converted-this-way).

Only pre-cutoff workouts with stable IDs and usable timestamps are exported. Missing optional references can still produce inventory warnings.
Duplicate IDs, overlaps, uncertain sports and missing or damaged linked files
are held. Workouts that reference no samples keep their summary, with bare
start and end records and no sensor values. Within one second GPS data wins
over live data, then the earliest value is kept. Rows without a supported
field are skipped. A sample up to 10 seconds before the workout is dropped
and an earlier one holds it. Samples after the end are cut. If any is more than
10 seconds late, at least 95% of the samples must be inside the workout. Active time up to 1 second over elapsed time is treated
as rounding. Up to 5 minutes over moves the end to start plus active time.

A heart rate of zero counts as no reading. Impossible readings are dropped.
If they exceed 10% the workout is held, because the units may differ.
Distance stored as steps is added up when it matches the workout total.
For GPS alignment, pair each sensor field with a free GPS slot within five
seconds using its original timestamp. The closest pair wins, then the
earlier reading and the earlier GPS point. An occupied slot leaves other
nearby slots eligible. A reading moves at most once. Unmatched readings
stay at their original FIT second. Readings of the same field cannot pass one another.

Check `samsung.sampled_distance_status` in `reconciliation.json` or the
`sampled_distance` counts for exported activities in `report.json`.

| Status | Meaning |
| --- | --- |
| `verified` | Readings never decrease. The last is within the greater of 20 m and 5% of the total, inclusive, using whole FIT centimetres. |
| `unverified_missing_total` | Readings never decrease and are retained. The source has no total, so the FIT total stays unset. |
| `discarded` | Readings decrease or fail the tolerance. Only the original total is kept if present. |
| `absent` | No usable distance samples were available for the check. |

A matched conversion can have unverified distance. The comparison confirms
the retained readings match the source, even when there is no total to
check against. The `omitted` section counts removed values, moves and
added distance steps.
Daily rows are counted only. Weight has its own [rules](weight.md#rules).

The standard-library codec targets a subset of [FIT activity files](https://developer.garmin.com/fit/articles/file-types/activity.html).
It assumes elapsed and active times in milliseconds, distance in metres,
`calorie` in kcal and GPS coordinates in degrees. Linked JSON lists or
`data` arrays use `start_time` or `timestamp` (epoch milliseconds or ISO time).
Supported sample fields include latitude, longitude, altitude in metres,
heart_rate, cadence, distance and speed in m/s. Times use whole FIT seconds.
The converter checks both CRCs and decodes each message against the expected
wire values. An optional independent check decoded all 1,096 synthetic activities.
Run `.venv/bin/python -B tests/verify_fit.py` to repeat it. This fetches a
hash-pinned test wheel into temporary storage and executes it offline on
synthetic data only. Garmin acceptance remains untested.

## Mock transfer

Run the complete dummy rehearsal without a private export or account.

```sh
.venv/bin/python -B -m unittest discover -s tests -p test_migration.py -v
```

The tests create disposable synthetic sources, batches and mock receipts. They
exercise the macOS worker with temporary paths in place of the production
storage location. The regular CLI always requires the storage checks above.
Use these commands with synthetic data only. They are not part of the import.

For a synthetic source in the verified private location, set the exclusive
cutoff and choose a fresh batch name. The date below is fictional.

```sh
.venv/bin/python -B -m garmin_migration --convert \
  --input "$HOME/GarminMigration/source" --cutoff 2025-02-01 \
  --output "$HOME/GarminMigration/batch-demo" --confirm-private-storage
```

Review the private `report.json` first. REVIEW can accompany a partial batch.
The private version 1 manifest records a hash of the ordered entries, hashed
source IDs, relative filenames, FIT format, validation status and SHA-256
checksums. These detect changes against the manifest and provide no signature.
Keep the directory private and unchanged. An interrupted conversion can leave
an unfinished directory. Preserve it and choose a new batch name for a rerun.

Run a separate offline rehearsal on a reviewed synthetic batch.

```sh
.venv/bin/python -B -m garmin_migration --simulate-upload \
  --batch "$HOME/GarminMigration/batch-demo" --confirm-private-storage
```

The worker has no source or network access. It checks every payload before
the first mock send. It records mock confirmations under the private
`mock-state` directory and skips matching IDs and checksums on reruns.
Changed checksums or pending outcomes stop the rehearsal. The recovery test
models independent confirmation after a timeout. No automatic retry or live
reconciliation is available. OK here means mock success only. Keep live
transfer disabled until the [compatibility prerequisites](compatibility.md)
are satisfied.

## Read-only Garmin overlap check

This check reads only the version 1 batches from `--convert`. It does not
support folders made by `--prepare-import`. A new Garmin account with no
history does not need it.

After preflight passes and a reviewed batch exists, run this optional command
yourself in a private local terminal. Use your own Garmin Connect global
account. See [Garmin's Personal API key instructions](https://developer.garmin.com/gc-developer-program/personal/personal-faq/).
Enter the key only at the hidden prompt. Keep it out of chat, arguments,
environment variables, logs and files.

```sh
.venv/bin/python -B -m garmin_migration --check-garmin \
  --batch "$HOME/GarminMigration/batch-demo" --confirm-private-storage --local-report
```

This is a network operation. The downloader sends the key to Garmin's token
endpoint and uses the returned bearer token to page through activity summaries
on personal.connectapi.garmin.com. It requests all available history including
child activities, without sending Samsung filters or batch content. It has no
source or batch read permission. The program keeps credentials and responses
in memory only. A separate offline worker receives UTC time intervals and
compares them against the checked FIT batch. No files are updated.

REVIEW indicates a time overlap of any sport. Inspect the listed hashed FIT
filenames locally. Adjacent intervals do not overlap. OK means no overlaps
in the returned history. Clock shifts, missing Garmin history and concurrent
account changes can affect results. Repeat after any account changes.
A failed request or invalid summary stops the check. Never interpret a
failed check as clearance. The conversion manifest remains unchecked.
This command cannot upload, edit or delete activities. Account authentication
and real responses remain untested.
