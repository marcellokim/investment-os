"""Shared pure-stdlib primitives for Investment OS runtime and lab planes.

Zero third-party dependencies. Zero imports from `lab/`.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from fcntl import LOCK_EX, flock
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
SEOUL = KST
DEFAULT_ROOT = Path(__file__).resolve().parents[2] / ".local" / "scenarios"
DIGEST = re.compile(r"[a-f0-9]{64}")
SYMBOL = re.compile(r"[0-9][0-9A-Z]{5}")
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
RELATIONS = {"gt": lambda a, b: a > b, "ge": lambda a, b: a >= b, "lt": lambda a, b: a < b,
             "le": lambda a, b: a <= b, "eq": lambda a, b: a == b}
_VI_INACTIVE_CODES = frozenset({"", "0", "00", "N"})


def encoded(value) -> bytes:
    """Serialize deterministically to canonical UTF-8 JSON bytes (NaN forbidden)."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()


def digest(value) -> str:
    """Return SHA-256 hex digest of canonically serialized JSON value."""
    return sha256(encoded(value)).hexdigest()


def read(path: Path):
    """Read and parse a JSON file."""
    return json.loads(Path(path).read_bytes())


def write(path: Path, value) -> None:
    """Atomically write canonical JSON with fsync and parent dir mode 0700."""
    target_path = Path(path)
    payload = encoded(value)
    target_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with NamedTemporaryFile(dir=target_path.parent, delete=False) as target:
        pending = Path(target.name)
        try:
            target.write(payload)
            target.flush()
            os.fsync(target.fileno())
            pending.replace(target_path)
        finally:
            pending.unlink(missing_ok=True)


@contextmanager
def locked(root: Path):
    """Acquire an exclusive advisory flock on `<root>/.lock`."""
    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root_path / ".lock").open("a") as lock:
        flock(lock, LOCK_EX)
        yield


def now() -> str:
    """Return current Asia/Seoul ISO-8601 timestamp (seconds precision)."""
    return datetime.now(SEOUL).isoformat(timespec="seconds")


def session(value) -> str:
    """Validate an ISO YYYY-MM-DD trading date string."""
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("expected an ISO trading date")
    return value


def timestamp(value: str) -> datetime:
    """Parse an offset-aware ISO timestamp and normalize to Asia/Seoul."""
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("timestamps require an offset")
    return parsed.astimezone(SEOUL)


def cutoff(day: str, hour: str) -> datetime:
    """Combine ISO date and HH:MM[:SS] time in Asia/Seoul timezone."""
    return datetime.combine(date.fromisoformat(day), time.fromisoformat(hour), SEOUL)


def numeric(value) -> bool:
    """Return True for ints (excluding bool) and finite floats."""
    return type(value) is int or (type(value) is float and math.isfinite(value))


def integer(value, lower: int, upper: int) -> int:
    """Validate exact int within inclusive [lower, upper]."""
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"expected integer in [{lower}, {upper}]")
    return value


def text(value) -> bool:
    """Return True for non-empty non-whitespace strings."""
    return isinstance(value, str) and bool(value.strip())


def dec(value, *, default: Decimal | None = None) -> Decimal:
    """Parse a finite Decimal from str/int/Decimal, optionally falling back to default."""
    if isinstance(value, Decimal):
        if value.is_finite():
            return value
        if default is not None:
            return default
        raise ValueError("non-finite decimal")
    if isinstance(value, bool) or value is None:
        if default is not None:
            return default
        raise ValueError("invalid decimal input")
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        if default is not None:
            return default
        raise ValueError(f"invalid decimal: {value!r}") from exc
    if not parsed.is_finite():
        if default is not None:
            return default
        raise ValueError("non-finite decimal")
    return parsed


def fmt(value: Decimal, places: str | None = None) -> str:
    """Format a Decimal without trailing scientific notation."""
    if places is not None:
        return str(value.quantize(Decimal(places)))
    return format(value, "f")


def is_vi_active(code: object) -> bool:
    """Return True when a KIS `vi_cls_code` indicates an active volatility interruption.

    Real KIS responses emit `"N"` (alongside `""`, `"0"`, `"00"`) when VI is inactive.
    """
    return str(code if code is not None else "").strip().upper() not in _VI_INACTIVE_CODES
