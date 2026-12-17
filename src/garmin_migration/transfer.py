"""Offline rehearsal only. No credentials, HTTP client or live destinations."""
import json
import os
import re

from .batch import canonical, digest
from .fit import decode

DESTINATION = "mock://garmin/activity"


class MockTransport:
    def send(self, destination, payload):
        if destination != DESTINATION:
            raise ValueError
        return "confirmed"


def validated(root):
    raw = (root / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    entries = manifest["records"]
    expected = dict(version=1, batch=digest(canonical(entries)), records=entries)
    if raw != canonical(expected) or not entries or not isinstance(entries, list):
        raise ValueError
    seen = set()
    for entry in entries:
        uid = entry["id"]
        if not re.fullmatch("[0-9a-f]{64}", uid) or uid in seen:
            raise ValueError
        seen.add(uid)
        name = uid + ".fit"
        expected = dict(id=uid, file=name, format="FIT", sha256=entry["sha256"],
                        status="validated")
        if entry != expected:
            raise ValueError
        data = (root / name).read_bytes()
        if digest(data) != entry["sha256"]:
            raise ValueError
        messages = decode(data)
        numbers = [number for number, _ in messages]
        if (numbers[:2] != [0, 21] or numbers[-4:] != [21, 19, 18, 34]
                or set(numbers[2:-4]) != {20}):
            raise ValueError
    return entries


def rehearse(root, state, transport, destination=DESTINATION):
    if destination != DESTINATION:
        raise ValueError
    entries = validated(root)
    for entry in entries:
        receipt = state / entry["id"]
        checksum = entry["sha256"]
        if receipt.exists():
            if receipt.read_text() != "confirmed " + checksum:
                return 1
            continue
        data = (root / entry["file"]).read_bytes()
        if digest(data) != checksum:
            raise ValueError
        # A crash at any point after reservation prevents automatic retry.
        with receipt.open("x") as stream:
            stream.write("pending " + checksum)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            result = transport.send(destination, data)
        except (TimeoutError, ConnectionError, PermissionError):
            return 1
        if result != "confirmed":
            return 1
        receipt.write_text("confirmed " + checksum)
    return 0
