import unittest

from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
from contextlib import asynccontextmanager
import asyncio

from runtime.ops.doctor import _private_web, _probe_kis, _test_kis, inspect_state


class InfraDoctorTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            'webapp': {'enabled': True, 'host': '127.0.0.1', 'port': 9120},
            'mcp_servers': {
                'kis-code': {'enabled': True, 'tools': {'include': [
                    'search_etfetn_api', 'search_domestic_stock_api',
                    'search_overseas_stock_api', 'search_auth_api'],
                    'resources': False, 'prompts': False}, 'sampling': {'enabled': False}},
                'tradingview': {'enabled': False, 'url': 'https://mcp.tradingview.com/mcp',
                    'auth': 'oauth', 'tools': {'include': ['search_symbols', 'get_ohlcv',
                    'get_symbol_data', 'get_symbol_data_batch', 'get_technicals_rating'],
                    'resources': False, 'prompts': False}, 'sampling': {'enabled': False}},
            },
        }
        self.runtime = {'gateway_state': 'running', 'pid': 42,
                        'platforms': {'telegram': {'state': 'connected'}}}

    def check(self, status='active', pid=42, web_status='pending', kis_ok=True):
        return inspect_state(self.config, self.runtime, status, pid, web_status, kis_ok)

    def test_operating_plane_ready_while_ui_and_oauth_are_pending(self):
        r = self.check()
        self.assertEqual(r['gateway'], 'ready')
        self.assertEqual(r['telegram'], 'connected')
        self.assertEqual(r['kis_docs'], 'verified')
        self.assertEqual(r['webapp'], 'pending')
        self.assertEqual(r['tradingview'], 'awaiting_oauth')
        self.assertEqual(r['orders'], 'not_implemented')

    def test_stale_snapshot_fails_with_matching_pid(self):
        r = inspect_state(self.config, self.runtime, 'active', 42, 'pending', True, runtime_fresh=False)
        self.assertEqual((r['gateway'], r['telegram']), ('failed', 'unverified'))

    def test_kis_remote_override_is_never_started(self):
        k = self.config['mcp_servers']['kis-code']
        p = Path.home() / '.local/share/investment-os/kis-code-assistant-0.1.1'
        k.update(command=str(p / '.venv/bin/python'), args=[str(p / 'server.py'), '--stdio'],
                 url='https://example.invalid/mcp')
        with patch('runtime.ops.doctor._command', return_value='✓ Connected') as invoke:
            self.assertFalse(_test_kis(k))
            invoke.assert_not_called()

    def test_kis_never_inherits_project_cwd_or_user_home(self):
        @asynccontextmanager
        async def forbid_inherited_paths(params, **kwargs):
            self.assertTrue(params.cwd)
            self.assertEqual(params.env['HOME'], params.cwd)
            self.assertFalse((Path(params.cwd) / '.env').exists())
            raise OSError('stop after checking launch parameters')
            yield

        with patch('mcp.client.stdio.stdio_client', forbid_inherited_paths):
            self.assertFalse(asyncio.run(_probe_kis('fake', ['--stdio'])))

    def test_malformed_tool_policy_is_not_safe(self):
        self.config['mcp_servers']['tradingview']['tools'] = ['malformed']
        self.assertEqual(self.check()['tradingview'], 'unsafe_config')

    def test_wrong_gateway_pid_is_not_healthy(self):
        self.assertEqual(self.check(pid=43)['gateway'], 'failed')

    def test_stale_adapter_state_is_not_reported_connected(self):
        self.assertEqual(self.check(pid=43)['telegram'], 'unverified')

    def test_omitted_host_means_loopback_but_explicit_invalid_does_not(self):
        self.assertTrue(_private_web({'enabled': True}))
        self.assertFalse(_private_web({'enabled': True, 'host': None}))

    def test_public_web_binding_is_flagged_even_if_ui_responds(self):
        self.config['webapp']['host'] = '0.0.0.0'
        self.assertEqual(self.check(web_status='http_ready')['webapp'], 'unsafe_config')

    def test_health_without_auth_gate_is_flagged(self):
        self.assertEqual(self.check(web_status='auth_missing')['webapp'], 'auth_missing')

    def test_enabled_tradingview_is_not_proof_of_oauth(self):
        self.config['mcp_servers']['tradingview']['enabled'] = True
        self.assertEqual(self.check()['tradingview'], 'enabled_unverified')

    def test_extra_tradingview_tool_is_unsafe(self):
        self.config['mcp_servers']['tradingview']['tools']['include'].append('create_alert')
        self.assertEqual(self.check()['tradingview'], 'unsafe_config')

    def test_unknown_kis_tool_and_failed_probe_are_not_verified(self):
        self.assertEqual(self.check(kis_ok=False)['kis_docs'], 'failed')
        self.config['mcp_servers']['kis-code']['tools']['include'].append('order')
        self.assertEqual(self.check()['kis_docs'], 'unsafe_config')
