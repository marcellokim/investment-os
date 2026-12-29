from contextlib import asynccontextmanager
from datetime import timedelta
import json
import unittest

from runtime.broker.kis_market_stream import KrxSubscription, collect_public_session
from test_kis_market_stream import DAY, ack, tick


class FixtureSocket:
    def __init__(self, frames):
        self.frames = iter(frames)
        self.sent = []
        self.pongs = []

    async def send(self, text):
        self.sent.append(json.loads(text))

    async def recv(self):
        return next(self.frames, None)

    async def pong(self, payload):
        self.pongs.append(payload)


class StreamRunnerTest(unittest.IsolatedAsyncioTestCase):
    def setup_stream(self, *series):
        sockets = [FixtureSocket(f) for f in series]
        cursor = iter(sockets)
        self.sockets = sockets
        self.attempts = 0
        self.waits = []
        self.states = []
        self.clock = DAY

        @asynccontextmanager
        async def dial():
            self.attempts += 1
            yield next(cursor)

        async def wait(seconds):
            self.waits.append(seconds)
            self.clock += timedelta(seconds=seconds)

        return {'connect': dial, 'clock': lambda: self.clock, 'delay': wait, 'emit': self.states.append,
                'market_open': lambda dt: True, 'approval_key': 'fixture-not-a-real-key'}

    async def test_reconnect_resubscribes_and_does_not_erase_gap(self):
        ping = '{"header":{"tr_id":"PINGPONG"}}'
        args = self.setup_stream([ping, tick(), ack(), tick()], [ack(), tick()])
        result = await collect_public_session(KrxSubscription('005930'), **args, attempts=2)
        self.assertEqual(self.attempts, 2)
        self.assertEqual(self.waits, [1])
        self.assertEqual(self.sockets[0].pongs, [ping.encode()])
        self.assertEqual(self.sockets[0].sent, self.sockets[1].sent)
        self.assertEqual(self.sockets[0].sent[0]['body']['input'], {'tr_id': 'H0STCNT0', 'tr_key': '005930'})
        self.assertTrue(any(s['state'] == 'fresh' for s in self.states))
        self.assertTrue(any(s['generation'] == 2 and s['transport_fresh'] and s['state'] == 'gap' for s in self.states))
        self.assertEqual(result['outcome'], 'retry_exhausted')
        self.assertNotIn('fixture-not-a-real-key', json.dumps(self.states))

    async def test_rejected_ack_does_not_retry_an_auth_or_subscription_failure(self):
        args = self.setup_stream([ack(ret='1', msg='OPSP0002')])
        result = await collect_public_session(KrxSubscription('005930'), **args, attempts=3)
        self.assertEqual(self.attempts, 1)
        self.assertEqual(result['outcome'], 'subscription_rejected')

    async def test_closed_calendar_has_no_outbound_work(self):
        args = self.setup_stream([])
        args['market_open'] = lambda dt: False
        result = await collect_public_session(KrxSubscription('005930'), **args)
        self.assertEqual(result['outcome'], 'closed')
        self.assertEqual(self.attempts, 0)
