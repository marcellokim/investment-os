"""Run the fixed, local KRX daily sample with the installed offline Lean engine."""

import argparse
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from importlib import import_module
import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo

if __package__:
    from .kis_lean_input import MAX_DAILY_BYTES, validated_dates
else:
    # Python -I does not add this script's directory to sys.path.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from kis_lean_input import MAX_DAILY_BYTES, validated_dates

IMAGE = 'quantconnect/lean@sha256:c9390a95823029135910fe6fc94d2c7f4eb23c1d732c22f4f02d71bf17eb7f54'
# Reviewed installed executor: --pull=never --network=none, dropped caps,
# no-new-privileges, readonly inputs, local provider, live-mode=False.
EXECUTOR_SHA256 = '1955bf2014d0917da807ff18d386f44305a1718e7782cd19b45c24dd7329593d'
SYMBOL, BENCHMARK = '005930', 'KOSPI'
START, END = date(2025, 1, 2), date(2025, 3, 31)
LIVE, FIXTURE = 'KIS live REST', 'synthetic fixture'
STRATEGY = 'sma_crossover'
CAPITAL, COMMISSION, TAX, SLIPPAGE = 10_000_000, 0.00015, 0.002, 0.0
PREPARATION_BARS, MIN_EVALUATION_BARS = 20, 20
# Lean truncates runtime statistic values beyond 200 characters. Each chunk
# holds up to 22 YYYYMMDD dates (197 characters including commas).
RUNTIME_DATES_PER_CHUNK = 22
DATASET_NAME = re.compile(r'kis-history-[a-z0-9_]{8}')
STOCK_CSV, INDEX_CSV = f'{SYMBOL}.csv', 'kospi.csv'
MANIFEST_FIELDS = {'status', 'source', 'symbol', 'from', 'to', 'stock_price_type',
                   'bars', 'fetched_at_utc', 'dataset'}
VENUE_METADATA = ('market-hours/market-hours-database.json',
                  'symbol-properties/symbol-properties-database.csv')


class HistoryError(ValueError):
    """A sanitized error safe to emit on stderr."""


@dataclass(frozen=True)
class History:
    source: str
    fetched_at_utc: str
    days: list[str]
    files: dict[str, bytes]
    symbol: str = SYMBOL

    def fingerprint(self) -> str:
        parts = [self.source, self.fetched_at_utc,
                 *(sha256(self.files[name]).hexdigest() for name in (f'{self.symbol}.csv', INDEX_CSV))]
        return sha256('\0'.join(parts).encode()).hexdigest()


def _open_private(path, kind, mode, *, parent=None):
    directory = kind == stat.S_ISDIR
    flags = os.O_RDONLY | os.O_NOFOLLOW | (os.O_DIRECTORY if directory else os.O_NONBLOCK)
    fd = os.open(path, flags, dir_fd=parent)
    try:
        info = os.fstat(fd)
        actual = stat.S_IMODE(info.st_mode)
        private = actual & 0o7077 == 0 if mode is None else actual == mode
        if not (kind(info.st_mode) and info.st_uid == os.getuid() and private
                and (directory or info.st_nlink == 1)):
            raise HistoryError('not an owner-private regular input')
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_private(parent, name, limit):
    fd = _open_private(name, stat.S_ISREG, 0o600, parent=parent)
    with os.fdopen(fd, 'rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise HistoryError('input file is too large')
    return data


def _reject_duplicate_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise HistoryError('duplicate JSON field')
    return obj


def load_dataset(root: Path, dataset: Path, *, fixture=False, fixed_symbol=True) -> History:
    """Snapshot a market MCP dataset; Lean callers retain the fixed sample symbol."""
    if (not root.is_absolute() or not dataset.is_absolute() or dataset.parent != root
            or not DATASET_NAME.fullmatch(dataset.name) or root.resolve() != root):
        raise HistoryError('invalid dataset path')
    source = FIXTURE if fixture else LIVE
    try:
        root_fd = _open_private(root, stat.S_ISDIR, None)
        try:
            fd = _open_private(dataset.name, stat.S_ISDIR, 0o700, parent=root_fd)
            try:
                raw_manifest = _read_private(fd, 'manifest.json', 4096)
                manifest = json.loads(raw_manifest, object_pairs_hook=_reject_duplicate_keys)
                if not isinstance(manifest, dict) or manifest.get('source') != source:
                    raise HistoryError('invalid dataset source')
                symbol = manifest.get('symbol')
                if (not isinstance(symbol, str) or not re.fullmatch(r'[0-9]{6}', symbol)
                        or (fixed_symbol and symbol != SYMBOL)):
                    raise HistoryError('invalid history symbol')
                stock_file = f'{symbol}.csv'
                files = {name: _read_private(fd, name, MAX_DAILY_BYTES)
                         for name in (stock_file, INDEX_CSV)}
            finally:
                os.close(fd)
        finally:
            os.close(root_fd)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise HistoryError('cannot open private dataset files or parse manifest') from exc

    # The interactive quote probe writes a different manifest.
    if set(manifest) != MANIFEST_FIELDS or any(manifest[key] != value for key, value in {
        'dataset': str(dataset), 'status': 'ok', 'stock_price_type': 'adjusted',
    }.items()):
        raise HistoryError('invalid history manifest')
    fetched = manifest['fetched_at_utc']
    if not isinstance(fetched, str) or not re.fullmatch(
        r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?\+00:00', fetched
    ):
        raise HistoryError('invalid history retrieval timestamp')
    try:
        retrieved = datetime.fromisoformat(fetched).astimezone(ZoneInfo('Asia/Seoul')).date()
        start, end = (date.fromisoformat(manifest[k]) for k in ('from', 'to'))
        if (start.isoformat(), end.isoformat()) != (manifest['from'], manifest['to']):
            raise ValueError('noncanonical history window')
        days = validated_dates(files[stock_file], files[INDEX_CSV])
    except (ValueError, TypeError) as exc:
        raise HistoryError('invalid timestamp or unaligned daily input') from exc
    recent = (start, end) != (START, END)
    if recent and (fixed_symbol or fixture or end - start != timedelta(days=83)
                   or not retrieved - timedelta(days=14) <= end < retrieved):
        raise HistoryError('invalid recent history window')
    if type(manifest['bars']) is not int or manifest['bars'] != len(days):
        raise HistoryError('manifest bar count does not match the CSV files')
    first, last = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    if (len(days) < PREPARATION_BARS + MIN_EVALUATION_BARS
            or not start <= first <= start + timedelta(days=7)
            or not end - timedelta(days=7) <= last <= end
            or (recent and last != end)):
        raise HistoryError('insufficient or out-of-window daily coverage')
    return History(source, fetched, days, files, symbol)


def _instrument(code):
    marker = '    def OnData(self, data):\n'
    ready = '            holdings = self.Portfolio[symbol].Quantity\n'
    if code.count(marker) != 1 or code.count(ready) != 1 or 'def OnEndOfAlgorithm' in code:
        raise HistoryError('vendor generator hook changed')
    code = code.replace(marker, marker + '''        seen = getattr(self, '_research_seen', [set() for _ in range(4)])
        offset = 2 if self.IsWarmingUp else 0
        for n, symbol in enumerate((self.symbols[0], self.kospi_symbol)):
            if symbol is not None and data.ContainsKey(symbol):
                item = data[symbol]
                if not item.IsFillForward:
                    seen[offset + n].add(self._research_day(item.Time))
        self._research_seen = seen
''', 1)
    code = code.replace(ready, '''            if not bar.IsFillForward and not getattr(self, '_research_ready_day', ''):
                self._research_ready_day = self._research_day(bar.Time)
''' + ready, 1)
    code += '''

    def _research_day(self, time):
        return time.ToString('yyyyMMdd') if hasattr(time, 'ToString') else time.strftime('%Y%m%d')

    def OnEndOfAlgorithm(self):
        seen = getattr(self, '_research_seen', [set() for _ in range(4)])
        for key, days in zip(('ResearchStockDays', 'ResearchIndexDays'), seen[:2]):
            dates = sorted(days)
            self.SetRuntimeStatistic(key, ','.join(dates[:_RESEARCH_CHUNK]) or '-')
            self.SetRuntimeStatistic(key + 'Continued', ','.join(dates[_RESEARCH_CHUNK:]) or '-')
        for key, days in zip(('ResearchStockWarmupDays', 'ResearchIndexWarmupDays'), seen[2:]):
            self.SetRuntimeStatistic(key, ','.join(sorted(days)) or '-')
        self.SetRuntimeStatistic('ResearchFirstReadyStockDay', getattr(self, '_research_ready_day', ''))
'''
    code += f'\n_RESEARCH_CHUNK = {RUNTIME_DATES_PER_CHUNK}\n'
    compile(code, 'research_main.py', 'exec')
    return code


def _runtime_days(runtime, key, allowed):
    raw = runtime.get(key)
    if not isinstance(raw, str):
        raise HistoryError(f'missing Lean runtime statistic: {key}')
    days = raw.split(',') if raw not in ('', '-') else []
    if len(days) > RUNTIME_DATES_PER_CHUNK or days != sorted(set(days)) or not set(days) <= allowed:
        raise HistoryError(f'invalid Lean runtime dates: {key}')
    return days


def _evaluation_days(runtime, key, allowed):
    first = _runtime_days(runtime, key, allowed)
    second = _runtime_days(runtime, key + 'Continued', allowed)
    days = first + second
    if (len(days) < MIN_EVALUATION_BARS or days != sorted(set(days))
            or (second and len(first) != RUNTIME_DATES_PER_CHUNK)):
        raise HistoryError(f'invalid Lean runtime dates: {key}')
    return days


def verify_result(path: Path, days: list[str]) -> dict:
    if path.name != 'Algorithm.json' or path.is_symlink() or not path.is_file():
        raise HistoryError('missing Lean Algorithm.json')
    data = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_reject_duplicate_keys)
    if not isinstance(data, dict):
        raise HistoryError('invalid Lean result')
    statistics, runtime, orders = (data.get(key) for key in ('statistics', 'runtimeStatistics', 'orders'))
    if not isinstance(statistics, dict) or not isinstance(runtime, dict):
        raise HistoryError('missing Lean statistics')
    count = statistics.get('Total Orders')
    if not isinstance(orders, dict) or not (type(count) in (str, int) and str(count) == str(len(orders))):
        raise HistoryError('Lean simulated orders do not match the order statistic')
    preparation, evaluation = set(days[:PREPARATION_BARS]), set(days[PREPARATION_BARS:])
    stock = _evaluation_days(runtime, 'ResearchStockDays', evaluation)
    index = _evaluation_days(runtime, 'ResearchIndexDays', evaluation)
    if stock != index:
        raise HistoryError('Lean stock/benchmark consumption dates do not align')
    warm_stock = _runtime_days(runtime, 'ResearchStockWarmupDays', preparation)
    warm_index = _runtime_days(runtime, 'ResearchIndexWarmupDays', preparation)
    ready = runtime.get('ResearchFirstReadyStockDay')
    if not isinstance(ready, str) or (ready and ready not in stock):
        raise HistoryError('invalid first Lean indicator-ready date')
    return {'consumed_first': stock[0], 'consumed_last': stock[-1], 'consumed_bars': len(stock),
            'stock_warmup_bars': len(warm_stock), 'index_warmup_bars': len(warm_index),
            'first_indicator_ready': ready or None, 'simulated_orders': len(orders)}


def _check_runtime(backtester):
    in_env = os.environ
    if set(in_env) != {'HOME', 'PATH', 'DOCKER_HOST', 'LANG'} or in_env['LANG'] != 'C.UTF-8':
        raise HistoryError('use the clean environment from the Lean runtime shell')
    host = in_env['DOCKER_HOST']
    socket = Path(host.removeprefix('unix://'))
    if (not host.startswith('unix:///') or socket.name != 'docker.sock'
            or socket.parent.name != 'investment-os-docker' or socket.is_symlink()
            or not socket.is_socket() or socket.stat().st_uid != os.getuid()):
        raise HistoryError('expected the dedicated rootless Docker Unix socket')
    base = backtester.parent.parent
    if in_env['PATH'] != f'{base}/docker-rootless-29.10.1/bin:/usr/sbin:/usr/bin:/bin':
        raise HistoryError('unexpected Lean runtime PATH')
    executor_file = backtester / 'kis_backtest/lean/executor.py'
    if sha256(executor_file.read_bytes()).hexdigest() != EXECUTOR_SHA256:
        raise HistoryError('installed offline Lean executor differs from the reviewed digest')
    check = subprocess.run(['docker', 'image', 'inspect', '--format', '{{.Os}}/{{.Architecture}}', IMAGE],
                           capture_output=True, text=True, check=False, timeout=10)
    if check.returncode or check.stdout.strip() != 'linux/amd64':
        raise HistoryError('pinned Lean image unavailable locally; no image was pulled')
    return executor_file


def _make_workspace(results_root, source):
    if not results_root.is_absolute() or results_root.resolve() != results_root:
        raise HistoryError('invalid Lean results directory')
    results_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.close(_open_private(results_root, stat.S_ISDIR, 0o700))
    prefix = 'kis-lean-fixture-' if source == FIXTURE else 'kis-lean-history-'
    return Path(tempfile.mkdtemp(prefix=prefix, dir=results_root))


def _run(history, backtester, results_root):
    backtester = backtester.resolve(strict=True)
    executor_file = _check_runtime(backtester)
    sys.path.insert(0, str(backtester))
    executor = import_module('kis_backtest.lean.executor')
    manager = import_module('kis_backtest.lean.project_manager').LeanProjectManager
    registry = import_module('kis_backtest.strategies').StrategyRegistry
    generator = import_module('kis_backtest.codegen.generator')
    if not executor.__file__ or Path(executor.__file__).resolve() != executor_file or executor.LEAN_IMAGE != IMAGE:
        raise HistoryError('unexpected vendor Lean executor or image')

    preparation_end = date.fromisoformat(history.days[PREPARATION_BARS - 1]).isoformat()
    evaluation_start = date.fromisoformat(history.days[PREPARATION_BARS]).isoformat()
    definition = registry.build(STRATEGY)
    if definition is None:
        raise HistoryError('fixed SMA strategy is unavailable')
    config = generator.CodeGenConfig(market='krx', initial_capital=CAPITAL, commission_rate=COMMISSION,
                                     tax_rate=TAX, slippage=SLIPPAGE)
    code = generator.LeanCodeGenerator(definition, config=config).generate(
        symbols=[SYMBOL], start_date=evaluation_start, end_date=END.isoformat(), initial_capital=CAPITAL)
    code = _instrument(code)
    workspace = _make_workspace(results_root, history.source)
    print(f'Lean workspace: {workspace}', file=sys.stderr)
    for rel in VENUE_METADATA:
        target = workspace / 'data' / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(backtester / '.lean-workspace/data' / rel, target)
    for folder, name in (('equity', STOCK_CSV), ('index', INDEX_CSV)):
        directory = workspace / 'data' / folder / 'krx/daily'
        directory.mkdir(parents=True, exist_ok=True)
        (directory / name).write_bytes(history.files[name])

    manager.set_workspace(str(workspace))
    project = manager.create_project('sample', [SYMBOL], evaluation_start, END.isoformat(), CAPITAL,
                                     commission_rate=COMMISSION, tax_rate=TAX, strategy_type=STRATEGY)
    project.main_py.write_text(code, encoding='utf-8')
    log = logging.FileHandler(workspace / 'engine.log', encoding='utf-8')
    executor.logger.addHandler(log)
    try:
        run = executor.LeanExecutor.run(project, timeout=120)
    finally:
        executor.logger.removeHandler(log)
        log.close()
    if not run.success:
        raise HistoryError('Lean did not complete successfully')
    result = project.output_dir / 'Algorithm.json'  # no vendor fallback to other JSONs
    verified = verify_result(result, history.days)
    report = workspace / 'report.md'
    summary = {'status': 'ok', 'source': history.source, 'symbol': SYMBOL, 'benchmark': BENCHMARK,
               'first': history.days[0], 'last': history.days[-1], 'bars': len(history.days),
               'evaluation_start': evaluation_start, 'evaluation_end': END.isoformat(),
               'result': str(result), 'report': str(report), 'live_orders': 0,
               'dataset_sha256': history.fingerprint(), **verified}
    evidence = {**summary, 'image': IMAGE, 'executor_sha256': EXECUTOR_SHA256, 'strategy': STRATEGY,
                'requested_start': START.isoformat(), 'requested_end': END.isoformat(),
                'preparation_end': preparation_end, 'preparation_bars': PREPARATION_BARS,
                'fetched_at_utc': history.fetched_at_utc,
                'input_sha256': {name: sha256(data).hexdigest() for name, data in history.files.items()},
                'assumptions': {'nominal_krw': CAPITAL, 'commission_rate': COMMISSION,
                                'sell_tax_rate': TAX, 'configured_slippage': SLIPPAGE,
                                'fill': 'vendor Lean backtesting defaults',
                                'stock_price_type': 'adjusted' if history.source == LIVE else 'synthetic'}}
    _write_report(report, evidence)
    (workspace / 'summary.json').write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')
    return summary


def _write_report(report, e):
    provenance = ('시장 MCP의 로컬 manifest 계약·범위·날짜 정렬을 검증했습니다. '
                  '파일 해시는 실행 입력을 식별하며 공급자 출처를 암호학적으로 증명하지 않습니다.'
                  if e['source'] == LIVE else '합성 데이터 전용: KIS 호출·실제 시세 검증 없음.')
    timestamp_label = 'manifest 조회 시각' if e['source'] == LIVE else 'fixture 생성 시각'
    hashes = '\n'.join(f'  - `{name}`: `{digest}`' for name, digest in e['input_sha256'].items())
    report.write_text(f'''# Lean KRX 샘플 — {e['source']}

{provenance}
**기능 검증용, 투자 성과 아님. 실주문 0건.**

- 전략: `{STRATEGY}` (벤더 SMA 프리셋), {SYMBOL} / {BENCHMARK}
- 요청 기간: {e['requested_start']} ~ {e['requested_end']}; {timestamp_label} (UTC): {e['fetched_at_utc']}
- 입력: {e['first']} ~ {e['last']}, 정렬·일치 {e['bars']}거래일; 주식 가격 기준: {e['assumptions']['stock_price_type']}
- 준비 구간: 입력 첫 {PREPARATION_BARS}봉, 마지막 {e['preparation_end']}
- 엔진 워밍업에서 관측한 비-fill-forward 원본 봉: 주식 {e['stock_warmup_bars']}, 지수 {e['index_warmup_bars']}
- 평가 설정: {e['evaluation_start']} ~ {e['evaluation_end']}; 워밍업 이후 양쪽에서 관측한 동일 원본 날짜 {e['consumed_bars']}개 ({e['consumed_first']} ~ {e['consumed_last']})
- 워밍업 중 벤더 전략의 `OnData`는 지표 업데이트 전에 반환합니다. 첫 지표 준비(fill-forward가 아닌 주식 봉): {e['first_indicator_ready'] or '관측되지 않음'}
- 엔진 내부 모의 주문: {e['simulated_orders']}건. 초기자금 가정 {CAPITAL:,}원, 수수료 {COMMISSION:.3%}, 매도세 {TAX:.1%}, 설정 슬리피지 {SLIPPAGE:.1%}. 벤더 Lean 기본 체결 모델/회계 통화 표현을 사용하므로 실제 체결·통화·비용 적합성을 검증한 것이 아닙니다.
- 엔진: `{IMAGE}` (로컬, 네트워크 없음, 자동 pull 금지)
- 결과: `{e['result']}`
- 입력 SHA-256:
{hashes}
''', encoding='utf-8')


def _generate_fixture(root):
    dataset = root / 'kis-history-fixture0'
    dataset.mkdir(mode=0o700)
    days = [START + timedelta(days=i) for i in range((END - START).days + 1)]
    days = [day.strftime('%Y%m%d') for day in days if day.weekday() < 5]
    for name, value in ((STOCK_CSV, 50000), (INDEX_CSV, 2500)):
        (dataset / name).write_text(''.join(f'{day},{value},{value},{value},{value},1000\n'
                                             for day in days), encoding='utf-8')
    (dataset / 'manifest.json').write_text(json.dumps({
        'status': 'ok', 'source': FIXTURE, 'symbol': SYMBOL, 'from': START.isoformat(),
        'to': END.isoformat(), 'bars': len(days), 'stock_price_type': 'adjusted',
        'fetched_at_utc': datetime.now(UTC).isoformat(),
        'dataset': str(dataset),
    }), encoding='utf-8')
    return dataset


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    for mode in ('history', 'fixture'):
        sub = modes.add_parser(mode)
        sub.add_argument('backtester', type=Path)
        sub.add_argument('results_root', type=Path)
        if mode == 'history':
            sub.add_argument('history_root', type=Path)
            sub.add_argument('dataset', type=Path)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        with redirect_stdout(sys.stderr):
            if args.mode == 'history':
                history = load_dataset(args.history_root, args.dataset)
            else:
                with tempfile.TemporaryDirectory(prefix='synthetic-input-', dir=Path.home()) as tmp:
                    root = Path(tmp)
                    history = load_dataset(root, _generate_fixture(root), fixture=True)
            summary = _run(history, args.backtester, args.results_root)
    except HistoryError as exc:
        print(f'Lean history: {exc}', file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError, ImportError, subprocess.SubprocessError) as exc:
        print(f'Lean history: {type(exc).__name__}; check the local workspace and engine log.', file=sys.stderr)
        return 1
    print(json.dumps(summary))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
