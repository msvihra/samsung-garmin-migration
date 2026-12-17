# Weight and body composition

`--prepare-weight` converts every Samsung weigh-in before the cutoff into its
own FIT weight file. On a real export of several years, every weigh-in was
imported and `--check-garmin-weight` matched each one to Samsung, field by
field.

## What moves to Garmin

| Samsung column | Garmin field | Conversion |
| --- | --- | --- |
| `weight` | Weight | None. Samsung stores kilograms. |
| `weight` and height | BMI | Weight ÷ height². Samsung's `bmi` column is empty. |
| `body_fat` | Body fat | None. It is a percentage. |
| `total_body_water` | Body water | Samsung stores kilograms. Garmin wants a percentage of weight. |
| `skeletal_muscle_mass` | Skeletal muscle mass | None. It is in kilograms. |
| `basal_metabolic_rate` | Basal metabolic rate | None. It is in kcal per day. Garmin ignores it on import. |

These stay in the Samsung archive:

- Fat-free mass and body fat mass. Garmin has no field for them, and both
  follow from weight and body fat.
- Body composition goals and comments.
- Bone mass and visceral fat. Samsung did not record them.

## Rules

- **Every weigh-in is kept** with its own time, so days with several
  weigh-ins keep all of them. Garmin's scales also upload one file per
  weigh-in.
- **The local day decides the cutoff.** The weigh-in time is UTC and
  `time_offset` gives the local day, the same as for workouts.
- **BMI height:** BMI uses the height stored with the weigh-in. Without one,
  it uses the latest earlier height from a weigh-in or the separate height
  table. Without an earlier height, BMI is left out. A height is never guessed.
- **Missing values** are left out of the file, never written as zero.
- **Implausible values hold the weigh-in.** The limits are weight 20–300 kg,
  height 100–250 cm, body fat 2–75%, water 20–80% of weight, muscle 5–100 kg
  and lighter than the body, and BMR 500–5,000 kcal.
- **Held weigh-ins:**
  - rows that repeat an ID,
  - rows without an ID or a usable time,
  - rows with columns that disagree,
  - rows with a unit other than kilograms.
- **Same second:** two weigh-ins in the same second are kept once if they
  agree and held if they differ.
- **Value check:** every file is decoded again and compared with its Samsung
  row. A mismatch holds the weigh-in.

## File format

Each file holds a FIT `file_id` of type weight and one `weight_scale` message
with the fields above. The [independent decoder check](reference.md#conversion-rules)
reads them with a second FIT library. Garmin does not document importing weight
files, but [Weight2Fit](https://github.com/SukkaW/Weight2Fit),
[Garmin-Body-Comp-Upload](https://github.com/eclat-shubh/Garmin-Body-Comp-Upload)
and [fitdays-to-garmin](https://github.com/rignaneseleo/fitdays-to-garmin)
report that Garmin Connect accepts them.

The earlier CSV route was dropped. It carries only weight, BMI and body fat,
keeps one value per day, and a later import of the same day overwrites it.

## Prepare

```sh
.venv/bin/python -B -m garmin_migration --prepare-weight \
  --input ~/GarminMigration/source --cutoff YYYY-MM-DD \
  --output ~/GarminMigration/batch-weight-NAME --confirm-private-storage
.venv/bin/python -B -m garmin_migration --verify-import \
  --batch ~/GarminMigration/batch-weight-NAME --confirm-private-storage
```

The batch looks like a workout batch: `000-pilot`, folders of up to 100 files,
`checklist.md`, `report.json` and `reconciliation.json`. The report counts
weigh-ins, held and excluded rows, each Garmin field and where each BMI height
came from.

## Import the pilot

The pilot holds two full weigh-ins from the same day and one weigh-in with
weight only.

1. In Garmin Connect Web, choose the upload icon and **Import Data**, then upload
   the three files in `000-pilot`. If Garmin rejects them, try **Health Stats →
   Body Composition** and its import button.
2. Open each date and compare with Samsung Health:
   - weight,
   - BMI,
   - body fat,
   - body water,
   - skeletal muscle mass,
   - the time of each weigh-in.
3. Check that both weigh-ins of the same day appear.
4. Check that the weight-only weigh-in shows no body fat. A zero would be wrong.
5. Stop if anything is wrong. Delete the pilot weigh-ins in Garmin Connect
   before importing a corrected batch.

Then import the numbered folders one at a time, as for workouts.

## Check after import

```sh
.venv/bin/python -B -m garmin_migration --check-garmin-weight \
  --batch ~/GarminMigration/batch-weight-1 --confirm-private-storage
```

Enter the Personal API key at the hidden prompt. One isolated worker downloads
every Garmin weigh-in and has no access to your files. A second worker has no
network. It matches the weigh-ins to the batch by time and compares weight, BMI,
body fat, body water and muscle mass with the Samsung values recorded in
`reconciliation.json`. Weigh-ins on or after the cutoff are ignored.

It prints counts only: weigh-ins matched, missing, duplicated or extra in
Garmin, and for each field how many are the same, differ, are missing or
appear where Samsung had none. `OK` means everything matched. `REVIEW` means
some count needs a look. Garmin does not store BMR, so it is not compared.

## Garmin test results

The [acceptance test](garmin-probe.md#results) with invented files showed:

- Weight, BMI, body fat, body water and skeletal muscle mass are stored.
- BMR is ignored. It stays in the Samsung archive.
- Garmin does not calculate a missing BMI from the profile height.
- Two weigh-ins on one day are both kept.
- A weigh-in imported twice was stored once.
- Body fat and body water are kept to one decimal, so they can move by up to
  0.05 from the file.

## Real import

- Every weigh-in arrived, with weight, BMI, body fat, body water and muscle
  mass within the rounding above.
- A few weigh-ins were missing after the first pass. The check listed them by
  folder and file number, and importing those files again fixed it without
  duplicates.
- Import each folder once anyway, and use the check to find gaps.
