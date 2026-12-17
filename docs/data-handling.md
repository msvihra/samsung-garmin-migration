# Data location and handling

Where the Samsung data lives, why it lives there and why the converter treats
it the way it does. The [README](../README.md) has the commands.

## Where things are

| Location | Contents | Encrypted | Keep |
| --- | --- | --- | --- |
| `data/` in this project | The original password-protected Samsung zip | Yes | Until the import is checked, plus a second copy elsewhere |
| `~/GarminMigration/source/` | The extracted copy that the app reads | No | Delete after the import is checked |
| `~/GarminMigration/batch-*/` | Converted FIT files, reports and checklist | No | Delete after the import is checked |

Only the zip belongs in `data/`. Git ignores that folder, but an extracted copy
there is unencrypted, is not excluded from backups and cannot be read by the app.

## Why a separate private folder

- **Health data stays out of the project.** Editors, agents, search indexes and
  Git all work in the project folder. Keeping records elsewhere means a mistake
  there cannot publish them.
- **One fixed path.** The app reads only `~/GarminMigration/source`. A mistyped
  path cannot expose another folder to it.
- **No unencrypted backups.** The folder is excluded from Time Machine. The
  encrypted zip is the copy to back up. The app cannot detect cloud sync, so
  keep `~/GarminMigration` out of iCloud Drive and similar services.
- **Owner-only permissions.** Other accounts on the Mac cannot read the records.
  The app stops if any file or folder is open to others.
- **The original is never changed.** The app has read-only access to the source
  and writes only to a new batch folder. If anything goes wrong, extract again.

## Extract the export

Samsung encrypts the zip with AES-256 using the password chosen at download.
Run this in your own terminal and type the password at the prompt.

```sh
mkdir -m 700 ~/GarminMigration ~/GarminMigration/source
tmutil addexclusion ~/GarminMigration
cd ~/Projects/Private/samsung-garmin-migration
.venv/bin/python -B -m garmin_migration --preflight
(umask 077; tar -xf data/*.zip -C ~/GarminMigration/source)
```

`umask 077` creates the files with owner-only permissions. Double-clicking the
zip in Finder extracts it into `data/` with open permissions. If that happens,
move the extracted folder and restrict it. Leave the zip where it is.

```sh
find data -mindepth 1 -maxdepth 1 -type d -exec mv -n {} ~/GarminMigration/source/ \;
chmod -R go= ~/GarminMigration/source
```

## Finder and .DS_Store

Finder writes a hidden `.DS_Store` file into folders it opens. It stores view
settings such as icon positions and is readable by other accounts. The
permission check used to stop with `STORAGE_BLOCKED` each time Finder was open
on the folder, even though no record was exposed.

The app now skips regular files with that exact name. It never opens them, and
`--verify-import` ignores them in the numbered folders. A link with that name
is still refused, as is any other file with open permissions. There is no need
to delete `.DS_Store`. Do not select it for upload.

If `STORAGE_BLOCKED` still appears, check these in order.

1. `--preflight` must print `OK`. It checks the folder and backup exclusion.
2. `find ~/GarminMigration -perm +077 ! -name .DS_Store | wc -l` must print 0.
   Otherwise run the `chmod` command above.
3. The batch name must be new. The app never overwrites an earlier batch.

## Why records are converted this way

These rules come from the structure of a real export. The limits are at the top
of `samples.py` and repeated in `reconcile.py`, which checks every result
separately.

| Finding | Rule | Reason |
| --- | --- | --- |
| Other Samsung tables also have exercise, time and duration columns. | Only `com.samsung.shealth.exercise` provides workouts. | Goals and routes looked like workouts and caused false overlaps that held real ones. |
| Sensors often keep recording after a workout ends. | Cut the tail if at least 95% of the samples are inside the workout. | A short tail is harmless. A large one may mean a wrong clock or file, so the workout is held. |
| Samsung sometimes stores an end time earlier than the active time allows. | Use start plus active time if the gap is at most 5 minutes. | Active time cannot exceed elapsed time, and the sensors recorded up to that later end. `reconciliation.json` shows each change as `end_moved_later_ms`. |
| Samples start with the workout. | Hold it if a sample is more than 10 seconds early. | An early sample would suggest a time zone error. |
| Distance is usually stored as steps between samples. | Add the steps up if they match the total within 5% or 20 m. | FIT expects a running total. Without a match the meaning is unclear, so only the total is kept. |
| Samsung uses type 0 for custom or unspecified workouts. | Import as Other. | The activity is real but its sport is unknown. Guessing would be wrong. |
| Samsung's swimming type does not say pool or open water. | Import as general swimming. | Lengths and strokes are not invented. |
| Garmin Connect rejected files with 15,659 records or more and accepted 14,699. | Above 14,700 records, keep readings at least 2 seconds apart, widening the gap if needed. The last reading stays. | Totals come from the Samsung summary and are unchanged. The route and charts look the same, and Garmin watches often record every few seconds too. `reconciliation.json` shows `thinned_records` and `thinned_seconds`. |

## What an agent may see

Agents get status words by default. The user may allow aggregate counts and
column names for a session. Such checks must run inside the app's sandbox,
which blocks the network, and must not print dates, values, file names or IDs.

## Clean up

Wait until every folder in `checklist.md` is confirmed in Garmin Connect. Then
delete `~/GarminMigration` yourself. Keep the encrypted zip and its password.
Sleep, HRV, stress and similar records exist only there.
