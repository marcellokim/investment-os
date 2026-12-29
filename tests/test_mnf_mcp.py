import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from runtime.hermes.mnf_mcp import (
    followup,
    history_observation,
    market_survey_tool,
    monitor_health,
    replay_summary,
    report_slot,
    screen_symbols_tool,
    size_plan_tool,
)
from runtime.ops.mnf_prep import ALL_DEFAULT_SECTORS
from test_kis_lean_history import dataset, DAYS


class MnfMcpTest(unittest.TestCase):
    def test_live_stream_state_does_not_use_offline_fixture_status(self):
        result = monitor_health(snapshot_path=Path('/nonexistent/kis-market-ws/snapshot.json'))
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

    def test_stage1_mcp_tools_expose_all_sectors_orderbook_prep_pass_and_p0_risk(self):
        seen_codes = []

        def survey_fetch(query):
            seen_codes.append((query['op'], query['code']))
            if query['op'] == 'index_daily':
                return {'status': 'ok', 'bars': [
                    {'date': '2026-12-17', 'index_close': '100.00', 'turnover_provider_units': 1000},
                    {'date': '2026-12-18', 'index_close': '102.00', 'turnover_provider_units': 1200},
                ]}
            return {'status': 'ok', 'index_level': '102.00', 'change_pct': '1.00',
                    'advancing': 10, 'declining': 5, 'unchanged': 1, 'turnover_provider_units': 500}

        bad_survey = market_survey_tool('2026-12-18', all_sectors='yes', fetch=survey_fetch)
        self.assertEqual((bad_survey['status'], bad_survey['order_authorized']), ('invalid_request', False))
        self.assertEqual(market_survey_tool('2026-12-18', prep_pass='bad', fetch=survey_fetch)['status'],
                         'invalid_request')
        survey = market_survey_tool('2026-12-18', include_intraday=False, all_sectors=True,
                                    prep_pass='evening_provisional', fetch=survey_fetch)
        self.assertEqual(survey['status'], 'ok')
        self.assertEqual(survey['prep_pass'], 'evening_provisional')
        self.assertFalse(survey['order_authorized'])
        queried_daily = {code for op, code in seen_codes if op == 'index_daily'}
        for code in ALL_DEFAULT_SECTORS:
            self.assertIn(code, queried_daily)

        csv = '\n'.join(f'{d},100,102,99,101,100000' for d in DAYS) + '\n'
        through = f'{DAYS[-1][:4]}-{DAYS[-1][4:6]}-{DAYS[-1][6:8]}'

        def screen_fetch(query):
            if query['op'] == 'recent_history':
                self.assertTrue(query.get('allow_today'))
                return {'status': 'ok', 'stock_csv': csv, 'kospi_csv': csv}
            if query['op'] == 'asking_price':
                return {'status': 'ok', 'spread_bps': '9.90', 'top5_ask_krw': 500000000,
                        'top5_bid_krw': 480000000, 'vi_cls_code': '0'}
            raise AssertionError(query)

        self.assertEqual(screen_symbols_tool(['005930'], through, prep_pass='bad', fetch=screen_fetch)['status'],
                         'invalid_request')
        screened = screen_symbols_tool(['005930'], through, include_orderbook=True,
                                       prep_pass='evening_provisional', fetch=screen_fetch)
        self.assertEqual(screened['prep_pass'], 'evening_provisional')
        self.assertFalse(screened['order_authorized'])
        self.assertEqual(screened['candidates'][0]['orderbook_liquidity']['spread_bps'], '9.90')

        sized = size_plan_tool({
            'trigger': '10000', 'cap': '10100', 'protect': '9500', 'target': '12000',
            'stress_exit': '9500', 'cost_per_unit': '0', 'risk_budget': '600000',
            'max_position_value': '10000000', 'max_total_exposure': '20000000',
            'max_portfolio_open_risk': '600000', 'existing_open_risk': '300000',
            'avg_daily_turnover_krw': '100000000', 'max_adv_participation_pct': '1.0',
            'structural_risk_multiplier': '0.5',
        })
        self.assertFalse(sized['order_authorized'])
        self.assertIn('max_adv_participation', sized['limits'])
        self.assertEqual(sized['quantity'], 99)

    def test_market_survey_auto_intraday_gating_and_compact_projection(self):
        ops = []

        def fetch(query):
            ops.append((query['op'], query['code']))
            if query['op'] == 'index_daily':
                return {'status': 'ok', 'bars': [
                    {'date': '2026-12-17', 'index_close': '100.00', 'turnover_provider_units': 1000},
                    {'date': '2026-12-18', 'index_close': '103.00', 'turnover_provider_units': 1500},
                ]}
            return {'status': 'ok', 'index_level': '104.00', 'change_pct': '1.00',
                    'advancing': 10, 'declining': 5, 'unchanged': 1, 'turnover_provider_units': 500}

        self.assertEqual(
            market_survey_tool('2026-12-18', compact='yes', fetch=fetch),
            {'status': 'invalid_request', 'reason': 'compact must be a boolean', 'order_authorized': False},
        )
        self.assertEqual(
            market_survey_tool('2026-12-18', include_intraday='yes', fetch=fetch),
            {'status': 'invalid_request', 'reason': 'include_intraday must be a boolean or None',
             'order_authorized': False},
        )

        # Weekday regular session (Fri 10:30 KST) auto-enables intraday snapshots
        ops.clear()
        intra = market_survey_tool('2026-12-18', all_sectors=True, compact=True,
                                   fetch=fetch, clock=lambda: '2026-12-18T10:30:00+09:00')
        self.assertTrue(intra['include_intraday'])
        self.assertTrue(intra['compact'])
        self.assertFalse(intra['order_authorized'])
        self.assertTrue(any(op == 'index_snapshot' for op, _ in ops))
        self.assertEqual(len(intra['sectors']), len(ALL_DEFAULT_SECTORS))
        self.assertEqual(len(intra['sectors_ranked_codes']), len(ALL_DEFAULT_SECTORS))
        self.assertEqual(len(intra['sectors_confirmed_ranked_codes']), len(ALL_DEFAULT_SECTORS))
        self.assertEqual(len(intra['sectors_intraday_ranked_codes']), len(ALL_DEFAULT_SECTORS))
        for legacy_key in ('sectors_ranked', 'sectors_confirmed_ranked', 'sectors_intraday_ranked'):
            self.assertNotIn(legacy_key, intra)

        # Off-hours (Fri 18:00 KST) and Sunday auto-disable intraday snapshots (zero index_snapshot calls)
        for off_ts in ('2026-12-18T18:00:00+09:00', '2026-12-20T22:00:00+09:00'):
            ops.clear()
            compact = market_survey_tool('2026-12-18', all_sectors=True, compact=True,
                                         fetch=fetch, clock=lambda ts=off_ts: ts)
            self.assertFalse(compact['include_intraday'])
            self.assertFalse(compact['order_authorized'])
            self.assertFalse(any(op == 'index_snapshot' for op, _ in ops))
            self.assertEqual(compact['sectors_intraday_ranked_codes'], [])
            self.assertEqual(compact['sectors'][0]['confirmed']['date'], '2026-12-18')

        full = market_survey_tool('2026-12-18', all_sectors=True, compact=False,
                                  fetch=fetch, clock=lambda: '2026-12-20T22:00:00+09:00')
        self.assertLess(len(json.dumps(compact, ensure_ascii=False)),
                        len(json.dumps(full, ensure_ascii=False)) * 0.6)
