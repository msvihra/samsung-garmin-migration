# Garmin acceptance test

Invented files that show what Garmin Connect accepts and how it displays it.
They contain no real data. Build them with:

```sh
.venv/bin/python -B tests/garmin_probe.py
```

The files go to `build/garmin-probe/`, which Git ignores. All dates are in
March 2020, so the entries are easy to find and delete and stay out of current
training metrics. Times are 08:00 or 18:00 UTC, which is 09:00 or 19:00 in
Central European time.

## Workouts

| File | Date | Sport | Time | Distance | kcal | HR avg/max | Cadence |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P1-run-gps | 2 Mar | Running | 10:00 | 1.23 km | 123 | 141/159 | 166 spm |
| P2-walk-gps | 3 Mar | Walking | 20:00 | 1.50 km | 88 | 101/112 | 110 spm |
| P3-indoor-rowing | 4 Mar | Indoor rowing | 12:00 | none | 99 | 131/150 | 26 strokes |
| P4-other-summary-only | 5 Mar | Other | 15:00 | none | 77 | 111/128 | none |
| P5-treadmill | 6 Mar | Running, treadmill | 15:00 | 2.00 km | 166 | 144/160 | 168 spm |
| P6-swimming-summary-only | 7 Mar | Swimming | 25:00 | 500 m | 222 | 122/138 | none |
| P7-cycling-gps | 8 Mar | Cycling | 30:00 | 9.88 km | 333 | 133/155 | 85 rpm |
| P8-strength-summary-only | 9 Mar | Strength training | 30:00 | none | 111 | 105/140 | none |
| P9-hiking-gps | 14 Mar | Hiking | 40:00 | 2.22 km | 244 | 117/135 | 104 spm |
| P10-mtb-gps | 15 Mar | Mountain biking | 35:00 | 7.78 km | 355 | 138/166 | 72 rpm |
| P11-indoor-cycling | 16 Mar | Indoor cycling | 25:00 | none | 211 | 127/149 | 92 rpm |

GPS workouts have a straight route heading north. Workouts with samples have a
heart rate chart that varies by ±3 bpm.

## Weight

| File | Local time | Weight | BMI | Body fat | Water | Muscle | BMR |
| --- | --- | --- | --- | --- | --- | --- | --- |
| W1-weight-only-no-height | 10 Mar 07:00 | 79.9 kg | not in file | none | none | none | none |
| W2-full | 11 Mar 07:00 | 77.7 kg | 24.8 | 22.2% | 57.1% | 33.3 kg | 1,666 |
| W3-full-same-day-evening | 11 Mar 19:00 | 78.8 kg | 25.2 | 23.3% | 57.7% | 33.4 kg | 1,677 |
| W4-weight-only-earlier-height | 12 Mar 07:00 | 76.6 kg | 24.5 | none | none | none | none |

## Run the test

1. Build the files with the command above.
2. Import everything in `build/garmin-probe/workouts` and
   `build/garmin-probe/weight` through **Import Data** in Garmin Connect Web.
   Then import `P1-run-gps.fit` and `W2-full.fit` a second time.
3. Create a Personal API key under
   [Garmin Connect settings](https://connect.garmin.com/app/settings/personalApiToken).
4. Run this in your own terminal and enter the key at the hidden prompt:

   ```sh
   .venv/bin/python -B -m garmin_migration --probe-garmin
   ```

With the Bitwarden CLI, pipe the key in instead. Bitwarden asks for your master
password, and the key never appears on screen or in your shell history:

```sh
bw get password "Garmin Personal API key" --session "$(bw unlock --raw)" \
  | .venv/bin/python -B -m garmin_migration --probe-garmin
```

Do not export `BW_SESSION` in direnv or your shell profile. It unlocks the whole
vault for every process in that shell, including agents.

Add `--cutoff YYYY-MM-DD` to also count every activity and weigh-in in the
account before that date. It prints only the two numbers. Before the real
import both should be 0. Afterwards they should match the exported counts in
the two `report.json` files.

The command only reads. The key goes only to an isolated worker that can reach
the network and nothing else. The worker asks Garmin for March 2020 only,
discards anything outside that month, and prints only measurement fields.
IDs, names, devices, locations and descriptions are removed. The output holds
only the invented test values, so it is safe to share.

## Questions

1. Does Import Data accept every file?
2. Do the sport, time, distance, calories and heart rate match the table?
3. Is running and walking cadence shown in steps per minute as above, or halved
   or doubled?
4. Do the summary-only workouts import and show their totals?
5. Do hiking, mountain biking and indoor cycling keep their Garmin type?
6. Do both weigh-ins on 11 March appear?
7. Which body composition fields does Garmin show?
8. Does W1 get a BMI from the profile height, or none?
9. Does importing P1 and W2 a second time create duplicates or get rejected?

## Results

Run on 2026-12-17 with P1–P8, a treadmill file as fitness equipment, the same
file as running → treadmill (then P5b), and W1–W4.

| Question | Result |
| --- | --- |
| 1. Accepted | All 13 files imported through Import Data. |
| 2. Values | Sport, local time, duration, distance, calories and average and maximum heart rate all match. |
| 3. Cadence | Running 166, walking 110 and treadmill 168 spm, so halving steps to strides is right. Rowing shows 26 strokes and cycling 85 rpm. |
| 4. Summary only | Other, swimming and strength import with their totals. |
| 5a. Hiking, mountain biking, indoor cycling | Stored as `hiking`, `mountain_biking` and `indoor_cycling` with matching values. Hiking cadence 104 spm, bike cadence 72 and 92 rpm. |
| 5. Treadmill | Fitness equipment / treadmill became generic `fitness_equipment` and showed cadence 84. Running / treadmill became `treadmill_running` with 168. The mapping is now running / treadmill. |
| 6. Two weigh-ins in a day | Both kept. |
| 7. Body composition | Weight, BMI, body fat, body water and muscle mass are stored. BMR is not. |
| 8. BMI without height | Garmin does not calculate one. W1 has no BMI. |
| 9. Second import | A repeated run and a repeated weigh-in were each stored once. |

Other findings:

- Garmin replaces the altitude of GPS workouts with its own elevation data
  (elevation correction). It can be turned off per activity.
- Imported workouts can set personal records.
- Indoor and summary-only workouts show a moving time of zero.
- `--probe-garmin` first counted each day's latest weigh-in twice, because the
  response repeats it. It now reads only the full list.

P9–P11 were imported in a second round. Every sport in the real export has now
been through Garmin.

## Clean up

Delete every workout and weigh-in from March 2020 afterwards. Check that the
profile weight did not change to a test value.
