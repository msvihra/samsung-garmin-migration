# Contributing

Use invented records only. Read [AGENTS.md](AGENTS.md) for the privacy boundary
and [SECURITY.md](SECURITY.md) for reporting a problem. Keep real exports,
derived records, reports and credentials outside the checkout. Do not send
them to GitHub, including in issues, screenshots or CI logs.

## Set up and check a change

Follow [the macOS setup](docs/reference.md#recreate-the-environment).
Run from the root of the checkout. These checks require no account or export.

```sh
.venv/bin/python -B -m garmin_migration --check-isolation
.venv/bin/python -B -m unittest discover -s tests -v
.venv/bin/python -B tests/verify_fit.py
git diff --cached --check
.venv/bin/python -IB scripts/check_public_files.py
```

The independent decoder check downloads a pinned wheel into temporary
storage, checks its SHA-256 and decodes synthetic FIT files offline. Keep
the isolation check enabled. GitHub Actions runs the synthetic checks on
macOS for pull requests and pushes to main. It needs no Garmin credentials.

## Before committing

Review staged changes locally. To run the publication check automatically,
first inspect any hooks you already use. The following command selects the
repository hook directory for this checkout, replacing the current selection.

```sh
git config --local core.hooksPath .githooks
```

Alternatively run `python3 -IB scripts/check_public_files.py --staged`.
The hook checks changed Git index entries. CI checks the whole index.
The check accepts small UTF-8 source, test, documentation and configuration
files in the paths listed in the script. It blocks other paths, links,
binary files, common credential patterns and some pasted export headers.
It cannot recognize every personal record or secret. Always inspect the diff
before publishing. If blocked, inspect locally with `git diff --cached`.
Unstage private material and move it outside the checkout. For a new public
file type, update the path rules and cover it with a synthetic test.

## Pull requests and releases

Use a short imperative title. Describe the affected migration stage, test
results, and any change to data access or transfer. Explain conversion changes
with synthetic examples. Distinguish offline checks from observations in
Garmin Connect. Leave live imports to the account owner.

Before a release, run the checks above on the release commit. Match the version
in `pyproject.toml` to the [changelog](CHANGELOG.md), record the release date
and review the tracked file list. After maintainer approval, tag the reviewed
commit as `vX.Y.Z` and use the matching changelog entry for the GitHub release.
Keep generated files and local logs out of release assets.
