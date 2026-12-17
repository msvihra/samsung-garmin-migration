"""Private, create-only FIT staging. A complete manifest is published last."""
from collections import Counter, defaultdict
from hashlib import sha256
import json

from . import fit
from .reconcile import reconcile
from .samples import samples_for


def digest(data):
    return sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def stage(result, paths, cutoff, output, *, manual=False):
    target = output
    if manual:
        from .manual import Activity, READY, organize, verify
        activities = []
        target = output / ".preparing"
        target.mkdir(mode=0o700)
    files = defaultdict(list)
    for path in paths:
        if path.suffix.lower() == ".json":
            files[path.name].append(path)
    entries = []
    comparisons = {}
    reasons = Counter()
    for w, row in zip(result.workouts, result.source_rows, strict=True):
        flags = w.flags - {"missing GPS reference", "missing sensor reference"}
        if w.period(cutoff) != "before cutoff":
            reasons[w.period(cutoff)] += 1
            continue
        if flags or w.sport not in fit.SPORTS:
            reasons[min(flags) if flags else "unverified sport"] += 1
            continue
        uid = digest(w.uid.encode())
        try:
            samples = samples_for(w, row, files, result.links)
            if manual and len(samples) >= 99_999:
                reasons["too many FIT samples"] += 1
                continue
            data = fit.activity(w, row, samples, int(uid[:8], 16) or 1)
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            reasons["missing or invalid samples or totals"] += 1
            continue
        audit = reconcile(row, files, data)
        comparisons[uid] = audit
        if audit["status"] != "matched":
            reasons["source comparison failed"] += 1
            continue
        if manual:
            if len(data) > 50_000_000:
                audit.update(status="held", differences=["oversize FIT"])
                reasons["oversize FIT"] += 1
                continue
            fields = frozenset(index for point in samples.values() for index in point)
            activities.append(Activity(uid, w.start, w.sport, fields))
        name = uid + ".fit"
        with (target / name).open("xb") as stream:
            stream.write(data)
        entries.append(dict(id=uid, file=name, sha256=digest(data),
                            format="FIT", status="validated"))
    entries.sort(key=lambda entry: entry["id"])
    report = dict(counts=result.counts, issues=result.issues, held=reasons,
                  exported=len(entries), garmin_duplicates="unchecked")
    if manual:
        report["exclusive_cutoff"] = cutoff.isoformat()
        report["import_status"] = "unconfirmed"
        organize(output, entries, activities)
    for entry in entries:
        comparisons[entry["id"]]["file"] = entry["file"]
    report["reconciliation"] = Counter(a["status"] for a in comparisons.values())
    report["sampled_distance"] = Counter(
        audit["samsung"]["sampled_distance_status"] for audit in comparisons.values()
        if audit["status"] == "matched")
    with (output / "reconciliation.json").open("x", encoding="utf-8") as stream:
        json.dump(comparisons, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")
    manifest = dict(version=2 if manual else 1,
                    batch=digest(canonical(entries)), records=entries)
    with (output / "report.json").open("xb") as stream:
        stream.write(canonical(report))
    with (output / "manifest.json").open("xb") as stream:
        stream.write(canonical(manifest))
    if manual:
        if entries:
            verify(output, target)
            target.rename(output / READY)
        else:
            target.rmdir()
    return bool(reasons or result.issues or not entries or
                result.counts["daily summaries"] or result.counts["body measurements"])
