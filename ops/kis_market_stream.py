"""Offline contract and state machine for one KIS public KRX trade subscription.

The 2026-12-01 KIS workbook's KRX trade layout has 47 fields, including
MARKET_CLS_CODE. Some vendor examples omit that field. Treat the discrepancy
as a bad frame, not as implicit regular-session evidence. This module does
not issue an approval key, connect to KIS, or enable account notifications.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import re
from zoneinfo import ZoneInfo

TR_ID = 'H0STCNT0'
COLUMNS = 47
ORDERBOOK_TR_ID = 'H0STASP0'
ORDERBOOK_COLUMNS = 63
KST = ZoneInfo('Asia/Seoul')
SYMBOL = re.compile(r'[0-9]{6}')
UINT = re.compile(r'[0-9]{1,16}')
SESSIONS = {'1': 'pre', '2': 'regular', '3': 'after', '5': 'close'}
MAX_FRAME = 65536


class ProtocolError(ValueError):
    """An untrusted frame does not meet the selected public data contract."""


@dataclass(frozen=True)
class Tick:
    symbol: str
    event_at: datetime
    price_krw: int
    volume: int
    cumulative_volume: int
    session: str
    halted: bool
    hour_class: str


@dataclass(frozen=True)
class OrderbookTick:
    symbol: str
    hour: str
    hour_class: str
    asks: tuple[tuple[int, int], ...]
    bids: tuple[tuple[int, int], ...]
    total_ask_qty: int
    total_bid_qty: int
    session: str


@dataclass(frozen=True)
class Message:
    kind: str
    ticks: tuple[Tick, ...] = ()
    orderbooks: tuple[OrderbookTick, ...] = ()


def _control(frame: str, symbol: str, *, expected_tr: str = TR_ID) -> Message:
    try:
        alert = json.loads(frame)
        head = alert['header']
        if head['tr_id'] == 'PINGPONG':
            return Message('ping')
        if head['tr_id'] != expected_tr or head['tr_key'] != symbol or head.get('encrypt') != 'N':
            raise ValueError
        body = alert['body']
        if not isinstance(body['rt_cd'], str) or not isinstance(body['msg_cd'], str):
            raise ValueError
        if body['rt_cd'] == '0' and body['msg_cd'] == 'OPSP0000':
            return Message('ack')
        return Message('rejected')
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ProtocolError('unrecognized KIS control frame') from None


def _orderbook_point(data: list[str], symbol: str) -> OrderbookTick:
    try:
        if (data[0] != symbol or not re.fullmatch(r'[0-9]{6}', data[1])
                or not re.fullmatch(r'[0-9A-Z]', data[2])):
            raise ValueError
        ask_prices = [data[i] for i in range(3, 8)]
        bid_prices = [data[i] for i in range(13, 18)]
        ask_qtys = [data[i] for i in range(23, 28)]
        bid_qtys = [data[i] for i in range(33, 38)]
        total_ask, total_bid = data[43], data[44]
        if not all(UINT.fullmatch(x) for x in (*ask_prices, *bid_prices, *ask_qtys, *bid_qtys, total_ask, total_bid)):
            raise ValueError
        asks = tuple((int(p), int(q)) for p, q in zip(ask_prices, ask_qtys, strict=True))
        bids = tuple((int(p), int(q)) for p, q in zip(bid_prices, bid_qtys, strict=True))
        if asks[0][0] <= 0 or bids[0][0] <= 0 or asks[0][0] < bids[0][0]:
            raise ValueError
        return OrderbookTick(
            symbol=symbol,
            hour=data[1],
            hour_class=data[2],
            asks=asks,
            bids=bids,
            total_ask_qty=int(total_ask),
            total_bid_qty=int(total_bid),
            session=SESSIONS[data[62]],
        )
    except (ValueError, KeyError, IndexError):
        raise ProtocolError('invalid KRX orderbook fields or session') from None


def decode_orderbook_frame(frame: str, symbol: str) -> Message:
    if not SYMBOL.fullmatch(symbol) or not frame or len(frame) > MAX_FRAME:
        raise ProtocolError('invalid frame length or subscription symbol')
    if frame.startswith('{'):
        return _control(frame, symbol, expected_tr=ORDERBOOK_TR_ID)
    parts = frame.split('|', 3)
    if len(parts) != 4 or parts[:2] != ['0', ORDERBOOK_TR_ID] or not re.fullmatch(r'[0-9]{3}', parts[2]):
        raise ProtocolError('only the public unencrypted KRX orderbook feed is understood')
    size = int(parts[2])
    fields = parts[3].split('^')
    if not size or len(fields) != size * ORDERBOOK_COLUMNS:
        raise ProtocolError('orderbook count or required MARKET_CLS_CODE layout mismatch')
    return Message(
        'orderbook',
        orderbooks=tuple(
            _orderbook_point(fields[i:i + ORDERBOOK_COLUMNS], symbol)
            for i in range(0, len(fields), ORDERBOOK_COLUMNS)
        ),
    )


def _point(data: list[str], symbol: str) -> Tick:
    try:
        if data[0] != symbol or not re.fullmatch(r'[0-9]{8}', data[33]) or not re.fullmatch(r'[0-9]{6}', data[1]):
            raise ValueError
        ts = datetime.strptime(data[33] + data[1], '%Y%m%d%H%M%S').replace(tzinfo=KST)
        if not all(UINT.fullmatch(data[i]) for i in (2, 12, 13)):
            raise ValueError
        price, volume, cumulative = (int(data[i]) for i in (2, 12, 13))
        if min(price, volume) <= 0 or cumulative < volume or data[35] not in ('Y', 'N'):
            raise ValueError
        if not re.fullmatch(r'[0-9A-Z]', data[43]):
            raise ValueError
        return Tick(symbol, ts, price, volume, cumulative, SESSIONS[data[46]], data[35] == 'Y', data[43])
    except (ValueError, KeyError):
        raise ProtocolError('invalid KRX trade fields or session') from None


def decode_market_frame(frame: str, symbol: str) -> Message:
    if not SYMBOL.fullmatch(symbol) or not frame or len(frame) > MAX_FRAME:
        raise ProtocolError('invalid frame length or subscription symbol')
    if frame.startswith('{'):
        return _control(frame, symbol)
    parts = frame.split('|', 3)
    if len(parts) != 4 or parts[:2] != ['0', TR_ID] or not re.fullmatch(r'[0-9]{3}', parts[2]):
        raise ProtocolError('only the public unencrypted KRX trade feed is understood')
    size = int(parts[2])
    fields = parts[3].split('^')
    if not size or len(fields) != size * COLUMNS:
        raise ProtocolError('trade count or required MARKET_CLS_CODE layout mismatch')
    return Message('trade', tuple(_point(fields[i:i + COLUMNS], symbol) for i in range(0, len(fields), COLUMNS)))


class KrxSubscription:
    """Conservative one-symbol state; liveness is not tick completeness."""

    def __init__(self, symbol: str, stale_after: timedelta = timedelta(seconds=30)):
        if not SYMBOL.fullmatch(symbol) or stale_after <= timedelta(0):
            raise ValueError('invalid subscription symbol or freshness bound')
        self.symbol = symbol
        self.stale_after = stale_after
        self.generation = 0
        self.phase = 'disconnected'
        self.last_tick: Tick | None = None
        self.last_orderbook: OrderbookTick | None = None
        self.last_backfill_at: datetime | None = None
        self.backfill_count: int = 0
        self.gap = False

    def connected(self) -> int:
        if self.phase == 'acknowledged':
            self.gap = True
        self.generation += 1
        self.phase = 'awaiting_ack'
        self.last_tick = None
        return self.generation

    def disconnected(self, generation: int, *, market_open: bool) -> None:
        if generation == self.generation:
            self.gap |= market_open
            self.phase = 'disconnected'
            self.last_tick = None

    def receive(self, generation: int, frame: str, at: datetime) -> Message | None:
        if generation != self.generation or self.phase in {'disconnected', 'rejected'}:
            return None
        if at.utcoffset() is None:
            raise ValueError('observation time must be timezone aware')
        try:
            message = decode_market_frame(frame, self.symbol)
        except ProtocolError:
            self.gap = True
            raise
        if message.kind == 'ack':
            self.phase = 'acknowledged'
        elif message.kind == 'rejected':
            self.gap |= self.phase == 'acknowledged'
            self.phase = 'rejected'
            self.last_tick = None
        elif message.kind == 'trade':
            if self.phase != 'acknowledged':
                return None
            # Compare observations without treating a timestamp/price as a unique trade ID.
            last = self.last_tick
            for point in message.ticks:
                if point.event_at > at or (last and (point.event_at < last.event_at or (
                        point.event_at.date() == last.event_at.date() and
                        point.cumulative_volume < last.cumulative_volume))):
                    self.gap = True
                    return None
                last = point
            self.last_tick = last
        return message

    def receive_orderbook(self, generation: int, frame: str, at: datetime) -> Message | None:
        if generation != self.generation or self.phase in {'disconnected', 'rejected'}:
            return None
        if at.utcoffset() is None:
            raise ValueError('observation time must be timezone aware')
        try:
            message = decode_orderbook_frame(frame, self.symbol)
        except ProtocolError:
            self.gap = True
            raise
        if message.kind == 'orderbook' and self.phase == 'acknowledged' and message.orderbooks:
            self.last_orderbook = message.orderbooks[-1]
        return message

    def backfill_gap_via_rest(self, rest_bars: list[dict], *, at: datetime) -> dict:
        """Reconcile a detected stream gap with ordered REST minute bars before clearing gap."""
        if at.utcoffset() is None:
            raise ValueError('reconcile time must be timezone aware')
        valid = isinstance(rest_bars, list) and len(rest_bars) > 0
        prev_key = None
        if valid:
            for bar in rest_bars:
                if not isinstance(bar, dict):
                    valid = False
                    break
                d_val, t_val = bar.get('date'), bar.get('time')
                if not (isinstance(d_val, str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', d_val)
                        and isinstance(t_val, str) and re.fullmatch(r'[0-9]{2}:[0-9]{2}:[0-9]{2}', t_val)):
                    valid = False
                    break
                key = (d_val, t_val)
                if prev_key is not None and key < prev_key:
                    valid = False
                    break
                prev_key = key
                o = bar.get('open_krw')
                h = bar.get('high_krw')
                low = bar.get('low_krw')
                c = bar.get('close_krw')
                vol = bar.get('volume')
                if not (all(type(v) is int and v > 0 for v in (o, h, low, c))
                        and low <= min(o, c) <= max(o, c) <= h
                        and type(vol) is int and vol >= 0):
                    valid = False
                    break
        if not valid:
            self.gap = True
            return {
                'status': 'backfill_failed',
                'symbol': self.symbol,
                'gap_unresolved': True,
                'order_authorized': False,
            }
        self.gap = False
        self.last_backfill_at = at
        self.backfill_count += 1
        return {
            'status': 'backfilled',
            'symbol': self.symbol,
            'bars_reconciled': len(rest_bars),
            'gap_unresolved': False,
            'last_backfill_at': at.isoformat(),
            'order_authorized': False,
        }

    def status(self, at: datetime, *, market_open: bool) -> dict:
        if at.utcoffset() is None:
            raise ValueError('evaluation time must be timezone aware')
        point = self.last_tick
        transport_fresh = (self.phase == 'acknowledged' and point is not None
                           and timedelta(0) <= at - point.event_at <= self.stale_after)
        if not market_open:
            state = 'closed'
        elif self.gap:
            state = 'gap'
        elif self.phase != 'acknowledged':
            state = self.phase
        elif point is None:
            state = 'awaiting_data'
        elif not transport_fresh:
            state = 'stale'
        elif point.halted or point.session != 'regular' or point.hour_class != '0':
            state = 'not_eligible_session'
        else:
            state = 'fresh'
        return {'state': state, 'generation': self.generation, 'transport_fresh': transport_fresh,
                'gap_unresolved': self.gap,
                'last_event_at': point.event_at.isoformat() if point else None}


async def collect_public_session(subscription: KrxSubscription, *, connect, approval_key: str,
                                 clock, market_open, emit, delay=asyncio.sleep,
                                 attempts: int = 3, session_seconds: int = 90) -> dict:
    """Exercise reconnect/read logic with a trusted injected transport.

    No live connector is wired here: callers providing a real transport must
    verify KIS approval-key transport security before dialing.
    """
    if not (type(attempts) is int and 1 <= attempts <= 5 and type(session_seconds) is int
            and 1 <= session_seconds <= 300 and re.fullmatch(r'[0-9a-zA-Z-]{1,286}', approval_key)):
        raise ValueError('invalid bounded stream configuration')
    request = json.dumps({'header': {'approval_key': approval_key, 'custtype': 'P',
                                    'tr_type': '1', 'content-type': 'utf-8'},
                          'body': {'input': {'tr_id': TR_ID, 'tr_key': subscription.symbol}}})

    def state(outcome: str) -> dict:
        now = clock()
        return {**subscription.status(now, market_open=market_open(now)), 'outcome': outcome}

    for attempt in range(attempts):
        if not market_open(clock()):
            return state('closed')
        generation = subscription.connected()
        outcome = 'disconnected'
        try:
            async with asyncio.timeout(session_seconds):
                async with connect() as ws:
                    await ws.send(request)
                    loop = asyncio.get_running_loop()
                    ack_due = loop.time() + 10
                    while market_open(clock()):
                        left = ack_due - loop.time() if subscription.phase == 'awaiting_ack' else 15
                        if left <= 0:
                            raise TimeoutError
                        frame = await asyncio.wait_for(ws.recv(), timeout=left)
                        if frame is None:
                            break
                        if not isinstance(frame, str):
                            raise ProtocolError('unexpected frame type')
                        msg = subscription.receive(generation, frame, clock())
                        if msg and msg.kind == 'ping':
                            payload = frame.encode('utf-8')
                            if len(payload) > 125:
                                raise ProtocolError('keepalive exceeds control frame limit')
                            await ws.pong(payload)
                        emit(state('observing'))
                        if msg and msg.kind == 'rejected':
                            return state('subscription_rejected')
                    else:
                        return state('closed')
        except (OSError, TimeoutError, ProtocolError):
            outcome = 'transport_or_protocol_error'
        finally:
            subscription.disconnected(generation, market_open=market_open(clock()))
        emit(state(outcome))
        if attempt + 1 < attempts and market_open(clock()):
            await delay(2 ** attempt)
    return state('retry_exhausted')
