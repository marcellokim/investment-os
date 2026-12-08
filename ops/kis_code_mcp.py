"""Stdio bridge exposing only the four approved KIS Code Assistant catalog tools."""
from __future__ import annotations

from importlib import import_module
from pathlib import Path
import sys

APPROVED_TOOLS = {
    'search_auth_api': ('auth', 'Search official KIS authentication API catalog metadata (offline).'),
    'search_domestic_stock_api': ('domestic_stock', 'Search official KIS domestic stock API catalog metadata (offline).'),
    'search_overseas_stock_api': ('overseas_stock', 'Search official KIS overseas stock API catalog metadata (offline).'),
    'search_etfetn_api': ('etfetn', 'Search official KIS ETF/ETN API catalog metadata (offline).'),
}


def build_server(searcher):
    FastMCP = import_module('mcp.server.fastmcp').FastMCP
    app = FastMCP(
        'kis-code',
        instructions='Offline KIS Open API documentation catalog search only (4 approved categories). No code download, quote, account, or order access.',
    )

    def _register(tool_name: str, category: str, doc: str) -> None:
        def _search(
            query: str | None = None,
            subcategory: str | None = None,
            api_name: str | None = None,
            function_name: str | None = None,
            description: str | None = None,
            response: str | None = None,
        ) -> dict:
            params = {'category': category}
            if subcategory:
                params['subcategory'] = subcategory
            if api_name:
                params['api_name'] = api_name
            if function_name:
                params['function_name'] = function_name
            if description:
                params['description'] = description
            if response:
                params['response'] = response
            return searcher.search(**params)

        _search.__name__ = tool_name
        _search.__doc__ = doc
        app.add_tool(_search, name=tool_name, description=doc)

    for name, (category, doc) in APPROVED_TOOLS.items():
        _register(name, category, doc)
    return app


def load_searcher(vendor: Path):
    vendor = vendor.resolve(strict=True)
    data_csv = (vendor / 'data.csv').resolve(strict=True)
    if vendor not in data_csv.parents:
        raise ValueError('data.csv outside vendor directory')
    sys.path.insert(0, str(vendor))
    api_searcher = import_module('src.utils.api_searcher')
    return api_searcher.APISearcher(str(data_csv))


def main() -> None:
    default_vendor = Path.home() / '.local/share/investment-os/kis-code-assistant-0.1.1'
    vendor = Path(sys.argv[1]) if len(sys.argv) > 1 else default_vendor
    app = build_server(load_searcher(vendor))
    app.run(transport='stdio')


if __name__ == '__main__':
    main()
