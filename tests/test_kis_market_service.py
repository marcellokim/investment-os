from datetime import datetime
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from runtime.broker import kis_market_service as market
from runtime.broker import kis_quote_check as quote
import test_kis_history_check as history_fixtures


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.state = Path(self.scratch.name)
        self.now = Mock(return_value=1700000000)
        self.service = market.MarketService('fixture-key', 'fixture-secret', self.state, self.now)

    def test_quote_reuses_token_and_only_returns_normalized_data(self):
        result = {'rt_cd': '0', 'output': {'stck_shrn_iscd': '005930', 'stck_prpr': '3200', 'unrelated': 'hidden'}}
        with patch.object(quote, '_request_json', side_effect=[{'access_token':'fixture-token', 'expires_in':86400}, result, result]) as api:
            first = self.service.dispatch({'op':'quote','symbol':'005930'})
            second = self.service.dispatch({'op':'quote','symbol':'005930'})
        self.assertEqual(first['price_krw'], second['price_krw'])
        self.assertEqual([c.args[1] for c in api.call_args_list], ['POST','GET','GET'])
        self.assertNotIn('fixture-token', json.dumps(first))
        self.assertNotIn('hidden', json.dumps(first))
        self.assertNotIn('fixture-token', (self.state/'last-token-attempt').read_text())

    def test_non_market_operations_fail_before_any_request(self):
        for payload in ({'op':'order','symbol':'005930'},{'op':'quote','symbol':'../foo'},
                        {'op':'quote','symbol':'005930','path':'/oauth2/tokenP'}, {'op':'history','symbol':1},
                        {'op':'health','symbol':'005930'}):
            with patch.object(quote, '_request_json') as api:
                with self.assertRaises(quote.ProbeError):
                    self.service.dispatch(payload)
                api.assert_not_called()

    def test_ineligible_recent_session_and_index_code_do_not_call_api(self):
        for payload in ({'op': 'recent_history', 'symbol': '005930', 'through': '2099-01-01'},
                        {'op': 'index_snapshot', 'code': 'https://'}):
            with patch.object(quote, '_request_json') as api:
                with self.assertRaises(quote.ProbeError):
                    self.service.dispatch(payload)
                api.assert_not_called()

    def test_index_snapshot_does_not_claim_a_final_bar(self):
        reply = {'rt_cd': '0', 'output': {
            'bstp_nmix_prpr': '3000.05', 'bstp_nmix_prdy_ctrt': '-0.15',
            'ascn_issu_cnt': '301', 'down_issu_cnt': '470',
            'stnr_issu_cnt': '44', 'acml_tr_pbmn': '123456'}}
        with patch.object(quote, '_request_json', side_effect=[
            {'access_token': 'fixture-token', 'expires_in': 86400}, reply,
        ]):
            result = self.service.dispatch({'op': 'index_snapshot', 'code': '0001'})
        self.assertEqual(result['finality'], 'unverified_snapshot')
        self.assertEqual(result['advancing'], 301)
        self.assertEqual(result['turnover_provider_units'], 123456)

    def test_index_daily_ignores_undated_breadth_and_hides_future_rows(self):
        from datetime import date

        past = {'stck_bsop_date': '20261202', 'bstp_nmix_prpr': '5500.1', 'acml_tr_pbmn': '1000'}
        future = dict(past, stck_bsop_date='20261203', bstp_nmix_prpr='9000')
        reply = {'rt_cd': '0', 'output1': {'ascn_issu_cnt': '730'}, 'output2': [future, past]}
        with patch.object(quote, '_request_json', return_value=reply):
            result = quote._index_daily('0001', date(2026, 12, 2), {})
        self.assertEqual(result['bars'], [
            {'date': '2026-12-02', 'index_close': '5500.1', 'turnover_provider_units': 1000},
        ])
        self.assertEqual(result['breadth'], 'not_reported_in_dated_rows')
        self.assertNotIn('730', json.dumps(result))

    def test_calendar_keeps_independent_flags_for_exact_day(self):
        from datetime import date

        day = {'bass_dt': '20261202', 'bzdy_yn': 'Y', 'tr_day_yn': 'Y', 'opnd_yn': 'N'}
        other = dict(day, bass_dt='20261203', opnd_yn='Y')
        with patch.object(quote, '_request_json', return_value={'rt_cd': '0', 'output': [other, day]}):
            result = quote._calendar_day(date(2026, 12, 2), {})
        self.assertTrue(result['business_day'])
        self.assertTrue(result['trading_day'])
        self.assertFalse(result['market_open_day'])

    def test_token_failure_has_cooldown_across_service_restart(self):
        with patch.object(quote, '_request_json', side_effect=quote.ProbeError('token failed')) as api:
            with self.assertRaises(quote.ProbeError):
                self.service.dispatch({'op':'quote','symbol':'005930'})
            restarted = market.MarketService('fixture-key','fixture-secret',self.state,self.now)
            with self.assertRaisesRegex(quote.ProbeError, 'cooldown'):
                restarted.dispatch({'op':'quote','symbol':'005930'})
            self.assertEqual(api.call_count,1)

    def test_history_returns_only_validated_csv_and_metadata(self):
        fixture = history_fixtures.HistoryProbeTests()
        fixture.setUp()
        with patch.object(quote, '_request_json', side_effect=[
                {'access_token':'fixture-token', 'expires_in':86400}, fixture.stock, fixture.index]) as api:
            data = self.service.dispatch({'op':'history','symbol':'005930'})
        self.assertEqual(data['bars'], len(fixture.days))
        self.assertTrue(data['stock_csv'].startswith(fixture.days[0] + ','))
        self.assertEqual(data['stock_csv'], data['kospi_csv'])
        self.assertNotIn('fixture-token', json.dumps(data))
        self.assertEqual([c.args[1] for c in api.call_args_list], ['POST','GET','GET'])

    def test_expired_token_replaced_without_reenrolling(self):
        result={'rt_cd':'0','output':{'stck_shrn_iscd':'005930','stck_prpr':'3000'}}
        with patch.object(quote,'_request_json',side_effect=[{'access_token':'fixture-a','expires_in':120},result,
                {'access_token':'fixture-b','expires_in':120},result]) as api:
            self.service.dispatch({'op':'quote','symbol':'005930'})
            self.now.return_value += 121
            self.service.dispatch({'op':'quote','symbol':'005930'})
        self.assertEqual(api.call_args.kwargs['headers']['authorization'],'Bearer fixture-b')

    def test_prepare_and_restart_share_one_encrypted_token(self):
        self.now.return_value = datetime.fromisoformat('2026-12-03T10:00:00+09:00').timestamp()
        response = {'access_token': 'fixture-token', 'expires_in': 86400,
                    'access_token_token_expired': '2026-12-04 10:00:00'}
        with patch.object(quote, '_request_json', return_value=response) as api:
            self.assertEqual(self.service.dispatch({'op': 'prepare'})['token'], 'ready')
            restarted = market.MarketService('fixture-key', 'fixture-secret', self.state, self.now)
            self.assertEqual(restarted.dispatch({'op': 'prepare'})['token'], 'ready')
            self.assertEqual(restarted.headers()['authorization'], 'Bearer fixture-token')
            self.assertEqual(api.call_count, 1)
        self.assertNotIn(b'fixture-token', (self.state / 'token.enc').read_bytes())

    def test_next_morning_prepares_token_before_midday_expiry(self):
        self.now.return_value = datetime.fromisoformat('2026-12-03T10:00:00+09:00').timestamp()
        with patch.object(quote, '_request_json', side_effect=[
            {'access_token': 'first', 'expires_in': 86400},
            {'access_token': 'next', 'expires_in': 86400},
        ]) as api:
            self.service.dispatch({'op': 'prepare'})
            self.now.return_value = datetime.fromisoformat('2026-12-04T06:30:00+09:00').timestamp()
            self.service.dispatch({'op': 'prepare'})
            self.service.dispatch({'op': 'prepare'})
            self.assertEqual(api.call_count, 2)

    def test_weekend_catchup_skips_token_request(self):
        self.now.return_value = datetime.fromisoformat('2026-12-05T10:00:00+09:00').timestamp()
        with patch.object(quote, '_request_json') as api:
            self.assertEqual(self.service.dispatch({'op': 'prepare'})['token'], 'weekend_skipped')
            api.assert_not_called()

    def test_socket_returns_health_and_bounds_request(self):
        address = str(self.state/'market.sock')
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as server:
            server.bind(address)
            server.listen(2)
            def serve():
                for _ in range(2):
                    conn,_ = server.accept()
                    with conn:
                        self.service.handle(conn)
            worker=threading.Thread(target=serve,daemon=True)
            worker.start()
            self.assertEqual(market.request(address,{'op':'health'}),{'status':'ok','mode':'market-read-only'})
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
                client.settimeout(2)
                client.connect(address)
                client.sendall(b'x'*512+b'\n')
                self.assertEqual(json.loads(client.makefile('rb').readline())['status'],'error')
            worker.join(2)
        self.assertFalse(worker.is_alive())
