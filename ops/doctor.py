"""Read-only local acceptance probe; no account keys, order adapter, or scheduler."""

import asyncio
import http.client
import json
import os
import subprocess
import tempfile
from pathlib import Path

KIS_TOOLS = {'search_etfetn_api', 'search_domestic_stock_api',
             'search_overseas_stock_api', 'search_auth_api'}
TV_TOOLS = {'search_symbols', 'get_ohlcv', 'get_symbol_data',
            'get_symbol_data_batch', 'get_technicals_rating'}
TV_URL = 'https://mcp.tradingview.com/mcp'


def _map(value):
    return value if isinstance(value, dict) else {}


def _allowed(server, expected):
    tools = _map(server.get('tools'))
    names = tools.get('include')
    return (isinstance(names, list) and all(isinstance(n, str) for n in names)
            and set(names) == expected
            and tools.get('resources') is False and tools.get('prompts') is False
            and _map(server.get('sampling')).get('enabled') is False)


def _private_web(web):
    return web.get('host', '127.0.0.1') == '127.0.0.1' and not web.get('public_url')


def inspect_state(config, runtime, service_state, service_pid, web_status, kis_ok, *, runtime_fresh=True):
    gateway_ok = (runtime_fresh and service_state == 'active' and service_pid > 0
                  and runtime.get('pid') == service_pid and runtime.get('gateway_state') == 'running')
    telegram = _map(_map(runtime.get('platforms')).get('telegram')).get('state')
    web = _map(config.get('webapp'))
    servers = _map(config.get('mcp_servers'))
    kis, tv = (_map(servers.get(key)) for key in ('kis-code', 'tradingview'))
    return {
        'gateway': 'ready' if gateway_ok else 'failed',
        'telegram': 'connected' if gateway_ok and telegram == 'connected' else 'unverified',
        'webapp': ('unsafe_config' if not _private_web(web) else
                   web_status if web.get('enabled') is True else 'disabled'),
        'kis_docs': ('unsafe_config' if not kis.get('enabled') or kis.get('url') or not _allowed(kis, KIS_TOOLS) else
                     'verified' if kis_ok else 'failed'),
        'tradingview': ('unsafe_config' if tv.get('url') != TV_URL or tv.get('auth') != 'oauth'
                        or not _allowed(tv, TV_TOOLS) else
                        'enabled_unverified' if tv.get('enabled') else 'awaiting_oauth'),
        'orders': 'not_implemented',
    }


def _command(*args):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=22, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ''
    return p.stdout if p.returncode == 0 else ''


def _web_probe(web):
    if not _private_web(web) or web.get('enabled') is not True:
        return 'not_probed'
    port = web.get('port', 9120)
    if type(port) is not int or not 1 <= port <= 65535:
        return 'failed'
    client = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
    try:
        def response(path):
            client.request('GET', path)
            reply = client.getresponse()
            status = reply.status
            client.close()
            return status

        if response('/') != 200:
            return 'failed'
        status = response('/api/sessions')
        return 'http_ready' if status in {401, 403} else 'auth_missing' if status == 200 else 'failed'
    except ConnectionRefusedError:
        return 'pending'
    except (OSError, http.client.HTTPException):
        return 'failed'
    finally:
        client.close()


def _test_kis(kis):
    # Only start the reviewed, pinned, documentation-only CLI. Never start a replacement from config.
    package = Path.home() / '.local/share/investment-os/kis-code-assistant-0.1.1'
    if (not kis.get('enabled') or kis.get('url') or not _allowed(kis, KIS_TOOLS)
            or kis.get('command') != str(package / '.venv/bin/python')
            or kis.get('args') != [str(package / 'server.py'), '--stdio'] or kis.get('env')):
        return False
    return asyncio.run(_probe_kis(kis['command'], kis['args']))


async def _probe_kis(command, args):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    try:
        async with asyncio.timeout(15):
            with tempfile.TemporaryDirectory(prefix='invos-kis-check-') as isolated, open(os.devnull, 'w') as sink:
                params = StdioServerParameters(command=command, args=args, cwd=isolated,
                                               env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
                                                    'HOME': isolated, 'PYTHON_DOTENV_DISABLED': '1',
                                                    'PYTHONDONTWRITEBYTECODE': '1'})
                async with stdio_client(params, errlog=sink) as (read, write):
                    async with ClientSession(read, write) as session:
                        info = await session.initialize()
                        tools = await session.list_tools()
                        return (info.server_info.name == 'kis-code-assistant-mcp'
                                and KIS_TOOLS <= {t.name for t in tools.tools})
    except (OSError, TimeoutError, ExceptionGroup):
        return False


def main():
    # Avoid the config loader's migrations and last-known-good writes.
    from gateway.status import (read_runtime_status, runtime_status_heartbeat_age_s,
                                runtime_status_pid_is_live)
    from hermes_constants import get_hermes_home
    from ruamel.yaml import YAML, YAMLError

    try:
        config = _map(YAML(typ='safe').load((get_hermes_home() / 'config.yaml').read_text()))
    except (OSError, ValueError, YAMLError):
        config = {}
    runtime = read_runtime_status() or {}
    age = runtime_status_heartbeat_age_s(runtime)
    fresh = age is not None and 0 <= age <= 180 and runtime_status_pid_is_live(runtime)
    data = _command('systemctl', '--user', 'show', 'hermes-gateway.service', '-p', 'MainPID', '-p', 'ActiveState')
    service = dict(line.split('=', 1) for line in data.splitlines() if '=' in line)
    try:
        pid = int(service.get('MainPID', '0'))
    except ValueError:
        pid = 0
    report = inspect_state(config, runtime, service.get('ActiveState'), pid,
                           _web_probe(_map(config.get('webapp'))),
                           _test_kis(_map(_map(config.get('mcp_servers')).get('kis-code'))),
                           runtime_fresh=fresh)
    print(json.dumps(report, indent=2))
    accepted = {'gateway': {'ready'}, 'telegram': {'connected'}, 'kis_docs': {'verified'},
                'webapp': {'http_ready', 'pending', 'disabled'},
                'tradingview': {'awaiting_oauth', 'enabled_unverified'},
                'orders': {'not_implemented'}}
    return int(any(value not in accepted[name] for name, value in report.items()))


if __name__ == '__main__':
    raise SystemExit(main())
