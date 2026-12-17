# Phase 2 Garmin compatibility

Reviewed 2026-12-16 using public sources only. **Programmatic uploads remain blocked for all three formats.** No account, credentials, private records or live transfer endpoints were used.

Garmin lists [personal access](https://developer.garmin.com/gc-developer-program/overview/) as pull-only. Its [Personal API reference](https://developer.garmin.com/gc-developer-program/personal/swagger-docs/) lists retrieval operations for activities, daily summaries and weight. These could help reconcile duplicates locally. The [business Activity API](https://developer.garmin.com/gc-developer-program/enterprise/activity-api/) describes delivery of device data from Garmin to integrations. None of these sources establishes a way for this account to create historical records programmatically.

For historical activities, the user chose local FIT preparation and personal
selection of each folder in Garmin Connect Web. See the [manual workflow](../README.md#2-prepare-history-for-manual-upload).
The CLI creates no browser session. Its 100-file groups use the low end of
[Garmin's guidance for account transfers](https://support.garmin.com/zh-HK/?faq=mZi3iyunkt3VSzheytHbz7).
A pilot of up to three files checks compatibility with converted Samsung data before bulk import.

## Current workflow

The owner imported and checked activity and weight FIT files manually.
[Daily CSV](daily.md) is experimental. Its values still need confirmation
after processing. The tool has no live upload command. The rest of this
page records the original research and the decisions it informed.

## Initial decisions by format

| Payload | Evidence | Next decision |
| --- | --- | --- |
| Activity FIT | [Garmin’s web importer](https://support.garmin.com/en-CA/?faq=Ht3ZP52Kju075uKvqTqu99) accepts FIT activities. | Prototype offline after reviewing tooling. Require evidence of a direct completed-activity write operation before a pilot. |
| Daily CSV | [Fitbit import guidance](https://support.garmin.com/en-IE/?faq=HfJ4xPchdD3cmZ2qtDpOR8) specifies a standalone `Activities` line and daily totals covering steps, distance, floors, calories and activity minutes. | Hold generation until column order, required fields, date format, units and minute semantics are verified. Never add workout totals twice. |
| Body CSV | The [same guidance](https://support.garmin.com/en-IE/?faq=HfJ4xPchdD3cmZ2qtDpOR8) specifies a standalone `Body` line and lists weight, BMI and body fat percentage. | Hold generation until field order, date format, units, decimal precision and missing-value handling are verified independently. |

Garmin describes Fitbit browser imports. Samsung-derived CSV compatibility remains unverified here. Weight uses FIT weight files instead. See [weight](weight.md#file-format). Re-importing with changed units can overwrite earlier values. Require create-only behavior and a way to confirm results for each format. The original review deferred CSV import pending a separate pilot.

## Initial tooling review

- [Garmin FIT Python SDK](https://github.com/garmin/fit-python-sdk) provides an encoder, decoder and integrity checks. [Package metadata](https://raw.githubusercontent.com/garmin/fit-python-sdk/main/pyproject.toml) for 21.223.0 declares no runtime dependencies on Python 3.15. Review the [FIT license](https://github.com/garmin/fit-python-sdk/blob/main/LICENSE.txt) before adoption. Section 1 describes internal business use, leaving personal use unresolved here.
- [fit-tool](https://pypi.org/project/fit-tool/) offers reading, writing and validation. Its maintainers report BSD-3-Clause licensing and no third-party runtime dependencies. The package name now belongs to a community fork. Verify provenance and bundled profile terms before selecting it.

No dependency is approved yet. Review the selected release and source for data handling, pin the artifact and hash, then exercise the in-memory API under the offline sandbox. Decode synthetic GPS and indoor activities, verify CRCs and compare times, totals and samples. Reject unexpected field loss.

## Transfer prerequisites

For each format, verify an authorized Garmin write method, account eligibility, required HTTPS destinations, duplicate handling and reconciliation after timeouts. Until then, limit Phase 5 to mocks and Phase 6 to synthetic rehearsals. Follow the [phase handoff](phases.md) and [privacy rules](../AGENTS.md).

## Synthetic verification and upload follow-up

The [personal API](https://developer.garmin.com/gc-developer-program/overview/)
remains pull-only. The unofficial [python-garminconnect release notes](https://github.com/cyberjunky/python-garminconnect/releases)
describe duplicate responses and separate upload consent. Its
[import discussion](https://github.com/cyberjunky/python-garminconnect/issues/322)
reports possible onward sharing with linked services. Do not grant consent
automatically. Verify eligibility, destination restrictions, linked-service
behavior and reconciliation independently before any live pilot.
No third-party uploader was installed. The current daily pilot is described in the [daily guide](daily.md).

[fitdecode 0.11.0](https://pypi.org/project/fitdecode/0.11.0/) is MIT-licensed
with no required runtime dependencies. The release wheel has no attestation.
Reviewed imports and file access for synthetic testing only. The optional
verification script pins its URL and SHA-256, imports it under the offline
sandbox and never installs it. Three years of two-sample fixtures covering
the [24 sport mappings](activities.md) passed strict CRC, time, summary and sensor checks.
The scale suite separately checks duplicate and cutoff holds and repeats a
mock transfer. This does not measure large sensor streams or Garmin acceptance.

## Personal API comparison

The optional local check uses Garmin's [Personal API reference](https://developer.garmin.com/gc-developer-program/personal/swagger-docs/)
for activity search and the [official Python client](https://github.com/garmin/connect-personal-api-python)
as a reference for plain-text token handling. No client dependency is installed.
The downloader uses a fixed HTTPS hostname with certificate verification,
no redirects and no proxy discovery. The sandbox restricts outbound TCP to
port 443. Host selection is enforced by the application. Synthetic tests
cover response handling and the offline comparison. A credential-free TLS
handshake succeeded. See the [current results](../README.md#what-it-migrates) for manual imports and read-back checks.
