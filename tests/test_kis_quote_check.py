"""Contract fixtures are synthetic; no test sends a broker request."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from runtime.broker import kis_quote_check as check


class Reply:
    def __init__(self, body, status=200):
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.status = status

    def read(self, limit):
        return self.body[:limit]


class BrokerFixture:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.paths = []
        self.last = None
        self.closed = False

    def request(self, method, path, body=None, headers=None):
        self.paths.append((method, path))
        self.last = (body, headers)

    def getresponse(self):
        return next(self.replies)

    def close(self):
        self.closed = True


TOKEN = {'access_token': 'example.token-only', 'token_type': 'Bearer'}
QUOTE = {'rt_cd': '0', 'output': {'stck_prpr': '12345', 'stck_shrn_iscd': '005930'}}


class QuoteContractTests(unittest.TestCase):
    def test_only_token_and_quote_use_fixed_live_destination(self):
        auth_conn, quote_conn = BrokerFixture(Reply(TOKEN)), BrokerFixture(Reply(QUOTE))
        with patch.object(check, 'HTTPSConnection', side_effect=[auth_conn, quote_conn]) as create:
            result = check.read_quote('005930', 'example-app', 'example-secret')
        self.assertEqual([call.args for call in create.call_args_list],
                         [('openapi.koreainvestment.com', 9443)] * 2)
        self.assertEqual(auth_conn.paths, [('POST', '/oauth2/tokenP')])
        assert auth_conn.last is not None and quote_conn.last is not None
        assert isinstance(auth_conn.last[0], bytes) and isinstance(quote_conn.last[1], dict)
        self.assertEqual(json.loads(auth_conn.last[0]),
                         {'grant_type': 'client_credentials', 'appkey': 'example-app', 'appsecret': 'example-secret'})
        method, path = quote_conn.paths[0]
        self.assertEqual(method, 'GET')
        self.assertEqual(urlsplit(path).path, '/uapi/domestic-stock/v1/quotations/inquire-price')
        self.assertEqual(parse_qs(urlsplit(path).query),
                         {'FID_COND_MRKT_DIV_CODE': ['J'], 'FID_INPUT_ISCD': ['005930']})
        self.assertEqual(quote_conn.last[1]['tr_id'], 'FHKST01010100')
        self.assertEqual(quote_conn.last[1]['authorization'], 'Bearer example.token-only')
        self.assertEqual(result['requested_symbol'], '005930')
        self.assertEqual(result['reported_symbol'], '005930')
        self.assertEqual(result['price_krw'], 12345)
        self.assertIn('fetched_at_utc', result)
        self.assertFalse(set(result) & {'access_token', 'appkey', 'appsecret', 'account'})
        self.assertTrue(auth_conn.closed and quote_conn.closed)

    def test_redirect_and_non_json_auth_fail_without_second_request_or_secret_echo(self):
        for body, status in ((b'example-secret', 302), (b'example-secret', 200)):
            with self.subTest(status=status):
                conn = BrokerFixture(Reply(body, status))
                with patch.object(check, 'HTTPSConnection', return_value=conn) as create:
                    with self.assertRaises(check.ProbeError) as ctx:
                        check.read_quote('005930', 'example-app', 'example-secret')
                    self.assertNotIn('example-secret', str(ctx.exception))
                    self.assertEqual(create.call_count, 1)
                    self.assertTrue(conn.closed)

    def test_broker_rejection_and_wrong_symbol_never_claim_success(self):
        for payload, message in (({'rt_cd': '1', 'msg1': 'example-secret'}, 'quote: KIS rejected'),
                                 ({'rt_cd': '0', 'output': dict(QUOTE['output'], stck_shrn_iscd='000660')},
                                  'quote: symbol mismatch')):
            with self.subTest(message=message):
                with patch.object(check, 'HTTPSConnection',
                                  side_effect=[BrokerFixture(Reply(TOKEN)), BrokerFixture(Reply(payload))]):
                    with self.assertRaises(check.ProbeError) as ctx:
                        check.read_quote('005930', 'example-app', 'example-secret')
                    self.assertEqual(str(ctx.exception), message)

    def test_invalid_symbol_never_calls_network(self):
        with patch.object(check, 'HTTPSConnection') as create:
            with self.assertRaises(check.ProbeError):
                check.read_quote('005930&order=yes', 'example-app', 'example-secret')
        create.assert_not_called()

    def test_noninteractive_cli_never_prompts_or_calls_network(self):
        with patch.object(check.sys, 'stdin', io.StringIO()), patch.object(check, 'getpass') as prompt, \
             patch.object(check, 'read_quote') as request, redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            self.assertEqual(check.main(['--live-quote-only', '--symbol', '005930']), 2)
        prompt.assert_not_called()
        request.assert_not_called()
