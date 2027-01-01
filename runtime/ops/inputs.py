"""One-shot, read-only inputs for MNF research. No scheduled collection or account access."""

import argparse
from collections import Counter
from csv import DictReader, Error as CsvError
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from getpass import GetPassWarning, getpass
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
from io import BytesIO, StringIO
import json
import os
import re
import sys
from urllib.parse import urlencode
import warnings
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo('Asia/Seoul')
MASTER = 'new.real.download.dws.co.kr'
KRX = 'data-dbg.krx.co.kr'
DART = 'opendart.fss.or.kr'
ECB = 'data-api.ecb.europa.eu'
FRED = 'fred.stlouisfed.org'
ECOS = 'ecos.bok.or.kr'
FDR_CACHE = 'raw.githubusercontent.com'

FRED_DEFAULT_SERIES: tuple[str, ...] = (
    'DGS10',
    'DGS2',
    'T10Y2Y',
    'DTWEXBGS',
    'VIXCLS',
    'DCOILWTICO',
    'BAMLC0A0CM',
    'FEDFUNDS',
    'CPIAUCSL',
    'UNRATE',
    'SOFR',
    'DGS3MO',
)
FRED_MONTHLY_SERIES = frozenset({'FEDFUNDS', 'CPIAUCSL', 'UNRATE'})

ECOS_DEFAULT_SERIES: dict[str, tuple[str, str, str, str]] = {
    'ECOS_BASE_RATE': ('722Y001', 'M', '0101000', '한국은행 기준금리'),
    'ECOS_KTB3Y': ('817Y002', 'D', '010200000', '국고채 3년'),
    'ECOS_KTB10Y': ('817Y002', 'D', '010210000', '국고채 10년'),
    'ECOS_USDKRW': ('731Y001', 'D', '0000001', '원/달러 종가'),
    'ECOS_CPI': ('901Y009', 'M', '0', '소비자물가지수'),
    'ECOS_M2': ('161Y005', 'M', 'BBHS00', 'M2 평잔(계절조정)'),
}

DART_REPRT_CODES = frozenset({'11013', '11012', '11014', '11011'})
DART_DILUTION_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ('piicDecsn', 'paid_in_capital_increase'),
    ('cvbdIsDecsn', 'convertible_bond'),
    ('bdwtIsDecsn', 'bond_with_warrant'),
)
MARKETS = {'KOSPI': ('kospi_code', 227, 'stk'), 'KOSDAQ': ('kosdaq_code', 221, 'ksq')}
FDR_MARKETS = {'STK': 'KOSPI', 'KSQ': 'KOSDAQ'}
FDR_MARKET_LABELS = {'KOSPI': 'STK', 'KOSDAQ': 'KSQ', 'KOSDAQ GLOBAL': 'KSQ', 'KONEX': 'KNX'}
GIT_REVISION = re.compile(r'[a-f0-9]{40}')
SYMBOL = re.compile(r'[0-9]{6}')
CODE = re.compile(r'[0-9]{4}')
RECEIPT = re.compile(r'[0-9]{14}')
DAY = re.compile(r'[0-9]{8}')
INTEGER = re.compile(r'[+-]?[0-9]{1,16}')
FX_VALUE = re.compile(r'[0-9]{1,12}(?:\.[0-9]{1,12})?')
LIMIT = 8 * 1024 * 1024


class InputError(Exception):
    def __init__(self, status, reason, *, details=None):
        super().__init__(reason)
        self.status = status
        self.details = details or {}

    def result(self):
        return {'status': self.status, 'reason': str(self), **self.details}


def _today():
    return datetime.now(SEOUL).date()


def _at():
    return datetime.now(UTC).isoformat()


def fetch(host, path, *, params=None, headers=None, limit=LIMIT):
    if params:
        path += '?' + urlencode(params)
    request_headers = dict(headers or {})
    if host == DART:
        # OpenDART redirects requests without an explicit client identifier to an error page.
        request_headers.setdefault('User-Agent', 'InvestmentOS-OpenDART/1.0')
    # No proxies, redirects or provider error bodies in logs. Use normal TLS validation.
    conn = HTTPSConnection(host, timeout=15)
    try:
        conn.request('GET', path, headers=request_headers)
        reply = conn.getresponse()
        if reply.status in (401, 403):
            if host == KRX:
                raise _krx_access_error(reply.read(1024), http_status=reply.status)
            raise InputError('access_required', 'provider denied access')
        if reply.status != 200:
            raise InputError('unavailable', f'provider HTTP {reply.status}')
        data = reply.read(limit + 1)
    except (OSError, HTTPException) as exc:
        raise InputError('unavailable', 'provider transport failed') from exc
    finally:
        conn.close()
    if len(data) > limit:
        raise InputError('invalid_data', 'provider response exceeds size limit')
    return data


def _json(data):
    try:
        value = json.loads(data)
    except (ValueError, RecursionError) as exc:
        raise InputError('invalid_data', 'invalid provider JSON') from exc
    if not isinstance(value, dict):
        raise InputError('invalid_data', 'unexpected provider envelope')
    return value


def _krx_access_error(data, *, http_status):
    if isinstance(data, bytes):
        try:
            data = _json(data)
        except InputError:
            data = {}
    code = str(data.get('respCode', ''))
    details = {'http_status': http_status}
    if re.fullmatch(r'[0-9]{3}', code):
        details['provider_code'] = code
    reason = {
        'unauthorized key': 'KRX returned Unauthorized Key',
        'forbidden': 'KRX returned Forbidden',
    }.get(str(data.get('respMsg', '')).strip().casefold(), 'KRX denied API access')
    return InputError('access_required', reason, details=details)


def _dart_error(status, operation):
    code = status if isinstance(status, str) and re.fullmatch(r'[0-9]{3}', status) else 'unknown'
    category = 'access_required' if code in ('010', '011', '012', '901') else 'unavailable'
    return InputError(category, f'OpenDART {operation}: provider status {code}')


def _require_dart_archive(data, operation):
    if data.startswith(b'PK'):
        return
    try:
        status = ElementTree.fromstring(data).findtext('status')
    except ElementTree.ParseError:
        status = None
    raise _dart_error(status, operation)


def _archive(data, member, *, limit=32 * 1024 * 1024):
    try:
        with ZipFile(BytesIO(data)) as zipped:
            entries = zipped.infolist()
            matches = [entry for entry in entries if entry.filename == member]
            if len(matches) != 1 or matches[0].file_size > limit:
                raise InputError('invalid_data', 'invalid provider archive member')
            return zipped.read(matches[0])
    except (BadZipFile, OSError, RuntimeError, NotImplementedError) as exc:
        raise InputError('invalid_data', 'malformed provider archive') from exc


def _master(name):
    data = fetch(MASTER, f'/common/master/{name}.mst.zip', limit=2 * 1024 * 1024)
    return _archive(data, f'{name}.mst', limit=4 * 1024 * 1024)


def _master_rows(data, width):
    records = {}
    try:
        for row in data.decode('cp949').splitlines():
            # KIS documents the fixed suffix in decoded characters, after the Korean name.
            symbol = row[:9].strip()
            if not SYMBOL.fullmatch(symbol):
                continue
            if len(row) < 21 + width or symbol in records:
                raise ValueError
            suffix = row[-width:]
            if suffix[:2] != 'ST':
                continue
            code = suffix[7:11]  # mid-level KIS index industry
            if not CODE.fullmatch(code):
                raise ValueError
            records[symbol] = {'symbol': symbol, 'name': row[21:-width].strip(), 'industry_code': code}
    except (UnicodeError, ValueError) as exc:
        raise InputError('invalid_data', 'KIS instrument master format changed') from exc
    if not records:
        raise InputError('invalid_data', 'KIS instrument master has no share records')
    return records


def kis_peers(market, symbol):
    name, width, _ = MARKETS[market]
    rows = _master_rows(_master(name), width)
    target = rows.get(symbol)
    if not target or target['industry_code'] == '0000':
        raise InputError('not_found', 'KIS master has no industry for this equity in the requested market')
    code = target['industry_code']
    names = []
    try:
        for line in _master('idxcode').splitlines():
            if line[1:5] == code.encode('ascii'):
                names.append(line[5:45].decode('cp949').strip())
    except UnicodeError as exc:
        raise InputError('invalid_data', 'KIS industry name is invalid') from exc
    if len(names) != 1 or not names[0]:
        raise InputError('invalid_data', 'KIS industry code has no unique name')
    peers = [row for key, row in sorted(rows.items()) if key != symbol and row['industry_code'] == code]
    return {'status': 'ok', 'source': 'KIS official instrument masters', 'market': market,
            'session': None, 'as_of_date': None, 'available_at': None, 'fetched_at_utc': _at(),
            'finality': 'current_classification_only', 'classification': 'KIS middle index industry',
            'universe': 'KIS market master, ST rows with six-digit symbols',
            'target': target, 'industry_name': names[0], 'peer_count': len(peers), 'peers': peers}


def _krx_capture(market, day, key, *, master=False):
    stem = MARKETS[market][2]
    endpoint = 'isu_base_info' if master else 'bydd_trd'
    raw = fetch(KRX, f'/svc/apis/sto/{stem}_{endpoint}.json',
                params={'basDd': day.strftime('%Y%m%d')}, headers={'AUTH_KEY': key})
    data = _json(raw)
    if data.get('respCode') in (401, 403, '401', '403'):
        raise _krx_access_error(data, http_status=200)
    rows = data.get('OutBlock_1')
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise InputError('invalid_data', 'unexpected KRX response schema')
    if not rows:
        raise InputError('unavailable', 'KRX returned no rows for the requested date')
    return raw, rows


def _krx_rows(market, day, key, *, master=False):
    return _krx_capture(market, day, key, master=master)[1]


def krx_daily_rows(market, day, key):
    """Fetch validated KRX daily trading rows for sector/leader ranking."""
    return _krx_rows(market, day, key, master=False)


def kis_industry_catalog(market):
    """Return `(master_rows, industry_names)` from official KIS instrument & industry masters."""
    name, width, _ = MARKETS[market]
    rows = _master_rows(_master(name), width)
    names = {}
    try:
        for line in _master('idxcode').splitlines():
            code = line[1:5].decode('ascii')
            label = line[5:45].decode('cp949').strip()
            if CODE.fullmatch(code) and label:
                names[code] = label
    except UnicodeError as exc:
        raise InputError('invalid_data', 'KIS industry catalog encoding is invalid') from exc
    return rows, names


def _integer(raw):
    if raw in (None, '', '-'):
        return None
    if not isinstance(raw, str) or not INTEGER.fullmatch(raw):
        raise InputError('invalid_data', 'invalid market integer field')
    return int(raw)


def _breadth_totals(rows):
    counts = Counter(dict.fromkeys(('advancing', 'declining', 'unchanged', 'not_traded', 'unknown'), 0))
    turnover = 0
    turnover_missing = 0
    for fields in rows:
        change, volume, value = map(_integer, fields)
        if (volume is not None and volume < 0) or (value is not None and value < 0):
            raise InputError('invalid_data', 'negative market trading activity')
        if value is None:
            turnover_missing += 1
        else:
            turnover += value
        if volume == 0:
            counts['not_traded'] += 1
        elif change is None or volume is None:
            counts['unknown'] += 1
        else:
            counts['advancing' if change > 0 else 'declining' if change < 0 else 'unchanged'] += 1
    return {'status': 'partial' if counts['unknown'] or turnover_missing else 'ok',
            'row_count': sum(counts.values()), **counts,
            'turnover_krw': None if turnover_missing else turnover, 'turnover_missing_rows': turnover_missing}


def krx_breadth(market, day, key):
    rows = _krx_rows(market, day, key)
    day_key = day.strftime('%Y%m%d')
    symbols = set()
    for row in rows:
        symbol = row.get('ISU_CD')
        if (not isinstance(symbol, str) or not symbol or symbol in symbols
                or row.get('BAS_DD') != day_key or row.get('MKT_NM') != market):
            raise InputError('invalid_data', 'KRX returned a mismatched date, market or duplicate instrument')
        symbols.add(symbol)
    totals = _breadth_totals((row.get('CMPPREVDD_PRC'), row.get('ACC_TRDVOL'), row.get('ACC_TRDVAL'))
                             for row in rows)
    return {**totals,
            'source': 'KRX OPEN API daily trading', 'market': market, 'observed_date': day.isoformat(),
            'session': 'provider_daily_scope', 'available_at': None, 'fetched_at_utc': _at(),
            'finality': 'published_daily', 'universe': 'all rows of this KRX share endpoint'}


def fdr_breadth(day, revision):
    if not GIT_REVISION.fullmatch(revision):
        raise InputError('invalid_request', 'expected a full lowercase Git commit SHA')
    path = f'/FinanceData/fdr_krx_data_cache/{revision}/data/listing/krx/{day.isoformat()}.csv'
    data = fetch(FDR_CACHE, path, limit=1024 * 1024)
    markets = {market_id: [] for market_id in FDR_MARKETS}
    seen = set()
    try:
        reader = DictReader(StringIO(data.decode('utf-8-sig')), strict=True)
        columns = {'Code', 'Market', 'MarketId', 'Changes', 'Volume', 'Amount'}
        if not reader.fieldnames or not columns.issubset(reader.fieldnames):
            raise InputError('invalid_data', 'unexpected FinanceDataReader archive header')
        if len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise InputError('invalid_data', 'duplicate FinanceDataReader archive column')
        for row in reader:
            code, market_id = row['Code'], row['MarketId']
            if (not code or code in seen or None in row or None in row.values()
                    or FDR_MARKET_LABELS.get(row['Market']) != market_id):
                raise InputError('invalid_data', 'invalid, duplicated or misclassified archive instrument')
            seen.add(code)
            if market_id in markets:
                markets[market_id].append((row['Changes'], row['Volume'], row['Amount']))
    except (UnicodeError, CsvError) as exc:
        raise InputError('invalid_data', 'unreadable FinanceDataReader archive') from exc
    if not all(markets.values()):
        raise InputError('invalid_data', 'FinanceDataReader archive lacks a requested market')
    totals = {FDR_MARKETS[market_id]: _breadth_totals(rows) for market_id, rows in markets.items()}
    return {'status': 'ok' if all(v['status'] == 'ok' for v in totals.values()) else 'partial',
            'source': 'FinanceDataReader public KRX cache', 'source_url': f'https://{FDR_CACHE}{path}',
            'observed_date': day.isoformat(), 'available_at': None, 'fetched_at_utc': _at(),
            'finality': 'archive_snapshot_unverified', 'archive_sha256': sha256(data).hexdigest(),
            'universe': 'archive MarketId STK and KSQ, including KOSDAQ GLOBAL', 'markets': totals}


def krx_instrument(market, day, symbol, key):
    rows = [row for row in _krx_rows(market, day, key, master=True) if row.get('ISU_SRT_CD') == symbol]
    if len(rows) != 1 or rows[0].get('MKT_TP_NM') != market:
        raise InputError('not_found', 'no unique KRX instrument in the requested market and date')
    row = rows[0]
    return {'status': 'ok', 'source': 'KRX OPEN API instrument master', 'market': market,
            'requested_date': day.isoformat(), 'effective_date': None,
            'available_at': None, 'fetched_at_utc': _at(), 'symbol': symbol,
            'isin': row.get('ISU_CD'), 'name': row.get('ISU_NM'), 'market_section': row.get('SECT_TP_NM'),
            'security_group': row.get('SECUGRP_NM'), 'industry_code': None}


def krx_verify(day, key):
    """Check both KRX daily trading feeds for historical market breadth."""
    checks = {}
    for market in MARKETS:
        check = f'{market}.daily_trading'
        try:
            checks[check] = krx_breadth(market, day, key)
        except InputError as exc:
            checks[check] = exc.result()
    states = {result['status'] for result in checks.values()}
    return {'status': states.pop() if len(states) == 1 else 'partial',
            'source': 'KRX OPEN API', 'requested_date': day.isoformat(), 'checks': checks}


def dart_filings(corp, start, end, key):
    if start > end or end - start > timedelta(days=90) or end > _today():
        raise InputError('invalid_request', 'use a completed or current date range of up to 90 days')
    result, receipts, pages = [], set(), 1
    for page in range(1, 6):
        data = _json(fetch(DART, '/api/list.json', params={
            'crtfc_key': key, 'corp_code': corp, 'bgn_de': start.strftime('%Y%m%d'),
            'end_de': end.strftime('%Y%m%d'), 'last_reprt_at': 'N', 'page_no': page, 'page_count': 100,
        }))
        status = data.get('status')
        if status == '013' and page == 1:
            break
        if status != '000':
            raise _dart_error(status, 'filing list')
        try:
            count = int(data['total_page'])
            if count < page or (page != 1 and count != pages):
                raise ValueError
            pages = count
            for row in data['list']:
                receipt, filed, title = (row[k] for k in ('rcept_no', 'rcept_dt', 'report_nm'))
                if (not RECEIPT.fullmatch(receipt) or receipt in receipts or not DAY.fullmatch(filed)
                        or receipt[:8] != filed or row['corp_code'] != corp
                        or not start <= date.fromisoformat(filed) <= end or not isinstance(title, str)):
                    raise ValueError
                receipts.add(receipt)
                result.append({'receipt': receipt, 'filed_date': date.fromisoformat(filed).isoformat(),
                               'title': title, 'remark': row.get('rm', ''),
                               'available_at': None,
                               'url': f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}'})
        except (KeyError, TypeError, ValueError) as exc:
            raise InputError('invalid_data', 'invalid OpenDART filing or page') from exc
        if page == pages:
            break
    return {'status': 'ok' if pages <= 5 else 'partial', 'source': 'OpenDART filing list',
            'corp_code': corp, 'from': start.isoformat(), 'through': end.isoformat(),
            'includes_amendments': True, 'coverage': 'within_window' if pages <= 5 else 'page_limit',
            'fetched_at_utc': _at(), 'filings': result}


def dart_corp(symbol, key):
    data = fetch(DART, '/api/corpCode.xml', params={'crtfc_key': key})
    _require_dart_archive(data, 'corporate-code archive')
    try:
        root = ElementTree.fromstring(_archive(data, 'CORPCODE.xml'))
        matches = [row for row in root.findall('list') if (row.findtext('stock_code') or '').strip() == symbol]
    except ElementTree.ParseError as exc:
        raise InputError('invalid_data', 'invalid OpenDART corporate-code XML') from exc
    if len(matches) != 1:
        raise InputError('not_found', 'OpenDART mapping did not return a unique company')
    row = matches[0]
    code = row.findtext('corp_code') or ''
    if not DAY.fullmatch(code):
        raise InputError('invalid_data', 'invalid OpenDART company identifier')
    return {'status': 'ok', 'source': 'OpenDART corporate-code master', 'symbol': symbol, 'corp_code': code,
            'name': row.findtext('corp_name'), 'available_at': None, 'fetched_at_utc': _at()}


def dart_document(receipt, key):
    data = fetch(DART, '/api/document.xml', params={'crtfc_key': key, 'rcept_no': receipt})
    _require_dart_archive(data, 'report archive')
    try:
        with ZipFile(BytesIO(data)) as zipped:
            entries = [entry for entry in zipped.infolist() if not entry.is_dir()]
            if not entries or sum(entry.file_size for entry in entries) > 32 * 1024 * 1024:
                raise InputError('invalid_data', 'invalid OpenDART report archive size')
            if zipped.testzip() is not None:
                raise InputError('invalid_data', 'OpenDART document checksum failed')
    except (BadZipFile, OSError, RuntimeError, NotImplementedError) as exc:
        raise InputError('invalid_data', 'malformed OpenDART report archive') from exc
    return {'status': 'ok', 'source': 'OpenDART original report archive', 'receipt': receipt,
            'url': f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}',
            'files': len(entries), 'archive_sha256': sha256(data).hexdigest(),
            'available_at': None, 'fetched_at_utc': _at()}


def dart_verify(key):
    """Check all three API paths against the known LS contract disclosure family."""
    company = dart_corp('006260', key)
    original = '20201217800256'
    amendments = ('20260812800769', '20260904800540')
    # The original and amendments are years apart. Use two bounded search windows.
    windows = ((date(2020, 12, 17), date(2020, 12, 17)),
               (date(2026, 8, 12), date(2026, 9, 4)))
    receipts = {
        filing['receipt']
        for start, end in windows
        for filing in dart_filings(company['corp_code'], start, end, key)['filings']
    }
    expected = (original, *amendments)
    if not set(expected).issubset(receipts):
        raise InputError('invalid_data', 'expected LS disclosure receipts missing from OpenDART lists')
    reports = [dart_document(receipt, key) for receipt in expected]
    return {'status': 'ok', 'source': 'OpenDART live API', 'symbol': company['symbol'],
            'corp_code': company['corp_code'], 'matched_receipts': list(expected),
            'documents': reports, 'fetched_at_utc': _at()}


def ecb_fx(currency, through):
    series = f'D.{currency}.EUR.SP00.A'
    data = fetch(ECB, f'/service/data/EXR/{series}', params={
        'format': 'csvdata', 'endPeriod': through.isoformat(), 'lastNObservations': 5,
    }, limit=64 * 1024)
    observations = {}
    try:
        for row in DictReader(StringIO(data.decode('utf-8-sig'))):
            day = date.fromisoformat(row['TIME_PERIOD'])
            value = row['OBS_VALUE']
            if (day > through or day in observations or row['KEY'] != f'EXR.{series}'
                    or row['CURRENCY'] != currency or row['CURRENCY_DENOM'] != 'EUR'
                    or row['UNIT_MULT'] != '0' or not FX_VALUE.fullmatch(value) or Decimal(value) <= 0):
                raise ValueError
            observations[day] = {'date': day.isoformat(), 'value': value, 'provider_status': row['OBS_STATUS']}
    except (KeyError, UnicodeError, TypeError, ValueError) as exc:
        raise InputError('invalid_data', 'invalid or misaligned ECB observation') from exc
    if not observations or len(observations) > 5:
        raise InputError('invalid_data', 'ECB did not return the bounded observation set')
    return {'status': 'ok', 'source': 'ECB reference exchange rates, SDMX', 'series': f'EXR.{series}',
            'unit': f'{currency} per EUR', 'through_date': through.isoformat(),
            'available_at': None, 'fetched_at_utc': _at(), 'vintage': 'current_provider_version',
            'observations': [observations[day] for day in sorted(observations)]}


def _next_month_day(obs: date, *, months_ahead: int, day_of_month: int) -> date:
    total = (obs.year * 12 + (obs.month - 1)) + months_ahead
    year, month = divmod(total, 12)
    return date(year, month + 1, day_of_month)


def _finite_float(raw) -> float | None:
    if raw in (None, '', '.', '-', 'NaN', 'nan', 'inf', '-inf'):
        return None
    try:
        cleaned = str(raw).replace(',', '').strip()
        if not cleaned or cleaned in {'.', '-'}:
            return None
        val = float(cleaned)
    except ValueError:
        return None
    if val != val or val in (float('inf'), float('-inf')):
        return None
    return val


def fred_series(series_id: str, start: date, end: date) -> dict:
    """Fetch keyless FRED public CSV series with conservative PIT available_date."""
    if not isinstance(series_id, str) or not re.fullmatch(r'[A-Z0-9_]{2,32}', series_id):
        raise InputError('invalid_request', 'invalid FRED series_id')
    if start > end:
        raise InputError('invalid_request', 'FRED start date must be <= end date')
    data = fetch(
        FRED,
        '/graph/fredgraph.csv',
        params={'id': series_id, 'cosd': start.isoformat(), 'coed': end.isoformat()},
        headers={
            'User-Agent': 'InvestmentOS-FRED/1.0',
            'Accept': '*/*',
            'Connection': 'close',
        },
        limit=4 * 1024 * 1024,
    )
    observations: list[dict] = []
    seen_dates: set[str] = set()
    try:
        reader = DictReader(StringIO(data.decode('utf-8-sig')))
        if not reader.fieldnames or len(reader.fieldnames) < 2:
            raise InputError('invalid_data', 'unexpected FRED CSV header')
        date_col = reader.fieldnames[0]
        val_col = series_id if series_id in reader.fieldnames else reader.fieldnames[1]
        is_monthly = series_id in FRED_MONTHLY_SERIES
        for row in reader:
            raw_day = (row.get(date_col) or '').strip()
            if not raw_day:
                continue
            obs = date.fromisoformat(raw_day)
            if not (start <= obs <= end):
                continue
            obs_iso = obs.isoformat()
            if obs_iso in seen_dates:
                continue
            val = _finite_float(row.get(val_col))
            if val is None:
                continue
            seen_dates.add(obs_iso)
            avail = _next_month_day(obs, months_ahead=1, day_of_month=15) if is_monthly else obs
            observations.append({
                'date': obs_iso,
                'available_date': avail.isoformat(),
                'value': val,
            })
    except (UnicodeError, CsvError, ValueError, KeyError) as exc:
        raise InputError('invalid_data', f'invalid FRED CSV payload for {series_id}') from exc
    observations.sort(key=lambda r: r['date'])
    return {
        'status': 'ok',
        'source': 'FRED public CSV',
        'series_id': series_id,
        'from': start.isoformat(),
        'through': end.isoformat(),
        'observations': observations,
        'fetched_at_utc': _at(),
        'order_authorized': False,
    }


def ecos_series(
    stat_code: str,
    cycle: str,
    start_period: str,
    end_period: str,
    item_code: str,
    key: str,
    *,
    series_id: str = '',
) -> dict:
    """Fetch Bank of Korea ECOS StatisticSearch series without ever leaking the API key."""
    if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9]{8,128}', key):
        raise InputError('access_required', 'ECOS API key is missing or invalid')
    if not re.fullmatch(r'[0-9A-Z]{4,16}', stat_code):
        raise InputError('invalid_request', 'invalid ECOS stat_code')
    if cycle not in {'D', 'M', 'Q', 'A'}:
        raise InputError('invalid_request', 'ECOS cycle must be D, M, Q, or A')
    if not re.fullmatch(r'[0-9A-Za-z_*]{1,32}', item_code):
        raise InputError('invalid_request', 'invalid ECOS item_code')
    if not re.fullmatch(r'[0-9]{4,8}', start_period) or not re.fullmatch(r'[0-9]{4,8}', end_period):
        raise InputError('invalid_request', 'invalid ECOS period range')
    label = series_id or f'ECOS_{stat_code}_{item_code}'
    path = f'/api/StatisticSearch/{key}/json/kr/1/10000/{stat_code}/{cycle}/{start_period}/{end_period}/{item_code}'
    try:
        raw = fetch(ECOS, path, limit=8 * 1024 * 1024)
    except InputError:
        raise InputError('unavailable', f'ECOS request failed for {label}') from None
    data = _json(raw)
    result_info = data.get('RESULT')
    if isinstance(result_info, dict):
        code = str(result_info.get('CODE') or '')
        if code == 'INFO-200':
            return {
                'status': 'ok',
                'source': 'BOK ECOS API',
                'series_id': label,
                'stat_code': stat_code,
                'cycle': cycle,
                'item_code': item_code,
                'unit': None,
                'observations': [],
                'fetched_at_utc': _at(),
                'order_authorized': False,
            }
        if code in {'ERROR-100', 'ERROR-200', 'ERROR-290', 'ERROR-300', 'ERROR-301'}:
            raise InputError('access_required', f'ECOS authentication or request error ({code})')
        raise InputError('unavailable', f'ECOS returned error code {code or "unknown"}')

    container = data.get('StatisticSearch')
    rows = container.get('row') if isinstance(container, dict) else None
    if not isinstance(rows, list):
        raise InputError('invalid_data', f'unexpected ECOS response schema for {label}')

    observations: list[dict] = []
    seen_dates: set[str] = set()
    unit_name = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        t_raw = str(row.get('TIME') or '').strip()
        val = _finite_float(row.get('DATA_VALUE'))
        if val is None or not t_raw:
            continue
        try:
            if cycle == 'D' and len(t_raw) == 8:
                obs = date(int(t_raw[:4]), int(t_raw[4:6]), int(t_raw[6:8]))
                avail = obs
            elif cycle == 'M' and len(t_raw) == 6:
                obs = date(int(t_raw[:4]), int(t_raw[4:6]), 1)
                avail = _next_month_day(obs, months_ahead=2, day_of_month=1)
            elif cycle == 'Q' and len(t_raw) == 6 and 'Q' in t_raw:
                yr = int(t_raw[:4])
                q = int(t_raw[5])
                obs = date(yr, (q - 1) * 3 + 1, 1)
                avail = _next_month_day(obs, months_ahead=4, day_of_month=1)
            elif cycle == 'A' and len(t_raw) == 4:
                obs = date(int(t_raw), 1, 1)
                avail = date(int(t_raw) + 1, 4, 1)
            else:
                continue
        except ValueError:
            continue
        obs_iso = obs.isoformat()
        if obs_iso in seen_dates:
            continue
        seen_dates.add(obs_iso)
        if unit_name is None and isinstance(row.get('UNIT_NAME'), str):
            unit_name = row['UNIT_NAME'].strip() or None
        observations.append({
            'date': obs_iso,
            'available_date': avail.isoformat(),
            'value': val,
        })
    observations.sort(key=lambda r: r['date'])
    return {
        'status': 'ok',
        'source': 'BOK ECOS API',
        'series_id': label,
        'stat_code': stat_code,
        'cycle': cycle,
        'item_code': item_code,
        'unit': unit_name,
        'observations': observations,
        'fetched_at_utc': _at(),
        'order_authorized': False,
    }


def krx_market_master(market: str, day: date, key: str) -> list[dict]:
    """Fetch KRX official instrument base info rows for a market and date."""
    return _krx_rows(market, day, key, master=True)


def dart_corp_table(key: str) -> dict[str, dict]:
    """Fetch full OpenDART corpCode.xml mapping indexed by 6-digit stock_code."""
    data = fetch(DART, '/api/corpCode.xml', params={'crtfc_key': key})
    _require_dart_archive(data, 'corporate-code archive')
    table: dict[str, dict] = {}
    try:
        root = ElementTree.fromstring(_archive(data, 'CORPCODE.xml'))
        for row in root.findall('list'):
            stock_code = (row.findtext('stock_code') or '').strip()
            corp_code = (row.findtext('corp_code') or '').strip()
            if not SYMBOL.fullmatch(stock_code) or not DAY.fullmatch(corp_code):
                continue
            mod_dt = (row.findtext('modify_date') or '').strip()
            prev = table.get(stock_code)
            if prev is None or mod_dt >= prev.get('modify_date', ''):
                table[stock_code] = {
                    'corp_code': corp_code,
                    'corp_name': (row.findtext('corp_name') or '').strip(),
                    'modify_date': mod_dt,
                }
    except ElementTree.ParseError as exc:
        raise InputError('invalid_data', 'invalid OpenDART corporate-code XML') from exc
    return table


def _rcept_dt_from_no(rcept_no: str) -> str | None:
    if isinstance(rcept_no, str) and RECEIPT.fullmatch(rcept_no):
        raw = rcept_no[:8]
        try:
            return date(int(raw[:4]), int(raw[4:6]), int(raw[6:8])).isoformat()
        except ValueError:
            return None
    return None


def _normalize_dart_account_rows(rows: list[dict], *, endpoint: str) -> list[dict]:
    out: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        rcept_no = str(row.get('rcept_no') or '').strip()
        rcept_dt = _rcept_dt_from_no(rcept_no)
        if not rcept_dt:
            continue
        out.append({
            'corp_code': str(row.get('corp_code') or '').strip(),
            'stock_code': str(row.get('stock_code') or '').strip(),
            'bsns_year': str(row.get('bsns_year') or '').strip(),
            'reprt_code': str(row.get('reprt_code') or '').strip(),
            'fs_div': str(row.get('fs_div') or '').strip(),
            'sj_div': str(row.get('sj_div') or '').strip(),
            'account_nm': str(row.get('account_nm') or '').strip(),
            'thstrm_amount': str(row.get('thstrm_amount') or '').strip(),
            'frmtrm_amount': str(row.get('frmtrm_amount') or '').strip(),
            'rcept_no': rcept_no,
            'rcept_dt': rcept_dt,
            'currency': str(row.get('currency') or 'KRW').strip(),
            'source_endpoint': endpoint,
        })
    return out


def dart_multi_account(corp_codes: list[str], bsns_year: int, reprt_code: str, key: str) -> list[dict]:
    """Batch-fetch OpenDART fnlttMultiAcnt.json (up to 100 corps) keyed by rcept_dt."""
    clean_codes = [c.strip() for c in corp_codes if isinstance(c, str) and DAY.fullmatch(c.strip())]
    if not clean_codes or len(clean_codes) > 100:
        raise InputError('invalid_request', 'corp_codes must contain 1..100 eight-digit OpenDART codes')
    if reprt_code not in DART_REPRT_CODES:
        raise InputError('invalid_request', f'invalid reprt_code: {reprt_code}')
    data = _json(fetch(
        DART,
        '/api/fnlttMultiAcnt.json',
        params={
            'crtfc_key': key,
            'corp_code': ','.join(clean_codes),
            'bsns_year': str(int(bsns_year)),
            'reprt_code': reprt_code,
        },
        limit=16 * 1024 * 1024,
    ))
    status = data.get('status')
    if status == '013':
        return []
    if status != '000':
        raise _dart_error(status, 'multi-account financials')
    rows = data.get('list')
    if not isinstance(rows, list):
        raise InputError('invalid_data', 'unexpected OpenDART multi-account schema')
    return _normalize_dart_account_rows(rows, endpoint='fnlttMultiAcnt')


def dart_single_account_all(corp_code: str, bsns_year: int, reprt_code: str, fs_div: str, key: str) -> list[dict]:
    """Fetch full OpenDART fnlttSinglAcntAll.json rows (including CF/OCF, AR, inventory)."""
    if not isinstance(corp_code, str) or not DAY.fullmatch(corp_code):
        raise InputError('invalid_request', 'expected an eight-digit OpenDART corp_code')
    if reprt_code not in DART_REPRT_CODES:
        raise InputError('invalid_request', f'invalid reprt_code: {reprt_code}')
    if fs_div not in {'CFS', 'OFS'}:
        raise InputError('invalid_request', "fs_div must be 'CFS' or 'OFS'")
    data = _json(fetch(
        DART,
        '/api/fnlttSinglAcntAll.json',
        params={
            'crtfc_key': key,
            'corp_code': corp_code,
            'bsns_year': str(int(bsns_year)),
            'reprt_code': reprt_code,
            'fs_div': fs_div,
        },
        limit=16 * 1024 * 1024,
    ))
    status = data.get('status')
    if status == '013':
        return []
    if status != '000':
        raise _dart_error(status, 'single-account all financials')
    rows = data.get('list')
    if not isinstance(rows, list):
        raise InputError('invalid_data', 'unexpected OpenDART single-account-all schema')
    return _normalize_dart_account_rows(rows, endpoint='fnlttSinglAcntAll')


def dart_dilution_events(corp_code: str, start: date, end: date, key: str) -> list[dict]:
    """Fetch OpenDART dilution decisions (paid-in capital increase, CB, BW) keyed by rcept_dt."""
    if not isinstance(corp_code, str) or not DAY.fullmatch(corp_code):
        raise InputError('invalid_request', 'expected an eight-digit OpenDART corp_code')
    if start > end:
        raise InputError('invalid_request', 'start date must be <= end date')
    events: list[dict] = []
    params = {
        'crtfc_key': key,
        'corp_code': corp_code,
        'bgn_de': start.strftime('%Y%m%d'),
        'end_de': end.strftime('%Y%m%d'),
    }
    for ep, ev_type in DART_DILUTION_ENDPOINTS:
        data = _json(fetch(DART, f'/api/{ep}.json', params=params, limit=8 * 1024 * 1024))
        status = data.get('status')
        if status == '013':
            continue
        if status != '000':
            raise _dart_error(status, ep)
        rows = data.get('list')
        if not isinstance(rows, list):
            raise InputError('invalid_data', f'unexpected OpenDART {ep} schema')
        for row in rows:
            if not isinstance(row, dict):
                continue
            rcept_no = str(row.get('rcept_no') or '').strip()
            rcept_dt = _rcept_dt_from_no(rcept_no)
            if not rcept_dt:
                continue
            events.append({
                'rcept_no': rcept_no,
                'rcept_dt': rcept_dt,
                'corp_code': corp_code,
                'event_type': ev_type,
                'raw': row,
            })
    return events


def dart_company_overview(corp_code: str, key: str) -> dict:
    """Fetch OpenDART company overview (`induty_code`, `corp_cls`) via `/api/company.json`."""
    if not isinstance(corp_code, str) or not DAY.fullmatch(corp_code):
        raise InputError('invalid_request', 'expected an eight-digit OpenDART corp_code')
    data = _json(fetch(DART, '/api/company.json', params={'crtfc_key': key, 'corp_code': corp_code}, limit=1024 * 1024))
    status = str(data.get('status') or '')
    if status == '013':
        return {'corp_code': corp_code, 'stock_code': '', 'corp_name': '', 'induty_code': '', 'corp_cls': '', 'status': '013'}
    if status != '000':
        raise _dart_error(status, 'company')
    return {
        'corp_code': corp_code,
        'stock_code': str(data.get('stock_code') or '').strip(),
        'corp_name': str(data.get('corp_name') or '').strip(),
        'induty_code': str(data.get('induty_code') or '').strip(),
        'corp_cls': str(data.get('corp_cls') or '').strip(),
        'status': '000',
    }


def _key(provider, prompt):
    key = os.environ.get(f'{provider}_API_KEY', '')
    if not key and prompt and sys.stdin.isatty() and sys.stderr.isatty():
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', GetPassWarning)
                key = getpass(f'{provider} API key (hidden): ')
        except (EOFError, GetPassWarning) as exc:
            raise InputError('access_required', 'a private terminal is required') from exc
    if not re.fullmatch(r'[A-Za-z0-9]{8,128}', key):
        raise InputError('access_required', f'{provider} API key is missing or invalid')
    return key


def _parse_date(raw):
    try:
        day = date.fromisoformat(raw)
        if day.isoformat() == raw:
            return day
    except ValueError:
        pass
    raise argparse.ArgumentTypeError('expected YYYY-MM-DD')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prompt-key', action='store_true', help='read approved API key once from a private terminal')
    commands = parser.add_subparsers(dest='command', required=True)
    peers = commands.add_parser('kis-peers')
    breadth = commands.add_parser('krx-breadth')
    fdr = commands.add_parser('fdr-breadth', help='read research breadth from one pinned public FDR archive')
    fdr.add_argument('--revision', required=True, help='full commit SHA of the FinanceDataReader cache')
    instrument = commands.add_parser('krx-instrument', help='read optional historical KRX instrument metadata')
    krx_check = commands.add_parser('krx-verify', help='check both KRX daily trading feeds for historical breadth')
    corp = commands.add_parser('dart-corp')
    document = commands.add_parser('dart-document')
    filings = commands.add_parser('dart-filings')
    commands.add_parser('dart-verify', help='check OpenDART against the known LS original and amendments')
    fx = commands.add_parser('ecb-fx')
    for command in (peers, breadth, instrument):
        command.add_argument('--market', choices=MARKETS, required=True)
    for command in (peers, instrument, corp):
        command.add_argument('symbol')
    for command in (breadth, instrument, krx_check, fdr):
        command.add_argument('day', type=_parse_date)
    filings.add_argument('corp_code')
    filings.add_argument('start', type=_parse_date)
    filings.add_argument('through', type=_parse_date)
    document.add_argument('receipt')
    fx.add_argument('currency')
    fx.add_argument('through', type=_parse_date)
    args = parser.parse_args(argv)
    try:
        if hasattr(args, 'symbol') and not SYMBOL.fullmatch(args.symbol):
            raise InputError('invalid_request', 'expected a six-digit equity symbol')
        if hasattr(args, 'day') and args.day >= _today():
            raise InputError('invalid_request', 'select a prior session to exclude intraday records')
        if args.command == 'kis-peers':
            result = kis_peers(args.market, args.symbol)
        elif args.command == 'krx-breadth':
            result = krx_breadth(args.market, args.day, _key('KRX', args.prompt_key))
        elif args.command == 'fdr-breadth':
            result = fdr_breadth(args.day, args.revision)
        elif args.command == 'krx-instrument':
            result = krx_instrument(args.market, args.day, args.symbol, _key('KRX', args.prompt_key))
        elif args.command == 'krx-verify':
            result = krx_verify(args.day, _key('KRX', args.prompt_key))
        elif args.command == 'dart-corp':
            result = dart_corp(args.symbol, _key('OPENDART', args.prompt_key))
        elif args.command == 'dart-verify':
            result = dart_verify(_key('OPENDART', args.prompt_key))
        elif args.command == 'dart-document':
            if not RECEIPT.fullmatch(args.receipt):
                raise InputError('invalid_request', 'expected a 14-digit OpenDART receipt number')
            result = dart_document(args.receipt, _key('OPENDART', args.prompt_key))
        elif args.command == 'ecb-fx':
            if not re.fullmatch(r'[A-Z]{3}', args.currency) or args.through >= _today():
                raise InputError('invalid_request', 'use an uppercase currency and a prior date')
            result = ecb_fx(args.currency, args.through)
        else:
            if not DAY.fullmatch(args.corp_code):
                raise InputError('invalid_request', 'expected an eight-digit OpenDART company code')
            result = dart_filings(args.corp_code, args.start, args.through, _key('OPENDART', args.prompt_key))
    except InputError as exc:
        print(json.dumps(exc.result(), ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 1 if args.command == 'krx-verify' and result['status'] != 'ok' else 0


if __name__ == '__main__':
    raise SystemExit(main())
