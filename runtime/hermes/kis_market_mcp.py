"""Stdio client for the administrator-installed, local KIS reader."""
from datetime import datetime, timedelta
from importlib import import_module
import json
import os
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from runtime.broker.kis_market_service import ADDRESS, request  # noqa: E402
from runtime.broker.kis_quote_check import HHMMSS, HISTORY_END, HISTORY_START, INDEX_CODE, SYMBOL, ProbeError, recent_window, session_date  # noqa: E402
from runtime.ops.history_store import MAX_DAILY_BYTES, validated_dates  # noqa: E402

mcp = import_module('mcp.server.fastmcp').FastMCP('kis-market')


def call(op, **fields):
    try:
        result = request(ADDRESS, {'op': op, **fields})
        if result['status'] == 'error':
            reason = ('session_unavailable' if result.get('error') == 'requested trading session unavailable'
                      else 'market_data_unavailable')
            return {'status': 'error', 'reason': reason, 'error': 'KIS market request did not return validated data'}
        return result
    except (OSError, ValueError):
        return {'status': 'error', 'error': 'local KIS market socket unavailable; check enrollment'}


@mcp.tool()
def market_status() -> dict:
    """Check local KIS reader availability without contacting KIS or issuing a token."""
    return call('health')


@mcp.tool()
def read_krx_quote(symbol: str) -> dict:
    """Read one KRX price using the local KIS service. Takes a six-digit stock code.

    Returns retrieval timestamp, not a trade timestamp. No account or order support.
    """
    return call('quote', symbol=symbol)


@mcp.tool()
def read_krx_index_snapshot(code: str) -> dict:
    """Read a KIS index or sector snapshot, including breadth and native-unit turnover.

    Pass a four-digit KIS index code. The retrieval timestamp is not a confirmed close.
    """
    if not INDEX_CODE.fullmatch(code):
        return {'status': 'error', 'error': 'expected an exact four-digit KIS index code'}
    return call('index_snapshot', code=code)


@mcp.tool()
def read_krx_index_daily(code: str, through_date: str) -> dict:
    """Read up to five dated KIS index closes and turnover through a recent prior session."""
    if not INDEX_CODE.fullmatch(code):
        return {'status': 'error', 'error': 'expected an exact four-digit KIS index code'}
    try:
        recent_window(through_date)
    except ProbeError as exc:
        return {'status': 'error', 'error': str(exc)}
    return call('index_daily', code=code, through=through_date)


@mcp.tool()
def read_krx_calendar_day(date: str) -> dict:
    """Read KIS business-day, trading-day and open-day flags for an ISO date within 14 days."""
    try:
        session_date(date)
    except ProbeError as exc:
        return {'status': 'error', 'error': str(exc)}
    return call('calendar_day', date=date)


@mcp.tool()
def read_krx_weekly_history(symbol: str, weeks: int = 60) -> dict:
    """Read adjusted weekly KRX OHLCV bars for a six-digit stock code (10..156 weeks)."""
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        return {'status': 'error', 'error': 'expected an exact six-digit KRX code'}
    if type(weeks) is not int or not 10 <= weeks <= 156:
        return {'status': 'error', 'error': 'weeks must be an integer between 10 and 156'}
    return call('weekly_history', symbol=symbol, weeks=weeks)


@mcp.tool()
def read_krx_minute_history(symbol: str, hour: str = '153000', date: str | None = None) -> dict:
    """Read today or dated KRX minute bars via the local KIS market reader."""
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        return {'status': 'error', 'error': 'expected an exact six-digit KRX code'}
    if not isinstance(hour, str) or not HHMMSS.fullmatch(hour):
        return {'status': 'error', 'error': 'hour must be HHMMSS'}
    fields: dict = {'symbol': symbol, 'hour': hour}
    if date is not None:
        try:
            session_date(date)
        except ProbeError as exc:
            return {'status': 'error', 'error': str(exc)}
        fields['date'] = date
    return call('minute_history', **fields)


@mcp.tool()
def read_krx_investor_flow(symbol: str, limit: int = 30) -> dict:
    """Read post-close foreign/institution/retail daily net flows for a six-digit KRX stock."""
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        return {'status': 'error', 'error': 'expected an exact six-digit KRX code'}
    if type(limit) is not int or not 1 <= limit <= 60:
        return {'status': 'error', 'error': 'limit must be an integer between 1 and 60'}
    return call('investor_flow', symbol=symbol, limit=limit)


@mcp.tool()
def read_krx_investor_flow_daily(symbol: str, end_date: str = '', pages: int = 1) -> dict:
    """Read paginated daily foreign/institution/retail net flows (`FHPTJ04160001`)."""
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        return {'status': 'error', 'error': 'expected an exact six-digit KRX code'}
    if end_date:
        try:
            session_date(end_date)
        except ProbeError as exc:
            return {'status': 'error', 'error': str(exc)}
    if type(pages) is not int or not 1 <= pages <= 15:
        return {'status': 'error', 'error': 'pages must be an integer between 1 and 15'}
    return call('investor_flow_daily', symbol=symbol, end_date=end_date, pages=pages)


@mcp.tool()
def read_krx_investor_leaders(market: str = '0000', investor: str = '1', limit: int = 30) -> dict:
    """Read market-wide foreign(1)/institution(2) net-buy leaders (`FHPTJ04400000`)."""
    if market not in ('0000', '0001', '1001'):
        return {'status': 'error', 'error': 'market must be 0000, 0001, or 1001'}
    if investor not in ('1', '2', '3'):
        return {'status': 'error', 'error': 'investor must be 1, 2, or 3'}
    if type(limit) is not int or not 1 <= limit <= 50:
        return {'status': 'error', 'error': 'limit must be an integer between 1 and 50'}
    return call('market_investor_leaders', market=market, investor=investor, limit=limit)


@mcp.tool()
def save_krx_history_sample(symbol: str) -> dict:
    """Save adjusted stock and KOSPI daily bars for the 2025-01-02–2025-03-31 test window.

    Takes a six-digit stock code. CSV files stay local; only the dataset ID and metadata are returned.
    """
    return _save_history(symbol, HISTORY_START, HISTORY_END)


@mcp.tool()
def save_recent_krx_history(symbol: str, through_date: str) -> dict:
    """Save adjusted stock and KOSPI daily bars ending on a confirmed past session.

    Pass a six-digit equity and a YYYY-MM-DD weekday within the preceding 14 days.
    """
    try:
        start, end = recent_window(through_date)
    except ProbeError as exc:
        return {'status': 'error', 'error': str(exc)}
    return _save_history(symbol, start, end, recent=True)


def _save_history(symbol, start, end, *, recent=False):
    if not SYMBOL.fullmatch(symbol):
        return {'status': 'error', 'error': 'expected an exact six-digit KRX code'}
    try:
        data = (call('recent_history', symbol=symbol, through=end.isoformat())
                if recent else call('history', symbol=symbol))
        if data.get('status') == 'error' and data.get('reason') in ('session_unavailable', 'market_data_unavailable'):
            return data
        metadata: dict[str, str | int] = {'status': 'ok', 'source': 'KIS live REST', 'symbol': symbol,
                    'from': start.isoformat(), 'to': end.isoformat(), 'stock_price_type': 'adjusted'}
        if not isinstance(data, dict) or any(data.get(key) != value for key, value in metadata.items()):
            raise ValueError('unexpected history contract')
        bars, fetched = data['bars'], data['fetched_at_utc']
        if (type(bars) is not int or not 40 <= bars <= 63 or not isinstance(fetched, str)
                or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?\+00:00', fetched)):
            raise ValueError('invalid metadata')
        datetime.fromisoformat(fetched)
        stock, kospi = data['stock_csv'], data['kospi_csv']
        if not all(isinstance(item, str) and 0 < len(item) <= MAX_DAILY_BYTES for item in (stock, kospi)):
            raise ValueError('invalid CSV payload')
        days = validated_dates(stock.encode('ascii'), kospi.encode('ascii'))
        if (len(days) != bars or not start <= datetime.strptime(days[0], '%Y%m%d').date()
                <= start + timedelta(days=7) or not end - timedelta(days=7)
                <= datetime.strptime(days[-1], '%Y%m%d').date() <= end
                or (recent and days[-1] != end.strftime('%Y%m%d'))):
            raise ValueError('incomplete CSV coverage')
        metadata.update(bars=bars, fetched_at_utc=fetched)
        root = Path.home() / '.local/share/investment-os/kis-history'
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        if root.is_symlink() or root.stat().st_mode & 0o077:
            return {'status': 'error', 'error': 'KIS history directory is not private'}
        with tempfile.TemporaryDirectory(prefix='.markets-', dir=root) as staging:
            stage = Path(staging)

            final = root / ('kis-history-' + stage.name.removeprefix('.markets-'))
            dataset = stage / 'dataset'
            dataset.mkdir(mode=0o700)
            result = {**metadata, 'dataset': str(final)}
            for name, value in ((f'{symbol}.csv', stock), ('kospi.csv', kospi),
                                ('manifest.json', json.dumps(result, ensure_ascii=False) + '\n')):
                with (dataset / name).open('x', encoding='utf-8') as f:
                    os.fchmod(f.fileno(), 0o600)
                    f.write(value)
            dataset.rename(final)
            return {**metadata, 'dataset_id': final.name}
    except (KeyError, TypeError, ValueError, OSError):
        return {'status': 'error', 'error': 'could not save the validated KIS history'}


if __name__ == '__main__':
    os.umask(0o077)
    mcp.run(transport='stdio')
