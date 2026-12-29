"""Restricted stdio MCP for the local KIS-to-Lean acceptance sample."""
from __future__ import annotations

import asyncio
import fcntl
import hashlib
from importlib import import_module
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import tempfile
import time

if __package__:
    from lab.scenarios.kis_lean_history import PREPARATION_BARS, History, load_dataset
else:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from lab.scenarios.kis_lean_history import PREPARATION_BARS, History, load_dataset

DATASET_ID = re.compile(r'kis-history-[a-z0-9_]{8}')
RUN_ID = re.compile(r'r-[0-9a-f]{32}')
LIVE_SOURCE = 'KIS live REST'
DEFAULT_RUNNER = Path(__file__).resolve().parents[1] / 'scenarios' / 'kis_lean_runtime.sh'
RUN_TIMEOUT_SECONDS = 155
CONTRACT_VERSION = b'kis-lean-history/v2'
MAX_OUTPUT = 65536


def _error(reason: str, **fields) -> dict:
    return {'status': 'error', 'error': reason, **fields}


def _private_dir(path: Path) -> bool:
    try:
        info = path.lstat()
        return (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                and stat.S_IMODE(info.st_mode) == 0o700)
    except OSError:
        return False


def _read_receipt(path: Path) -> dict | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'r', encoding='utf-8') as fh:
        info = os.fstat(fh.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
            raise ValueError('invalid receipt')
        raw = json.loads(fh.read(4097))
    if not isinstance(raw, dict) or raw.get('run_id') != path.stem:
        raise ValueError('invalid receipt')
    if raw.get('status') == 'ok':
        if raw.get('source') != LIVE_SOURCE or not DATASET_ID.fullmatch(raw.get('dataset_id', '')):
            raise ValueError('invalid success receipt')
        return raw
    if raw.get('status') != 'error':
        raise ValueError('invalid failure receipt')
    return _error('local Lean run failed verification', run_id=path.stem)


def _run_id(dataset_id: str, snapshot: History) -> str:
    fingerprint = hashlib.sha256(CONTRACT_VERSION + b'\0' + dataset_id.encode()
                                 + b'\0' + snapshot.fingerprint().encode()).hexdigest()
    return 'r-' + fingerprint[:32]


def _summary(raw: dict, run_id: str, dataset_id: str, snapshot: History) -> dict:
    if raw.get('status') != 'ok' or raw.get('source') != LIVE_SOURCE:
        raise ValueError('runner did not verify the live history sample')
    expected = {'bars': len(snapshot.days), 'consumed_bars': len(snapshot.days) - PREPARATION_BARS,
                'consumed_first': snapshot.days[PREPARATION_BARS], 'consumed_last': snapshot.days[-1],
                'live_orders': 0, 'dataset_sha256': snapshot.fingerprint()}
    if any(type(raw.get(k)) is not type(v) or raw[k] != v for k, v in expected.items()):
        raise ValueError('runner evidence does not match this input snapshot')
    orders = raw.get('simulated_orders')
    if type(orders) is not int or not 0 <= orders <= 1000:
        raise ValueError('invalid simulated order count')
    return {
        'status': 'ok', 'source': LIVE_SOURCE, 'run_id': run_id, 'dataset_id': dataset_id,
        'scope': 'function acceptance only; no broker orders; not a strategy performance claim',
        **expected, 'simulated_orders': orders,
    }


def _bounded_output(proc: subprocess.Popen, timeout: float) -> bytes:
    deadline = time.monotonic() + timeout
    data = bytearray()
    if proc.stdout is None:
        raise ValueError('runner stdout is missing')
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not selector.select(left):
                raise subprocess.TimeoutExpired(proc.args, timeout)
            chunk = os.read(proc.stdout.fileno(), min(8192, MAX_OUTPUT + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > MAX_OUTPUT:
                raise ValueError('runner returned oversized output')
    if proc.wait(timeout=max(0, deadline - time.monotonic())) != 0:
        raise ValueError('runner failed')
    return bytes(data)


def _runtime_directory() -> str:
    uid = os.getuid()
    if uid == 0:
        # unshare -Urn reports uid 0 inside, but the socket lives in the
        # single non-root owning user's runtime directory outside the namespace.
        row = Path('/proc/self/uid_map').read_text(encoding='ascii').split()
        if len(row) != 3 or row[0] != '0' or row[2] != '1' or not row[1].isdigit() or int(row[1]) == 0:
            raise ValueError('expected a single unprivileged namespace user mapping')
        uid = int(row[1])
    return f'/run/user/{uid}'


class ResearchRuns:
    def __init__(self, base: Path, runner: Path = DEFAULT_RUNNER):
        self.base = base
        self.runner = runner
        self.receipts = base / 'lean-mcp-receipts'
        self.history_root = base / 'kis-history'

    def get(self, run_id: str) -> dict:
        if not RUN_ID.fullmatch(run_id):
            return _error('expected an exact research run ID')
        if not _private_dir(self.receipts):
            return _error('research run unavailable')
        try:
            receipt = _read_receipt(self.receipts / (run_id + '.json'))
            if not receipt:
                return _error('research run unavailable')
            if receipt['status'] == 'error':
                return receipt
            dataset_id = receipt['dataset_id']
            snapshot = load_dataset(self.history_root, self.history_root / dataset_id)
            if _run_id(dataset_id, snapshot) != run_id:
                return _error('research run unavailable for this dataset revision')
            return _summary(receipt, run_id, dataset_id, snapshot)
        except (OSError, ValueError, TypeError, RecursionError, KeyError):
            return _error('research run unavailable')

    def run(self, dataset_id: str) -> dict:
        if not DATASET_ID.fullmatch(dataset_id):
            return _error('expected an exact KIS history dataset ID')
        dataset = self.history_root / dataset_id
        if not _private_dir(self.history_root) or not _private_dir(dataset):
            return _error('private history sample not available; no remote fallback')
        try:
            self.receipts.mkdir(mode=0o700, exist_ok=True)
            if not _private_dir(self.receipts):
                return _error('private research storage not available')
            snapshot = load_dataset(self.history_root, dataset)
            run_id = _run_id(dataset_id, snapshot)
            receipt = self.receipts / (run_id + '.json')
            fd = os.open(self.receipts / '.run.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            with os.fdopen(fd, 'rb') as handle:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
                    return _error('invalid research lock')
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return {'status': 'busy', 'run_id': run_id, 'reason': 'one local research run at a time'}
                cached = _read_receipt(receipt)
                if cached and cached['status'] == 'ok':
                    return _summary(cached, run_id, dataset_id, snapshot)
                result = self._execute(dataset, run_id, dataset_id, snapshot)
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.receipts,
                                                 prefix='.receipt-', delete=False) as stage:
                    stage_path = Path(stage.name)
                    try:
                        json.dump(result, stage)
                        stage.flush()
                        os.fsync(stage.fileno())
                        stage_path.replace(receipt)
                    finally:
                        stage_path.unlink(missing_ok=True)
                return result
        except (OSError, ValueError, TypeError, RecursionError, KeyError):
            return _error('local research store failed validation')

    def _execute(self, dataset: Path, run_id: str, dataset_id: str, snapshot: History) -> dict:
        try:
            env = {'HOME': str(Path.home()), 'XDG_RUNTIME_DIR': _runtime_directory(),
                   'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LANG': 'C.UTF-8'}
            with subprocess.Popen(['/bin/bash', str(self.runner), 'history', str(dataset)],
                                  cwd='/', env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, start_new_session=True) as proc:
                try:
                    output = _bounded_output(proc, RUN_TIMEOUT_SECONDS)
                finally:
                    if proc.poll() is None:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
            raw = json.loads(output)
            if not isinstance(raw, dict):
                raise ValueError('invalid runner response')
            return _summary(raw, run_id, dataset_id, snapshot)
        except (OSError, ValueError, subprocess.TimeoutExpired, RecursionError):
            return _error('local Lean run failed verification', run_id=run_id)


def main() -> None:
    os.umask(0o077)
    runs = ResearchRuns(Path.home() / '.local/share/investment-os')
    mcp = import_module('mcp.server.fastmcp').FastMCP('kis-research')

    @mcp.tool()
    async def run_history_sample(dataset_id: str) -> dict:
        """Run the fixed offline Lean acceptance sample using a local verified KIS dataset ID."""
        return await asyncio.to_thread(runs.run, dataset_id)

    @mcp.tool()
    def get_research_run(run_id: str) -> dict:
        """Read the sanitized result of a recorded local acceptance run. Does not run Lean."""
        return runs.get(run_id)

    mcp.run(transport='stdio')


if __name__ == '__main__':
    main()
