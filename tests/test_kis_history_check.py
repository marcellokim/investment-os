from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from runtime.broker import kis_quote_check as probe


class HistoryProbeTests(unittest.TestCase):
    def setUp(self):
        days = [date(2025, 1, 2) + timedelta(days=i) for i in range(89)]
        self.days = [d.strftime('%Y%m%d') for d in days if d.weekday() < 5]
        self.stock = self.response('stck_shrn_iscd', '005930',
                                   ('stck_oprc', 'stck_hgpr', 'stck_lwpr', 'stck_clpr'))
        self.index = self.response('bstp_cls_code', '0001',
                                   ('bstp_nmix_oprc', 'bstp_nmix_hgpr', 'bstp_nmix_lwpr', 'bstp_nmix_prpr'))

    def response(self, key, value, fields):
        return {'rt_cd': '0', 'output1': {key: value}, 'output2': [
            {'stck_bsop_date': d, 'acml_vol': '500', **dict(zip(fields, ('101', '103', '100', '102')))}
            for d in reversed(self.days)
        ]}

    def test_history_reads_two_allowlisted_series_with_one_token(self):
        with tempfile.TemporaryDirectory() as t, patch.object(probe, '_request_json', side_effect=[
            {'access_token': 'test-token'}, self.stock, self.index,
        ]) as call:
            result = probe.read_history('005930', 'test-key', 'test-secret', Path(t))
            self.assertEqual(result['series_counts'], {'005930': len(self.days), 'KOSPI': len(self.days)})
            paths = [urlsplit(c.args[2]) for c in call.call_args_list]
            self.assertEqual([c.args[1] for c in call.call_args_list], ['POST', 'GET', 'GET'])
            self.assertEqual([p.path for p in paths], ['/oauth2/tokenP',
                '/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice',
                '/uapi/domestic-stock/v1/quotations/inquire-daily-indexchartprice'])
            self.assertEqual(parse_qs(paths[1].query)['FID_ORG_ADJ_PRC'], ['0'])
            files = list(Path(result['dataset']).iterdir())
            self.assertEqual({p.name for p in files}, {'005930.csv', 'kospi.csv', 'manifest.json'})
            p = Path(result['dataset'], '005930.csv')
            self.assertEqual(p.read_text().splitlines()[0], f'{self.days[0]},101,103,100,102,500')
            self.assertNotIn('test-token', ''.join(x.read_text() for x in files))

    def test_bad_index_identity_saves_nothing(self):
        self.index['output1']['bstp_cls_code'] = '1001'
        with tempfile.TemporaryDirectory() as t, patch.object(probe, '_request_json', side_effect=[
            {'access_token': 'test-token'}, self.stock, self.index,
        ]):
            with self.assertRaisesRegex(probe.ProbeError, 'identity'):
                probe.read_history('005930', 'test-key', 'test-secret', Path(t))
            self.assertEqual(list(Path(t).iterdir()), [])

    def test_index_page_truncation_fetches_older_days(self):
        rows = self.index['output2']
        newest, older = rows[:50], rows[50:]
        with tempfile.TemporaryDirectory() as t, patch.object(probe, '_request_json', side_effect=[
            {'access_token': 'test-token'}, self.stock,
            dict(self.index, output2=newest), dict(self.index, output2=older),
        ]) as api:
            result = probe.read_history('005930', 'test-key', 'test-secret', Path(t))
        oldest = newest[-1]['stck_bsop_date']
        expected = date(int(oldest[:4]), int(oldest[4:6]), int(oldest[6:])) - timedelta(days=1)
        self.assertEqual(parse_qs(urlsplit(api.call_args.args[2]).query)['FID_INPUT_DATE_2'], [expected.strftime('%Y%m%d')])
        self.assertEqual(result['series_counts']['KOSPI'], len(self.days))

    def test_index_ignoring_cursor_fails_without_publishing(self):
        page = dict(self.index, output2=self.index['output2'][:50])
        with tempfile.TemporaryDirectory() as t, patch.object(probe, '_request_json', side_effect=[
            {'access_token': 'test-token'}, self.stock, page, page,
        ]) as api:
            with self.assertRaisesRegex(probe.ProbeError, 'invalid or duplicate'):
                probe.read_history('005930', 'test-key', 'test-secret', Path(t))
            self.assertEqual(list(Path(t).iterdir()), [])
        self.assertEqual(api.call_count, 4)

    def test_duplicate_bad_candle_or_missing_session_saves_nothing(self):
        for condition in ('duplicate', 'range', 'missing'):
            with self.subTest(condition=condition):
                stock = self.response('stck_shrn_iscd', '005930',
                                      ('stck_oprc', 'stck_hgpr', 'stck_lwpr', 'stck_clpr'))
                rows = stock['output2']
                if condition == 'duplicate': rows.append(rows[0])
                if condition == 'range': rows[0]['stck_hgpr'] = '90'
                if condition == 'missing': rows.pop(5)
                with tempfile.TemporaryDirectory() as t, patch.object(probe, '_request_json', side_effect=[
                    {'access_token': 'test-token'}, stock, self.index,
                ]):
                    with self.assertRaises(probe.ProbeError):
                        probe.read_history('005930', 'test-key', 'test-secret', Path(t))
                    self.assertEqual(list(Path(t).iterdir()), [])
