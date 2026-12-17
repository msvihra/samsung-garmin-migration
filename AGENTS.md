# Samsung Health to Garmin Connect migration

## Goal and scope

Build a local Python CLI for a one-time migration from Samsung Health on Android to Garmin Connect, run on macOS. Preserve the original export and protect any data already recorded by Garmin.

Workouts and weight have been converted, imported by hand and verified field by field against a real export. Daily totals are in testing. See README.md for what the tool does and the current CLI, and [data handling](docs/data-handling.md) for data locations and the reasons behind the conversion rules. A maintainer may keep a private progress log in `docs/status.md`. Git ignores it. Keep code, documentation and CLI output in English. Discuss progress with the user in English.

## Project agents

When the user requests delegation, use [the phase guide](docs/phases.md) to scope the assignment. `garmin_offline` owns phases 1, 3 and 4. `garmin_transfer` owns phases 2, 5 and 6. Keep shared CLI and contract edits coordinated. Both agents develop and test with synthetic data only. Neither agent may authenticate or execute a live migration.

## Mandatory privacy boundary

The original Samsung Health export must stay on the user's Mac. The only permitted disclosure of migration data is a direct transfer of selected, validated records to the user's own Garmin Connect account from that Mac. For this one-time activity migration, the user will personally select validated FIT files in Garmin Connect Web. Agents and scripts must stop at offline preparation. This rule applies to every phase, including debugging and recovery.

### Agent responsibilities

- Build and test using synthetic fixtures. For real data, invoke the local CLI in a local session only. If only a remote runner is available, limit work to synthetic tests and provide the local command. Never ask the user to attach, paste or sync an export.
- Never inspect real files with agent tools, print sample rows, take screenshots of records or send records, derived data or credentials to a model. Only the local process may parse or validate them. The agent may receive a fixed status code and a non-sensitive diagnostic code. The user may also choose to share the `--layout-report` output, which holds column names and counts only. Agents must not run it on real data unless the user allows aggregate counts and column names for that session. Run any such check inside the app's sandbox and never print dates, values, file names or IDs. Keep detailed counts, dates, filenames, GPS points, identifiers and error details in the local user interface or private local reports only.
- Do not use cloud workspaces, hosted converters, third-party sync services, remote CI, telemetry or crash reporting for real data. Prepare and review dependencies before exposing data to the runtime.

### Offline processing

- Use local, non-synced storage outside the repository for the export, staging area, temporary files, reports, manifests and backups. Exclude cloud backup, shared volumes and network mounts. Reject unsafe paths, symlink escapes and overlapping input and output directories. Use owner-only permissions and add repository ignore rules as a secondary safeguard.
- Treat the entire export as read-only. Never alter, move, rename or delete it. Keep raw and derived data out of Git and out of system and shell logs.
- Run inventory, deduplication, conversion, validation and batch preparation locally with outbound network access denied. Enforce this outside the Python process as well. If isolation cannot be verified, stop before reading real data.
- Keep the data processor separate from the uploader. The processor has no Garmin credentials. Grant the uploader access only to the selected validated batch and the minimum local state needed for its transfer. Deny it access to the source export and unrelated files.

### Direct Garmin transfer

- Keep any scripted transfer in mock mode. No upload during inventory, conversion, validation, tests or a dry run. No agent-operated browser upload, automatic background sync or cloud-based agent transfer. Use a separate invocation for each selected batch.
- Verify a direct upload method for each format and the target account before enabling it. Allow only the required Garmin authentication and Garmin Connect destinations over verified HTTPS. Restrict outbound access, check redirects and refuse unexpected hosts. Never send records to authentication endpoints. Do not use external relays.
- Authenticate locally through a secure user prompt or local credential store. Keep secrets, MFA, cookies and tokens out of prompts to the agent, CLI arguments, source files, logs and version control.
- Select only reviewed, allowlisted fields. Recheck each staged file against the approved local manifest and checksum. Send only the required converted payload and protocol metadata. Never upload the original archive, raw Samsung files, reports, logs or manifest.
- Copy new records only. Do not delete, update or overwrite existing Garmin records. Skip known duplicates and hold ambiguous matches for local review. Record confirmed successes locally. On a timeout or unknown result, reconcile with Garmin before retrying.
- If a safe direct transfer cannot be verified for a format, mark it blocked and retain it locally. Do not fall back to another service. The user's manual FIT import is the only browser exception. Verify FIT and CSV independently. A web import feature does not establish programmatic upload support.

## First milestone — inventory and dry run

- [x] Create an isolated Python environment and a minimal CLI. Document setup for macOS in README.md.
- [x] Detect the main exercise CSV, linked sensor and route JSON files, daily summaries and body measurements. Identify columns by header. Account for metadata rows, encoding, changing file names and auxiliary exercise tables.
- [x] Implement a read-only dry run. Show counts by category and sport, missing fields, unmatched sensor files, duplicates, overlaps and unsupported types only in a local user session. In agent mode, return fixed status codes only. Write no output files in this mode.
- [x] Identify the first day of Garmin use with the user. Do not guess it from the project date. Use an exclusive local cutoff date. Only include earlier records in the first batch. Flag workouts spanning the cutoff for review.
- [x] Respect source offsets and time zones. Apply a fallback zone (`--assume-timezone`) only when the user supplies one. Flag ambiguous timestamps and test daylight-saving changes, midnight boundaries and travel.
- [x] Prefer stable source IDs for deduplication. Use sport, start time and duration to flag possible duplicates when IDs are missing. Never silently discard distinct sessions. Without existing Garmin records, report cross-account duplicates as unchecked.

CLI contract for the first milestone after local storage verification (see README.md)

```sh
python3 -m garmin_migration --input "$SAMSUNG_EXPORT" --dry-run --agent-safe --confirm-private-storage
```

The inventory must work before a cutoff is known. Require an explicit cutoff and separate output path for conversion. Make agent-safe output the default. Keep mock transfer and read-back checks independent of the export path.

There is no upload command. The user imports the prepared folders in Garmin Connect Web.

## Conversion priorities

| Input | Target | Verification |
| --- | --- | --- |
| Walking, running, hiking, cycling and MTB | One FIT file per workout | Verify sport, start, duration, distance, calories, GPS, heart rate, elevation and cadence where available. |
| Strength training and cardio | FIT with reviewed sport mappings | Preserve available summaries and samples. Flag uncertain mappings. Never invent sets, repetitions, weights or sensor samples. |
| Daily steps, distance, floors, calories and active minutes | Optional Fitbit-style CSV | Verify direct upload support before a small pilot. Samsung active minutes may differ from Garmin intensity minutes. |
| Weight, BMI, body fat, body water, skeletal muscle mass and BMR | FIT weight files, one per weigh-in (`--prepare-weight`) | Verify units, dates and availability. Keep missing values distinct from zero. See [weight](docs/weight.md). |
| Sleep, all-day heart rate, HRV, stress and SpO₂ | Archive only for the initial version | Count available records and explain exclusions. Do not synthesize Garmin-specific scores. |

Treat Fitbit-style CSV conversion as an unofficial compatibility workaround. Confirm the current Garmin import schema before generating any CSV. Report incomplete rows separately when required values are absent. Do not count individual workouts again in daily summaries.

## Validation and release

Checked items describe implemented checks or documented rehearsals. Repeat
the [synthetic checks](CONTRIBUTING.md) for each release. The account owner
reviews each live pilot separately.

- [x] Test malformed rows, absent GPS or heart rate, sparse sensor samples, duplicate IDs, unknown sport codes, units, time zones and cutoff boundaries using synthetic data.
- [x] Decode every generated FIT file and verify its integrity, sport, timestamps and totals against the source. Validate CSV headers, date formats, units and numeric precision.
- [x] Make reruns idempotent. Use a private local manifest and stable identifiers. Keep conversion status separate from confirmed Garmin import status. Never overwrite an existing batch silently.
- [ ] Reconcile input totals by category with exported, skipped, pending-review and failed records. Keep a redacted local report with reasons for exclusions.
- [x] Use synthetic canary values to test that agent output, exceptions and logs disclose no data. Verify denied network access for offline processing and denied source access for the uploader.
- [x] Test uploads with synthetic files and a mock transport. Reject off-list redirects, unexpected recipients, changed checksums and unverified formats. Cover duplicates, expired authentication, timeouts and safe resumption.
- [ ] Stage a small pilot with one GPS workout and one indoor workout if available. Test daily and weight records separately only if direct transfer is verified. The user checks the manual FIT pilot in Garmin Connect before proceeding to other batches.
- [x] Document local execution, isolation checks, mock transfer, verification, duplicate handling and recovery. Preserve the original export and a private record of each batch.

## References

Review upstream code, dependencies, licenses and data handling before reuse. Third-party scripts are candidates for evaluation.

- [Samsung Health personal data export](https://www.samsung.com/us/support/answer/ANS10001379/)
- [Garmin activity import](https://support.garmin.com/en-US/?faq=Ht3ZP52Kju075uKvqTqu99)
- [Garmin Fitbit CSV import](https://support.garmin.com/en-IE/?faq=HfJ4xPchdD3cmZ2qtDpOR8)
- [Garmin FIT Python SDK](https://github.com/garmin/fit-python-sdk)
- [Samsung Health to Garmin FIT converter](https://github.com/joaoruimatos/samsung-health-to-garmin)
- [FromSamToGarm](https://github.com/PhilippImhof/FromSamToGarm)
