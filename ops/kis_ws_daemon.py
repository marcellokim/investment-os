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
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

if __package__:
    from . import kis_market_service, kis_market_stream as stream
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from ops import kis_market_service, kis_market_stream as stream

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
            return sub.receive_orderbook(generation, frame, now_kst)
        return sub.receive(generation, frame, now_kst)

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
            symbol_states[sym] = {
                **st,
                "last_price_krw": sub.last_tick.price_krw if sub.last_tick else None,
                "best_ask_krw": ob.asks[0][0] if ob else None,
                "best_bid_krw": ob.bids[0][0] if ob else None,
                "backfill_count": sub.backfill_count,
                "last_backfill_at": sub.last_backfill_at.isoformat() if sub.last_backfill_at else None,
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
    ) -> dict:
        if not (type(attempts) is int and 1 <= attempts <= 5 and type(session_seconds) is int and 1 <= session_seconds <= 300):
            raise ValueError("invalid bounded ws run config")
        approval_key = self.fetch_approval_key()
        self._stream_active = True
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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", nargs="+", required=True, help="1..20 six-digit KRX stock codes")
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT_PATH)
    parser.add_argument("--write-initial-snapshot", action="store_true",
                        help="write an offline status snapshot and exit without opening a socket")
    args = parser.parse_args(argv)
    daemon = PublicQuoteDaemon(args.symbols, snapshot_path=args.snapshot)
    if args.write_initial_snapshot:
        path = daemon.write_snapshot()
        print(json.dumps({"status": "ok", "snapshot": str(path), "order_authorized": False}, ensure_ascii=False))
        return 0
    print(json.dumps({
        "status": "blocked",
        "reason": "no external websocket client library installed; run with injectable connect_factory or install websockets",
        "tls_probe": TLS_PROBE_FACT,
        "order_authorized": False,
    }, ensure_ascii=False), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
