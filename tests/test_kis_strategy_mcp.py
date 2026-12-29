import unittest

from lab.mcp import kis_strategy_mcp as bridge


class StrategyBoundaryTests(unittest.TestCase):
    def test_vendor_never_receives_a_path_or_an_unbounded_payload(self):
        for item in ('/etc/passwd', 'version-file.kis.yaml', 'version: 1\n' + 'a' * 32768):
            with self.subTest(item=item[:24]):
                self.assertFalse(bridge.check_inline_yaml(item))

    def test_inline_strategy_starts_with_exact_version_key(self):
        self.assertTrue(bridge.check_inline_yaml('version: "1.0"\nstrategy: {}\n'))
        self.assertFalse(bridge.check_inline_yaml('version_file: 1\nstrategy: {}'))
        self.assertFalse(bridge.check_inline_yaml('strategy: {}\nversion: 1'))
