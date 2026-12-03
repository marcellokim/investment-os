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
class Message:
    kind: str
    ticks: tuple[Tick, ...] = ()


def _control(frame: str, symbol: str) -> Message:
    try:
        alert = json.loads(frame)
        head = alert['header']
        if head['tr_id'] == 'PINGPONG':
            return Message('ping')
        if head['tr_id'] != TR_ID or head['tr_key'] != symbol or head.get('encrypt') != 'N':
            raise ValueError
        body = alert['body']
        if not isinstance(body['rt_cd'], str) or not isinstance(body['msg_cd'], str):
            raise ValueError
        if body['rt_cd'] == '0' and body['msg_cd'] == 'OPSP0000':
            return Message('ack')
        return Message('rejected')
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ProtocolError('unrecognized KIS control frame') from None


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
