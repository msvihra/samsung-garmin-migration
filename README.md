# Samsung Health to Garmin Connect

A local macOS tool that converts a Samsung Health export into files you import
into Garmin Connect yourself. It runs offline in a sandbox, never uploads
anything, and checks the result against your Garmin account afterwards.

## What it migrates

| Data | Route into Garmin | Result on a real multi-year export |
| --- | --- | --- |
| Workouts, with route, heart rate, cadence and totals | FIT activity files, Import Data | Every workout imported. Sport, durations, distance, calories and heart rate matched Samsung for each one. |
| [Weight and body composition](docs/weight.md): weight, BMI, body fat, body water, muscle mass | FIT weight files, Import Data | Every weigh-in imported and matched field by field. |
| [Daily steps, distance, floors and calories](docs/daily.md) | Fitbit-style CSV, Import Data | In testing. Garmin accepts the file and processes it for up to 24 hours. |

Sleep, all-day heart rate, HRV, stress, SpO₂, breathing rate, skin temperature,
ECG and food have no import route into Garmin. Garmin fills them only from its
own devices, so they stay in the Samsung export.

Workouts the tool cannot convert safely, for example with conflicting clocks or
unknown sports, are held for review instead of guessed.

## Requirements

- macOS on Apple silicon, with Homebrew Python 3.11 or later. The privacy
  sandbox uses macOS `sandbox-exec`.
- A Samsung Health data export (Samsung Health app → Settings → Download
  personal data).
- A Garmin Connect account. For the checks after import, a Garmin
  [Personal API key](https://connect.garmin.com/app/settings/personalApiToken),
  entered only at a hidden prompt.

```sh
git clone https://github.com/msvihra/samsung-garmin-migration.git
cd samsung-garmin-migration
```

Then create the environment as described in the
[reference](docs/reference.md#recreate-the-environment). There are no
dependencies outside the Python standard library.

## Documentation

| Page | What it covers |
| --- | --- |
| [Data location and handling](docs/data-handling.md) | Where files live and why, extraction, `.DS_Store`, conversion decisions, cleanup |
| [Weight](docs/weight.md) | What weight data moves, the rules, and how to prepare and check it |
| [Daily totals](docs/daily.md) | Steps, distance, floors and calories as Fitbit CSV |
| [Garmin acceptance test](docs/garmin-probe.md) | Invented files that show what Garmin accepts |
| [Sport mappings](docs/activities.md) | Samsung types and their Garmin sports |
| [Reference](docs/reference.md) | Setup, report details, conversion rules and optional commands |
| [Garmin compatibility](docs/compatibility.md) | Why uploads are manual |
| [AGENTS.md](AGENTS.md), [phases](docs/phases.md) | Privacy rules and instructions for agents |

For development, see [Contributing](CONTRIBUTING.md), the
[security policy](SECURITY.md) and the [changelog](CHANGELOG.md).

## Before you start

Follow [data location and handling](docs/data-handling.md) to create the private
folder and extract the encrypted zip. Then check the setup.

```sh
.venv/bin/python -B -m garmin_migration --check-isolation
.venv/bin/python -B -m garmin_migration --preflight
```

Both must print `OK`. If `.venv` is missing, see the [reference](docs/reference.md#recreate-the-environment).

Run the reports in your own terminal. Do not record, redirect or share them.

## 1. Look at the export

This reads the export, creates no files and shows workout counts and review flags.

```sh
.venv/bin/python -B -m garmin_migration --dry-run \
  --input ~/GarminMigration/source --confirm-private-storage --local-report
```

`REVIEW` is normal for a full export because it holds far more than workouts.
Check the number of workouts and any sport marked `hold for review`. The
[reference](docs/reference.md#interpret-the-inventory) explains each flag.

For help with an unknown layout, use `--layout-report` instead. It lists column
names and counts without values, dates, file names or IDs. Read it before you
share it. The counts show roughly how much you have recorded.

## 2. Prepare history for manual upload

The cutoff is your first day with Garmin. Workouts on or after it are left out.

```sh
.venv/bin/python -B -m garmin_migration --prepare-import \
  --input ~/GarminMigration/source --cutoff YYYY-MM-DD \
  --output ~/GarminMigration/batch-NAME --confirm-private-storage
.venv/bin/python -B -m garmin_migration --verify-import \
  --batch ~/GarminMigration/batch-NAME --confirm-private-storage
```

Use a new name each time, with lowercase letters, digits and hyphens. The
second command must print `OK`. `REVIEW` from the first one means some workouts
were held.

| In the batch folder | Purpose |
| --- | --- |
| `ready-to-import/000-pilot` | Up to three different workouts to test first |
| `ready-to-import/001-…` and later | Up to 100 workouts each, oldest first |
| `checklist.md` | Tick off each imported folder |
| `report.json` | How many workouts were exported or held, with reasons |
| `reconciliation.json` | Samsung and FIT values for each workout, and every adjustment |

These files contain health data. Upload only the `.fit` files.

## 3. Import the pilot

1. Open [Garmin Connect Web](https://connect.garmin.com/), choose the upload icon
   and **Import Data**. See [Garmin's instructions](https://support.garmin.com/en-GB/?faq=Ht3ZP52Kju075uKvqTqu99&identifier=90675&tab=topics).
2. Upload only the files in `000-pilot`.
3. Compare each workout with Samsung Health. Check the start time, sport,
   duration, distance, route, calories, heart rate and running cadence.
4. Stop if anything is wrong. Delete the pilot from Garmin Connect before
   importing a corrected batch.

## 4. Import the rest

1. Import one numbered folder at a time and tick it in `checklist.md`.
2. If a folder imports only partly, note which workouts are missing and retry
   only those.
3. Stay with one batch. Do not switch to a newer batch after a partial import,
   or workouts may appear twice.

### Check the import

After the last folder, compare Garmin with the batch. Enter your Personal API
key at the hidden prompt.

```sh
.venv/bin/python -B -m garmin_migration --check-garmin-workouts \
  --batch ~/GarminMigration/batch-NAME --confirm-private-storage
```

One isolated worker downloads your Garmin activities and cannot read your
files. A second worker has no network. It matches activities by start time and
compares sport, durations, distance, calories and heart rate. It prints counts
only, and lists each missing workout by folder and file number. Import those
files again. Garmin stores a repeated file only once.

## 5. Import weight

Weight has its own command, batch and pilot. See [weight](docs/weight.md).
It is independent of the workouts, so its order does not matter. Check it
with `--check-garmin-weight`, described there.

## 6. Import daily totals

Steps, distance, floors and calories go in as Fitbit-style CSV files. Test three
days first and check them before the full import. See [daily totals](docs/daily.md).

When everything is confirmed, follow the [cleanup steps](docs/data-handling.md#clean-up).

## Status words

| Exit | Status | Meaning |
| --- | --- | --- |
| 0 | `OK` | The check passed |
| 1 | `REVIEW` | It finished, and something was flagged or held |
| 2 | `INVALID_ARGUMENTS` | Check the options. Reports need an interactive terminal |
| 3 | `STORAGE_BLOCKED` | See [Finder and storage problems](docs/data-handling.md#finder-and-ds_store) |
| 4 | `ISOLATION_BLOCKED` | The sandbox failed, or the run took over 10 minutes |
| 5 | `PROCESSING_FAILED` | A batch is damaged, or the run failed |

## Develop

```sh
.venv/bin/python -B -m unittest discover -s tests
.venv/bin/python -B tests/verify_fit.py
```

Tests use synthetic data only. The second command downloads a pinned decoder
and checks the FIT files independently. Never put real records in tests.

## Credits

- The daily CSV layout follows two Samsung converters:
  [FromSamToGarm](https://github.com/PhilippImhof/FromSamToGarm) by
  PhilippImhof and [samsung-health-to-garmin](https://github.com/joaoruimatos/samsung-health-to-garmin)
  by joaoruimatos. No code was copied from either.
- Samsung's [exercise type table](https://developer.samsung.com/health/android/data/api-reference/EXERCISE_TYPE.html)
  and Garmin's [FIT SDK](https://developer.garmin.com/fit/) profile define the
  sport mappings.
- [fitdecode](https://pypi.org/project/fitdecode/) decodes the FIT files in the
  independent check.

This project is not affiliated with Samsung or Garmin. Samsung Health, Garmin
Connect and Fitbit are trademarks of their owners.

## Licence

[MIT](LICENSE)
