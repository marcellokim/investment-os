"""Isolated public-quote-only KIS WebSocket daemon (`H0STCNT0` + `H0STASP0`).

Security boundary (empirical TLS probe 2026-12-28T22:37:51+09:00 KST):
- Upstream `ops.koreainvestment.com:21000` (and `:31000`) accept TCP but time out
  on TLS handshakes (`wss://` unsupported upstream).
- Therefore this daemon runs strictly isolated with ZERO account/order credentials:
  it requests a temporary public approval key from `kis-investment-market.sock`,
  subscribes only to public `H0STCNT0` (47-field trade) and `H0STASP0` (63-field
  orderbook), performs REST minute-bar gap backfill on reconnect, and atomically
  writes a read-only status snapshot (`order_authorized: False`).
"""

from __future__ import annotations

import argparse
import asyncio
from base64 import b64encode
from collections import deque
from datetime import datetime
from hashlib import sha1
import json
import os
from pathlib import Path
import re
import struct
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

if __package__:
    from . import kis_market_service, kis_market_stream as stream
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from runtime.broker import kis_market_service, kis_market_stream as stream

KST = ZoneInfo("Asia/Seoul")
WS_PUBLIC_URL = "ws://ops.koreainvestment.com:21000"
ALLOWED_TR_IDS = frozenset({stream.TR_ID, stream.ORDERBOOK_TR_ID})
DEFAULT_SNAPSHOT_PATH = Path("/run/kis-market-ws/snapshot.json")
SYMBOL_RE = re.compile(r"[0-9]{6}")
APPROVAL_KEY_RE = re.compile(r"[0-9a-zA-Z._-]{1,286}")

TLS_PROBE_FACT = {
    "tested_at_kst": "2026-12-28T22:37:51+09:00",
    "endpoint": "ops.koreainvestment.com:21000",
    "tls_supported": False,
    "reason": "upstream_tls_handshake_timeout",
}


class PublicQuoteDaemon:
    """Public-quote-only multi-symbol WS state manager with REST gap reconciliation."""

    def __init__(
        self,
        symbols: list[str] | tuple[str, ...],
        *,
        snapshot_path: Path = DEFAULT_SNAPSHOT_PATH,
        market_requester=None,
        clock=None,
        market_open=None,
    ) -> None:
        cleaned = list(dict.fromkeys(symbols))
        if not 1 <= len(cleaned) <= 20 or not all(isinstance(s, str) and SYMBOL_RE.fullmatch(s) for s in cleaned):
            raise ValueError("symbols must contain 1..20 exact six-digit KRX codes")
        self.symbols = tuple(cleaned)
        self.snapshot_path = Path(snapshot_path)
        self._request = market_requester or (lambda payload: kis_market_service.request(kis_market_service.ADDRESS, payload))
        self._clock = clock or (lambda: datetime.now(KST))
        self._market_open = market_open or (lambda dt: dt.weekday() < 5 and 9 <= dt.hour < 16)
        self.subscriptions: dict[str, stream.KrxSubscription] = {
            s: stream.KrxSubscription(s) for s in self.symbols
        }
        self._stream_active = False
        self._metrics: dict[str, dict] = {
            s: {"ticks_received": 0, "orderbooks_received": 0, "last_seen_price_krw": None, "last_seen_event_at": None}
            for s in self.symbols
        }
        self._trade_ring: dict[str, deque[dict]] = {s: deque(maxlen=180) for s in self.symbols}
        self._orderbook_ring: dict[str, deque[dict]] = {s: deque(maxlen=60) for s in self.symbols}
        self._vwap_state: dict[str, dict] = {s: {"cum_pv": 0.0, "cum_vol": 0} for s in self.symbols}
        self._opening_bar: dict[str, dict | None] = {s: None for s in self.symbols}

    def _subscribe_message(self, approval_key: str, tr_id: str, symbol: str) -> str:
        if tr_id not in ALLOWED_TR_IDS:
            raise stream.ProtocolError(f"forbidden TR_ID in public quote daemon: {tr_id}")
        if not SYMBOL_RE.fullmatch(symbol):
            raise ValueError("invalid subscription symbol")
        if not isinstance(approval_key, str) or not APPROVAL_KEY_RE.fullmatch(approval_key):
            raise ValueError("invalid approval_key")
        return json.dumps({
            "header": {
                "approval_key": approval_key,
                "custtype": "P",
                "tr_type": "1",
                "content-type": "utf-8",
            },
            "body": {"input": {"tr_id": tr_id, "tr_key": symbol}},
        })

    def fetch_approval_key(self) -> str:
        reply = self._request({"op": "ws_approval_key"})
        if not isinstance(reply, dict) or reply.get("status") != "ok":
            raise RuntimeError("ws approval key unavailable")
        key = reply.get("approval_key")
        if not isinstance(key, str) or not APPROVAL_KEY_RE.fullmatch(key):
            raise RuntimeError("invalid ws approval key")
        return key

    def reconcile_gap(self, symbol: str) -> dict:
        sub = self.subscriptions[symbol]
        now_kst = self._clock().astimezone(KST)
        try:
            reply = self._request({
                "op": "minute_history",
                "symbol": symbol,
                "hour": now_kst.strftime("%H%M%S"),
            })
        except (OSError, ValueError, RuntimeError):
            return {"status": "backfill_failed", "symbol": symbol, "gap_unresolved": True, "order_authorized": False}
        bars = reply.get("bars") if isinstance(reply, dict) and reply.get("status") == "ok" else None
        return sub.backfill_gap_via_rest(bars if isinstance(bars, list) else [], at=now_kst)

    def ingest_frame(self, symbol: str, generation: int, frame: str) -> stream.Message | None:
        if symbol not in self.subscriptions:
            raise ValueError(f"unsubscribed symbol: {symbol}")
        sub = self.subscriptions[symbol]
        now_kst = self._clock().astimezone(KST)
        if frame.startswith("{"):
            head = json.loads(frame).get("header", {})
            tr_id = head.get("tr_id")
            if tr_id == "PINGPONG":
                return stream.Message("ping")
            if tr_id not in ALLOWED_TR_IDS:
                raise stream.ProtocolError(f"forbidden TR_ID frame: {tr_id}")
            if tr_id == stream.ORDERBOOK_TR_ID:
                msg = stream.decode_orderbook_frame(frame, symbol)
                if msg.kind == "rejected":
                    sub.gap |= sub.phase == "acknowledged"
                return msg
            msg = sub.receive(generation, frame, now_kst)
            if msg and msg.kind == "ack" and sub.gap:
                self.reconcile_gap(symbol)
            return msg

        parts = frame.split("|", 3)
        if len(parts) < 2 or parts[1] not in ALLOWED_TR_IDS:
            raise stream.ProtocolError("forbidden or malformed realtime frame")
        if parts[1] == stream.ORDERBOOK_TR_ID:
            msg = sub.receive_orderbook(generation, frame, now_kst)
            if msg and msg.orderbooks:
                self._metrics[symbol]["orderbooks_received"] += len(msg.orderbooks)
                for ob in msg.orderbooks:
                    self._orderbook_ring[symbol].append({
                        "hour": ob.hour,
                        "asks": [[p, q] for p, q in ob.asks],
                        "bids": [[p, q] for p, q in ob.bids],
                        "total_ask_qty": ob.total_ask_qty,
                        "total_bid_qty": ob.total_bid_qty,
                        "session": ob.session,
                    })
            return msg
        msg = sub.receive(generation, frame, now_kst)
        if msg and msg.ticks:
            self._metrics[symbol]["ticks_received"] += len(msg.ticks)
            self._metrics[symbol]["last_seen_price_krw"] = msg.ticks[-1].price_krw
            self._metrics[symbol]["last_seen_event_at"] = msg.ticks[-1].event_at.isoformat()
            for tick in msg.ticks:
                self._trade_ring[symbol].append({
                    "at": tick.event_at.isoformat(),
                    "price_krw": tick.price_krw,
                    "volume": tick.volume,
                    "session": tick.session,
                    "halted": tick.halted,
                })
                if tick.session == "regular" and tick.volume > 0:
                    st_v = self._vwap_state[symbol]
                    st_v["cum_pv"] += float(tick.price_krw) * float(tick.volume)
                    st_v["cum_vol"] += int(tick.volume)
                    hhmmss = tick.event_at.astimezone(KST).strftime("%H%M%S")
                    if "090000" <= hhmmss < "090500":
                        bar = self._opening_bar[symbol]
                        if bar is None:
                            self._opening_bar[symbol] = {
                                "open": tick.price_krw,
                                "high": tick.price_krw,
                                "low": tick.price_krw,
                                "close": tick.price_krw,
                                "volume": tick.volume,
                            }
                        else:
                            bar["high"] = max(bar["high"], tick.price_krw)
                            bar["low"] = min(bar["low"], tick.price_krw)
                            bar["close"] = tick.price_krw
                            bar["volume"] += tick.volume
        return msg

    def build_snapshot(self) -> dict:
        now_kst = self._clock().astimezone(KST)
        open_flag = bool(self._market_open(now_kst))
        symbol_states: dict[str, dict] = {}
        latest_event: str | None = None
        states_seen = set()

        for sym, sub in self.subscriptions.items():
            st = sub.status(now_kst, market_open=open_flag)
            states_seen.add(st["state"])
            if st["last_event_at"] and (latest_event is None or st["last_event_at"] > latest_event):
                latest_event = st["last_event_at"]
            ob = sub.last_orderbook
            v_st = self._vwap_state[sym]
            vwap_krw = round(v_st["cum_pv"] / v_st["cum_vol"], 2) if v_st["cum_vol"] > 0 else None
            symbol_states[sym] = {
                **st,
                "last_price_krw": sub.last_tick.price_krw if sub.last_tick else None,
                "best_ask_krw": ob.asks[0][0] if ob else None,
                "best_bid_krw": ob.bids[0][0] if ob else None,
                "backfill_count": sub.backfill_count,
                "last_backfill_at": sub.last_backfill_at.isoformat() if sub.last_backfill_at else None,
                "ring_buffer": {
                    "trades_buffered": len(self._trade_ring[sym]),
                    "orderbooks_buffered": len(self._orderbook_ring[sym]),
                    "vwap_krw": vwap_krw,
                    "opening_bar_0900_0905": dict(self._opening_bar[sym]) if self._opening_bar[sym] else None,
                    "recent_trades": list(self._trade_ring[sym])[-30:],
                    "recent_orderbooks": list(self._orderbook_ring[sym])[-15:],
                },
                **self._metrics[sym],
            }

        if not open_flag:
            overall = "closed"
        elif "gap" in states_seen:
            overall = "gap"
        elif "fresh" in states_seen and states_seen <= {"fresh"}:
            overall = "fresh"
        elif "stale" in states_seen:
            overall = "stale"
        else:
            overall = "awaiting_data"

        return {
            "state": overall,
            "scope": "KRX public KIS WebSocket",
            "transport": "ws_plaintext_public_quote_only",
            "stream_active": self._stream_active,
            "account_credentials_present": False,
            "allowed_tr_ids": sorted(ALLOWED_TR_IDS),
            "tls_probe": dict(TLS_PROBE_FACT),
            "updated_at_kst": now_kst.isoformat(),
            "last_event_at": latest_event,
            "symbols": symbol_states,
            "order_authorized": False,
        }

    def write_snapshot(self) -> Path:
        payload = self.build_snapshot()
        encoded = (json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
        self.snapshot_path.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        with NamedTemporaryFile(dir=self.snapshot_path.parent, prefix=".ws-snap-", delete=False) as tmp:
            pending = Path(tmp.name)
            try:
                tmp.write(encoded)
                tmp.flush()
                os.fsync(tmp.fileno())
                os.chmod(pending, 0o600)
                pending.replace(self.snapshot_path)
            finally:
                pending.unlink(missing_ok=True)
        return self.snapshot_path

    async def run_once(
        self,
        connect_factory,
        *,
        attempts: int = 3,
        session_seconds: int = 90,
        delay=asyncio.sleep,
        wait_for_open_seconds: int = 600,
        watch_loader=None,
        reload_interval_seconds: int = 60,
    ) -> dict:
        if not (type(attempts) is int and 1 <= attempts <= 5 and type(session_seconds) is int and 1 <= session_seconds <= 28800):
            raise ValueError("invalid bounded ws run config")
        # Wait calmly when launched pre-open (e.g. 08:55 KST before 09:00 open)
        waited = 0
        while not self._market_open(self._clock().astimezone(KST)):
            now_dt = self._clock().astimezone(KST)
            if now_dt.weekday() < 5 and now_dt.hour < 9 and waited < max(0, int(wait_for_open_seconds)):
                step = min(10, max(1, int(wait_for_open_seconds) - waited))
                await delay(step)
                waited += step
                continue
            self.write_snapshot()
            return self.build_snapshot()
        approval_key = self.fetch_approval_key()
        self._stream_active = True
        last_reload = self._clock().astimezone(KST)
        try:
            for attempt in range(attempts):
                if not self._market_open(self._clock().astimezone(KST)):
                    self.write_snapshot()
                    return self.build_snapshot()
                gens = {sym: sub.connected() for sym, sub in self.subscriptions.items()}
                try:
                    async with asyncio.timeout(session_seconds):
                        async with connect_factory(WS_PUBLIC_URL) as ws:
                            for sym in self.symbols:
                                await ws.send(self._subscribe_message(approval_key, stream.TR_ID, sym))
                                await ws.send(self._subscribe_message(approval_key, stream.ORDERBOOK_TR_ID, sym))
                            while self._market_open(self._clock().astimezone(KST)):
                                # Periodically pick up newly frozen active swing symbols without restart
                                now_tick = self._clock().astimezone(KST)
                                if watch_loader is not None and (now_tick - last_reload).total_seconds() >= max(10, int(reload_interval_seconds)):
                                    last_reload = now_tick
                                    try:
                                        fresh_syms = list(watch_loader() or [])
                                    except Exception:
                                        fresh_syms = []
                                    for sym in fresh_syms:
                                        if len(self.subscriptions) >= 20:
                                            break
                                        if isinstance(sym, str) and SYMBOL_RE.fullmatch(sym) and sym not in self.subscriptions:
                                            sub_new = stream.KrxSubscription(sym)
                                            self.subscriptions[sym] = sub_new
                                            self._metrics[sym] = {"ticks_received": 0, "orderbooks_received": 0, "last_seen_price_krw": None, "last_seen_event_at": None}
                                            self._trade_ring[sym] = deque(maxlen=180)
                                            self._orderbook_ring[sym] = deque(maxlen=60)
                                            self._vwap_state[sym] = {"cum_pv": 0.0, "cum_vol": 0}
                                            self._opening_bar[sym] = None
                                            self.symbols = tuple(self.subscriptions.keys())
                                            gens[sym] = sub_new.connected()
                                            await ws.send(self._subscribe_message(approval_key, stream.TR_ID, sym))
                                            await ws.send(self._subscribe_message(approval_key, stream.ORDERBOOK_TR_ID, sym))
                                frame = await asyncio.wait_for(ws.recv(), timeout=15)
                                if frame is None:
                                    break
                                if not isinstance(frame, str):
                                    raise stream.ProtocolError("unexpected ws frame type")
                                if frame.startswith("{"):
                                    head = json.loads(frame).get("header", {})
                                    if head.get("tr_id") == "PINGPONG":
                                        raw = frame.encode("utf-8")
                                        if len(raw) > 125:
                                            raise stream.ProtocolError("ping payload too large")
                                        await ws.pong(raw)
                                        continue
                                    sym = head.get("tr_key")
                                    if sym in gens:
                                        self.ingest_frame(sym, gens[sym], frame)
                                else:
                                    parts = frame.split("|", 3)
                                    sym = parts[3].split("^", 1)[0] if len(parts) == 4 else ""
                                    if sym in gens:
                                        self.ingest_frame(sym, gens[sym], frame)
                                self.write_snapshot()
                except (OSError, TimeoutError, ValueError, stream.ProtocolError):
                    pass
                finally:
                    open_now = bool(self._market_open(self._clock().astimezone(KST)))
                    for sym, sub in self.subscriptions.items():
                        sub.disconnected(gens[sym], market_open=open_now)
                    self.write_snapshot()
                if attempt + 1 < attempts and self._market_open(self._clock().astimezone(KST)):
                    await delay(2 ** attempt)
            return self.build_snapshot()
        finally:
            self._stream_active = False


WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
WS_MAX_HEADER = 16384


class _StdlibWSClient:
    """Minimal pure-stdlib RFC 6455 client strictly for public `ws://` quote streams."""

    def __init__(self, url: str, *, connect_timeout: float = 10.0) -> None:
        parsed = urlsplit(url)
        if parsed.scheme != "ws" or not parsed.hostname:
            raise ValueError("stdlib WS client accepts ws:// URLs only")
        self.url = url
        self.host = parsed.hostname
        self.port = parsed.port or 80
        self.path = parsed.path or "/"
        if parsed.query:
            self.path = f"{self.path}?{parsed.query}"
        self._connect_timeout = connect_timeout
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def __aenter__(self) -> _StdlibWSClient:
        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port),
            timeout=self._connect_timeout,
        )
        raw_key = b64encode(os.urandom(16)).decode("ascii")
        expected_accept = b64encode(sha1((raw_key + WS_GUID).encode("ascii")).digest()).decode("ascii")
        host_hdr = f"{self.host}:{self.port}" if self.port != 80 else self.host
        req = (
            f"GET {self.path} HTTP/1.1\r\n"
            f"Host: {host_hdr}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {raw_key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"\r\n"
        ).encode("ascii")
        self._writer.write(req)
        await self._writer.drain()
        header_bytes = await asyncio.wait_for(
            self._reader.readuntil(b"\r\n\r\n"),
            timeout=self._connect_timeout,
        )
        if len(header_bytes) > WS_MAX_HEADER:
            raise stream.ProtocolError("WS handshake header too large")
        lines = header_bytes.decode("iso-8859-1").split("\r\n")
        if not lines or " 101 " not in lines[0]:
            raise stream.ProtocolError("WS upgrade rejected")
        hdrs: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                hdrs[k.strip().lower()] = v.strip()
        if hdrs.get("sec-websocket-accept") != expected_accept:
            raise stream.ProtocolError("WS Sec-WebSocket-Accept mismatch")
        return self

    async def __aexit__(self, *exc) -> bool:
        if self._writer is not None:
            try:
                await self._write_frame(0x8, b"")
            except OSError:
                pass
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except OSError:
                pass
        return False

    async def _write_frame(self, opcode: int, payload: bytes) -> None:
        if self._writer is None:
            raise OSError("WS not connected")
        mask = os.urandom(4)
        length = len(payload)
        head = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            head.append(0x80 | length)
        elif length < 65536:
            head.append(0x80 | 126)
            head.extend(struct.pack("!H", length))
        else:
            head.append(0x80 | 127)
            head.extend(struct.pack("!Q", length))
        head.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self._writer.write(bytes(head) + masked)
        await self._writer.drain()

    async def send(self, text: str) -> None:
        await self._write_frame(0x1, text.encode("utf-8"))

    async def pong(self, payload: bytes) -> None:
        if len(payload) > 125:
            raise stream.ProtocolError("pong payload exceeds 125 bytes")
        await self._write_frame(0xA, payload)

    async def recv(self) -> str | None:
        if self._reader is None:
            raise OSError("WS not connected")
        chunks: list[bytes] = []
        total = 0
        while True:
            hdr = await self._reader.readexactly(2)
            fin = bool(hdr[0] & 0x80)
            opcode = hdr[0] & 0x0F
            masked = bool(hdr[1] & 0x80)
            length = hdr[1] & 0x7F
            if length == 126:
                length = struct.unpack("!H", await self._reader.readexactly(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", await self._reader.readexactly(8))[0]
            if length > stream.MAX_FRAME or total + length > stream.MAX_FRAME:
                raise stream.ProtocolError("WS frame exceeds MAX_FRAME")
            mask_key = await self._reader.readexactly(4) if masked else b""
            data = await self._reader.readexactly(length) if length else b""
            if masked:
                data = bytes(b ^ mask_key[i & 3] for i, b in enumerate(data))
            if opcode == 0x8:
                return None
            if opcode == 0x9:
                await self.pong(data[:125])
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x0, 0x1):
                chunks.append(data)
                total += length
                if fin:
                    return b"".join(chunks).decode("utf-8")
            else:
                raise stream.ProtocolError(f"unsupported WS opcode: {opcode}")


def stdlib_ws_connect(url: str) -> _StdlibWSClient:
    return _StdlibWSClient(url)


DEFAULT_WATCH_SYMBOLS = ("005930", "000660", "005380", "035420")
SEOUL = ZoneInfo("Asia/Seoul")


def _seconds_until_kst(hhmm: str, *, now_dt: datetime | None = None) -> int:
    """Return bounded seconds (1..28800) until the next HH:MM Asia/Seoul cutoff today."""
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", hhmm):
        raise ValueError("--until-kst requires HH:MM in 24h format")
    current = (now_dt or datetime.now(SEOUL)).astimezone(SEOUL)
    hh, mm = map(int, hhmm.split(":"))
    target = current.replace(hour=hh, minute=mm, second=0, microsecond=0)
    delta = int((target - current).total_seconds())
    return max(0, min(delta, 28800))


def _load_dynamic_watch_symbols(store_root: Path | None = None) -> list[str]:
    root = store_root or (Path(__file__).resolve().parents[2] / ".local" / "daily")
    today = datetime.now(SEOUL).date().isoformat()
    found: list[str] = []
    # 1. Multi-day / multi-symbol active swing plans
    active_p = root / "active_plans.json"
    if active_p.is_file():
        try:
            adata = json.loads(active_p.read_text(encoding="utf-8"))
            plans = adata.get("plans") if isinstance(adata, dict) and isinstance(adata.get("plans"), dict) else {}
            for sym in plans.keys():
                s = str(sym or "").strip()
                if re.fullmatch(r"[0-9]{6}", s) and s not in found:
                    found.append(s)
        except (OSError, ValueError):
            pass
    # 2. Today's frozen plan fallback
    frozen = root / "frozen_plans" / f"{today}.json"
    if frozen.is_file():
        try:
            data = json.loads(frozen.read_text(encoding="utf-8"))
            sym = str(data.get("symbol") or "").strip()
            if re.fullmatch(r"[0-9]{6}", sym) and sym not in found:
                found.append(sym)
        except (OSError, ValueError):
            pass
    # 3. Pre-open dynamic scan symbols
    pre = root / "daily" / today / "pre_open.json"
    if pre.is_file():
        try:
            data = json.loads(pre.read_text(encoding="utf-8"))
            for sym in data.get("symbols") or []:
                s = str(sym).strip()
                if re.fullmatch(r"[0-9]{6}", s) and s not in found:
                    found.append(s)
        except (OSError, ValueError):
            pass
    return found[:20] if found else list(DEFAULT_WATCH_SYMBOLS)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", nargs="*", default=None, help="1..20 six-digit KRX stock codes")
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT_PATH)
    parser.add_argument("--write-initial-snapshot", action="store_true",
                        help="write an offline status snapshot and exit without opening a socket")
    parser.add_argument("--live-seconds", type=int, default=15, help="bounded live listen duration (1..28800)")
    parser.add_argument("--until-kst", default="", help="stop cleanly at HH:MM Asia/Seoul (e.g. 15:35)")
    parser.add_argument("--attempts", type=int, default=1, help="bounded reconnect attempts (1..5)")
    parser.add_argument("--allow-holiday", action="store_true", help="run even on KRX holidays/weekends")
    args = parser.parse_args(argv)
    if not args.allow_holiday and not args.write_initial_snapshot:
        from runtime.ops.ux_state import is_krx_open_day
        today_iso = datetime.now(SEOUL).date().isoformat()
        is_open, reason = is_krx_open_day(today_iso)
        if not is_open:
            print(json.dumps({"status": "market_closed_silent", "day": today_iso, "reason": reason, "order_authorized": False}, ensure_ascii=False))
            return 0
    symbols = list(args.symbols) if args.symbols else _load_dynamic_watch_symbols()
    if not (1 <= args.live_seconds <= 28800 and 1 <= args.attempts <= 5):
        parser.error("--live-seconds must be 1..28800 and --attempts must be 1..5")
    listen_seconds = args.live_seconds
    if args.until_kst:
        try:
            remaining = _seconds_until_kst(args.until_kst)
        except ValueError as exc:
            parser.error(str(exc))
        if remaining == 0:
            daemon = PublicQuoteDaemon(symbols, snapshot_path=args.snapshot)
            daemon.write_snapshot()
            print(json.dumps({"status": "after_cutoff_stopped", "until_kst": args.until_kst, "order_authorized": False}, ensure_ascii=False))
            return 0
        listen_seconds = remaining
    daemon = PublicQuoteDaemon(symbols, snapshot_path=args.snapshot)
    if args.write_initial_snapshot:
        path = daemon.write_snapshot()
        print(json.dumps({"status": "ok", "snapshot": str(path), "order_authorized": False}, ensure_ascii=False))
        return 0
    snap = asyncio.run(daemon.run_once(
        stdlib_ws_connect,
        attempts=args.attempts,
        session_seconds=listen_seconds,
        watch_loader=None if args.symbols else _load_dynamic_watch_symbols,
    ))
    print(json.dumps(snap, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
