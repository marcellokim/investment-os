"""Owner-run KIS read-only checks for a public quote or bounded daily history."""
import argparse
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from getpass import GetPassWarning, getpass
from http.client import HTTPException, HTTPSConnection
import json
from pathlib import Path
import re
import resource
import ssl
import sys
import tempfile
from urllib.parse import urlencode
import warnings
from zoneinfo import ZoneInfo

HOST = 'openapi.koreainvestment.com'
PORT = 9443
TOKEN_PATH = '/oauth2/tokenP'
APPROVAL_PATH = '/oauth2/Approval'
QUOTE_PATH = '/uapi/domestic-stock/v1/quotations/inquire-price'
ASKING_PRICE_PATH = '/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn'
TR_ID = 'FHKST01010100'
ASKING_TR_ID = 'FHKST01010200'
DAILY_PATH = '/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice'
MINUTE_TODAY_PATH = '/uapi/domestic-stock/v1/quotations/inquire-time-itemchartprice'
MINUTE_TODAY_TR_ID = 'FHKST03010200'
MINUTE_DAILY_PATH = '/uapi/domestic-stock/v1/quotations/inquire-time-dailychartprice'
MINUTE_DAILY_TR_ID = 'FHKST03010230'
INVESTOR_PATH = '/uapi/domestic-stock/v1/quotations/inquire-investor'
INVESTOR_TR_ID = 'FHKST01010900'
INVESTOR_DAILY_PATH = '/uapi/domestic-stock/v1/quotations/investor-trade-by-stock-daily'
INVESTOR_DAILY_TR_ID = 'FHPTJ04160001'
FOREIGN_INST_TOTAL_PATH = '/uapi/domestic-stock/v1/quotations/foreign-institution-total'
FOREIGN_INST_TOTAL_TR_ID = 'FHPTJ04400000'
INDEX_PATH = '/uapi/domestic-stock/v1/quotations/inquire-daily-indexchartprice'
INDEX_SNAPSHOT_PATH = '/uapi/domestic-stock/v1/quotations/inquire-index-price'
INDEX_DAILY_PATH = '/uapi/domestic-stock/v1/quotations/inquire-index-daily-price'
HOLIDAY_PATH = '/uapi/domestic-stock/v1/quotations/chk-holiday'
HISTORY_START, HISTORY_END = date(2025, 1, 2), date(2025, 3, 31)
KOSPI = '0001'
PRICE = re.compile(r'[0-9]{1,13}(?:\.[0-9]{1,6})?')
MAX_BODY = 128 * 1024
SYMBOL = re.compile(r'[0-9]{6}')
INDEX_CODE = re.compile(r'[0-9]{4}')
HHMMSS = re.compile(r'(?:[01][0-9]|2[0-3])[0-5][0-9][0-5][0-9]')
APPROVAL_KEY = re.compile(r'[0-9a-zA-Z._-]{1,286}')
VOLATILITY_INDEX_CODES = frozenset({'0503'})
SEOUL = ZoneInfo('Asia/Seoul')
HEADER_VALUE = re.compile(r'[\x21-\x7e]{1,8192}')
SIGNED_INT = re.compile(r'[+-]?[0-9]{1,16}')
UNSIGNED_INT = re.compile(r'[0-9]{1,16}')
PCT_VALUE = re.compile(r'[+-]?[0-9]{1,6}(?:\.[0-9]{1,6})?')
MARKET_WARNINGS = {'01': 'market_warning_caution', '02': 'market_warning_warning', '03': 'market_warning_danger'}
STATUS_CODE_EXCLUSIONS = {
    '51': 'managed_issue',
    '52': 'market_warning_danger',
    '53': 'market_warning_warning',
    '54': 'market_warning_caution',
    '58': 'trading_halt',
    '59': 'short_term_overheated',
}


class ProbeError(Exception):
    """A bounded diagnostic; do not print server bodies or client exceptions."""


def _request_json(stage, method, path, *, headers, body=None):
    # Direct TLS with the distribution trust store. No proxy, redirects, or TLS key log.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        context.load_verify_locations(cafile='/etc/ssl/certs/ca-certificates.crt')
        connection = HTTPSConnection(HOST, PORT, context=context, timeout=12)
        try:
            connection.request(method, path, body=body, headers=headers)
            reply = connection.getresponse()
            if reply.status != 200:
                raise ProbeError(f'{stage}: HTTP {reply.status}')
            data = reply.read(MAX_BODY + 1)
        finally:
            connection.close()
    except (OSError, HTTPException):
        raise ProbeError(f'{stage}: transport or TLS failure') from None
    if len(data) > MAX_BODY:
        raise ProbeError(f'{stage}: response too large')
    try:
        decoded = json.loads(data)
    except (ValueError, RecursionError):
        raise ProbeError(f'{stage}: invalid JSON') from None
    if not isinstance(decoded, dict):
        raise ProbeError(f'{stage}: unexpected response shape')
    return decoded


def _issue_token(app_key, app_secret):
    if not all(HEADER_VALUE.fullmatch(value) for value in (app_key, app_secret)):
        raise ProbeError('missing or invalid credentials; nothing sent')
    common = {'Content-Type': 'application/json; charset=utf-8', 'Accept': 'application/json'}
    token_response = _request_json('token', 'POST', TOKEN_PATH, headers=common, body=json.dumps({
        'grant_type': 'client_credentials', 'appkey': app_key, 'appsecret': app_secret,
    }).encode())
    token = token_response.get('access_token')
    if not isinstance(token, str) or not HEADER_VALUE.fullmatch(token):
        raise ProbeError('token: no valid access token returned')
    return token, token_response.get('expires_in'), token_response.get('access_token_token_expired')


def _auth_headers(app_key, app_secret, token):
    return {'Content-Type': 'application/json; charset=utf-8', 'Accept': 'application/json',
            'authorization': f'Bearer {token}',
            'appkey': app_key, 'appsecret': app_secret, 'custtype': 'P'}


def _market_headers(app_key, app_secret):
    token, _, _ = _issue_token(app_key, app_secret)
    return _auth_headers(app_key, app_secret, token)


def read_quote(symbol, app_key, app_secret):
    if not SYMBOL.fullmatch(symbol):
        raise ProbeError('expected an exact six-digit KRX stock code')
    return _quote_with_headers(symbol, _market_headers(app_key, app_secret))


def _quote_with_headers(symbol, headers):
    path = QUOTE_PATH + '?' + urlencode({'FID_COND_MRKT_DIV_CODE': 'J', 'FID_INPUT_ISCD': symbol})
    quote = _request_json('quote', 'GET', path, headers={**headers, 'tr_id': TR_ID})
    if quote.get('rt_cd') != '0':
        raise ProbeError('quote: KIS rejected')
    output = quote.get('output')
    if not isinstance(output, dict) or output.get('stck_shrn_iscd') != symbol:
        raise ProbeError('quote: symbol mismatch')
    price = output.get('stck_prpr')
    if not isinstance(price, str) or not re.fullmatch(r'[0-9]{1,13}', price) or int(price) <= 0:
        raise ProbeError('quote: no valid KRW price returned')
    result = {'status': 'ok', 'environment': 'live', 'requested_symbol': symbol, 'reported_symbol': symbol,
              'market': 'KRX', 'price_krw': int(price), 'fetched_at_utc': datetime.now(UTC).isoformat()}
    for raw_key, out_key in (('stck_oprc', 'open_krw'), ('stck_hgpr', 'high_krw'), ('stck_lwpr', 'low_krw'),
                             ('stck_sdpr', 'prev_close_krw'), ('acml_vol', 'volume'),
                             ('acml_tr_pbmn', 'turnover_krw'), ('aspr_unit', 'tick_size_krw')):
        raw = output.get(raw_key)
        if isinstance(raw, str) and UNSIGNED_INT.fullmatch(raw):
            result[out_key] = int(raw)
    for raw_key, out_key in (('frgn_ntby_qty', 'foreign_net_qty'), ('pgtr_ntby_qty', 'program_net_qty')):
        raw = output.get(raw_key)
        if isinstance(raw, str) and SIGNED_INT.fullmatch(raw):
            result[out_key] = int(raw)
    change = output.get('prdy_ctrt')
    if isinstance(change, str) and PCT_VALUE.fullmatch(change):
        result['change_pct'] = change
    sector = output.get('bstp_kor_isnm')
    if isinstance(sector, str):
        cleaned = sector.strip()
        if cleaned and len(cleaned) <= 64 and all(ch.isprintable() for ch in cleaned):
            result['sector_name'] = cleaned
    status_keys = {'temp_stop_yn', 'iscd_stat_cls_code', 'sltr_yn', 'mang_issu_cls_code',
                   'short_over_yn', 'invt_caful_yn', 'mrkt_warn_cls_code', 'acml_vol', 'vi_cls_code'}
    vi_raw = output.get('vi_cls_code')
    vi_active = False
    if isinstance(vi_raw, str) and re.fullmatch(r'[A-Za-z0-9]{1,8}', vi_raw):
        result['vi_cls_code'] = vi_raw
        vi_active = vi_raw not in ('', '0', 'N')
        result['vi_active'] = vi_active
    if status_keys & output.keys():
        stat_code = output.get('iscd_stat_cls_code')
        stat_code = stat_code if isinstance(stat_code, str) else ''
        warn_code = output.get('mrkt_warn_cls_code')
        warn_code = warn_code if isinstance(warn_code, str) else ''
        halted = output.get('temp_stop_yn') == 'Y' or stat_code == '58'
        exclusions = []

        def add_flag(flag: str) -> None:
            if flag and flag not in exclusions:
                exclusions.append(flag)

        if halted:
            add_flag('trading_halt')
        if vi_active:
            add_flag('vi_active')
        if output.get('sltr_yn') == 'Y':
            add_flag('clearance_trade')
        if output.get('mang_issu_cls_code') == 'Y':
            add_flag('managed_issue')
        if output.get('short_over_yn') == 'Y':
            add_flag('short_term_overheated')
        if output.get('invt_caful_yn') == 'Y':
            add_flag('investment_caution')
        if stat_flag := STATUS_CODE_EXCLUSIONS.get(stat_code):
            add_flag(stat_flag)
        if warn := MARKET_WARNINGS.get(warn_code):
            add_flag(warn)
        result['trading_state'] = 'halted' if halted else ('no_trade' if result.get('volume') == 0 else 'traded')
        result['forced_exclusions'] = exclusions
    return result


def session_date(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        raise ProbeError('expected an ISO date')
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ProbeError('invalid session date') from None


def recent_window(through, today=None, *, allow_today=False):
    end = session_date(through)
    today = today or datetime.now(SEOUL).date()
    in_range = (today - timedelta(days=14) <= end <= today) if allow_today else (today - timedelta(days=14) <= end < today)
    if not in_range or end.weekday() >= 5:
        raise ProbeError('choose a past weekday within 14 days; current session excluded')
    return end - timedelta(days=115), end


def _asking_price(symbol, headers):
    if not SYMBOL.fullmatch(symbol):
        raise ProbeError('expected an exact six-digit KRX stock code')
    path = ASKING_PRICE_PATH + '?' + urlencode({'FID_COND_MRKT_DIV_CODE': 'J', 'FID_INPUT_ISCD': symbol})
    reply = _request_json('asking price', 'GET', path, headers={**headers, 'tr_id': ASKING_TR_ID})
    if reply.get('rt_cd') != '0':
        raise ProbeError('asking price: KIS rejected')
    output1 = reply.get('output1')
    output2 = reply.get('output2')
    if isinstance(output2, list) and len(output2) == 1:
        output2 = output2[0]
    if not isinstance(output1, dict) or (output2 is not None and not isinstance(output2, dict)):
        raise ProbeError('asking price: invalid response shape')
    if isinstance(output2, dict) and output2.get('stck_shrn_iscd') and output2.get('stck_shrn_iscd') != symbol:
        raise ProbeError('asking price: symbol mismatch')

    def _uint(mapping, key):
        raw = mapping.get(key)
        if isinstance(raw, str) and UNSIGNED_INT.fullmatch(raw):
            return int(raw)
        return None

    ask_levels = [(_uint(output1, f'askp{i}'), _uint(output1, f'askp_rsqn{i}')) for i in range(1, 6)]
    bid_levels = [(_uint(output1, f'bidp{i}'), _uint(output1, f'bidp_rsqn{i}')) for i in range(1, 6)]
    best_ask, best_bid = ask_levels[0][0], bid_levels[0][0]
    if best_ask is None or best_bid is None or best_ask <= 0 or best_bid <= 0 or best_ask < best_bid:
        raise ProbeError('asking price: invalid top of book')
    mid = Decimal(best_ask + best_bid) / Decimal(2)
    spread = best_ask - best_bid
    spread_bps = f"{(Decimal(spread) / mid * Decimal(10000)):.2f}"
    top5_ask_val = sum(px * qty for px, qty in ask_levels if px is not None and qty is not None)
    top5_bid_val = sum(px * qty for px, qty in bid_levels if px is not None and qty is not None)
    result = {
        'status': 'ok',
        'source': 'KIS live REST',
        'requested_symbol': symbol,
        'market': 'KRX',
        'best_ask_krw': best_ask,
        'best_bid_krw': best_bid,
        'best_ask_qty': ask_levels[0][1] or 0,
        'best_bid_qty': bid_levels[0][1] or 0,
        'spread_krw': spread,
        'spread_bps': spread_bps,
        'top5_ask_value_krw': top5_ask_val,
        'top5_bid_value_krw': top5_bid_val,
        'total_ask_qty': _uint(output1, 'total_askp_rsqn'),
        'total_bid_qty': _uint(output1, 'total_bidp_rsqn'),
        'finality': 'unverified_snapshot',
        'fetched_at_utc': datetime.now(UTC).isoformat(),
    }
    if isinstance(output2, dict):
        if (prpr := _uint(output2, 'stck_prpr')) is not None and prpr > 0:
            result['price_krw'] = prpr
        if (exp_px := _uint(output2, 'antc_cnpr')) is not None:
            result['expected_price_krw'] = exp_px
        if (exp_vol := _uint(output2, 'antc_vol')) is not None:
            result['expected_volume'] = exp_vol
        vi = output2.get('vi_cls_code')
        if isinstance(vi, str) and re.fullmatch(r'[A-Za-z0-9]{1,8}', vi):
            result['vi_cls_code'] = vi
            result['vi_active'] = vi not in ('', '0', 'N')
    return result


def _index_snapshot(code, headers):
    query = urlencode({'FID_COND_MRKT_DIV_CODE': 'U', 'FID_INPUT_ISCD': code})
    reply = _request_json('index snapshot', 'GET', INDEX_SNAPSHOT_PATH + '?' + query,
                          headers={**headers, 'tr_id': 'FHPUP02100000'})
    row = reply.get('output')
    if reply.get('rt_cd') != '0' or not isinstance(row, dict):
        raise ProbeError('index snapshot: KIS rejected or response missing')
    fields = {'advancing': 'ascn_issu_cnt', 'declining': 'down_issu_cnt',
              'unchanged': 'stnr_issu_cnt', 'turnover_provider_units': 'acml_tr_pbmn'}
    counts = {k: row.get(v) for k, v in fields.items()}
    level, change = row.get('bstp_nmix_prpr'), row.get('bstp_nmix_prdy_ctrt')
    if (any(not isinstance(v, str) or not re.fullmatch(r'[0-9]{1,16}', v) for v in counts.values())
            or not isinstance(level, str) or not PRICE.fullmatch(level) or Decimal(level) <= 0
            or not isinstance(change, str) or not re.fullmatch(r'[+-]?[0-9]{1,6}(?:\.[0-9]{1,6})?', change)):
        raise ProbeError('index snapshot: invalid or missing market fields')
    counts = {k: int(v) for k, v in counts.items()}
    result = {'status': 'ok', 'source': 'KIS live REST', 'requested_index_code': code,
              'index_level': level, 'change_pct': change, **counts,
              'finality': 'unverified_snapshot', 'fetched_at_utc': datetime.now(UTC).isoformat()}
    if not (counts['advancing'] + counts['declining'] + counts['unchanged']):
        if code not in VOLATILITY_INDEX_CODES:
            raise ProbeError('index snapshot: market breadth unavailable')
        result['breadth'] = 'not_applicable'
    return result


def _index_daily(code, through, headers):
    query = urlencode({'FID_COND_MRKT_DIV_CODE': 'U', 'FID_INPUT_ISCD': code,
                       'FID_PERIOD_DIV_CODE': 'D', 'FID_INPUT_DATE_1': through.strftime('%Y%m%d')})
    reply = _request_json('index daily context', 'GET', INDEX_DAILY_PATH + '?' + query,
                          headers={**headers, 'tr_id': 'FHPUP02120000'})
    rows = reply.get('output2')
    if reply.get('rt_cd') != '0' or not isinstance(rows, list):
        raise ProbeError('index daily context: KIS rejected or response missing')
    bars = {}
    # output1 is a current summary with no matching session date for its breadth counts.
    for row in rows:
        try:
            day = row['stck_bsop_date']
            if not isinstance(day, str) or not re.fullmatch(r'[0-9]{8}', day):
                raise ValueError
            parsed = date.fromisoformat(day)
            if parsed > through:
                continue
            close, turnover = row['bstp_nmix_prpr'], row['acml_tr_pbmn']
            if (day in bars or not PRICE.fullmatch(close) or Decimal(close) <= 0
                    or not re.fullmatch(r'[0-9]{1,16}', turnover)):
                raise ValueError
            bars[day] = {'date': parsed.isoformat(), 'index_close': close,
                         'turnover_provider_units': int(turnover)}
        except (KeyError, ValueError, TypeError):
            raise ProbeError('index daily context: invalid or duplicate daily row') from None
    if through.strftime('%Y%m%d') not in bars:
        raise ProbeError('requested trading session unavailable')
    return {'status': 'ok', 'source': 'KIS live REST', 'requested_index_code': code,
            'through_date': through.isoformat(), 'bars': [bars[day] for day in sorted(bars)[-5:]],
            'breadth': 'not_reported_in_dated_rows', 'fetched_at_utc': datetime.now(UTC).isoformat()}


def _calendar_day(day, headers):
    day_key = day.strftime('%Y%m%d')
    query = urlencode({'BASS_DT': day_key, 'CTX_AREA_NK': '', 'CTX_AREA_FK': ''})
    reply = _request_json('calendar day', 'GET', HOLIDAY_PATH + '?' + query,
                          headers={**headers, 'tr_id': 'CTCA0903R'})
    rows = reply.get('output')
    if reply.get('rt_cd') != '0' or not isinstance(rows, list):
        raise ProbeError('calendar day: KIS rejected or response missing')
    records = [row for row in rows if isinstance(row, dict) and row.get('bass_dt') == day_key]
    fields = {'business_day': 'bzdy_yn', 'trading_day': 'tr_day_yn', 'market_open_day': 'opnd_yn'}
    if len(records) != 1 or any(records[0].get(k) not in ('Y', 'N') for k in fields.values()):
        raise ProbeError('calendar day: exact day or flags unavailable')
    return {'status': 'ok', 'source': 'KIS live REST', 'date': day.isoformat(),
            **{name: records[0][key] == 'Y' for name, key in fields.items()},
            'fetched_at_utc': datetime.now(UTC).isoformat()}


def _daily_series(headers, symbol, *, index, start=HISTORY_START, end=HISTORY_END, turnover=None):
    stage, endpoint, tr_id, market = (
        ('index daily', INDEX_PATH, 'FHKUP03500100', 'U') if index
        else ('stock daily', DAILY_PATH, 'FHKST03010100', 'J')
    )
    params = {'FID_COND_MRKT_DIV_CODE': market, 'FID_INPUT_ISCD': symbol,
              'FID_INPUT_DATE_1': start.strftime('%Y%m%d'),
              'FID_INPUT_DATE_2': end.strftime('%Y%m%d'), 'FID_PERIOD_DIV_CODE': 'D'}
    if not index:
        params['FID_ORG_ADJ_PRC'] = '0'
    identity = 'bstp_cls_code' if index else 'stck_shrn_iscd'
    fields = (('bstp_nmix_oprc', 'bstp_nmix_hgpr', 'bstp_nmix_lwpr', 'bstp_nmix_prpr') if index
              else ('stck_oprc', 'stck_hgpr', 'stck_lwpr', 'stck_clpr'))
    data = {}
    cursor = end
    for _ in range(3 if index else 2):
        params['FID_INPUT_DATE_2'] = cursor.strftime('%Y%m%d')
        reply = _request_json(stage, 'GET', endpoint + '?' + urlencode(params), headers={**headers, 'tr_id': tr_id})
        if reply.get('rt_cd') != '0':
            raise ProbeError(f'{stage}: KIS rejected')
        info = reply.get('output1')
        if not isinstance(info, dict) or info.get(identity) != symbol:
            raise ProbeError(f'{stage}: response identity mismatch')
        output = reply.get('output2')
        if not isinstance(output, list) or not 1 <= len(output) <= 100:
            raise ProbeError(f'{stage}: incomplete or invalid daily response')
        oldest = _merge_daily_page(output, fields, cursor, data, stage, start=start, turnover=turnover)
        if oldest <= start + timedelta(days=7):
            break
        cursor = oldest - timedelta(days=1)
    days = sorted(data)
    if (len(days) < 40 or days[0] > (start + timedelta(days=7)).strftime('%Y%m%d') or
            days[-1] < (end - timedelta(days=7)).strftime('%Y%m%d')):
        raise ProbeError(f'{stage}: coverage incomplete')
    return days, data


def _merge_daily_page(output, fields, cursor, data, stage, *, start=HISTORY_START, turnover=None):
    oldest = cursor
    for row in output:
        try:
            day = row['stck_bsop_date']
            if not re.fullmatch(r'[0-9]{8}', day):
                raise ValueError
            dt = datetime.strptime(day, '%Y%m%d').date()
            values = [row[f] for f in (*fields, 'acml_vol')]
            if not all(PRICE.fullmatch(s) for s in values[:4]) or not re.fullmatch(r'[0-9]{1,16}', values[4]):
                raise ValueError
            o, h, low, c = map(Decimal, values[:4])
            if not (0 < low <= min(o, c) <= max(o, c) <= h):
                raise ValueError
            if day in data or not start <= dt <= cursor or dt.weekday() >= 5:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise ProbeError(f'{stage}: invalid or duplicate daily row') from None
        data[day] = ','.join((day, *values)) + '\n'
        if turnover is not None:
            raw_turn = row.get('acml_tr_pbmn')
            if isinstance(raw_turn, str) and UNSIGNED_INT.fullmatch(raw_turn):
                turnover[day] = int(raw_turn)
        oldest = min(oldest, dt)
    return oldest


def _index_history(code, start, end, headers):
    if not isinstance(code, str) or not INDEX_CODE.fullmatch(code):
        raise ProbeError('expected a four-digit KIS index code')
    turnover = {}
    days, index = _daily_series(headers, code, index=True, start=start, end=end, turnover=turnover)
    payload = {
        'status': 'ok',
        'source': 'KIS live REST',
        'requested_index_code': code,
        'from': start.isoformat(),
        'to': end.isoformat(),
        'bars': len(days),
        'index_csv': ''.join(index[d] for d in days),
        'fetched_at_utc': datetime.now(UTC).isoformat(),
    }
    if turnover:
        payload['turnover_by_day'] = turnover
    return payload


def _history_with_turnover(symbol, headers, *, start=HISTORY_START, end=HISTORY_END):
    stock_turnover = {}
    index_turnover = {}
    days, stock = _daily_series(headers, symbol, index=False, start=start, end=end, turnover=stock_turnover)
    index_days, index = _daily_series(headers, KOSPI, index=True, start=start, end=end, turnover=index_turnover)
    if days != index_days:
        raise ProbeError('daily history: stock and index trading dates differ')
    return days, stock, index, stock_turnover, index_turnover


def read_history(symbol, app_key, app_secret, root):
    if not SYMBOL.fullmatch(symbol):
        raise ProbeError('expected an exact six-digit KRX stock code')
    days, stock, index = _history_with_headers(symbol, _market_headers(app_key, app_secret))
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    if root.is_symlink() or root.stat().st_mode & 0o077:
        raise ProbeError('daily history: use a private, non-symlink storage directory')
    dataset = Path(tempfile.mkdtemp(prefix='kis-history-', dir=root.resolve()))
    result = {'status': 'ok', 'source': 'KIS live REST', 'dataset': str(dataset),
              'series_counts': {symbol: len(days), 'KOSPI': len(days)},
              'requested': [HISTORY_START.isoformat(), HISTORY_END.isoformat()],
              'observed': [days[0], days[-1]], 'stock_price_type': 'adjusted',
              'fetched_at_utc': datetime.now(UTC).isoformat()}
    for filename, text in ((symbol + '.csv', ''.join(stock[d] for d in days)),
                           ('kospi.csv', ''.join(index[d] for d in days)),
                           ('manifest.json', json.dumps(result, ensure_ascii=False) + '\n')):
        p = dataset / filename
        with p.open('x', encoding='utf-8') as fh:
            p.chmod(0o600)
            fh.write(text)
    return result


def _history_with_headers(symbol, headers, *, start=HISTORY_START, end=HISTORY_END):
    days, stock = _daily_series(headers, symbol, index=False, start=start, end=end)
    index_days, index = _daily_series(headers, KOSPI, index=True, start=start, end=end)
    if days != index_days:
        raise ProbeError('daily history: stock and index trading dates differ')
    return days, stock, index


def _issue_ws_approval_key(app_key, app_secret):
    if not all(isinstance(value, str) and HEADER_VALUE.fullmatch(value) for value in (app_key, app_secret)):
        raise ProbeError('missing or invalid credentials; nothing sent')
    common = {'Content-Type': 'application/json; charset=utf-8', 'Accept': 'application/json'}
    # KIS /oauth2/Approval requires `secretkey` (not `appsecret`).
    reply = _request_json('ws approval', 'POST', APPROVAL_PATH, headers=common, body=json.dumps({
        'grant_type': 'client_credentials', 'appkey': app_key, 'secretkey': app_secret,
    }).encode())
    key = reply.get('approval_key')
    if not isinstance(key, str) or not APPROVAL_KEY.fullmatch(key):
        raise ProbeError('ws approval: no valid approval key returned')
    return key


def _weekly_history(symbol, headers, *, start, end):
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        raise ProbeError('expected an exact six-digit KRX stock code')
    if not (isinstance(start, date) and isinstance(end, date) and start <= end):
        raise ProbeError('weekly history: invalid date range')
    params = {
        'FID_COND_MRKT_DIV_CODE': 'J',
        'FID_INPUT_ISCD': symbol,
        'FID_INPUT_DATE_1': start.strftime('%Y%m%d'),
        'FID_INPUT_DATE_2': end.strftime('%Y%m%d'),
        'FID_PERIOD_DIV_CODE': 'W',
        'FID_ORG_ADJ_PRC': '0',
    }
    data = {}
    cursor = end
    for _ in range(3):
        params['FID_INPUT_DATE_2'] = cursor.strftime('%Y%m%d')
        reply = _request_json('weekly history', 'GET', DAILY_PATH + '?' + urlencode(params),
                              headers={**headers, 'tr_id': 'FHKST03010100'})
        if reply.get('rt_cd') != '0':
            raise ProbeError('weekly history: KIS rejected')
        info = reply.get('output1')
        if not isinstance(info, dict) or info.get('stck_shrn_iscd') != symbol:
            raise ProbeError('weekly history: response identity mismatch')
        output = reply.get('output2')
        if not isinstance(output, list) or not 1 <= len(output) <= 100:
            raise ProbeError('weekly history: incomplete or invalid weekly response')
        oldest = cursor
        for row in output:
            try:
                day_raw = row['stck_bsop_date']
                if not isinstance(day_raw, str) or not re.fullmatch(r'[0-9]{8}', day_raw):
                    raise ValueError
                dt = datetime.strptime(day_raw, '%Y%m%d').date()
                if not start <= dt <= cursor:
                    continue
                vals = [row[k] for k in ('stck_oprc', 'stck_hgpr', 'stck_lwpr', 'stck_clpr', 'acml_vol')]
                if not all(isinstance(s, str) and PRICE.fullmatch(s) for s in vals[:4]):
                    raise ValueError
                if not (isinstance(vals[4], str) and UNSIGNED_INT.fullmatch(vals[4])):
                    raise ValueError
                o, h, low, c = map(Decimal, vals[:4])
                if not (0 < low <= min(o, c) <= max(o, c) <= h):
                    raise ValueError
                bar = {
                    'date': dt.isoformat(),
                    'open_krw': int(o),
                    'high_krw': int(h),
                    'low_krw': int(low),
                    'close_krw': int(c),
                    'volume': int(vals[4]),
                }
                raw_turn = row.get('acml_tr_pbmn')
                if isinstance(raw_turn, str) and UNSIGNED_INT.fullmatch(raw_turn):
                    bar['turnover_krw'] = int(raw_turn)
                if day_raw in data:
                    continue
                data[day_raw] = bar
                oldest = min(oldest, dt)
            except (KeyError, TypeError, ValueError):
                raise ProbeError('weekly history: invalid weekly row') from None
        if oldest <= start + timedelta(days=7) or oldest == cursor:
            break
        cursor = oldest - timedelta(days=1)
    if not data:
        raise ProbeError('weekly history: no bars returned')
    return {
        'status': 'ok',
        'source': 'KIS live REST',
        'symbol': symbol,
        'period': 'W',
        'from': start.isoformat(),
        'to': end.isoformat(),
        'bars': [data[k] for k in sorted(data)],
        'fetched_at_utc': datetime.now(UTC).isoformat(),
        'order_authorized': False,
    }


def _minute_history(symbol, headers, *, hour='153000', day=None, include_past=True):
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        raise ProbeError('expected an exact six-digit KRX stock code')
    if not isinstance(hour, str) or not HHMMSS.fullmatch(hour):
        raise ProbeError('minute history: expected HHMMSS hour')
    if day is None:
        endpoint, tr_id = MINUTE_TODAY_PATH, MINUTE_TODAY_TR_ID
        params = {
            'FID_COND_MRKT_DIV_CODE': 'J',
            'FID_INPUT_ISCD': symbol,
            'FID_INPUT_HOUR_1': hour,
            'FID_PW_DATA_INCU_YN': 'Y' if include_past else 'N',
            'FID_ETC_CLS_CODE': '',
        }
    elif isinstance(day, date):
        endpoint, tr_id = MINUTE_DAILY_PATH, MINUTE_DAILY_TR_ID
        params = {
            'FID_COND_MRKT_DIV_CODE': 'J',
            'FID_INPUT_ISCD': symbol,
            'FID_INPUT_HOUR_1': hour,
            'FID_INPUT_DATE_1': day.strftime('%Y%m%d'),
            'FID_PW_DATA_INCU_YN': 'Y' if include_past else 'N',
            'FID_FAKE_TICK_INCU_YN': '',
        }
    else:
        raise ProbeError('minute history: invalid date')
    reply = _request_json('minute history', 'GET', endpoint + '?' + urlencode(params),
                          headers={**headers, 'tr_id': tr_id})
    if reply.get('rt_cd') != '0':
        raise ProbeError('minute history: KIS rejected')
    rows = reply.get('output2')
    if not isinstance(rows, list):
        raise ProbeError('minute history: invalid response shape')
    parsed = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ProbeError('minute history: invalid row')
        try:
            d_raw = row['stck_bsop_date']
            t_raw = row['stck_cntg_hour']
            if not (isinstance(d_raw, str) and re.fullmatch(r'[0-9]{8}', d_raw)
                    and isinstance(t_raw, str) and HHMMSS.fullmatch(t_raw)):
                raise ValueError
            vals = [row[k] for k in ('stck_oprc', 'stck_hgpr', 'stck_lwpr', 'stck_prpr', 'cntg_vol')]
            if not all(isinstance(s, str) and PRICE.fullmatch(s) for s in vals[:4]):
                raise ValueError
            if not (isinstance(vals[4], str) and UNSIGNED_INT.fullmatch(vals[4])):
                raise ValueError
            o, h, low, c = map(Decimal, vals[:4])
            if not (0 < low <= min(o, c) <= max(o, c) <= h):
                raise ValueError
            dt_iso = datetime.strptime(d_raw, '%Y%m%d').date().isoformat()
            tm_iso = f'{t_raw[:2]}:{t_raw[2:4]}:{t_raw[4:6]}'
            bar = {
                'date': dt_iso,
                'time': tm_iso,
                'open_krw': int(o),
                'high_krw': int(h),
                'low_krw': int(low),
                'close_krw': int(c),
                'volume': int(vals[4]),
            }
            raw_turn = row.get('acml_tr_pbmn')
            if isinstance(raw_turn, str) and UNSIGNED_INT.fullmatch(raw_turn):
                bar['turnover_krw'] = int(raw_turn)
            parsed.setdefault((d_raw, t_raw), bar)
        except (KeyError, TypeError, ValueError):
            raise ProbeError('minute history: invalid minute bar row') from None
    return {
        'status': 'ok',
        'source': 'KIS live REST',
        'symbol': symbol,
        'requested_hour': hour,
        'requested_date': day.isoformat() if day else None,
        'first_bar_volume_caveat': day is None,
        'bars': [parsed[k] for k in sorted(parsed)],
        'fetched_at_utc': datetime.now(UTC).isoformat(),
        'order_authorized': False,
    }


def _investor_flow(symbol, headers, *, limit=30):
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        raise ProbeError('expected an exact six-digit KRX stock code')
    if type(limit) is not int or not 1 <= limit <= 60:
        raise ProbeError('investor flow: limit must be 1..60')
    params = {'FID_COND_MRKT_DIV_CODE': 'J', 'FID_INPUT_ISCD': symbol}
    reply = _request_json('investor flow', 'GET', INVESTOR_PATH + '?' + urlencode(params),
                          headers={**headers, 'tr_id': INVESTOR_TR_ID})
    if reply.get('rt_cd') != '0':
        raise ProbeError('investor flow: KIS rejected')
    output = reply.get('output')
    if not isinstance(output, list):
        raise ProbeError('investor flow: invalid response shape')
    rows_by_day = {}
    signed_fields = (
        ('prsn_ntby_qty', 'retail_net_qty'),
        ('frgn_ntby_qty', 'foreign_net_qty'),
        ('orgn_ntby_qty', 'institution_net_qty'),
        ('prsn_ntby_tr_pbmn', 'retail_net_value_krw'),
        ('frgn_ntby_tr_pbmn', 'foreign_net_value_krw'),
        ('orgn_ntby_tr_pbmn', 'institution_net_value_krw'),
    )
    for row in output:
        if not isinstance(row, dict):
            raise ProbeError('investor flow: invalid row')
        try:
            d_raw = row['stck_bsop_date']
            if not isinstance(d_raw, str) or not re.fullmatch(r'[0-9]{8}', d_raw):
                raise ValueError
            dt_iso = datetime.strptime(d_raw, '%Y%m%d').date().isoformat()
        except (KeyError, TypeError, ValueError):
            raise ProbeError('investor flow: invalid date') from None
        item = {'date': dt_iso}
        clpr = row.get('stck_clpr')
        if isinstance(clpr, str) and UNSIGNED_INT.fullmatch(clpr):
            item['close_krw'] = int(clpr)
        for src, dst in signed_fields:
            raw = row.get(src)
            if isinstance(raw, str) and SIGNED_INT.fullmatch(raw):
                item[dst] = int(raw)
        rows_by_day.setdefault(d_raw, item)
    days_sorted = sorted(rows_by_day)[-limit:]
    return {
        'status': 'ok',
        'source': 'KIS live REST',
        'symbol': symbol,
        'finality': 'post_close_reported',
        'rows': [rows_by_day[d] for d in days_sorted],
        'fetched_at_utc': datetime.now(UTC).isoformat(),
        'order_authorized': False,
    }


def _parse_investor_flow_rows(output, *, limit=None):
    rows_by_day = {}
    signed_fields = (
        ('prsn_ntby_qty', 'retail_net_qty'),
        ('frgn_ntby_qty', 'foreign_net_qty'),
        ('orgn_ntby_qty', 'institution_net_qty'),
        ('prsn_ntby_tr_pbmn', 'retail_net_value_krw'),
        ('frgn_ntby_tr_pbmn', 'foreign_net_value_krw'),
        ('orgn_ntby_tr_pbmn', 'institution_net_value_krw'),
        ('pgtr_ntby_qty', 'program_net_qty'),
    )
    for row in output:
        if not isinstance(row, dict):
            raise ProbeError('investor flow daily: invalid row')
        d_raw = row.get('stck_bsop_date')
        if not isinstance(d_raw, str) or not re.fullmatch(r'[0-9]{8}', d_raw):
            continue
        try:
            dt_iso = datetime.strptime(d_raw, '%Y%m%d').date().isoformat()
        except ValueError:
            continue
        item = {'date': dt_iso}
        clpr = row.get('stck_clpr')
        if isinstance(clpr, str) and UNSIGNED_INT.fullmatch(clpr):
            item['close_krw'] = int(clpr)
        for src, dst in signed_fields:
            raw = row.get(src)
            if isinstance(raw, str) and SIGNED_INT.fullmatch(raw):
                item[dst] = int(raw)
        rows_by_day.setdefault(d_raw, item)
    days_sorted = sorted(rows_by_day)
    if limit is not None:
        days_sorted = days_sorted[-limit:]
    return rows_by_day, [rows_by_day[d] for d in days_sorted]


def _investor_flow_daily(symbol, headers, *, end_date='', pages=1):
    """Read date-paginated daily foreign/institution/retail net flow (`FHPTJ04160001`)."""
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        raise ProbeError('expected an exact six-digit KRX stock code')
    if type(pages) is not int or not 1 <= pages <= 15:
        raise ProbeError('investor flow daily: pages must be 1..15')
    if end_date:
        cursor_dt = session_date(end_date)
    else:
        cursor_dt = datetime.now(SEOUL).date()
    merged = {}
    for _ in range(pages):
        params = {
            'FID_COND_MRKT_DIV_CODE': 'J',
            'FID_INPUT_ISCD': symbol,
            'FID_INPUT_DATE_1': cursor_dt.strftime('%Y%m%d'),
            'FID_ORG_ADJ_PRC': '',
            'FID_ETC_CLS_CODE': '',
        }
        reply = _request_json(
            'investor flow daily',
            'GET',
            INVESTOR_DAILY_PATH + '?' + urlencode(params),
            headers={**headers, 'tr_id': INVESTOR_DAILY_TR_ID},
        )
        if reply.get('rt_cd') != '0':
            raise ProbeError('investor flow daily: KIS rejected')
        output = reply.get('output2') if isinstance(reply.get('output2'), list) else reply.get('output')
        if not isinstance(output, list):
            raise ProbeError('investor flow daily: invalid response shape')
        if not output:
            break
        batch, _ = _parse_investor_flow_rows(output)
        if not batch:
            break
        new_keys = [k for k in batch if k not in merged]
        if not new_keys:
            break
        for k, v in batch.items():
            merged.setdefault(k, v)
        oldest_raw = min(batch.keys())
        cursor_dt = datetime.strptime(oldest_raw, '%Y%m%d').date() - timedelta(days=1)
    ordered = [merged[k] for k in sorted(merged.keys())]
    return {
        'status': 'ok',
        'source': 'KIS live REST (FHPTJ04160001)',
        'symbol': symbol,
        'finality': 'post_close_reported',
        'pages_requested': pages,
        'rows': ordered,
        'fetched_at_utc': datetime.now(UTC).isoformat(),
        'order_authorized': False,
    }


def _market_investor_leaders(headers, *, market='0000', investor='1', limit=30):
    """Read market-wide foreign/institution net-buy leaders (`FHPTJ04400000`)."""
    if market not in ('0000', '0001', '1001'):
        raise ProbeError('market investor leaders: market must be 0000, 0001, or 1001')
    if investor not in ('1', '2', '3'):
        raise ProbeError('market investor leaders: investor must be 1(foreign), 2(inst), or 3(other)')
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ProbeError('market investor leaders: limit must be 1..50')
    params = {
        'FID_COND_MRKT_DIV_CODE': 'V',
        'FID_COND_SCR_DIV_CODE': '16449',
        'FID_INPUT_ISCD': market,
        'FID_DIV_CLS_CODE': '0',
        'FID_RANK_SORT_CLS_CODE': '0',
        'FID_ETC_CLS_CODE': investor,
    }
    reply = _request_json(
        'market investor leaders',
        'GET',
        FOREIGN_INST_TOTAL_PATH + '?' + urlencode(params),
        headers={**headers, 'tr_id': FOREIGN_INST_TOTAL_TR_ID},
    )
    if reply.get('rt_cd') != '0':
        raise ProbeError('market investor leaders: KIS rejected')
    output = reply.get('output')
    if not isinstance(output, list):
        raise ProbeError('market investor leaders: invalid response shape')
    leaders = []
    for row in output[:limit]:
        if not isinstance(row, dict):
            continue
        code = str(row.get('mksc_shrn_iscd') or row.get('stck_shrn_iscd') or '').strip()
        if not SYMBOL.fullmatch(code):
            continue
        item = {'symbol': code, 'name': str(row.get('hts_kor_isnm') or code).strip()[:48]}
        for src, dst in (
            ('stck_prpr', 'price_krw'),
            ('frgn_ntby_qty', 'foreign_net_qty'),
            ('orgn_ntby_qty', 'institution_net_qty'),
            ('ntby_qty', 'net_qty'),
            ('frgn_ntby_tr_pbmn', 'foreign_net_value_krw'),
            ('orgn_ntby_tr_pbmn', 'institution_net_value_krw'),
        ):
            raw = row.get(src)
            if isinstance(raw, str) and SIGNED_INT.fullmatch(raw):
                item[dst] = int(raw)
        pct = row.get('prdy_ctrt')
        if isinstance(pct, str) and PCT_VALUE.fullmatch(pct):
            item['change_pct'] = pct
        leaders.append(item)
    return {
        'status': 'ok',
        'source': 'KIS live REST (FHPTJ04400000)',
        'market': market,
        'investor': investor,
        'leaders': leaders,
        'fetched_at_utc': datetime.now(UTC).isoformat(),
        'order_authorized': False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--live-quote-only', action='store_true',
                        help='explicitly use live token issuance and one quote read; no balance or order')
    mode.add_argument('--live-history-only', action='store_true',
                      help='one live token, one stock and at most two KOSPI history reads; no balance or order')
    parser.add_argument('--symbol', required=True, help='six-digit KRX stock code')
    args = parser.parse_args(argv)
    if not SYMBOL.fullmatch(args.symbol):
        parser.error('expected an exact six-digit KRX stock code')
    if not (sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty()):
        print('Run this only in your own interactive terminal. Do not pipe or paste credentials into chat.', file=sys.stderr)
        return 2
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        with warnings.catch_warnings():
            warnings.simplefilter('error', GetPassWarning)
            app_key = getpass('KIS live APP KEY (hidden): ')
            app_secret = getpass('KIS live APP SECRET (hidden): ')
        if args.live_history_only:
            root = Path.home() / '.local/share/investment-os/kis-history'
            result = read_history(args.symbol, app_key, app_secret, root)
        else:
            result = read_quote(args.symbol, app_key, app_secret)
        print(json.dumps(result, ensure_ascii=False))
    except ProbeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (GetPassWarning, EOFError, KeyboardInterrupt, OSError, ValueError):
        print('Local input unavailable or canceled.', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
