"""Local-only KIS market reader. Service credentials never cross its socket."""
import argparse
from base64 import urlsafe_b64encode
from datetime import UTC, datetime, time as wall_time, timedelta
from getpass import GetPassWarning, getpass
from hashlib import sha256
import json
import os
from pathlib import Path
import resource
import socket
import struct
import subprocess
import sys
import tempfile
import time
import warnings
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken

if __package__:
    from . import kis_quote_check as kis
else:
    # Production daemon is launched with -I from an administrator-owned directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import kis_quote_check as kis

ADDRESS = '/run/kis-investment-market.sock'
CREDENTIAL = 'kis-market.json'
SEALED_PATH = Path('/etc/kis-investment-market/market.cred')
MAX_REQ = 256
MAX_REPLY = 131072
TOKEN_COOLDOWN = 65
INDEX_CACHE_TTL = 300
INDEX_CACHE_MAX = 8
RESPONSE_CACHE_MAX = 64
MINUTE_CACHE_TTL = 15
WEEKLY_CACHE_TTL = 300
FLOW_CACHE_TTL = 300
SEOUL = ZoneInfo('Asia/Seoul')


class TokenBucket:
    """Rate limiter for KIS REST endpoints (AlgoLab #8)."""

    def __init__(self, rate_per_sec: float = 15.0, capacity: float = 15.0,
                 monotonic=time.monotonic, sleeper=time.sleep):
        if rate_per_sec <= 0 or capacity < 1:
            raise ValueError('invalid token bucket parameters')
        self.rate = float(rate_per_sec)
        self.capacity = float(capacity)
        self.tokens = float(capacity)
        self._monotonic = monotonic
        self._sleep = sleeper
        self._last = monotonic()
        self._cooldown_until = 0.0

    def _refill(self, now: float) -> None:
        elapsed = max(0.0, now - self._last)
        self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
        self._last = now

    def acquire(self, cost: float = 1.0) -> float:
        slept = 0.0
        now = self._monotonic()
        if now < self._cooldown_until:
            wait = self._cooldown_until - now
            self._sleep(wait)
            slept += wait
            now = self._monotonic()
        self._refill(now)
        if self.tokens < cost:
            wait = (cost - self.tokens) / self.rate
            self._sleep(wait)
            slept += wait
            now = self._monotonic()
            self._refill(now)
        self.tokens = max(0.0, self.tokens - cost)
        return slept

    def backoff(self, seconds: float = 1.0) -> None:
        self.tokens = 0.0
        self._cooldown_until = max(self._cooldown_until, self._monotonic() + max(0.0, seconds))


class MarketService:
    def __init__(self, app_key, app_secret, state, clock=time.time, rate_limiter=None):
        if not all(isinstance(v, str) and kis.HEADER_VALUE.fullmatch(v) for v in (app_key, app_secret)):
            raise kis.ProbeError('invalid credential format')
        self.app_key, self.app_secret = app_key, app_secret
        self.stamp = state / 'last-token-attempt'
        self.cache = state / 'token.enc'
        key = sha256(f'investment-os-kis-token-v1\0{app_key}\0{app_secret}'.encode()).digest()
        self.cipher = Fernet(urlsafe_b64encode(key))
        self.clock = clock
        self.deadline = 0
        self.issued_at = 0
        self.token = None
        self.last_request = float('-inf')
        self.rate_limiter = rate_limiter if rate_limiter is not None else TokenBucket()
        self._index_cache = {}
        self._response_cache = {}
        try:
            cached = json.loads(self.cipher.decrypt(self.cache.read_bytes()))
            self.token = cached['token']
            self.deadline = float(cached['deadline'])
            self.issued_at = float(cached['issued_at'])
        except (OSError, InvalidToken, TypeError, ValueError, KeyError):
            self.token, self.deadline, self.issued_at = None, 0, 0

    def _cached_call(self, key, ttl, fn):
        now_ts = self.clock()
        hit = self._response_cache.get(key)
        if hit is not None and now_ts - hit[0] < ttl:
            return hit[1]
        value = fn()
        if len(self._response_cache) >= RESPONSE_CACHE_MAX:
            oldest = next(iter(self._response_cache))
            del self._response_cache[oldest]
        self._response_cache[key] = (now_ts, value)
        return value

    def headers(self, *, through=0):
        now = self.clock()
        if self.token is None or now >= self.deadline or through > self.deadline:
            try:
                last = float(self.stamp.read_text())
            except FileNotFoundError:
                last = float('-inf')
            if now - last < TOKEN_COOLDOWN:
                raise kis.ProbeError('KIS token issuance cooldown; retry later')
            # Persist only the issuance time so restarts don't bypass the cooldown.
            temporary = self.stamp.with_suffix('.tmp')
            temporary.write_text(str(now))
            temporary.replace(self.stamp)
            token, ttl, expires_at = kis._issue_token(self.app_key, self.app_secret)
            if isinstance(ttl, str) and ttl.isascii() and ttl.isdigit() and len(ttl) <= 6:
                ttl = int(ttl)
            if type(ttl) is not int or not 66 <= ttl <= 7 * 86400:
                raise kis.ProbeError('KIS token: invalid expiry')
            expiry = now + ttl
            if expires_at:
                try:
                    reported = datetime.strptime(expires_at, '%Y-%m-%d %H:%M:%S').replace(tzinfo=SEOUL)
                    expiry = min(expiry, reported.timestamp())
                except (TypeError, ValueError):
                    raise kis.ProbeError('KIS token: invalid expiry timestamp') from None
            deadline = expiry - min(60, ttl // 10)
            if deadline <= now:
                raise kis.ProbeError('KIS token: already expired')
            issued_at = self.issued_at if token == self.token else now
            temporary = self.cache.with_suffix('.tmp')
            temporary.write_bytes(self.cipher.encrypt(json.dumps({
                'token': token, 'deadline': deadline, 'issued_at': issued_at,
            }).encode()))
            temporary.replace(self.cache)
            self.token, self.deadline, self.issued_at = token, deadline, issued_at
        return kis._auth_headers(self.app_key, self.app_secret, self.token)

    def dispatch(self, payload):
        if payload == {'op': 'health'}:
            return {'status': 'ok', 'mode': 'market-read-only'}
        if payload == {'op': 'prepare'}:
            local = datetime.fromtimestamp(self.clock(), SEOUL)
            if local.weekday() >= 5:
                return {'status': 'ok', 'token': 'weekend_skipped'}
            through = datetime.combine(local.date(), wall_time(20, 0), SEOUL).timestamp()
            issued_today = datetime.fromtimestamp(self.issued_at, SEOUL).date() == local.date()
            self.headers(through=0 if issued_today or through <= local.timestamp() else through)
            if self.deadline < through:
                raise kis.ProbeError('KIS token: validity does not cover this session')
            return {'status': 'ok', 'token': 'ready'}
        if not isinstance(payload, dict):
            raise kis.ProbeError('invalid market request')
        op, symbol = payload.get('op'), payload.get('symbol')
        start, end = kis.HISTORY_START, kis.HISTORY_END
        allow_today = False
        local_dt = datetime.fromtimestamp(self.clock(), SEOUL)
        local_today = local_dt.date()
        keys = set(payload)
        if op == 'index_snapshot' and keys == {'op', 'code'}:
            code = payload['code']
            if not isinstance(code, str) or not kis.INDEX_CODE.fullmatch(code):
                raise kis.ProbeError('expected a four-digit KIS index code')
        elif op in ('index_daily', 'index_history') and {'op', 'code', 'through'} <= keys <= {'op', 'code', 'through', 'allow_today'}:
            code = payload['code']
            if not isinstance(code, str) or not kis.INDEX_CODE.fullmatch(code):
                raise kis.ProbeError('expected a four-digit KIS index code')
            allow_today = payload.get('allow_today', False)
            if type(allow_today) is not bool:
                raise kis.ProbeError('invalid market request')
            if allow_today and local_dt.time() < wall_time(15, 30):
                raise kis.ProbeError('same-day bars unavailable before 15:30 KST')
            start, end = kis.recent_window(payload['through'], today=local_today, allow_today=allow_today)
        elif op == 'calendar_day' and keys == {'op', 'date'}:
            end = kis.session_date(payload['date'])
            if abs(end - local_today) > timedelta(days=14):
                raise kis.ProbeError('calendar day must be within 14 days of today')
        elif (op in ('quote', 'asking_price', 'history') and keys == {'op', 'symbol'}
              and isinstance(symbol, str) and kis.SYMBOL.fullmatch(symbol)):
            pass
        elif (op == 'recent_history' and {'op', 'symbol', 'through'} <= keys <= {'op', 'symbol', 'through', 'allow_today'}
              and isinstance(symbol, str) and kis.SYMBOL.fullmatch(symbol)):
            allow_today = payload.get('allow_today', False)
            if type(allow_today) is not bool:
                raise kis.ProbeError('invalid market request')
            if allow_today and local_dt.time() < wall_time(15, 30):
                raise kis.ProbeError('same-day bars unavailable before 15:30 KST')
            start, end = kis.recent_window(payload['through'], today=local_today, allow_today=allow_today)
        elif (op == 'weekly_history' and {'op', 'symbol'} <= keys <= {'op', 'symbol', 'weeks'}
              and isinstance(symbol, str) and kis.SYMBOL.fullmatch(symbol)):
            weeks = payload.get('weeks', 60)
            if type(weeks) is not int or not 10 <= weeks <= 156:
                raise kis.ProbeError('weekly history: weeks must be 10..156')
            end = local_today
            start = end - timedelta(weeks=weeks)
        elif (op == 'minute_history' and {'op', 'symbol'} <= keys <= {'op', 'symbol', 'hour', 'date'}
              and isinstance(symbol, str) and kis.SYMBOL.fullmatch(symbol)):
            minute_hour = payload.get('hour', '153000')
            if not isinstance(minute_hour, str) or not kis.HHMMSS.fullmatch(minute_hour):
                raise kis.ProbeError('minute history: expected HHMMSS hour')
            minute_day = None
            if payload.get('date') is not None:
                minute_day = kis.session_date(payload['date'])
                if minute_day > local_today or (local_today - minute_day).days > 365:
                    raise kis.ProbeError('minute history: date must be within past 365 days')
        elif (op == 'investor_flow' and {'op', 'symbol'} <= keys <= {'op', 'symbol', 'limit'}
              and isinstance(symbol, str) and kis.SYMBOL.fullmatch(symbol)):
            flow_limit = payload.get('limit', 30)
            if type(flow_limit) is not int or not 1 <= flow_limit <= 60:
                raise kis.ProbeError('investor flow: limit must be 1..60')
        elif op == 'ws_approval_key' and keys == {'op'}:
            self.rate_limiter.acquire()
            try:
                key = kis._issue_ws_approval_key(self.app_key, self.app_secret)
                return {
                    'status': 'ok',
                    'approval_key': key,
                    'scope': 'public_quote_ws_only',
                    'fetched_at_utc': datetime.now(UTC).isoformat(),
                    'order_authorized': False,
                }
            finally:
                self.last_request = time.monotonic()
        else:
            raise kis.ProbeError('invalid market request')
        self.rate_limiter.acquire()
        try:
            headers = self.headers()
            if op == 'quote':
                return kis._quote_with_headers(symbol, headers)
            if op == 'asking_price':
                return kis._asking_price(symbol, headers)
            if op == 'weekly_history':
                return self._cached_call(
                    ('weekly_history', symbol, start.isoformat(), end.isoformat()),
                    WEEKLY_CACHE_TTL,
                    lambda: kis._weekly_history(symbol, headers, start=start, end=end),
                )
            if op == 'minute_history':
                ttl = MINUTE_CACHE_TTL if minute_day is None else WEEKLY_CACHE_TTL
                return self._cached_call(
                    ('minute_history', symbol, minute_hour, minute_day.isoformat() if minute_day else 'today'),
                    ttl,
                    lambda: kis._minute_history(symbol, headers, hour=minute_hour, day=minute_day),
                )
            if op == 'investor_flow':
                return self._cached_call(
                    ('investor_flow', symbol, flow_limit),
                    FLOW_CACHE_TTL,
                    lambda: kis._investor_flow(symbol, headers, limit=flow_limit),
                )
            if op == 'index_snapshot':
                return kis._index_snapshot(code, headers)
            if op == 'index_daily':
                reply = kis._index_daily(code, end, headers)
                if allow_today and end == local_today:
                    reply['finality'] = 'provisional_same_day'
                return reply
            if op == 'index_history':
                return self._cached_index_history(code, start, end, headers, same_day=(allow_today and end == local_today))
            if op == 'calendar_day':
                return kis._calendar_day(end, headers)
            if op == 'history':
                days, stock, index = kis._history_with_headers(symbol, headers, start=start, end=end)
                return {'status': 'ok', 'source': 'KIS live REST', 'symbol': symbol,
                        'from': start.isoformat(), 'to': end.isoformat(),
                        'stock_price_type': 'adjusted', 'bars': len(days),
                        'fetched_at_utc': datetime.now(UTC).isoformat(),
                        'stock_csv': ''.join(stock[d] for d in days),
                        'kospi_csv': ''.join(index[d] for d in days)}
            # recent_history with KOSPI cache + optional acml_tr_pbmn turnover
            stock_turnover = {}
            stock_days, stock = kis._daily_series(
                headers, symbol, index=False, start=start, end=end, turnover=stock_turnover,
            )
            idx_days, idx_data, _ = self._cached_kospi(start, end, headers, same_day=(allow_today and end == local_today))
            if stock_days != idx_days:
                raise kis.ProbeError('daily history: stock and index trading dates differ')
            if stock_days[-1] != end.strftime('%Y%m%d'):
                raise kis.ProbeError('requested trading session unavailable')
            payload_out = {
                'status': 'ok',
                'source': 'KIS live REST',
                'symbol': symbol,
                'from': start.isoformat(),
                'to': end.isoformat(),
                'stock_price_type': 'adjusted',
                'bars': len(stock_days),
                'finality': 'provisional_same_day' if (allow_today and end == local_today) else 'final',
                'fetched_at_utc': datetime.now(UTC).isoformat(),
                'stock_csv': ''.join(stock[d] for d in stock_days),
                'kospi_csv': ''.join(idx_data[d] for d in stock_days),
            }
            if stock_turnover:
                payload_out['turnover_by_day'] = stock_turnover
            return payload_out
        finally:
            self.last_request = time.monotonic()

    def _cached_kospi(self, start, end, headers, *, same_day=False):
        key = (kis.KOSPI, start.isoformat(), end.isoformat())
        now_ts = self.clock()
        if not same_day:
            hit = self._index_cache.get(key)
            if hit is not None and now_ts - hit[0] < INDEX_CACHE_TTL:
                return hit[1], hit[2], hit[3]
        turnover = {}
        idx_days, idx_data = kis._daily_series(headers, kis.KOSPI, index=True, start=start, end=end, turnover=turnover)
        if not same_day:
            if len(self._index_cache) >= INDEX_CACHE_MAX:
                oldest = next(iter(self._index_cache))
                del self._index_cache[oldest]
            self._index_cache[key] = (now_ts, idx_days, idx_data, turnover)
        return idx_days, idx_data, turnover

    def _cached_index_history(self, code, start, end, headers, *, same_day=False):
        if code == kis.KOSPI and not same_day:
            days, data, turnover = self._cached_kospi(start, end, headers, same_day=False)
            out = {
                'status': 'ok',
                'source': 'KIS live REST',
                'requested_index_code': code,
                'from': start.isoformat(),
                'to': end.isoformat(),
                'bars': len(days),
                'finality': 'final',
                'index_csv': ''.join(data[d] for d in days),
                'fetched_at_utc': datetime.now(UTC).isoformat(),
            }
            if turnover:
                out['turnover_by_day'] = turnover
            return out
        reply = kis._index_history(code, start, end, headers)
        reply['finality'] = 'provisional_same_day' if same_day else 'final'
        return reply

    def handle(self, conn):
        try:
            conn.settimeout(2)
            with conn.makefile('rb') as reader:
                raw = reader.readline(MAX_REQ + 1)
            if len(raw) > MAX_REQ or not raw.endswith(b'\n'):
                raise kis.ProbeError('invalid request size or framing')
            response = self.dispatch(json.loads(raw))
        except kis.ProbeError as exc:
            response = {'status': 'error', 'error': str(exc)}
        except (ValueError, OSError, RecursionError):
            response = {'status': 'error', 'error': 'market request unavailable'}
        try:
            conn.sendall(json.dumps(response, separators=(',', ':')).encode() + b'\n')
        except OSError:
            pass


def request(address, payload):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(55)
        conn.connect(address)
        conn.sendall(json.dumps(payload, separators=(',', ':')).encode() + b'\n')
        with conn.makefile('rb') as reader:
            raw = reader.readline(MAX_REPLY + 1)
    if len(raw) > MAX_REPLY or not raw.endswith(b'\n'):
        raise ValueError('invalid market reply')
    result = json.loads(raw)
    if not isinstance(result, dict) or result.get('status') not in ('ok', 'error'):
        raise ValueError('invalid market reply')
    return result


def serve():
    uid = int(os.environ['KIS_OPERATOR_UID'])
    if int(os.environ.get('LISTEN_PID', '0')) != os.getpid() or os.environ.get('LISTEN_FDS') != '1':
        raise RuntimeError('service requires its system socket')
    credential = Path(os.environ['CREDENTIALS_DIRECTORY']) / CREDENTIAL
    with credential.open('rb') as fh:
        data = json.loads(fh.read(32768))
    market = MarketService(data['appkey'], data['appsecret'], Path(os.environ['STATE_DIRECTORY']))
    with socket.socket(fileno=3) as server:
        while True:
            conn, _ = server.accept()
            with conn:
                peer = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if peer[1] == uid:
                    market.handle(conn)


def enroll():
    if os.geteuid() != 0 or not all(s.isatty() for s in (sys.stdin, sys.stdout, sys.stderr)):
        raise kis.ProbeError('enroll from your private WSL terminal with sudo')
    with warnings.catch_warnings():
        warnings.simplefilter('error', GetPassWarning)
        app_key = getpass('KIS APP KEY (hidden): ')
        app_secret = getpass('KIS APP SECRET (hidden): ')
    if not all(kis.HEADER_VALUE.fullmatch(v) for v in (app_key, app_secret)):
        raise kis.ProbeError('invalid credential format; nothing registered')
    payload = json.dumps({'appkey': app_key, 'appsecret': app_secret}).encode()
    with tempfile.TemporaryDirectory(prefix='enroll-', dir=SEALED_PATH.parent) as d:
        target = Path(d) / 'market.cred'
        done = subprocess.run(['/usr/bin/systemd-creds', 'encrypt', '--with-key=host',
                               f'--name={CREDENTIAL}', '-', str(target)], input=payload,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        if done.returncode:
            raise kis.ProbeError('systemd credential encryption failed; previous credential unchanged')
        target.chmod(0o600)
        target.replace(SEALED_PATH)
    print('KIS credential encrypted and stored; no live API request made.')


def main():
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('op', choices=('serve', 'enroll', 'health', 'prepare', 'quote', 'history'))
    p.add_argument('symbol', nargs='?')
    args = p.parse_args()
    wants_symbol = args.op in ('quote', 'history')
    if wants_symbol != (args.symbol is not None) or (wants_symbol and not kis.SYMBOL.fullmatch(args.symbol or '')):
        p.error('quote/history requires an exact six-digit KRX symbol; other actions take no symbol')
    try:
        if args.op == 'serve':
            serve()
        elif args.op == 'enroll':
            enroll()
        else:
            payload = {'op': args.op, 'symbol': args.symbol} if wants_symbol else {'op': args.op}
            result = request(ADDRESS, payload)
            print(json.dumps(result, ensure_ascii=False))
            return int(result['status'] != 'ok')
    except kis.ProbeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError, KeyError, EOFError, KeyboardInterrupt, GetPassWarning, subprocess.TimeoutExpired):
        print('KIS market service unavailable or registration canceled.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
