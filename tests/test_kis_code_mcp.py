import asyncio
import unittest

from lab.mcp import kis_code_mcp as bridge

EXPECTED_TOOLS = {
    'search_auth_api',
    'search_domestic_stock_api',
    'search_overseas_stock_api',
    'search_etfetn_api',
}


class FakeSearcher:
    def __init__(self):
        self.calls = []

    def search(self, **kwargs):
        self.calls.append(kwargs)
        return {'status': 'success', 'total_count': 1, 'results': [kwargs]}


class KisCodeBoundaryTests(unittest.TestCase):
    def test_exposes_only_four_approved_catalog_tools_and_no_prompts_or_resources(self):
        searcher = FakeSearcher()
        server = bridge.build_server(searcher)
        tools = asyncio.run(server.list_tools())
        names = {tool.name for tool in tools}
        self.assertEqual(names, EXPECTED_TOOLS)
        self.assertNotIn('read_source_code', names)
        self.assertEqual(asyncio.run(server.list_prompts()), [])
        self.assertEqual(asyncio.run(server.list_resources()), [])

    def test_each_tool_forwards_exact_category_without_extra_empty_fields(self):
        searcher = FakeSearcher()
        server = bridge.build_server(searcher)
        asyncio.run(server.call_tool('search_etfetn_api', {'query': '현재가', 'api_name': 'ETF'}))
        asyncio.run(server.call_tool('search_auth_api', {'subcategory': 'OAuth'}))
        self.assertEqual(
            searcher.calls,
            [
                {'category': 'etfetn', 'api_name': 'ETF'},
                {'category': 'auth', 'subcategory': 'OAuth'},
            ],
        )
