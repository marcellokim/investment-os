"""Exercise the exact isolated stdio tools, optionally with owner-approved KIS reads.

Use the dedicated KIS MCP Python. The default path neither contacts KIS nor runs Lean.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json

from pathlib import Path
import re
import stat
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
DATASET_ID = re.compile(r'kis-history-[a-z0-9_]{8}')


def server(module: str) -> StdioServerParameters:
    for rel_dir in ('lab/mcp', 'runtime/hermes', 'runtime/broker'):
        candidate = ROOT / rel_dir / module
        if candidate.is_file():
            path = candidate
            break
    else:
        raise FileNotFoundError(f'MCP module not found: {module}')
    return StdioServerParameters(command='/usr/bin/unshare',
                                 args=['-Urn', '/usr/bin/env', '-i', f'HOME={Path.home()}',
                                       'LANG=C.UTF-8', 'PATH=/usr/bin:/bin',
                                       sys.executable, '-I', '-B', str(path)], cwd='/')


async def tool(session: ClientSession, name: str, args: dict) -> dict:
    reply = await session.call_tool(name, args)
    wire = reply.model_dump(by_alias=True)
    if wire.get('isError'):
        raise RuntimeError(f'{name}: MCP returned an error envelope')
    content = wire.get('structuredContent') or json.loads(wire['content'][0]['text'])
    if not isinstance(content, dict):
        raise RuntimeError(f'{name}: invalid response')
    return content


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise RuntimeError(reason)


def verify_dataset(raw: dict) -> dict:
    dataset_id = raw.get('dataset_id', '')
    require(bool(DATASET_ID.fullmatch(dataset_id)), 'invalid dataset identifier')
    require(not {'dataset', 'stock_csv', 'kospi_csv'}.intersection(raw), 'market result exposed local detail')
    p = Path.home() / '.local/share/investment-os/kis-history' / dataset_id
    require(p.is_dir() and not p.is_symlink() and stat.S_IMODE(p.stat().st_mode) == 0o700,
            'not a private dataset directory')
    manifest = json.loads((p / 'manifest.json').read_text())
    require(manifest == {**{key: val for key, val in raw.items() if key != 'dataset_id'}, 'dataset': str(p)},
            'manifest differs from the public result')
    require(raw.get('source') == 'KIS live REST' and raw.get('symbol') == '005930',
            'wrong dataset source or asset')
    dates = []
    for name in ('005930.csv', 'kospi.csv'):
        q = p / name
        require(q.is_file() and not q.is_symlink() and stat.S_IMODE(q.stat().st_mode) == 0o600,
                'daily file is not private')
        with q.open(newline='') as fh:
            rows = list(csv.reader(fh, strict=True))
        require(all(len(row) == 6 for row in rows) and len(rows) >= 40 and len(rows) == raw.get('bars'),
                'missing or malformed daily rows')
        days = [row[0] for row in rows]
        require(sorted(set(days)) == days and '20250102' <= days[0] <= '20250109'
                and '20250324' <= days[-1] <= '20250331', 'unexpected date coverage')
        dates.append(days)
    require(dates[0] == dates[1], 'stock and benchmark trading dates differ')
    return {'dataset_id': dataset_id, 'bars': len(dates[0]), 'first': dates[0][0], 'last': dates[0][-1]}


async def acceptance(mode: str) -> None:
    market_cfg = server('kis_market_mcp.py')
    research_cfg = server('kis_research_mcp.py')
    summary = None
    async with stdio_client(market_cfg) as (rd, wr), ClientSession(rd, wr) as market:
        await market.initialize()
        tools = {t.name for t in (await market.list_tools()).tools}
        require(tools == {'market_status', 'read_krx_quote', 'save_krx_history_sample'}, 'unexpected market tools')
        health = await tool(market, 'market_status', {})
        require(health.get('status') == 'ok' and health.get('mode') == 'market-read-only', 'market service health failed')
        if mode != 'offline':
            raw = await tool(market, 'save_krx_history_sample', {'symbol': '005930'})
            if raw.get('status') != 'ok':
                raise RuntimeError(f"history failed: {raw.get('error', 'no verified history')}")
            summary = verify_dataset(raw)
            print(json.dumps({'stage': 'live_history', **summary}), flush=True)
            if mode == 'history':
                return
    async with stdio_client(research_cfg) as (rd, wr), ClientSession(rd, wr) as research:
        await research.initialize()
        tools = {t.name for t in (await research.list_tools()).tools}
        require(tools == {'get_research_run', 'run_history_sample'}, 'unexpected research tools')
        missing = await tool(research, 'get_research_run', {'run_id': 'r-' + '0' * 32})
        require(missing.get('status') == 'error', 'nonexistent result must fail closed')
        if mode == 'offline':
            rejected = await tool(research, 'run_history_sample', {'dataset_id': '../outside'})
            require(rejected.get('status') == 'error', 'paths must not be accepted')
            print(json.dumps({'stage': 'offline_stdio', 'market_tools': 3, 'research_tools': 2,
                              'market_health': health['mode'], 'path_rejected': True}))
        else:
            if summary is None:
                raise RuntimeError('no verified KIS dataset to run')
            result = await tool(research, 'run_history_sample', {'dataset_id': summary['dataset_id']})
            require(result.get('status') == 'ok' and result.get('source') == 'KIS live REST',
                    'Lean via research MCP did not pass')
            same = await tool(research, 'get_research_run', {'run_id': result['run_id']})
            require(same == result, 'research receipt differs from first result')
            print(json.dumps({'stage': 'live_history_to_offline_lean_stdio', **result}), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['offline', 'history', 'full'], default='offline')
    args = parser.parse_args()
    asyncio.run(asyncio.wait_for(acceptance(args.mode), timeout=250))
