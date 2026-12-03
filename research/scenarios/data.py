"""Immutable daily inputs for local scenario research."""

from contextlib import contextmanager
from datetime import date, datetime, time
from fcntl import LOCK_EX, flock
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")
DEFAULT_ROOT = Path(__file__).resolve().parents[2] / ".local" / "scenarios"
DIGEST = re.compile(r"[a-f0-9]{64}")
SYMBOL = re.compile(r"[0-9][0-9A-Z]{5}")
MARKETS = {"KOSPI", "KOSDAQ"}
FIELDS = ("open", "high", "low", "close")
SOURCES = ("krx", "fdr", "pykrx")
STATES = {"traded", "halted", "no_trade", "missing"}


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()


def digest(value):
    return sha256(encoded(value)).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    payload = encoded(value)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with NamedTemporaryFile(dir=path.parent, delete=False) as target:
        pending = Path(target.name)
        try:
            target.write(payload)
            target.flush()
            os.fsync(target.fileno())
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


@contextmanager
def locked(root):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / ".lock").open("a") as lock:
        flock(lock, LOCK_EX)
        yield


def now():
    return datetime.now(SEOUL).isoformat(timespec="seconds")


def session(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("expected an ISO trading date")
    return value


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("timestamps require an offset")
    return parsed.astimezone(SEOUL)


def cutoff(day, hour):
    return datetime.combine(date.fromisoformat(day), time.fromisoformat(hour), SEOUL)


def numeric(value):
    return type(value) is int or type(value) is float and math.isfinite(value)


def _bar(bar):
    if not isinstance(bar, dict) or set(bar) != {*FIELDS, "volume"}:
        raise ValueError("invalid OHLCV fields")
    if any(not numeric(bar[k]) or bar[k] <= 0 for k in FIELDS):
        raise ValueError("invalid OHLC price")
    if not bar["low"] <= min(bar["open"], bar["close"]) <= max(bar["open"], bar["close"]) <= bar["high"]:
        raise ValueError("inconsistent OHLC range")
    if not numeric(bar["volume"]) or bar["volume"] < 0:
        raise ValueError("invalid volume")


def packet(rows, retrieved, *, available=None, assumed=None, original=None):
    value = {"retrieved_at": retrieved, "available_at": available, "assumed_at": assumed,
             "rows": rows, "original": original}
    return {**value, "sha256": digest(value)}


def validate(day, snapshot):
    session(day)
    if snapshot.get("day") != day or snapshot.get("kind") not in {"korean", "synthetic"}:
        raise ValueError("invalid snapshot identity")
    for source in SOURCES:
        item = snapshot[source]
        if item["sha256"] != digest({k: v for k, v in item.items() if k != "sha256"}):
            raise ValueError(f"{day}: {source} checksum mismatch")
        retrieved = timestamp(item["retrieved_at"])
        if retrieved.date().isoformat() < day:
            raise ValueError(f"{day}: retrieval precedes session")
        for name in ("available_at", "assumed_at"):
            if item[name] is not None:
                value = timestamp(item[name])
                if value.date().isoformat() < day or (name == "available_at" and value > retrieved):
                    raise ValueError(f"{day}: invalid {source} {name}")
    universe, daily, flows = (snapshot[s]["rows"] for s in SOURCES)
    if not universe:
        raise ValueError(f"{day}: empty KRX universe")
    seen = set()
    for identifier, row in universe.items():
        if not identifier or not SYMBOL.fullmatch(row["symbol"]) or row["market"] not in MARKETS:
            raise ValueError(f"{day}: invalid instrument")
        if row["symbol"] in seen or row["state"] not in STATES:
            raise ValueError(f"{day}: duplicate symbol or unknown market state")
        seen.add(row["symbol"])
        if row["state"] == "traded":
            _bar(row["bar"])
            if row["bar"]["volume"] <= 0:
                raise ValueError(f"{day}: traded KRX row has no volume")
        elif row["bar"] is not None:
            raise ValueError(f"{day}: non-traded row carries a fill price")
    for code, bar in daily.items():
        if not (code in universe or code.startswith("index:")):
            raise ValueError(f"{day}: FDR instrument absent from its dated universe")
        _bar(bar)
    for code, values in flows.items():
        if code not in universe or set(values) != {"foreign_net", "institution_net"}:
            raise ValueError(f"{day}: invalid investor flow instrument or fields")
        if any(type(value) is not int for value in values.values()):
            raise ValueError(f"{day}: investor flows require integer KRW")


def available(item, at, mode):
    value = item["available_at"]
    if mode == "retrospective" and item["assumed_at"] is not None:
        value = item["assumed_at"]
    return value is not None and timestamp(value) <= at


def status(root):
    return read(root / "data-status.json") if (root / "data-status.json").exists() else {
        "last_valid": None, "last_failure": None}


def record_failure(root, exc, *, day=None):
    write(root / "data-status.json", {**status(root), "last_failure": {
        "at": now(), "day": day, "reason": str(exc), "type": type(exc).__name__}})


def publish(root, snapshots, *, coverage, correction=False):
    """Publish in one transaction. Retain every previous manifest and raw snapshot."""
    with locked(root):
        state = status(root)
        try:
            days = sorted(snapshots)
            if not days:
                raise ValueError("no sessions supplied")
            if not isinstance(coverage, dict) or not coverage.get("calendar") or not coverage.get("price_basis"):
                raise ValueError("calendar provenance and price basis are required")
            previous = load_manifest(root, state["last_valid"]) if state["last_valid"] else None
            if previous and previous["coverage"] != coverage:
                raise ValueError("data coverage changed; use a separate data store")
            hashes = dict(previous["sessions"]) if previous else {}
            for day in days:
                snapshot = snapshots[day]
                validate(day, snapshot)
                if previous and snapshot["kind"] != previous["kind"]:
                    raise ValueError("data kind changed")
                if snapshot["kind"] != snapshots[days[0]]["kind"]:
                    raise ValueError("mixed data kinds")
                identity = digest(snapshot)
                if day in hashes:
                    old = read(root / "raw" / f"{hashes[day]}.json")
                    if digest(old) != hashes[day]:
                        raise ValueError(f"{day}: previous raw snapshot checksum mismatch")
                    keys = ("rows", "available_at", "assumed_at")
                    if all(old[s][k] == snapshot[s][k] for s in SOURCES for k in keys):
                        continue
                    if not correction and all(old[s][k] == snapshot[s][k] for s in SOURCES for k in ("rows", "assumed_at")):
                        continue
                    if not correction:
                        raise ValueError(f"{day}: change requires explicit correction")
                elif hashes and day <= max(hashes):
                    raise ValueError(f"{day}: append must follow the latest session")
                raw = root / "raw" / f"{identity}.json"
                if not raw.exists():
                    write(raw, snapshot)
                hashes[day] = identity
            manifest = {"schema": 1, "kind": snapshots[days[0]]["kind"], "coverage": coverage, "sessions": hashes}
            identity = digest(manifest)
            write(root / "datasets" / f"{identity}.json", manifest)
            write(root / "data-status.json", {"last_valid": identity, "last_failure": state["last_failure"]})
            return identity
        except (KeyError, TypeError, ValueError, OSError) as exc:
            record_failure(root, exc)
            raise


def load_manifest(root, identity):
    if not isinstance(identity, str) or not DIGEST.fullmatch(identity):
        raise ValueError("expected a dataset SHA-256")
    value = read(root / "datasets" / f"{identity}.json")
    if digest(value) != identity:
        raise ValueError("dataset manifest checksum mismatch")
    return value


def load_dataset(root, identity):
    manifest = load_manifest(root, identity)
    snapshots = {}
    for day, expected in sorted(manifest["sessions"].items()):
        if not DIGEST.fullmatch(expected):
            raise ValueError("invalid snapshot checksum")
        item = read(root / "raw" / f"{expected}.json")
        if digest(item) != expected:
            raise ValueError(f"{day}: raw snapshot checksum mismatch")
        validate(day, item)
        snapshots[day] = item
    return manifest, snapshots
