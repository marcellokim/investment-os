"""Validate the fixed KIS daily CSV format consumed by the Lean generator."""

from datetime import date
from decimal import Decimal
from pathlib import Path
import re

MAX_DAILY_BYTES = 32768
PRICE = re.compile(r'[0-9]{1,13}(?:\.[0-9]{1,6})?')
DAY = re.compile(r'[0-9]{8}')
VOLUME = re.compile(r'[0-9]{1,16}')


def _dates(series: Path | bytes) -> list[str]:
    if isinstance(series, Path):
        if series.is_symlink() or not series.is_file():
            raise ValueError('invalid daily file')
        with series.open('rb') as f:
            series = f.read(MAX_DAILY_BYTES + 1)
    if len(series) > MAX_DAILY_BYTES:
        raise ValueError('invalid daily file size')
    if not series:
        raise ValueError('empty daily file')

    dates = []
    # Vendor Readers use line.split(','); accepting CSV quoting here would
    # validate dates that the engine cannot actually read.
    for line in series.removesuffix(b'\n').decode('ascii').split('\n'):
        fields = line.split(',')
        if len(fields) != 6:
            raise ValueError('invalid daily row width')
        day, open_, high, low, close, volume = fields
        if not DAY.fullmatch(day) or date.fromisoformat(day).weekday() >= 5:
            raise ValueError('invalid trading date')
        prices = (open_, high, low, close)
        if not all(PRICE.fullmatch(x) for x in prices) or not VOLUME.fullmatch(volume):
            raise ValueError('invalid numeric field')
        o, h, low_, c = map(Decimal, prices)
        if not 0 < low_ <= min(o, c) <= max(o, c) <= h:
            raise ValueError('invalid OHLC')
        if dates and day <= dates[-1]:
            raise ValueError('duplicate or unordered date')
        dates.append(day)
    return dates


def validated_dates(stock: Path | bytes, benchmark: Path | bytes) -> list[str]:
    """Return nonempty, strictly increasing dates shared by both series."""
    days = _dates(stock)
    if days != _dates(benchmark):
        raise ValueError('stock/benchmark date alignment failed')
    return days
