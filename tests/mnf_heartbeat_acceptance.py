"""Exercise the installed Hermes HeartbeatManager with a real read-only MCP.

This is an isolated driver test, not a Telegram heartbeat or a running job.
Pass an existing locally verified Lean run ID. Never starts a market read.
"""
import argparse
import asyncio
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from mcp import ClientSession
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runtime.hermes.mnf_mcp import followup

HARNESS = runpy.run_path(str(ROOT / 'tests/kis_history_stdio_acceptance.py'))


async def acceptance(run_id: str) -> None:
    sys.path.append(str(Path.home() / '.hermes/hermes-agent'))
    import hermes_cli.heartbeat as native

    with TemporaryDirectory(prefix='mnf-heartbeat-fixture-') as tmp:
        state = Path(tmp) / 'state.json'

        def load(_):
            if not state.is_file():
                return None
            s = native.HeartbeatState.from_json(state.read_text())
            return s if s.status != 'cleared' else None

        def save(_, s):
            state.write_text(s.to_json())

        with patch.object(native, 'load_heartbeat', load), patch.object(native, 'save_heartbeat', save):
            mgr = native.HeartbeatManager('investment-os-rehearsal')
            s = mgr.set(f'Read get_research_run for {run_id}', native.MIN_INTERVAL_SECONDS)
            fire_at = s.created_at + s.interval_seconds
            assert mgr.due_prompt(fire_at - 1) is None
            assert mgr.due_prompt(fire_at) and mgr.abandon_fire()  # a turn was preempted before start
            assert mgr.due_prompt(fire_at) and mgr.due_prompt(fire_at) is None
            async with stdio_client(HARNESS['server']('kis_research_mcp.py')) as (rd, wr), ClientSession(rd, wr) as mcp:
                await mcp.initialize()
                result = await HARNESS['tool'](mcp, 'get_research_run', {'run_id': run_id})
            assert result.get('status') == 'ok' and result.get('run_id') == run_id
            assert followup('running', 'running') == 'silent'
            assert followup('running', 'completed') == 'notify_and_stop'
            assert mgr.clear()
            assert native.HeartbeatManager('investment-os-rehearsal').due_prompt(fire_at + 120) is None
            print(json.dumps({'status': 'ok', 'scope': 'isolated native heartbeat driver + stdio; not Telegram',
                              'run_id': run_id, 'call_count': 1, 'duplicate_suppressed': True,
                              'preempted_tick_reclaimed': True, 'stop_verified': True}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id')
    args = parser.parse_args()
    asyncio.run(asyncio.wait_for(acceptance(args.run_id), 25))
