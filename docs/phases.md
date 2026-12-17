# Garmin migration phases

Open Codex in the `samsung-garmin-migration` checkout. In a [trusted project](https://developers.openai.com/codex/config-basic/), ask for either [custom agent](https://developers.openai.com/codex/subagents/) by name. If the roles are unavailable, explicitly ask Codex to use the linked instructions for a one-time agent.

- [garmin_offline](../.codex/agents/garmin_offline.toml) handles inventory, conversion and validation.
- [garmin_transfer](../.codex/agents/garmin_transfer.toml) handles compatibility, transfer and recovery.

Each request covers one assignment. Both agents may work concurrently on independent files. The parent coordinates changes to the CLI, shared contracts and top-level guides.

| Phase | Owner | Completion criteria |
| --- | --- | --- |
| 1. Inventory | `garmin_offline` | Read-only synthetic dry runs handle incomplete data, time zones, duplicates and review flags. Agent output contains fixed codes only. |
| 2. Compatibility | `garmin_transfer` | The [compatibility review](compatibility.md) distinguishes local tooling from direct transfer for each format. Unknowns remain blocked. |
| 3. Activities | `garmin_offline` | After tooling review, synthetic FIT files round-trip through a decoder. Check samples, summaries and time boundaries. |
| 4. Daily and body metrics | `garmin_offline` | Confirm each schema before generation. Test each CSV independently. Document excluded fields and unsupported formats. |
| 5. Uploader | `garmin_transfer` | With a synthetic batch contract, prove isolation, recipient checks, checksum verification, authentication failure handling and safe retries using mocks. |
| 6. Pilot and reconciliation | `garmin_transfer` | Rehearse recovery with synthetic batches. Keep live execution pending until the user runs each verified batch locally and reconciles the results. |

## Assign work

> Spawn two agents. Have one follow `.codex/agents/garmin_offline.toml` for Phase 1 and the other follow `.codex/agents/garmin_transfer.toml` for Phase 2. Report test results and format decisions.

> Have garmin_offline review Phase 1 for missing test cases and report what still blocks Phase 3.

> Have garmin_transfer refresh Phase 2 from public sources and give a separate transfer decision for each format.

> Have garmin_offline implement Phase 3 with synthetic workouts using the reviewed FIT tooling.

## Handoff

Agree on a versioned batch contract before integrating phases 3–5. Use synthetic examples with a batch ID, format, relative payload name, stable record ID, checksum and validation status. The uploader must reject unsupported versions, absolute paths, path escapes, unapproved fields and changed files. Conversion success never counts as import success.

Exchange only synthetic examples, code and public research. Keep real records, manifests and reconciliation state on the Mac. No agent may perform a live import. Read [AGENTS.md](../AGENTS.md) before changing any data boundary.

## Verification

For code changes, run the following from the project root using synthetic fixtures.

```sh
.venv/bin/python -B -m garmin_migration --check-isolation
.venv/bin/python -B -m unittest discover -s tests -v
```

If the outer runner prevents macOS sandbox startup, report the failure and rerun in a permitted local session with the application sandbox intact. For research, check source links and distinguish confirmed facts from pending account checks. End each assignment with what changed, what passed, what remains blocked and what the other agent needs.
