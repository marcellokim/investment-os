from datetime import date, timedelta
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from lab.scenarios.kis_lean_history import load_dataset, verify_result


CALENDAR = [date(2025, 1, 2) + timedelta(days=i) for i in range(89)]
DAYS = [d.strftime('%Y%m%d') for d in CALENDAR if d.weekday() < 5]


def private_file(path, text):
    path.write_text(text, encoding='utf-8')
    path.chmod(0o600)


def dataset(root, source='KIS live REST'):
    p = root / 'kis-history-abc_1234'
    p.mkdir(mode=0o700)
    for name, value in [('005930.csv', 100), ('kospi.csv', 200)]:
        private_file(p / name, ''.join(f'{day},{value},{value},{value},{value},0\n' for day in DAYS))
    manifest = {
        'status': 'ok', 'source': source, 'symbol': '005930',
        'from': '2025-01-02', 'to': '2025-03-31', 'stock_price_type': 'adjusted',
        'bars': len(DAYS), 'fetched_at_utc': '2026-12-02T00:00:00+00:00',
        'dataset': str(p),
    }
    private_file(p / 'manifest.json', json.dumps(manifest))
    return p, manifest


class HistoryTest(unittest.TestCase):
    def test_rejects_wrong_source_and_path(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, manifest = dataset(root, 'synthetic fixture')
            with self.assertRaisesRegex(ValueError, 'source'):
                load_dataset(root, p)
            self.assertEqual(load_dataset(root, p, fixture=True).source, 'synthetic fixture')
            manifest['source'] = 'KIS live REST'
            private_file(p / 'manifest.json', json.dumps(manifest))
            self.assertEqual(load_dataset(root, p).days, DAYS)
            with self.assertRaisesRegex(ValueError, 'dataset path'):
                load_dataset(root, root / 'other' / p.name)
            shadow = root / 'kis-history-link0000'
            shadow.symlink_to(p, target_is_directory=True)
            with self.assertRaises(ValueError):
                load_dataset(root, shadow)

    def test_manifest_must_match_mcp_publication(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, manifest = dataset(root)
            for fields in ({'dataset': str(root)}, {'bars': 40}, {'bars': True},
                           {'fetched_at_utc': '2026-12-02'}, {'from': '2025-01-03'},
                           {'stock_csv': 'unexpected raw CSV'}):
                with self.subTest(fields=fields):
                    private_file(p / 'manifest.json', json.dumps(manifest | fields))
                    with self.assertRaises(ValueError):
                        load_dataset(root, p)
            # The standalone quote probe's manifest is not the stdio MCP profile.
            private_file(p / 'manifest.json', json.dumps({
                'status': 'ok', 'source': 'KIS live REST', 'dataset': str(p),
                'series_counts': {'005930': len(DAYS), 'KOSPI': len(DAYS)},
                'requested': [manifest['from'], manifest['to']],
                'observed': [DAYS[0], DAYS[-1]], 'stock_price_type': 'adjusted',
                'fetched_at_utc': manifest['fetched_at_utc'],
            }))
            with self.assertRaises(ValueError):
                load_dataset(root, p)

    def test_rejects_nonprivate_input_and_symlink(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, _ = dataset(root)
            index = p / 'kospi.csv'
            index.chmod(0o644)
            with self.assertRaises(ValueError):
                load_dataset(root, p)
            index.unlink()
            index.symlink_to(p / '005930.csv')
            with self.assertRaises(ValueError):
                load_dataset(root, p)

    def test_rejects_clipped_input_despite_self_consistent_counts(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, manifest = dataset(root)
            for name in ('005930.csv', 'kospi.csv'):
                path = p / name
                private_file(path, '\n'.join(path.read_text().splitlines()[:-10]) + '\n')
            private_file(p / 'manifest.json', json.dumps(manifest | {'bars': len(DAYS) - 10}))
            with self.assertRaisesRegex(ValueError, 'coverage'):
                load_dataset(root, p)

    def test_rejects_hardlinked_private_file(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, _ = dataset(root)
            os.link(p / '005930.csv', root / 'another-file')
            with self.assertRaises(ValueError):
                load_dataset(root, p)

    def result(self, root):
        path = root / 'Algorithm.json'
        evaluation = ','.join(DAYS[20:42])
        continuation = ','.join(DAYS[42:])
        result = {'orders': {}, 'statistics': {'Total Orders': '0'},
                  'runtimeStatistics': {'ResearchStockDays': evaluation, 'ResearchIndexDays': evaluation,
                                        'ResearchStockDaysContinued': continuation,
                                        'ResearchIndexDaysContinued': continuation,
                                        'ResearchStockWarmupDays': '', 'ResearchIndexWarmupDays': '',
                                        'ResearchFirstReadyStockDay': ''}}
        return path, result

    def test_recovers_full_dates_from_bounded_lean_runtime_statistics(self):
        with TemporaryDirectory() as tmp:
            path, result = self.result(Path(tmp))
            private_file(path, json.dumps(result))
            summary = verify_result(path, DAYS)
            self.assertEqual(summary['consumed_last'], DAYS[-1])
            self.assertEqual(summary['consumed_bars'], len(DAYS[20:]))
            result['runtimeStatistics']['ResearchStockDaysContinued'] = '20'
            private_file(path, json.dumps(result))
            with self.assertRaisesRegex(ValueError, 'ResearchStockDays'):
                verify_result(path, DAYS)

    def test_rejects_missing_benchmark_runtime_stat(self):
        with TemporaryDirectory() as tmp:
            path, result = self.result(Path(tmp))
            del result['runtimeStatistics']['ResearchIndexDays']
            private_file(path, json.dumps(result))
            with self.assertRaisesRegex(ValueError, 'ResearchIndexDays'):
                verify_result(path, DAYS)

    def test_rejects_fabricated_misaligned_or_too_short_runtime_dates(self):
        with TemporaryDirectory() as tmp:
            path, result = self.result(Path(tmp))
            rt = result['runtimeStatistics']
            for days in (DAYS[21:], DAYS[20:-1] + ['20250401'], DAYS[20:22],
                         [DAYS[20]] + DAYS[20:], [DAYS[0]] + DAYS[20:]):
                with self.subTest(days=days):
                    rt['ResearchIndexDays'] = ','.join(days)
                    private_file(path, json.dumps(result))
                    with self.assertRaises(ValueError):
                        verify_result(path, DAYS)

    def test_supports_zero_simulated_orders(self):
        with TemporaryDirectory() as tmp:
            path, result = self.result(Path(tmp))
            private_file(path, json.dumps(result))
            summary = verify_result(path, DAYS)
            self.assertEqual(summary['simulated_orders'], 0)
            self.assertEqual(summary['consumed_bars'], len(DAYS[20:]))
            result['statistics']['Total Orders'] = '1'
            private_file(path, json.dumps(result))
            with self.assertRaisesRegex(ValueError, 'orders'):
                verify_result(path, DAYS)

    def test_never_passes_credentials_to_executor(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            base = home / '.local/share/investment-os'
            bins = base / 'docker-rootless-29.10.1/bin'
            bins.mkdir(parents=True)
            backtester = base / 'kis-research-apps-f098dc7/backtester'
            venv_bin = backtester / '.venv/bin'
            venv_bin.mkdir(parents=True)
            for p in (bins / 'docker', bins / 'systemctl'):
                p.write_text('#!/bin/sh\nprintf "docker-start-stub\\n"\n')
                p.chmod(0o700)
            child = venv_bin / 'python'
            child.write_text('#!/usr/bin/python3\nimport json,os,sys\n'
                             'print(json.dumps({"env": dict(os.environ), "args": sys.argv[1:]}))\n')
            child.chmod(0o700)
            fake_dataset = base / 'kis-history/kis-history-abc_1234'
            env = {'HOME': str(home), 'TMPDIR': str(home), 'XDG_RUNTIME_DIR': str(home),
                   'PATH': f'{bins}:/usr/bin:/bin', 'DOCKER_HOST': 'tcp://bad.invalid',
                   'KIS_APP_KEY': 'fake', 'KIS_APP_SECRET': 'fake', 'PYTHONPATH': '/untrusted',
                   'DOCKER_CONFIG': '/untrusted'}
            proc = subprocess.run(['/bin/bash', 'lab/scenarios/kis_lean_runtime.sh', 'history', str(fake_dataset)],
                                  env=env, capture_output=True, text=True, check=True)
            output = json.loads(proc.stdout)
            self.assertEqual(set(output['env']), {'HOME', 'PATH', 'LANG', 'DOCKER_HOST'})
            self.assertNotEqual(output['env']['HOME'], str(home))
            self.assertEqual(output['env']['DOCKER_HOST'], f'unix://{home}/investment-os-docker/docker.sock')
            self.assertIn(str(backtester), output['args'])
            self.assertIn(str(base / 'lean-results'), output['args'])
            self.assertIn(str(fake_dataset), output['args'])
            self.assertIn('docker-start-stub', proc.stderr)
            self.assertFalse(Path(output['env']['HOME']).exists())
