import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ops.mnf_mcp import replay_summary, history_observation, report_slot, followup, monitor_health
from test_kis_lean_history import dataset, DAYS


class MnfMcpTest(unittest.TestCase):
    def test_live_stream_state_does_not_use_offline_fixture_status(self):
        result = monitor_health()
        self.assertEqual(result['state'], 'blocked')
        self.assertIsNone(result['last_event_at'])
        self.assertFalse(result['stream_active'])

    def test_replay_and_blind_projection(self):
        a = replay_summary('full')
        self.assertEqual(a, replay_summary('full'))
        self.assertEqual(len(a['stages']), 6)
        self.assertEqual(a['reconciliation']['held'], 700)
        b = replay_summary('blind')
        self.assertEqual(b['stages']['MNF-05']['status'], 'outcome_hidden')
        self.assertNotIn('cancel-confirmed', json.dumps(b))
        self.assertNotIn('reconciliation', b)
        self.assertFalse(b['order_authorized'])
        self.assertEqual(replay_summary('../full')['status'], 'invalid_request')

    def test_history_is_observation_not_approval(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, _ = dataset(root)
            d = history_observation(root, p.name)
            self.assertEqual((d['status'], d['bars']), ('observation_only', len(DAYS)))
            self.assertEqual(d['stock_return_pct'], '0.0000')
            self.assertEqual(d['market_gate'], 'manual_required')
            self.assertFalse(d['order_authorized'])
            self.assertNotIn(str(root), json.dumps(d))
            self.assertEqual(history_observation(root, '../x')['status'], 'unavailable')

    def test_report_schedule_handles_missing_calendar_and_early_close(self):
        day = {'date': '2026-12-02', 'status': 'open', 'open_at': '09:00', 'close_at': '13:00'}
        self.assertEqual(report_slot('post_close', '2026-12-02T13:05:00+09:00', day)['status'], 'not_due')
        ready = report_slot('post_close', '2026-12-02T13:10:00+09:00', day)
        self.assertEqual(ready['status'], 'due')
        self.assertEqual(report_slot('post_close', '2026-12-02T13:11:00+09:00', day, ready['report_id'])['status'], 'unchanged')
        self.assertEqual(report_slot('pre_open', '2026-12-02T09:01:00+09:00', day)['status'], 'missed')
        self.assertEqual(report_slot('post_close', '2026-12-02T13:10:00+09:00', None)['status'], 'information_missing')
        self.assertEqual(report_slot('pre_open', '2026-12-02T08:50:00+09:00', {'date': '2026-12-02', 'status': 'closed'})['status'], 'closed')
        self.assertEqual(report_slot('weekly', '2026-12-06T18:00:00+09:00', None)['status'], 'due')

    def test_followup_reports_terminal_transition_once(self):
        self.assertEqual(followup('running', 'running'), 'silent')
        self.assertEqual(followup('running', 'completed'), 'notify_and_stop')
        self.assertEqual(followup('running', 'failed'), 'notify_and_stop')
        self.assertEqual(followup('completed', 'completed'), 'stop')
        self.assertEqual(followup('running', 'unavailable'), 'silent')
