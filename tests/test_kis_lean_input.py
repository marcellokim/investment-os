from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lab.scenarios.kis_lean_input import validated_dates


BAR = '20250102,100,105,99,102,1000\n'


class InputTest(unittest.TestCase):
    def test_rejects_wrong_dates_even_with_same_count(self):
        with TemporaryDirectory() as tmp:
            stock, index = (Path(tmp) / name for name in ('stock.csv', 'index.csv'))
            stock.write_text(BAR)
            index.write_text(BAR.replace('20250102', '20250103'))
            with self.assertRaisesRegex(ValueError, 'alignment'):
                validated_dates(stock, index)
            index.write_text(BAR)
            self.assertEqual(validated_dates(stock, index), ['20250102'])

    def test_rejects_invalid_daily_rows(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'daily.csv'
            for text in (BAR.replace('105', 'NaN'), BAR * 2, '', BAR[:-6],
                         BAR.replace('20250102', '2025012'), BAR.replace('20250102', '20250104'),
                         BAR.replace('20250102', '20250230'), BAR.replace('105', '101'),
                         BAR.replace('1000', '-1'), BAR.rstrip() + ',extra\n'):
                with self.subTest(text=text):
                    path.write_text(text)
                    with self.assertRaises(ValueError):
                        validated_dates(path, path)

    def test_rejects_symlink_and_oversized_file(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / 'daily.csv'
            link = Path(tmp) / 'link.csv'
            target.write_text(BAR)
            link.symlink_to(target)
            with self.assertRaisesRegex(ValueError, 'daily file'):
                validated_dates(link, target)
            target.write_bytes(b'x' * 32769)
            with self.assertRaisesRegex(ValueError, 'daily file'):
                validated_dates(target, target)

    def test_rejects_non_lean_record_separator(self):
        stock = BAR.rstrip() + '\v' + BAR.replace('20250102', '20250103')
        with self.assertRaises(ValueError):
            validated_dates(stock.encode('ascii'), stock.encode('ascii'))
