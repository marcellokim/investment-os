from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import unittest
from unittest.mock import patch

from runtime.hermes.mnf_mcp import draft_mnf_screen, read_mnf_screen_draft, scenario_seed
from test_kis_lean_history import dataset, DAYS, private_file


class ScreenTest(unittest.TestCase):
    def test_writes_deterministic_draft_and_checks_relative_strength(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            history = root / 'history'
            history.mkdir(mode=0o700)
            p, _ = dataset(history)
            stock = p / '005930.csv'
            rows = [f'{day},100,100,100,100,10\n' for day in DAYS]
            rows[21] = f'{DAYS[21]},100,120,100,120,20\n'
            rows[22] = f'{DAYS[22]},100,800,100,800,10000\n'
            private_file(stock, ''.join(rows))
            output = root / 'drafts'
            through = date.fromisoformat(DAYS[21]).isoformat()
            result = draft_mnf_screen(history, output, [p.name], through)
            self.assertEqual(result['status'], 'draft_saved')
            self.assertEqual(result, draft_mnf_screen(history, output, [p.name], through))
            self.assertFalse(result['order_authorized'])
            self.assertEqual(result['market_gate'], 'incomplete')
            row = result['candidates'][0]
            self.assertEqual(row['disposition'], 'scenario_draft_candidate')
            self.assertEqual(row['relative_return_pp'], '20.0000')
            self.assertEqual(row['relative_volume'], '2.0000')
            self.assertEqual(row['close'], '120')
            saved, = output.glob('*.json')
            self.assertEqual(saved.name, result['draft_id'] + '.json')
            self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(saved.read_bytes()), result)
            self.assertEqual(read_mnf_screen_draft(output, result['draft_id']), result)
            seed = scenario_seed(output, result['draft_id'], '005930')
            self.assertEqual(seed['screen_draft_id'], result['draft_id'])
            self.assertEqual(seed['candidate'], row)
            self.assertEqual(seed['market_gate'], 'incomplete')
            self.assertFalse(seed['order_authorized'])
            self.assertTrue(all(value is None for value in seed['plan'].values()))
            self.assertEqual(scenario_seed(output, result['draft_id'], '000270')['status'],
                             'candidate_not_eligible')
            self.assertEqual(read_mnf_screen_draft(output, '../x')['status'], 'invalid_request')
            self.assertNotIn(tmp, saved.read_text())
            # Existing evidence is never overwritten, even if it was corrupted.
            private_file(saved, '{}')
            self.assertEqual(draft_mnf_screen(history, output, [p.name], through)['status'], 'unavailable')
            self.assertEqual(read_mnf_screen_draft(output, result['draft_id'])['status'], 'unavailable')
            self.assertEqual(saved.read_text(), '{}')

    def test_invalid_input_unknown_session_or_insufficient_warmup_does_not_write(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, _ = dataset(root)
            output = root / 'drafts'
            for ids, day in [([], '2025-03-31'), (['../x'], '2025-03-31'),
                             ([p.name, p.name], '2025-03-31'), ([p.name], '20250331'),
                             ([p.name], '2025-03-30'), ([p.name], '2025-01-02')]:
                with self.subTest(ids=ids, day=day):
                    self.assertNotEqual(draft_mnf_screen(root, output, ids, day)['status'], 'draft_saved')
            self.assertFalse(output.exists())

    def test_publish_does_not_depend_on_cleanup_after_final_filename_appears(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, _ = dataset(root)
            output = root / 'drafts'
            real_unlink = os.unlink

            def interrupted_unlink(name, **kwargs):
                if str(name).startswith('.draft-') and list(output.glob('*.json')):
                    raise SystemExit('interrupted after publication')
                return real_unlink(name, **kwargs)

            with patch('runtime.hermes.mnf_mcp.os.unlink', side_effect=interrupted_unlink):
                try:
                    draft_mnf_screen(root, output, [p.name], '2025-03-31')
                except SystemExit:
                    pass
            result = draft_mnf_screen(root, output, [p.name], '2025-03-31')
            self.assertEqual(result['status'], 'draft_saved')
            self.assertEqual(read_mnf_screen_draft(output, result['draft_id']), result)

    def test_duplicate_symbol_and_divergent_benchmark_block_group(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, manifest = dataset(root)
            q = root / 'kis-history-second22'
            q.mkdir(mode=0o700)
            private_file(q / 'manifest.json', json.dumps(manifest | {'dataset': str(q)}))
            for name in ('005930.csv', 'kospi.csv'):
                private_file(q / name, (p / name).read_text())
            output = root / 'drafts'
            ids = [p.name, q.name]
            self.assertEqual(draft_mnf_screen(root, output, ids, '2025-03-31')['status'], 'duplicate_symbol')
            private_file(q / 'manifest.json', json.dumps(manifest | {'dataset': str(q), 'symbol': '000660'}))
            (q / '005930.csv').rename(q / '000660.csv')
            private_file(q / 'kospi.csv', (p / 'kospi.csv').read_text().replace(',200', ',201'))
            self.assertEqual(draft_mnf_screen(root, output, ids, '2025-03-31')['status'], 'benchmark_conflict')
            self.assertFalse(output.exists())

    def test_shared_date_gap_is_not_reported_as_complete_calendar_coverage(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, manifest = dataset(root)
            for name in ('005930.csv', 'kospi.csv'):
                target = p / name
                rows = target.read_text().splitlines(keepends=True)
                del rows[-2]
                private_file(target, ''.join(rows))
            private_file(p / 'manifest.json', json.dumps(manifest | {'bars': len(DAYS) - 1}))
            result = draft_mnf_screen(root, root / 'drafts', [p.name], '2025-03-31')
            self.assertEqual(result['status'], 'draft_saved')
            self.assertEqual(result.get('lookback_observations'), 20)
            self.assertEqual(result['window_start'], date.fromisoformat(DAYS[-22]).isoformat())
            self.assertEqual(result['calendar_coverage'], 'unverified_shared_gaps_possible')
            self.assertNotIn('lookback_sessions', result)

    def test_zero_latest_volume_is_not_a_valid_candidate(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, _ = dataset(root)
            result = draft_mnf_screen(root, root / 'drafts', [p.name], '2025-03-31')
            self.assertEqual(result['candidates'][0]['disposition'], 'insufficient_data')
            self.assertIsNone(result['candidates'][0]['relative_volume'])

    def test_candidates_can_all_be_filtered_out(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, _ = dataset(root)
            rows = [f'{day},100,100,100,100,10\n' for day in DAYS]
            rows[-1] = f'{DAYS[-1]},100,100,80,80,100\n'
            private_file(p / '005930.csv', ''.join(rows))
            result = draft_mnf_screen(root, root / 'drafts', [p.name], '2025-03-31')
            self.assertEqual(result['status'], 'draft_saved')
            self.assertEqual(result['candidates'][0]['disposition'], 'screened_out')

    def test_rejects_symlink_output_directory(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p, _ = dataset(root)
            other = root / 'other'
            other.mkdir(mode=0o700)
            output = root / 'drafts'
            output.symlink_to(other, target_is_directory=True)
            self.assertEqual(draft_mnf_screen(root, output, [p.name], '2025-03-31')['status'], 'unavailable')
            self.assertEqual(list(other.iterdir()), [])
