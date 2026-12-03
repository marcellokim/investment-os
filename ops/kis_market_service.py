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
MAX_REPLY = 65536
TOKEN_COOLDOWN = 65
SEOUL = ZoneInfo('Asia/Seoul')


class MarketService:
    def __init__(self, app_key, app_secret, state, clock=time.time):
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
        try:
            cached = json.loads(self.cipher.decrypt(self.cache.read_bytes()))
            self.token = cached['token']
            self.deadline = float(cached['deadline'])
            self.issued_at = float(cached['issued_at'])
        except (OSError, InvalidToken, TypeError, ValueError, KeyError):
            self.token, self.deadline, self.issued_at = None, 0, 0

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
        if ((op == 'index_snapshot' and set(payload) == {'op', 'code'})
                or (op == 'index_daily' and set(payload) == {'op', 'code', 'through'})):
            code = payload['code']
            if not isinstance(code, str) or not kis.INDEX_CODE.fullmatch(code):
                raise kis.ProbeError('expected a four-digit KIS index code')
            if op == 'index_daily':
                _, end = kis.recent_window(payload['through'])
        elif op == 'calendar_day' and set(payload) == {'op', 'date'}:
            end = kis.session_date(payload['date'])
            today = datetime.fromtimestamp(self.clock(), SEOUL).date()
            if abs(end - today) > timedelta(days=14):
                raise kis.ProbeError('calendar day must be within 14 days of today')
        elif (op in ('quote', 'history', 'recent_history')
              and set(payload) == ({'op', 'symbol', 'through'} if op == 'recent_history' else {'op', 'symbol'})
              and isinstance(symbol, str) and kis.SYMBOL.fullmatch(symbol)):
            if op == 'recent_history':
                start, end = kis.recent_window(payload['through'])
        else:
            raise kis.ProbeError('invalid market request')
        now = time.monotonic()
        if now - self.last_request < 1:
            time.sleep(1 - (now - self.last_request))
        try:
            headers = self.headers()
            if op == 'quote':
                return kis._quote_with_headers(symbol, headers)
            if op == 'index_snapshot':
                return kis._index_snapshot(code, headers)
            if op == 'index_daily':
                return kis._index_daily(code, end, headers)
            if op == 'calendar_day':
                return kis._calendar_day(end, headers)
            days, stock, index = kis._history_with_headers(symbol, headers, start=start, end=end)
            if op == 'recent_history' and days[-1] != end.strftime('%Y%m%d'):
                raise kis.ProbeError('requested trading session unavailable')
            return {'status': 'ok', 'source': 'KIS live REST', 'symbol': symbol,
                    'from': start.isoformat(), 'to': end.isoformat(),
                    'stock_price_type': 'adjusted', 'bars': len(days),
                    'fetched_at_utc': datetime.now(UTC).isoformat(),
                    'stock_csv': ''.join(stock[d] for d in days),
                    'kospi_csv': ''.join(index[d] for d in days)}
        finally:
            self.last_request = time.monotonic()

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
