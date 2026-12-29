import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from lab.mcp import kis_research_mcp as mod
from runtime.hermes import kis_market_mcp as market
from lab.scenarios.kis_lean_history import load_dataset
from test_kis_lean_history import DAYS, dataset, private_file


class ResearchMcpTests(unittest.TestCase):
    def test_unshare_root_mapping_preserves_owner_runtime_directory(self):
        command = ['/usr/bin/unshare', '-Urn', sys.executable, '-B', '-c',
                   'from lab.mcp.kis_research_mcp import _runtime_directory; print(_runtime_directory())']
        check = subprocess.run(command, capture_output=True, text=True, timeout=10)
        if check.returncode and check.stderr.strip() in {
            'unshare: unshare failed: Operation not permitted',
            'unshare: write failed /proc/self/uid_map: Operation not permitted',
        }:
            self.skipTest('unprivileged user namespaces are disabled')
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertEqual(check.stdout.strip(), f'/run/user/{os.getuid()}')

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        history_root = self.base / 'kis-history'
        history_root.mkdir(mode=0o700)
        self.dataset, _ = dataset(history_root)
        self.dataset_id = self.dataset.name
        self.marker = self.base / 'calls'
        self.script = self.base / 'runner.sh'
        self.payload = {'status': 'ok', 'source': 'KIS live REST', 'live_orders': 0,
                        'bars': len(DAYS), 'consumed_bars': len(DAYS[20:]),
                        'consumed_first': DAYS[20], 'consumed_last': DAYS[-1],
                        'simulated_orders': 0, 'report': '/private/report.md',
                        'result': '/private/Algorithm.json'}
        self.write_runner()
        self.api = mod.ResearchRuns(self.base, self.script)

    def write_runner(self):
        fingerprint = load_dataset(self.dataset.parent, self.dataset).fingerprint()
        payload = json.dumps({**self.payload, 'dataset_sha256': fingerprint})
        self.script.write_text(f'''set -eu
[[ $1 == history && $2 == {self.dataset} && $# == 2 ]]
[[ ! -v KIS_APP_SECRET && ! -v OPENAI_API_KEY ]]
printf 'call\\n' >> {self.marker}
printf '%s\\n' '{payload}'
''')

    def test_good_result_uses_fixed_runner_and_has_retrievable_id(self):
        with patch.dict(os.environ, {'KIS_APP_SECRET': 'synthetic-secret', 'OPENAI_API_KEY': 'synthetic-secret'}):
            started = self.api.run(self.dataset_id)
        self.assertEqual(started['status'], 'ok')
        self.assertEqual(started['source'], 'KIS live REST')
        self.assertEqual(self.api.get(started['run_id']), started)
        self.assertNotIn('/private/', json.dumps(started))
        self.assertNotIn(str(self.dataset), json.dumps(started))
        self.assertEqual(self.marker.read_text(), 'call\n')

    def test_duplicate_does_not_execute_again(self):
        self.assertEqual(self.api.run(self.dataset_id), self.api.run(self.dataset_id))
        self.assertEqual(self.marker.read_text(), 'call\n')

    def test_missing_invalid_or_symlink_dataset_never_runs(self):
        for val in ('../kis-history-abcd_123', str(self.dataset), 'kis-history-missing0'):
            with self.subTest(val=val):
                self.assertNotEqual(self.api.run(val)['status'], 'ok')
        for item in self.dataset.iterdir():
            item.unlink()
        self.dataset.rmdir()
        other = self.base / 'other'
        other.mkdir(mode=0o700)
        self.dataset.symlink_to(other, target_is_directory=True)
        self.assertNotEqual(self.api.run(self.dataset_id)['status'], 'ok')
        self.assertFalse(self.marker.exists())

    def test_failure_does_not_return_untrusted_output(self):
        self.script.write_text('printf "accidental disclosure\\n"; exit 1\n')
        result = self.api.run(self.dataset_id)
        self.assertEqual(result['status'], 'error')
        self.assertNotIn('accidental', json.dumps(result))
        self.assertEqual(self.api.get(result['run_id']), result)

    def test_rejects_fixture_result_on_live_path(self):
        self.script.write_text("printf '%s\\n' '{\"status\":\"ok\",\"source\":\"synthetic\"}'\n")
        self.assertEqual(self.api.run(self.dataset_id)['status'], 'error')

    def test_label_only_live_result_is_not_a_success(self):
        self.script.write_text("printf '%s\\n' '{\"status\":\"ok\",\"source\":\"KIS live REST\"}'\n")
        self.assertEqual(self.api.run(self.dataset_id)['status'], 'error')

    def test_lean_result_must_account_for_all_evaluation_bars(self):
        self.payload['consumed_bars'] -= 1
        self.write_runner()
        self.assertEqual(self.api.run(self.dataset_id)['status'], 'error')

    def test_updated_input_never_reuses_older_receipt(self):
        old = self.api.run(self.dataset_id)
        stock = self.dataset / '005930.csv'
        private_file(stock, stock.read_text().replace(',100,100,100,100,', ',101,101,101,101,', 1))
        self.assertEqual(self.api.get(old['run_id'])['status'], 'error')
        self.write_runner()
        updated = self.api.run(self.dataset_id)
        self.assertEqual(updated['status'], 'ok')
        self.assertNotEqual(updated['run_id'], old['run_id'])
        self.assertEqual(self.marker.read_text(), 'call\ncall\n')

    def test_overlong_runner_output_is_not_a_success(self):
        self.script.write_text("/usr/bin/yes unrelated-output\n")
        with patch.object(mod, 'RUN_TIMEOUT_SECONDS', 0.5):
            self.assertEqual(self.api.run(self.dataset_id)['status'], 'error')

    def test_ignores_unknown_run_and_blocks_arbitrary_paths(self):
        for value in ('../receipt.json', str(self.dataset), 'r-' + '0' * 32):
            self.assertEqual(self.api.get(value)['status'], 'error')

    def test_busy_run_does_not_spawn_duplicate_process(self):
        self.api.receipts.mkdir(mode=0o700)
        lock = self.api.receipts / '.run.lock'
        lock.touch(mode=0o600)
        with lock.open('rb') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(self.api.run(self.dataset_id)['status'], 'busy')
        self.assertFalse(self.marker.exists())

    def test_timeout_returns_sanitized_failure(self):
        self.script.write_text('sleep 30\n')
        with patch.object(mod, 'RUN_TIMEOUT_SECONDS', 0.1):
            result = self.api.run(self.dataset_id)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(self.api.get(result['run_id']), result)


class MarketDatasetIdTests(unittest.TestCase):
    def test_does_not_publish_csv_with_dates_missing_from_one_series(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            rows = [f'{day},100,100,100,100,0\n' for day in DAYS]
            payload = {'status': 'ok', 'symbol': '005930', 'source': 'KIS live REST', 'bars': len(rows),
                       'from': '2025-01-02', 'to': '2025-03-31', 'stock_price_type': 'adjusted',
                       'fetched_at_utc': '2026-12-02T00:00:00+00:00',
                       'stock_csv': ''.join(rows), 'kospi_csv': ''.join(rows[1:])}
            with patch.object(market, 'call', return_value=payload), patch.object(market.Path, 'home', return_value=home):
                data = market.save_krx_history_sample('005930')
            self.assertEqual(data['status'], 'error')
            self.assertFalse(list(home.rglob('manifest.json')))

    def test_upstream_error_is_not_forwarded(self):
        with patch.object(market, 'call', return_value={'status': 'error', 'error': 'internal /private detail'}):
            self.assertNotIn('/private', json.dumps(market.save_krx_history_sample('005930')))

    def test_public_result_has_id_and_local_manifest_retains_path(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            rows = ''.join(f'{day},100,100,100,100,0\n' for day in DAYS)
            payload = {'status': 'ok', 'symbol': '005930', 'source': 'KIS live REST', 'bars': len(DAYS),
                       'from': '2025-01-02', 'to': '2025-03-31', 'stock_price_type': 'adjusted',
                       'fetched_at_utc': '2026-12-02T00:00:00+00:00',
                       'stock_csv': rows, 'kospi_csv': rows, 'unexpected': '/private'}
            with patch.object(market, 'call', return_value=payload), patch.object(market.Path, 'home', return_value=home):
                data = market.save_krx_history_sample('005930')
            self.assertEqual(data['status'], 'ok')
            self.assertNotIn('dataset', data)
            self.assertNotIn('stock_csv', data)
            self.assertNotIn('kospi_csv', data)
            self.assertNotIn('unexpected', data)
            self.assertRegex(data['dataset_id'], mod.DATASET_ID)
            local = home / '.local/share/investment-os/kis-history' / data['dataset_id']
            self.assertEqual(json.loads((local / 'manifest.json').read_text())['dataset'], str(local))
