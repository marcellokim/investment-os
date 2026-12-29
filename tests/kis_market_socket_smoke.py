"""Black-box local smoke: systemd fd activation + configured MCP tool contract.

Uses a fixture credential and a network namespace with no external connectivity.
Does not install, change or inspect production credentials or service state.
"""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from importlib import import_module

sdk = import_module('mcp')
stdio_client = import_module('mcp.client.stdio').stdio_client


async def check_mcp(bridge, address, home):
    launch = (
        'from pathlib import Path; import runpy,sys; '
        'sys.path.insert(0,str(Path(sys.argv[1]).parent)); '
        'from runtime.broker import kis_market_service; kis_market_service.ADDRESS=sys.argv[2]; '
        'runpy.run_path(sys.argv[1],run_name="__main__")'
    )
    options = sdk.StdioServerParameters(command=sys.executable,
                                        args=['-I','-B','-c',launch,str(bridge),address],
                                        env={'HOME': str(home)})
    async with stdio_client(options) as (rd, wr), sdk.ClientSession(rd, wr) as client:
        await client.initialize()
        names = sorted(t.name for t in (await client.list_tools()).tools)
        assert names == ['market_status', 'read_krx_quote', 'save_krx_history_sample'], names
        reply = await client.call_tool('market_status', {})
        data = reply.structuredContent or json.loads(reply.content[0].text)
        assert not reply.isError and data == {'status':'ok','mode':'market-read-only'}, data
        reply = await client.call_tool('read_krx_quote', {'symbol':'005930/../'})
        data = reply.structuredContent or json.loads(reply.content[0].text)
        assert data['status'] == 'error' and 'six-digit' in data['error'], data
        print('systemd socket activation → service → MCP: health OK; invalid symbol rejected; tools:', ', '.join(names))


def main():
    ops = Path(__file__).resolve().parents[1] / 'ops'
    with tempfile.TemporaryDirectory(prefix='kis-socket-', dir=os.environ['TMPDIR']) as directory:
        home = Path(directory)
        credential = home / 'kis-market.json'
        credential.write_text(json.dumps({'appkey':'fixture-key','appsecret':'fixture-secret'}))
        credential.chmod(0o600)
        address = str(home / 'local.sock')
        command = ['/usr/bin/systemd-socket-activate', '-l', address,
                   '-E', f'KIS_OPERATOR_UID={os.getuid()}', '-E', f'CREDENTIALS_DIRECTORY={home}',
                   '-E', f'STATE_DIRECTORY={home}', '/usr/bin/python3.12', '-I', '-B',
                   str(ops / 'kis_market_service.py'), 'serve']
        with subprocess.Popen(command, env={'PATH':'/usr/bin:/bin'}, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE) as child:
            try:
                for _ in range(50):
                    if Path(address).is_socket():
                        break
                    time.sleep(.05)
                asyncio.run(asyncio.wait_for(check_mcp(Path(__file__).resolve().parents[1]/'runtime/hermes/kis_market_mcp.py', address, home), 15))
                with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
                    conn.settimeout(2)
                    conn.connect(address)
                    conn.sendall(b'{"op":"order","symbol":"005930"}\n')
                    result=json.loads(conn.makefile('rb').readline())
                    assert result['status']=='error' and 'only quote or history' in result['error'],result
                assert not (home/'last-token-attempt').exists(), 'non-market calls contacted authentication'
                print('Direct socket rejected order; no token request recorded')
            finally:
                child.terminate()
                _, err = child.communicate(timeout=5)
                if child.returncode not in (0,-15):
                    print(err.decode(errors='replace'),file=sys.stderr)
                    raise RuntimeError('socket activation child failed')


if __name__ == '__main__':
    main()
