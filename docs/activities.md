# Samsung activity types and Garmin FIT

The mapping controls the sport and sub-sport in the FIT session. Connect
chooses the display label after import. A successful decode confirms the
file fields. Check the displayed labels in the pilot before continuing.

Sources are Samsung's [legacy numeric exercise types](https://developer.samsung.com/health/android/data/api-reference/EXERCISE_TYPE.html),
its [current named exercise types](https://developer.samsung.com/health/data/api-reference/-shd/com.samsung.android.sdk.health.data.request/-data-type/-exercise-type/-predefined-exercise-type/index.html)
and the [Garmin FIT profile](https://github.com/garmin/fit-python-sdk/blob/main/garmin_fit_sdk/profile.py).
Numeric codes are from the legacy scheme only. Newer SDK names do not
establish numeric IDs or guarantee which layout a downloaded export uses.

The [Garmin acceptance test](garmin-probe.md#workouts) exercised 11
mappings with invented workouts imported into Connect. These are marked
**Observed**. The other 13 are marked **Pending** until a Garmin read-back
confirms the type. The independent decoder checks all 24 FIT mappings.

| Samsung input examples | Intended activity | FIT sport / sub-sport | IDs | Connect |
| --- | --- | --- | --- | --- |
| 1001 | Walking | walking / generic | 11/0 | Observed |
| 1002 | Running | running / generic | 1/0 | Observed |
| TRACK_RUNNING | Track running | running / track | 1/4 | Pending |
| 13001 | Hiking | hiking / generic | 17/0 | Observed |
| 11007, BIKING | Cycling | cycling / generic | 2/0 | Observed |
| 13004, MOUNTAIN_BIKING | Mountain biking | cycling / mountain | 2/8 | Observed |
| 15003, STATIONARY_BIKING | Indoor cycling | cycling / indoor_cycling | 2/6 | Observed |
| 15004, ROWING_MACHINE | Indoor rowing | fitness_equipment / indoor_rowing | 4/14 | Observed |
| 15005 | Treadmill | running / treadmill | 1/1 | Observed |
| 15006 | Elliptical | fitness_equipment / elliptical | 4/15 | Pending |
| 15002, WEIGHT_MACHINE, strength training | Strength training | training / strength_training | 10/20 | Observed |
| cardio | Cardio | training / cardio_training | 10/26 | Pending |
| 10001 | Stretching | training / flexibility_training | 10/19 | Pending |
| 9002 | Yoga | training / yoga | 10/43 | Pending |
| 9001 | Pilates | fitness_equipment / pilates | 4/44 | Pending |
| 16001 | Cross-country skiing | cross_country_skiing / generic | 12/0 | Pending |
| 16002, 16008 | Downhill or alpine skiing | alpine_skiing / generic | 13/0 | Pending |
| 16007 | Snowboarding | snowboarding / generic | 14/0 | Pending |
| 16004 | Ice skating | ice_skating / generic | 33/0 | Pending |
| 11001 | Inline skating | inline_skating / generic | 30/0 | Pending |
| 14007 | Kayaking | kayaking / generic | 41/0 | Pending |
| 6002 | Tennis | tennis / generic | 8/0 | Pending |
| 14001 | Swimming | swimming / generic | 5/0 | Observed |
| 0 | Custom or unspecified, shown as Other | generic / generic | 0/0 | Observed |

## Decisions to check locally

- The interactive dry run shows each recognized code or label, the intended
  activity, the two FIT IDs and a count. It groups arbitrary text under
  "unrecognized label". Unknown short numeric codes remain visible locally.
  Counts include records that may later fail conversion checks.
- No sport is inferred from speed, missing GPS, activity titles or routes.
  Treadmill can include walking and jogging, so 15005 uses the running / treadmill mapping.
  Weight-machine sessions use the broader strength category with no invented
  sets, weights or reps. Cardio requires an explicit label.
- Custom or unspecified workouts (0) become Other. Unknown codes remain held.
  Samsung's swimming code does not identify pool or open water, so it stays general. Circuit training and aerobics are not assumed to be
  cardio. The older code 14010 has an ambiguous rowing description, so only
  the dedicated 15004 code and explicit indoor labels use indoor rowing.
- The mappings are covered by the synthetic rehearsal and independent decoder.
  Support here covers sport classification and existing general metrics.
  It does not add sport-specific details like ski runs or rowing strokes.
