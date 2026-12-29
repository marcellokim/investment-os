"""Pure-stdlib local KIS history dataset reader (shared by runtime MCP and lab Lean runner)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from zoneinfo import ZoneInfo

SYMBOL, BENCHMARK = '005930', 'KOSPI'
START, END = date(2025, 1, 2), date(2025, 3, 31)
LIVE, FIXTURE = 'KIS live REST', 'synthetic fixture'
PREPARATION_BARS, MIN_EVALUATION_BARS = 20, 20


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

DATASET_NAME = re.compile(r'kis-history-[a-z0-9_]{8}')
STOCK_CSV, INDEX_CSV = f'{SYMBOL}.csv', 'kospi.csv'
MANIFEST_FIELDS = {'status', 'source', 'symbol', 'from', 'to', 'stock_price_type',
                   'bars', 'fetched_at_utc', 'dataset'}
VENUE_METADATA = ('market-hours/market-hours-database.json',
                  'symbol-properties/symbol-properties-database.csv')


class HistoryError(ValueError):
    """A sanitized error safe to emit on stderr."""


@dataclass(frozen=True)
class History:
    source: str
    fetched_at_utc: str
    days: list[str]
    files: dict[str, bytes]
    symbol: str = SYMBOL

    def fingerprint(self) -> str:
        parts = [self.source, self.fetched_at_utc,
                 *(sha256(self.files[name]).hexdigest() for name in (f'{self.symbol}.csv', INDEX_CSV))]
        return sha256('\0'.join(parts).encode()).hexdigest()


def _open_private(path, kind, mode, *, parent=None):
    directory = kind == stat.S_ISDIR
    flags = os.O_RDONLY | os.O_NOFOLLOW | (os.O_DIRECTORY if directory else os.O_NONBLOCK)
    fd = os.open(path, flags, dir_fd=parent)
    try:
        info = os.fstat(fd)
        actual = stat.S_IMODE(info.st_mode)
        private = actual & 0o7077 == 0 if mode is None else actual == mode
        if not (kind(info.st_mode) and info.st_uid == os.getuid() and private
                and (directory or info.st_nlink == 1)):
            raise HistoryError('not an owner-private regular input')
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_private(parent, name, limit):
    fd = _open_private(name, stat.S_ISREG, 0o600, parent=parent)
    with os.fdopen(fd, 'rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise HistoryError('input file is too large')
    return data


def _reject_duplicate_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise HistoryError('duplicate JSON field')
    return obj


def load_dataset(root: Path, dataset: Path, *, fixture=False, fixed_symbol=True) -> History:
    """Snapshot a market MCP dataset; Lean callers retain the fixed sample symbol."""
    if (not root.is_absolute() or not dataset.is_absolute() or dataset.parent != root
            or not DATASET_NAME.fullmatch(dataset.name) or root.resolve() != root):
        raise HistoryError('invalid dataset path')
    source = FIXTURE if fixture else LIVE
    try:
        root_fd = _open_private(root, stat.S_ISDIR, None)
        try:
            fd = _open_private(dataset.name, stat.S_ISDIR, 0o700, parent=root_fd)
            try:
                raw_manifest = _read_private(fd, 'manifest.json', 4096)
                manifest = json.loads(raw_manifest, object_pairs_hook=_reject_duplicate_keys)
                if not isinstance(manifest, dict) or manifest.get('source') != source:
                    raise HistoryError('invalid dataset source')
                symbol = manifest.get('symbol')
                if (not isinstance(symbol, str) or not re.fullmatch(r'[0-9]{6}', symbol)
                        or (fixed_symbol and symbol != SYMBOL)):
                    raise HistoryError('invalid history symbol')
                stock_file = f'{symbol}.csv'
                files = {name: _read_private(fd, name, MAX_DAILY_BYTES)
                         for name in (stock_file, INDEX_CSV)}
            finally:
                os.close(fd)
        finally:
            os.close(root_fd)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise HistoryError('cannot open private dataset files or parse manifest') from exc

    # The interactive quote probe writes a different manifest.
    if set(manifest) != MANIFEST_FIELDS or any(manifest[key] != value for key, value in {
        'dataset': str(dataset), 'status': 'ok', 'stock_price_type': 'adjusted',
    }.items()):
        raise HistoryError('invalid history manifest')
    fetched = manifest['fetched_at_utc']
    if not isinstance(fetched, str) or not re.fullmatch(
        r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?\+00:00', fetched
    ):
        raise HistoryError('invalid history retrieval timestamp')
    try:
        retrieved = datetime.fromisoformat(fetched).astimezone(ZoneInfo('Asia/Seoul')).date()
        start, end = (date.fromisoformat(manifest[k]) for k in ('from', 'to'))
        if (start.isoformat(), end.isoformat()) != (manifest['from'], manifest['to']):
            raise ValueError('noncanonical history window')
        days = validated_dates(files[stock_file], files[INDEX_CSV])
    except (ValueError, TypeError) as exc:
        raise HistoryError('invalid timestamp or unaligned daily input') from exc
    recent = (start, end) != (START, END)
    if recent and (fixed_symbol or fixture or end - start != timedelta(days=83)
                   or not retrieved - timedelta(days=14) <= end < retrieved):
        raise HistoryError('invalid recent history window')
    if type(manifest['bars']) is not int or manifest['bars'] != len(days):
        raise HistoryError('manifest bar count does not match the CSV files')
    first, last = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    if (len(days) < PREPARATION_BARS + MIN_EVALUATION_BARS
            or not start <= first <= start + timedelta(days=7)
            or not end - timedelta(days=7) <= last <= end
            or (recent and last != end)):
        raise HistoryError('insufficient or out-of-window daily coverage')
    return History(source, fetched, days, files, symbol)

