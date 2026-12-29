"""Stdio bridge to four offline tools from the pinned KIS Backtester."""
import os
from pathlib import Path
import re
import sys

MAX_YAML = 32768
VERSION_LINE = re.compile(r'\Aversion:[ \t]*[^\r\n]+\r?\n')


def check_inline_yaml(text):
    # The vendor loader accepts paths too. Only pass inline documents to it.
    return len(text) <= MAX_YAML and bool(VERSION_LINE.match(text.lstrip()))


def main():
    vendor, work_dir = (Path(value).resolve(strict=True) for value in sys.argv[1:3])
    os.chdir(work_dir)
    import yaml
    from mcp.server.fastmcp import FastMCP

    sys.path.insert(0, str(vendor))
    from kis_mcp.tools import strategy

    app = FastMCP('kis-strategy', instructions='Offline official KIS presets, indicators and draft YAML validation. No execution.')
    app.add_tool(strategy.list_presets)
    app.add_tool(strategy.list_indicators)

    @app.tool()
    def get_preset_yaml(strategy_id: str) -> dict:
        """Return the official YAML for a named KIS preset with vendor defaults."""
        if not re.fullmatch(r'[a-z0-9_]{1,64}', strategy_id):
            return {'success': False, 'error': 'Expected a KIS preset ID.'}
        return strategy.get_preset_yaml(strategy_id)

    @app.tool()
    def validate_yaml(yaml_content: str) -> dict:
        """Validate inline KIS strategy YAML (not a filename); no backtest or order."""
        if not check_inline_yaml(yaml_content):
            return {'success': False, 'error': 'Expected inline YAML beginning with version: (up to 32768 characters).'}
        document = yaml_content.lstrip()
        depth = 0
        try:
            for token in yaml.scan(document):
                if isinstance(token, (yaml.AliasToken, yaml.AnchorToken, yaml.TagToken)):
                    return {'success': False, 'error': 'YAML aliases, anchors and custom tags are not accepted.'}
                if isinstance(token, (yaml.BlockMappingStartToken, yaml.BlockSequenceStartToken,
                                      yaml.FlowMappingStartToken, yaml.FlowSequenceStartToken)):
                    depth += 1
                    if depth > 32:
                        return {'success': False, 'error': 'YAML nesting limit exceeded.'}
                elif isinstance(token, (yaml.BlockEndToken, yaml.FlowMappingEndToken, yaml.FlowSequenceEndToken)):
                    depth -= 1
        except yaml.YAMLError:
            return {'success': False, 'error': 'Invalid YAML syntax.'}
        return strategy.validate_yaml(document)

    app.run(transport='stdio')


if __name__ == '__main__':
    main()
