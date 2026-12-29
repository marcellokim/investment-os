import json
from datetime import datetime, timedelta
import unittest
from zoneinfo import ZoneInfo

from runtime.broker.kis_market_stream import KrxSubscription, ProtocolError, decode_market_frame

KST = ZoneInfo('Asia/Seoul')
DAY = datetime(2025, 3, 10, 9, 1, 1, tzinfo=KST)


def tick(*, columns=47, symbol='005930', market='2', day='20250310', cumulative='800'):
    fields = [''] * 47
    for index, value in {0: symbol, 1: '090100', 2: '70000', 12: '7',
                         13: cumulative, 33: day, 35: 'N', 43: '0', 46: market}.items():
        fields[index] = value
    return '0|H0STCNT0|001|' + '^'.join(fields[:columns])


def ack(*, symbol='005930', ret='0', msg='OPSP0000'):
    return json.dumps({'header': {'tr_id': 'H0STCNT0', 'tr_key': symbol, 'encrypt': 'N'},
                       'body': {'rt_cd': ret, 'msg_cd': msg, 'msg1': 'message'}})


class MarketStreamTest(unittest.TestCase):
    def test_new_trading_date_can_reset_cumulative_volume(self):
        monitor = KrxSubscription('005930')
        generation = monitor.connected()
        monitor.receive(generation, ack(), DAY)
        monitor.receive(generation, tick(), DAY)
        tomorrow = DAY + timedelta(days=1)
        monitor.receive(generation, tick(day='20250311', cumulative='7'), tomorrow)
        result = monitor.status(tomorrow, market_open=True)
        self.assertEqual(result['state'], 'fresh')
        self.assertTrue(result['last_event_at'].startswith('2025-03-11'))

    def test_negative_ack_after_data_does_not_erase_coverage_gap(self):
        monitor = KrxSubscription('005930')
        a = monitor.connected()
        monitor.receive(a, ack(), DAY)
        monitor.receive(a, tick(), DAY)
        monitor.receive(a, ack(ret='1', msg='OPSP0002'), DAY)
        b = monitor.connected()
        monitor.receive(b, ack(), DAY)
        monitor.receive(b, tick(), DAY)
        self.assertTrue(monitor.status(DAY, market_open=True)['gap_unresolved'])

    def test_uses_last_documented_field_to_label_regime(self):
        msg = decode_market_frame(tick(), '005930')
        self.assertEqual((msg.kind, msg.ticks[0].session, msg.ticks[0].price_krw), ('trade', 'regular', 70000))
        self.assertEqual(msg.ticks[0].event_at, DAY - timedelta(seconds=1))
        self.assertEqual(decode_market_frame(tick(market='3'), '005930').ticks[0].session, 'after')

    def test_sample_missing_required_market_class_is_not_padded(self):
        for frame in (tick(columns=46), tick(market=''), tick(market='9'), tick().replace('001|', '002|')):
            with self.subTest(frame=frame), self.assertRaises(ProtocolError):
                decode_market_frame(frame, '005930')

    def test_rejects_wrong_and_private_tr_without_parsing_body(self):
        for frame in (tick(symbol='000660'), tick().replace('H0STCNT0', 'H0STCNI0'),
                      tick().replace('0|H0STCNT0', '1|H0STCNT0'), ack(symbol='000660')):
            with self.subTest(frame=frame), self.assertRaises(ProtocolError):
                decode_market_frame(frame, '005930')

    def test_ping_and_ack_do_not_mark_data_fresh(self):
        monitor = KrxSubscription('005930')
        generation = monitor.connected()
        self.assertEqual(monitor.receive(generation, '{"header":{"tr_id":"PINGPONG"}}', DAY).kind, 'ping')
        self.assertEqual(monitor.status(DAY, market_open=True)['state'], 'awaiting_ack')
        self.assertEqual(monitor.receive(generation, ack(ret='1', msg='OPSP0002'), DAY).kind, 'rejected')
        self.assertEqual(monitor.status(DAY, market_open=True)['state'], 'rejected')

    def test_data_requires_ack_and_has_explicit_freshness(self):
        monitor = KrxSubscription('005930')
        generation = monitor.connected()
        self.assertIsNone(monitor.receive(generation, tick(), DAY))
        monitor.receive(generation, ack(), DAY)
        self.assertEqual(monitor.status(DAY, market_open=True)['state'], 'awaiting_data')
        monitor.receive(generation, tick(), DAY)
        self.assertEqual(monitor.status(DAY, market_open=True)['state'], 'fresh')
        self.assertEqual(monitor.status(DAY + timedelta(minutes=1), market_open=True)['state'], 'stale')
        self.assertEqual(monitor.status(DAY + timedelta(minutes=1), market_open=False)['state'], 'closed')

    def test_new_generation_cannot_silently_remove_a_gap(self):
        monitor = KrxSubscription('005930')
        a = monitor.connected()
        monitor.receive(a, ack(), DAY)
        monitor.receive(a, tick(), DAY)
        monitor.disconnected(a, market_open=True)
        b = monitor.connected()
        self.assertIsNone(monitor.receive(a, ack(), DAY))
        self.assertEqual(monitor.status(DAY, market_open=True)['state'], 'gap')
        monitor.receive(b, ack(), DAY)
        monitor.receive(b, tick(), DAY)
        result = monitor.status(DAY, market_open=True)
        self.assertEqual((result['state'], result['transport_fresh']), ('gap', True))
