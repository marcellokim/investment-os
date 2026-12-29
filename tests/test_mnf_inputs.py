from datetime import date
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from runtime.ops import inputs as inputs


class InputTests(unittest.TestCase):
    def test_dart_http_identifies_client_without_following_redirect(self):
        with patch.object(inputs, 'HTTPSConnection') as connect:
            connection = connect.return_value
            connection.getresponse.return_value.status = 302
            with self.assertRaisesRegex(inputs.InputError, '302'):
                inputs.fetch(inputs.DART, '/api/corpCode.xml')
            connection.request.assert_called_once_with(
                'GET', '/api/corpCode.xml', headers={'User-Agent': 'InvestmentOS-OpenDART/1.0'})

    def test_dart_archive_auth_error_exposes_only_the_provider_code(self):
        failure = b'<result><status>010</status><message>private details</message></result>'
        with patch.object(inputs, 'fetch', return_value=failure):
            with self.assertRaises(inputs.InputError) as context:
                inputs.dart_corp('006260', 'fixture')
        self.assertEqual(context.exception.status, 'access_required')
        self.assertRegex(str(context.exception), 'archive: provider status 010')
        self.assertNotIn('private details', str(context.exception))

    def test_current_kis_classification_cannot_be_read_as_a_historical_snapshot(self):
        def row(symbol, name, group='ST'):
            suffix = group + '1' + '0027' + '0015' + '0000'
            return (f'{symbol:<9}KR7000270009{name}' + suffix.ljust(227)).encode('cp949')
        data = b'\n'.join((row('000270', '기아'), row('005380', '현대차'), row('012330', '현대모비스', 'EF')))
        industry = '00015운송장비·부품'.encode('cp949')
        with patch.object(inputs, '_master', side_effect=[data, industry]):
            result = inputs.kis_peers('KOSPI', '000270')
        self.assertIsNone(result['as_of_date'])
        self.assertEqual(result['finality'], 'current_classification_only')
        self.assertEqual([row['symbol'] for row in result['peers']], ['005380'])

    def test_krx_counts_unchanged_untraded_and_missing_separately(self):
        def row(n, change, volume, value):
            return dict(BAS_DD='20261202', MKT_NM='KOSPI', ISU_CD=str(n),
                        CMPPREVDD_PRC=change, ACC_TRDVOL=volume, ACC_TRDVAL=value)
        rows = [row(1, '1', '3', '100'), row(2, '-1', '1', '100'), row(3, '0', '2', '100'),
                row(4, '0', '0', '0'), row(5, '-', '5', '-')]
        with patch.object(inputs, '_krx_rows', return_value=rows):
            result = inputs.krx_breadth('KOSPI', date(2026, 12, 2), 'fixture')
        self.assertEqual(result['status'], 'partial')
        self.assertEqual([result[k] for k in ('advancing', 'declining', 'unchanged', 'not_traded', 'unknown')],
                         [1, 1, 1, 1, 1])
        self.assertIsNone(result['turnover_krw'])

    def test_krx_rejects_duplicate_or_mismatched_date_and_market(self):
        row = dict(BAS_DD='20261202', MKT_NM='KOSPI', ISU_CD='005930',
                   CMPPREVDD_PRC='1', ACC_TRDVOL='3', ACC_TRDVAL='100')
        for rows in ([row, row], [dict(row, BAS_DD='20261201')], [dict(row, MKT_NM='KOSDAQ')]):
            with patch.object(inputs, '_krx_rows', return_value=rows):
                with self.assertRaises(inputs.InputError) as context:
                    inputs.krx_breadth('KOSPI', date(2026, 12, 2), 'fixture')
            self.assertEqual(context.exception.status, 'invalid_data')

    def test_fdr_archive_includes_kosdaq_global_and_reads_both_markets_once(self):
        archive = (b'Code,Market,MarketId,Changes,Volume,Amount\n'
                   b'000001,KOSPI,STK,2,10,30\n'
                   b'000002,KOSDAQ,KSQ,-2,3,8\n'
                   b'000003,KOSDAQ GLOBAL,KSQ,0,0,0\n'
                   b'000004,KONEX,KNX,0,2,8\n')
        revision = 'a' * 40
        with patch.object(inputs, 'fetch', return_value=archive) as fetch:
            result = inputs.fdr_breadth(date(2026, 12, 2), revision)
            fetch.assert_called_once_with(
                inputs.FDR_CACHE, f'/FinanceData/fdr_krx_data_cache/{revision}/data/listing/krx/2026-12-02.csv',
                limit=1024 * 1024)
        self.assertEqual(result['finality'], 'archive_snapshot_unverified')
        self.assertIsNone(result['available_at'])
        self.assertEqual(set(result['markets']), {'KOSPI', 'KOSDAQ'})
        self.assertEqual(result['markets']['KOSPI']['advancing'], 1)
        self.assertEqual(result['markets']['KOSDAQ']['row_count'], 2)
        self.assertEqual(result['markets']['KOSDAQ']['declining'], 1)
        self.assertEqual(result['markets']['KOSDAQ']['not_traded'], 1)

    def test_fdr_archive_rejects_unpinned_or_incomplete_inputs(self):
        with patch.object(inputs, 'fetch') as fetch:
            with self.assertRaises(inputs.InputError):
                inputs.fdr_breadth(date(2026, 12, 2), 'master')
            fetch.assert_not_called()
        header = b'Code,Market,MarketId,Changes,Volume,Amount\n'
        valid = b'000001,KOSPI,STK,2,10,30\n'
        for row in (b'', valid, b'000002,KOSDAQ GLOBAL,STK,0,0,0\n'):
            with self.subTest(row=row), patch.object(inputs, 'fetch', return_value=header + valid + row):
                with self.assertRaises(inputs.InputError) as context:
                    inputs.fdr_breadth(date(2026, 12, 2), 'a' * 40)
                self.assertEqual(context.exception.status, 'invalid_data')

    def test_krx_verification_keeps_other_results_when_one_service_is_denied(self):
        approved = {'status': 'ok'}
        day = date(2026, 12, 2)
        denied = inputs.InputError('access_required', 'KRX denied the requested API service')
        with patch.object(inputs, 'krx_breadth', side_effect=[denied, approved]) as breadth:
            result = inputs.krx_verify(day, 'fixture')
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['checks'], {'KOSPI.daily_trading': denied.result(),
                                            'KOSDAQ.daily_trading': approved})
        self.assertEqual([call.args for call in breadth.call_args_list],
                         [('KOSPI', day, 'fixture'), ('KOSDAQ', day, 'fixture')])

    def test_krx_verification_reports_safe_codes_from_the_official_json_routes(self):
        unauthorized = b'{"respCode":"401","respMsg":"Unauthorized Key"}'
        for http_status, denied_response, denied_code in (
            (401, b'{"respCode":"403","respMsg":"reflected fixture key"}', {'provider_code': '403'}),
            (200, b'<html>reflected fixture key</html>', {}),
        ):
            with self.subTest(http_status=http_status), patch.object(inputs, 'HTTPSConnection') as connect:
                connection = connect.return_value
                connection.getresponse.side_effect = [
                    Mock(status=http_status, read=BytesIO(unauthorized).read),
                    Mock(status=403, read=BytesIO(denied_response).read),
                ]
                result = inputs.krx_verify(date(2026, 12, 2), 'fixture')
                self.assertEqual(result['status'], 'access_required')
                self.assertEqual(result['checks'], {
                    'KOSPI.daily_trading': {'status': 'access_required', 'http_status': http_status,
                                            'provider_code': '401', 'reason': 'KRX returned Unauthorized Key'},
                    'KOSDAQ.daily_trading': {'status': 'access_required', 'http_status': 403,
                                             'reason': 'KRX denied API access', **denied_code},
                })
                self.assertEqual([call.args[1] for call in connection.request.call_args_list], [
                    '/svc/apis/sto/stk_bydd_trd.json?basDd=20261202',
                    '/svc/apis/sto/ksq_bydd_trd.json?basDd=20261202',
                ])
                self.assertTrue(all(call.kwargs['headers'] == {'AUTH_KEY': 'fixture'}
                                    for call in connection.request.call_args_list))

    def test_dart_keeps_original_and_amendment_without_inventing_release_time(self):
        rows = [dict(rcept_no='20260904800540', rcept_dt='20260904', corp_code='12345678',
                     report_nm='[기재정정] 단일판매·공급계약', rm=''),
                dict(rcept_no='20260812800769', rcept_dt='20260812', corp_code='12345678',
                     report_nm='단일판매·공급계약', rm='정')]
        data = json.dumps({'status': '000', 'total_page': 1, 'list': rows}).encode()
        with patch.object(inputs, 'fetch', return_value=data) as fetch, patch.object(
                inputs, '_today', return_value=date(2026, 12, 3)):
            result = inputs.dart_filings('12345678', date(2026, 8, 1), date(2026, 9, 5), 'fixture')
        self.assertEqual(fetch.call_args.kwargs['params']['last_reprt_at'], 'N')
        self.assertEqual(len(result['filings']), 2)
        self.assertTrue(all(row['available_at'] is None for row in result['filings']))

    def test_open_dart_document_records_receipt_and_hash(self):
        archive = BytesIO()
        with ZipFile(archive, 'w') as zipped:
            zipped.writestr('example.xml', '<report />')
        with patch.object(inputs, 'fetch', return_value=archive.getvalue()):
            result = inputs.dart_document('20260904800540', 'fixture')
        self.assertEqual(result['files'], 1)
        self.assertEqual(result['receipt'], '20260904800540')
        self.assertRegex(result['archive_sha256'], r'^[a-f0-9]{64}$')
        self.assertIsNone(result['available_at'])

    def test_dart_acceptance_checks_list_before_fetching_reports(self):
        original, first, latest = '20201217800256', '20260812800769', '20260904800540'
        listings = [{'filings': [{'receipt': original}]},
                    {'filings': [{'receipt': first}, {'receipt': latest}]}]
        with patch.object(inputs, 'dart_corp', return_value={'symbol': '006260', 'corp_code': '12345678'}):
            with patch.object(inputs, 'dart_filings', side_effect=listings), patch.object(
                    inputs, 'dart_document', side_effect=lambda receipt, key: {'receipt': receipt}) as document:
                result = inputs.dart_verify('fixture')
            self.assertEqual(result['matched_receipts'], [original, first, latest])
            self.assertEqual([call.args[0] for call in document.call_args_list], [original, first, latest])
            with patch.object(inputs, 'dart_filings', return_value={'filings': []}), patch.object(
                    inputs, 'dart_document') as document:
                with self.assertRaises(inputs.InputError):
                    inputs.dart_verify('fixture')
                document.assert_not_called()

    def test_ecb_checks_series_and_rejects_observations_after_cutoff(self):
        header = 'KEY,CURRENCY,CURRENCY_DENOM,UNIT_MULT,TIME_PERIOD,OBS_VALUE,OBS_STATUS\n'
        series = 'EXR.D.USD.EUR.SP00.A,USD,EUR,0,'
        through = date(2026, 12, 2)
        with patch.object(inputs, 'fetch', return_value=(header + series + '2026-12-02,1.0856,A\n').encode()):
            result = inputs.ecb_fx('USD', through)
        self.assertEqual(result['unit'], 'USD per EUR')
        self.assertIsNone(result['available_at'])
        for row in (series + '2026-12-03,1.1,A\n', 'EXR.D.JPY.EUR.SP00.A,JPY,EUR,0,2026-12-02,150,A\n'):
            with patch.object(inputs, 'fetch', return_value=(header + row).encode()):
                with self.assertRaises(inputs.InputError):
                    inputs.ecb_fx('USD', through)
