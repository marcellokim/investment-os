"""MNF projections and local research drafts for Hermes, with no broker path."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from fcntl import LOCK_EX, flock
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
import re
from secrets import token_hex
import stat
import sys
from zoneinfo import ZoneInfo

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from runtime.ops.history_store import DATASET_NAME, INDEX_CSV, STOCK_CSV, SYMBOL, _open_private, _read_private, load_dataset
from runtime.core import lessons_backlog
from runtime.core import mnf_patterns
from runtime.core import scenario_ir
from runtime.ops.mnf_prep import (
    ALL_DEFAULT_SECTORS,
    DEFAULT_SECTORS,
    draft_plan_from_spec as run_draft_plan,
    market_survey as run_market_survey,
    screen_symbols as run_screen_symbols,
)
from runtime.core.mnf_review import analyze_week as run_analyze_week
from runtime.core.mnf_rules import portfolio_risk_summary as run_portfolio_risk, size_long_plan as run_size_long_plan
from runtime.core.mnf_screen import LOOKBACK, RULE_VERSION, candidate_metrics, market_metrics
from runtime.core.mnf_workflow import DEFAULT_FIXTURE, replay
from runtime.core.common import DEFAULT_ROOT

KST = ZoneInfo('Asia/Seoul')
DRAFT_ID = re.compile(r'mnf-screen-[a-f0-9]{64}')
MAX_DRAFT_BYTES = 16384


def replay_summary(mode: str) -> dict:
    if mode not in ('full', 'blind'):
        return {'status': 'invalid_request'}
    try:
        result = replay(json.loads(DEFAULT_FIXTURE.read_text(encoding='utf-8')), blind=mode == 'blind')
    except (OSError, ValueError, KeyError, TypeError):
        return {'status': 'unavailable', 'source': 'synthetic-no-order'}
    out = {k: result[k] for k in ('result_id', 'scenario_id', 'revision', 'decision_at', 'order_authorized')}
    out.update(status='ok', source='synthetic-no-order', mode=mode,
               stages={k: {f: v[f] for f in ('status', 'event_ids')} for k, v in result['stages'].items()})
    if mode == 'full':
        out['reconciliation'] = result['stages']['MNF-05']['reconciliation']
    return out


def history_observation(root: Path, dataset_id: str) -> dict:
    """Whole-window observation, not a point-in-time signal or strategy result."""
    unavailable = {'status': 'unavailable', 'order_authorized': False}
    if not DATASET_NAME.fullmatch(dataset_id):
        return unavailable
    try:
        data = load_dataset(root, root / dataset_id)
    except (OSError, ValueError, TypeError):
        return unavailable

    def window_return(name: str) -> Decimal:
        lines = data.files[name].splitlines()
        first, last = (Decimal(lines[i].split(b',')[4].decode('ascii')) for i in (0, -1))
        return (last / first - 1) * 100

    stock, index = window_return(STOCK_CSV), window_return(INDEX_CSV)
    return {'status': 'observation_only', 'source': data.source, 'dataset_id': dataset_id,
            'symbol': SYMBOL, 'benchmark': 'KOSPI', 'first': data.days[0], 'last': data.days[-1],
            'bars': len(data.days), 'retrieved_at_utc': data.fetched_at_utc,
            'stock_return_pct': f'{stock:.4f}', 'benchmark_return_pct': f'{index:.4f}',
            'difference_pp': f'{stock - index:.4f}', 'market_gate': 'manual_required',
            'missing_for_mnf_gate': ['market breadth', 'market turnover', 'volatility rule', 'CIO decision'],
            'order_authorized': False, 'scope': 'historical observation only; not a trade or a signal'}


def _json_bytes(payload: dict) -> bytes:
    return (json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def _draft_id(payload: dict) -> str:
    return 'mnf-screen-' + sha256(_json_bytes(payload)).hexdigest()


def read_mnf_screen_draft(root: Path, draft_id: str) -> dict:
    if not isinstance(draft_id, str) or not DRAFT_ID.fullmatch(draft_id):
        return {'status': 'invalid_request', 'order_authorized': False}
    try:
        if not root.is_absolute() or root.parent.resolve() != root.parent:
            raise ValueError
        directory = _open_private(root, stat.S_ISDIR, 0o700)
        try:
            raw = _read_private(directory, draft_id + '.json', MAX_DRAFT_BYTES)
        finally:
            os.close(directory)
        draft = json.loads(raw)
        if (not isinstance(draft, dict) or draft.pop('draft_id', None) != draft_id
                or draft.get('status') != 'draft_saved' or draft.get('order_authorized') is not False
                or draft.get('review_status') != 'unreviewed' or _draft_id(draft) != draft_id):
            raise ValueError
        draft['draft_id'] = draft_id
        if _json_bytes(draft) != raw:
            raise ValueError
        return draft
    except (OSError, ValueError, TypeError, RecursionError):
        return {'status': 'unavailable', 'order_authorized': False}


def _publish_draft(root: Path, draft: dict) -> None:
    # A fixed owner-private directory. Never replace existing draft evidence.
    if not root.is_absolute() or root.parent.resolve() != root.parent:
        raise ValueError('invalid draft directory')
    root.mkdir(mode=0o700, exist_ok=True)
    directory = _open_private(root, stat.S_ISDIR, 0o700)
    try:
        flock(directory, LOCK_EX)
        name = f"{draft['draft_id']}.json"
        content = _json_bytes(draft)
        if len(content) > MAX_DRAFT_BYTES:
            raise ValueError('oversize draft')
        try:
            saved = _read_private(directory, name, len(content))
        except FileNotFoundError:
            stage = '.draft-' + token_hex(16)
            fd = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                # Every draft publisher holds this directory lock from existence check
                # through rename. Rename publishes and removes the stage in one step.
                os.rename(stage, name, src_dir_fd=directory, dst_dir_fd=directory)
            except BaseException:
                try:
                    os.unlink(stage, dir_fd=directory)
                except FileNotFoundError:
                    pass
                raise
            os.fsync(directory)
            saved = _read_private(directory, name, len(content))
        if saved != content:
            raise ValueError('draft readback mismatch')
    finally:
        os.close(directory)


def draft_mnf_screen(root: Path, output: Path, dataset_ids: list[str], through_date: str) -> dict:
    """Screen a bounded list of historical KIS snapshots and persist an unapproved draft."""
    def fail(status: str) -> dict:
        return {'status': status, 'order_authorized': False}

    if (not isinstance(dataset_ids, list) or not 1 <= len(dataset_ids) <= 8
            or any(not isinstance(i, str) or not DATASET_NAME.fullmatch(i) for i in dataset_ids)
            or len(set(dataset_ids)) != len(dataset_ids)):
        return fail('invalid_request')
    try:
        through = date.fromisoformat(through_date)
        if through.isoformat() != through_date:
            raise ValueError
    except (TypeError, ValueError):
        return fail('invalid_request')
    try:
        inputs = [(i, load_dataset(root, root / i, fixed_symbol=False)) for i in sorted(dataset_ids)]
        if len({d.symbol for _, d in inputs}) != len(inputs):
            return fail('duplicate_symbol')
        first = inputs[0][1]
        index = first.files[INDEX_CSV]
        if any(d.files[INDEX_CSV] != index for _, d in inputs):
            return fail('benchmark_conflict')
        through_key = through.strftime('%Y%m%d')
        if through_key not in first.days:
            return fail('session_unavailable')
        end = first.days.index(through_key)
        if end < LOOKBACK:
            return fail('insufficient_history')
        candidates = []
        for i, data in sorted(inputs, key=lambda item: item[1].symbol):
            candidates.append({'symbol': data.symbol, 'dataset_id': i, 'dataset_sha256': data.fingerprint(),
                               'retrieved_at_utc': data.fetched_at_utc,
                               **candidate_metrics(data.files[f'{data.symbol}.csv'], index, end)})
        draft = {'status': 'draft_saved', 'review_status': 'unreviewed', 'order_authorized': False,
                 'rule_version': RULE_VERSION, 'rule_ids': ['MNF-F01', 'MNF-F02', 'MNF-F03'],
                 'through_date': through_date, 'lookback_observations': LOOKBACK,
                 'window_start': date.fromisoformat(first.days[end - LOOKBACK]).isoformat(),
                 'calendar_coverage': 'unverified_shared_gaps_possible',
                 'source': first.source, 'benchmark': 'KOSPI', 'stock_price_type': 'adjusted',
                 'market_gate': 'incomplete', 'market': market_metrics(index, end),
                 'needs_review': ['market_breadth_and_turnover', 'sector_context', 'event_and_hypothesis',
                                  'liquidity_and_risk_budget', 'exchange_calendar_coverage'],
                 'candidates': candidates,
                 'scope': 'Retrospective sample using later-retrieved adjusted bars; '
                          'not point-in-time evidence, a trade signal or a performance test.'}
        draft['draft_id'] = _draft_id(draft)
        _publish_draft(output, draft)
        return draft
    except (OSError, ValueError, TypeError):
        return fail('unavailable')


def scenario_seed(root: Path, draft_id: str, symbol: str) -> dict:
    """Link a specific eligible research candidate to its exact screen evidence."""
    if not isinstance(symbol, str) or not re.fullmatch(r'[0-9]{6}', symbol):
        return {'status': 'invalid_request', 'order_authorized': False}
    draft = read_mnf_screen_draft(root, draft_id)
    if draft['status'] != 'draft_saved':
        return {'status': draft['status'], 'order_authorized': False}
    candidate = next((row for row in draft['candidates'] if row['symbol'] == symbol), None)
    if candidate is None or candidate['disposition'] != 'scenario_draft_candidate':
        return {'status': 'candidate_not_eligible', 'order_authorized': False}
    return {
        'status': 'scenario_seed', 'review_status': 'unreviewed', 'order_authorized': False,
        'screen_draft_id': draft_id, 'through_date': draft['through_date'],
        'rule_version': draft['rule_version'], 'market_gate': draft['market_gate'],
        'scope': draft['scope'], 'market': draft['market'], 'candidate': candidate,
        'needs_review': draft['needs_review'],
        'plan': dict.fromkeys(('hypothesis', 'invalidation', 'entry_ceiling', 'risk_budget', 'expires_at')),
    }


def report_slot(kind: str, at: str, calendar: dict | None, delivered_id: str = '') -> dict:
    """Pure schedule policy; calendar is an explicitly supplied fixture, not inferred."""
    if kind not in ('pre_open', 'post_close', 'weekly'):
        return {'status': 'invalid_request'}
    try:
        now = datetime.fromisoformat(at)
        if now.utcoffset() is None:
            raise ValueError
        now = now.astimezone(KST)
    except (ValueError, TypeError):
        return {'status': 'invalid_request'}
    day = now.date()
    if kind == 'weekly':
        sunday = day + timedelta(days=6 - day.weekday())
        if now < datetime.combine(sunday, time(18), KST):
            return {'status': 'not_due'}
    else:
        if not calendar or calendar.get('date') != day.isoformat():
            return {'status': 'information_missing'}
        if calendar.get('status') == 'closed':
            return {'status': 'closed'}
        try:
            if calendar.get('status') != 'open':
                raise ValueError
            opening, closing = (datetime.combine(day, time.fromisoformat(calendar[k]), KST)
                                for k in ('open_at', 'close_at'))
            if opening >= closing:
                raise ValueError
        except (ValueError, TypeError, KeyError):
            return {'status': 'information_missing'}
        if kind == 'pre_open' and now >= opening:
            return {'status': 'missed'}
        due = opening - timedelta(minutes=20) if kind == 'pre_open' else closing + timedelta(minutes=10)
        if now < due:
            return {'status': 'not_due'}
    key = f'mnf-calendar-fixture:v1:KRX:{kind}:{day.isoformat()}'
    return {'status': 'unchanged' if key == delivered_id else 'due', 'report_id': key,
            'trading_date': day.isoformat(), 'scope': 'schedule policy fixture; not an exchange calendar'}


def followup(previous: str, current: str) -> str:
    states = {'running', 'completed', 'failed', 'unavailable'}
    if previous not in states or current not in states:
        return 'invalid_request'
    if previous in ('completed', 'failed'):
        return 'stop'
    if current in ('completed', 'failed'):
        return 'notify_and_stop'
    return 'silent'


def _kis_socket_fetch():
    from runtime.broker.kis_market_service import ADDRESS, request

    def _call(query):
        return request(ADDRESS, query)

    return _call


def _is_krx_intraday_window(clock=None) -> bool:
    """True only during KRX weekday regular/closing window (Mon–Fri 09:00–15:35 KST)."""
    raw = datetime.now(KST) if clock is None else (clock() if callable(clock) else clock)
    if isinstance(raw, str):
        parsed = datetime.fromisoformat(raw)
        if parsed.utcoffset() is None:
            raise ValueError('clock timestamp requires timezone offset')
        current = parsed.astimezone(KST)
    elif isinstance(raw, datetime):
        current = raw.astimezone(KST) if raw.utcoffset() is not None else raw.replace(tzinfo=KST)
    else:
        raise TypeError('clock must return datetime or ISO string')
    return current.weekday() < 5 and time(9, 0) <= current.time() <= time(15, 35)


def _compact_survey(result: dict) -> dict:
    """Deduplicate repeated sector objects into one compact list plus three rank-order code lists."""
    if not isinstance(result, dict) or result.get('status') == 'invalid_request':
        return result
    sectors = []
    for row in result.get('sectors_ranked', []):
        entry = {
            'code': row['code'],
            'name': row['name'],
            'rel_vs_kospi_1d_pp': row.get('rel_vs_kospi_1d_pp'),
            'rel_vs_kospi_window_pp': row.get('rel_vs_kospi_window_pp'),
        }
        conf = row.get('confirmed_prior_close')
        if isinstance(conf, dict):
            entry['confirmed'] = {
                'date': conf.get('through_date'),
                'close': conf.get('close'),
                'return_1d_pct': conf.get('return_1d_pct'),
                'return_window_pct': conf.get('return_window_pct'),
                'turnover_vs_prior_avg': conf.get('turnover_vs_prior_avg'),
                'finality': conf.get('finality'),
            }
        else:
            entry['confirmed'] = None
        if row.get('intraday_snapshot') is not None:
            entry['intraday'] = row['intraday_snapshot']
            entry['intraday_rel_vs_kospi_pp'] = row.get('intraday_rel_vs_kospi_pp')
        sectors.append(entry)

    out = {
        k: v
        for k, v in result.items()
        if k not in ('sectors_ranked', 'sectors_confirmed_ranked', 'sectors_intraday_ranked')
    }
    out['compact'] = True
    out['sectors'] = sectors
    out['sectors_ranked_codes'] = [r['code'] for r in result.get('sectors_ranked', [])]
    out['sectors_confirmed_ranked_codes'] = [r['code'] for r in result.get('sectors_confirmed_ranked', [])]
    out['sectors_intraday_ranked_codes'] = [r['code'] for r in result.get('sectors_intraday_ranked', [])]
    return out


def market_survey_tool(
    through_date: str,
    sectors: list[str] | None = None,
    include_intraday: bool | None = None,
    all_sectors: bool = False,
    prep_pass: str = 'confirmed',
    compact: bool = False,
    *,
    fetch=None,
    clock=None,
) -> dict:
    """Read-only MNF-F01 market and sector survey via the local KIS socket."""
    try:
        if type(all_sectors) is not bool:
            raise ValueError('all_sectors must be a boolean')
        if type(compact) is not bool:
            raise ValueError('compact must be a boolean')
        if include_intraday is not None and type(include_intraday) is not bool:
            raise ValueError('include_intraday must be a boolean or None')
        if prep_pass not in ('confirmed', 'evening_provisional'):
            raise ValueError("prep_pass must be 'confirmed' or 'evening_provisional'")
        effective_intraday = _is_krx_intraday_window(clock) if include_intraday is None else include_intraday
        reader = _kis_socket_fetch() if fetch is None else fetch
        chosen = (ALL_DEFAULT_SECTORS if all_sectors else DEFAULT_SECTORS) if sectors is None else sectors
        kwargs = {}
        if clock is not None:
            def _str_clock():
                val = clock() if callable(clock) else clock
                return val.astimezone(KST).isoformat() if isinstance(val, datetime) else val
            kwargs['clock'] = _str_clock
        result = run_market_survey(
            reader,
            through_date=through_date,
            sectors=chosen,
            include_intraday=effective_intraday,
            prep_pass=prep_pass,
            **kwargs,
        )
        return _compact_survey(result) if compact else result
    except (OSError, ValueError, TypeError) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def screen_symbols_tool(
    symbols: list[str],
    through_date: str,
    min_avg_turnover_krw: str | None = None,
    include_intraday: bool = False,
    include_orderbook: bool = False,
    prep_pass: str = 'confirmed',
    *,
    fetch=None,
) -> dict:
    """Read-only MNF-F02 candidate compression on 1..12 KRX symbols via the local KIS socket."""
    try:
        if prep_pass not in ('confirmed', 'evening_provisional'):
            raise ValueError("prep_pass must be 'confirmed' or 'evening_provisional'")
        reader = _kis_socket_fetch() if fetch is None else fetch
        return run_screen_symbols(
            reader,
            symbols,
            through_date=through_date,
            min_avg_turnover_krw=min_avg_turnover_krw,
            include_intraday=include_intraday,
            include_orderbook=include_orderbook,
            prep_pass=prep_pass,
        )
    except (OSError, ValueError, TypeError, InvalidOperation) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def size_plan_tool(spec: dict) -> dict:
    """Pure MNF-F05 risk-to-quantity calculation; never authorizes orders."""
    try:
        return run_size_long_plan(spec)
    except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def draft_plan_tool(spec: dict, *, clock=None) -> dict:
    """Assemble an unapproved Stage-1 MNF plan draft; never writes or authorizes orders."""
    try:
        return run_draft_plan(spec) if clock is None else run_draft_plan(spec, clock=clock)
    except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def week_review_tool(monday: str, reveal_outcomes: bool = False, *, root: Path | None = None) -> dict:
    """Read-only dual-blind weekly review analysis (B08/Z06); never authorizes orders."""
    try:
        root_path = root.resolve() if root is not None else DEFAULT_ROOT.resolve()
        return run_analyze_week(root_path, monday, reveal_outcomes=reveal_outcomes)
    except (OSError, KeyError, ValueError, TypeError, InvalidOperation) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def portfolio_risk_tool(spec: dict) -> dict:
    """Pure portfolio Open R, concentration and circuit-breaker check; never authorizes orders."""
    try:
        if not isinstance(spec, dict) or 'holdings' not in spec:
            raise ValueError("spec requires 'holdings'")
        return run_portfolio_risk(**spec)
    except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def orderbook_tool(symbol: str, *, fetch=None) -> dict:
    """Read-only KRX top-5 asking price & spread snapshot via local KIS socket."""
    try:
        if not isinstance(symbol, str) or not re.fullmatch(r'[0-9]{6}', symbol):
            raise ValueError('symbol must be a six-digit KRX stock code')
        reader = _kis_socket_fetch() if fetch is None else fetch
        reply = reader({'op': 'asking_price', 'symbol': symbol})
        if not isinstance(reply, dict):
            raise ValueError('invalid market reply')
        return {**reply, 'order_authorized': False}
    except (OSError, ValueError, TypeError) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def monitor_health(snapshot_path: Path | None = None, *, reference_at: str | None = None) -> dict:
    from runtime.ops import daily_pipeline

    candidates = (
        [snapshot_path]
        if snapshot_path is not None
        else [
            Path('/run/kis-market-ws/snapshot.json'),
            Path(__file__).resolve().parents[2] / '.local' / 'ws' / 'snapshot.json',
        ]
    )
    for target in candidates:
        try:
            if target.is_file():
                data = json.loads(target.read_text(encoding='utf-8'))
                if (isinstance(data, dict)
                        and data.get('transport') == 'ws_plaintext_public_quote_only'
                        and data.get('order_authorized') is False):
                    age_seconds, stale = daily_pipeline._compute_snapshot_freshness(data, reference_at=reference_at)
                    enriched = {**data, 'age_seconds': age_seconds, 'stale': stale, 'snapshot_path': str(target)}
                    if stale and enriched.get('state') == 'ok':
                        enriched['state'] = 'stale'
                    return enriched
        except (OSError, ValueError, TypeError):
            pass
    return {'state': 'blocked', 'scope': 'KRX public KIS WebSocket', 'stream_active': False,
            'reason': 'verified secure live transport not configured', 'last_event_at': None}


def record_lesson_tool(spec: dict, *, backlog_root: Path | None = None) -> dict:
    """Append a 4-filter lesson to the Lessons Ledger; never edits code or authorizes orders."""
    try:
        root = backlog_root.resolve() if backlog_root is not None else lessons_backlog.DEFAULT_BACKLOG_ROOT.resolve()
        return lessons_backlog.record_lesson(root, spec)
    except (OSError, ValueError, TypeError) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def propose_backlog_tool(
    spec: dict,
    *,
    backlog_root: Path | None = None,
    notify_store: Path | None = None,
    notify_env_path: Path | None = None,
    opener=None,
) -> dict:
    """Propose a Hermes->agy backlog item backed by verified lesson IDs; propose-only."""
    try:
        root = backlog_root.resolve() if backlog_root is not None else lessons_backlog.DEFAULT_BACKLOG_ROOT.resolve()
        item = lessons_backlog.propose_backlog_item(root, spec)
    except (OSError, ValueError, TypeError) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}
    if notify_store is not None and os.environ.get('INVOS_DISABLE_TELEGRAM_ALERTS') != '1':
        try:
            from runtime.ops import notify as mnf_notify

            item['alert_status'] = mnf_notify.send_backlog_alert(
                notify_store, item, env_path=notify_env_path, opener=opener
            )
        except (OSError, ValueError, RuntimeError):
            item['alert_status'] = 'unavailable'
    return item


def calibrated_analysis_registry_tool(*, registry_path: Path | None = None) -> dict:
    """Read the calibrated MNF analysis feature registry (read-only, fails closed to REPORT_ONLY)."""
    from runtime.analysis import load_calibrated_registry

    reg = load_calibrated_registry(registry_path)
    return {
        **reg,
        'registry_status': reg.get('status'),
        'status': 'ok',
        'order_authorized': False,
    }


def analyze_market_regime_tool(
    data_cutoff: str = '',
    db_path: str = '',
    *,
    state_history: dict | None = None,
) -> dict:
    """Run read-only 2-axis MNF Market/Macro Regime analysis from the local PIT SQLite DB."""
    from runtime.analysis.market_regime import analyze_market_regime_from_pit
    from runtime.analysis.pit_reader import DEFAULT_PIT_DB, latest_trading_day, open_readonly

    try:
        target_db = Path(db_path).resolve() if db_path.strip() else DEFAULT_PIT_DB
        cutoff = data_cutoff.strip()
        if not cutoff:
            conn = open_readonly(target_db)
            if conn is not None:
                try:
                    cutoff = latest_trading_day(conn) or ''
                finally:
                    conn.close()
        if not cutoff:
            cutoff = datetime.now(KST).date().isoformat()
        env = analyze_market_regime_from_pit(
            cutoff,
            db_path=target_db,
            state_history=state_history,
        )
        return {'status': 'ok', **env.to_dict()}
    except (OSError, ValueError, TypeError) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def analyze_symbol_fundamentals_tool(
    symbol: str,
    data_cutoff: str = '',
    db_path: str = '',
) -> dict:
    """Run read-only PIT Fundamental/Valuation/Hard-Gate analysis for one 6-digit KRX symbol."""
    from runtime.analysis.fundamental import analyze_symbol_fundamentals_from_pit
    from runtime.analysis.pit_reader import DEFAULT_PIT_DB, latest_trading_day, open_readonly

    try:
        if not isinstance(symbol, str) or not re.fullmatch(r'[0-9]{6}', symbol):
            raise ValueError('symbol must be a six-digit KRX stock code')
        target_db = Path(db_path).resolve() if db_path.strip() else DEFAULT_PIT_DB
        cutoff = data_cutoff.strip()
        if not cutoff:
            conn = open_readonly(target_db)
            if conn is not None:
                try:
                    cutoff = latest_trading_day(conn) or ''
                finally:
                    conn.close()
        if not cutoff:
            cutoff = datetime.now(KST).date().isoformat()
        env = analyze_symbol_fundamentals_from_pit(symbol, cutoff, db_path=target_db)
        return {'status': 'ok', **env.to_dict()}
    except (OSError, ValueError, TypeError) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def analyze_symbol_technicals_tool(
    symbol: str,
    data_cutoff: str = '',
    db_path: str = '',
) -> dict:
    """Run read-only causal MNF 33-technique/MTF/fakeout analysis for one 6-digit KRX symbol."""
    from runtime.analysis.pit_reader import DEFAULT_PIT_DB, latest_trading_day, open_readonly
    from runtime.analysis.technical import analyze_symbol_technicals_from_pit

    try:
        if not isinstance(symbol, str) or not re.fullmatch(r'[0-9]{6}', symbol):
            raise ValueError('symbol must be a six-digit KRX stock code')
        target_db = Path(db_path).resolve() if db_path.strip() else DEFAULT_PIT_DB
        cutoff = data_cutoff.strip()
        if not cutoff:
            conn = open_readonly(target_db)
            if conn is not None:
                try:
                    cutoff = latest_trading_day(conn) or ''
                finally:
                    conn.close()
        if not cutoff:
            cutoff = datetime.now(KST).date().isoformat()
        env = analyze_symbol_technicals_from_pit(symbol, cutoff, db_path=target_db)
        return {'status': 'ok', **env.to_dict()}
    except (OSError, ValueError, TypeError) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def inspect_ws_triangle_tool(
    symbol: str,
    approved_symbols: list[str],
    chart_bias: str = 'NEUTRAL',
    snapshot_path: str = '',
) -> dict:
    """Inspect 3-screen triangle (Chart × Tape × Orderbook) strictly for approved/held symbols."""
    from runtime.analysis.microstructure import inspect_ws_triangle_from_snapshot

    try:
        if not isinstance(symbol, str) or not re.fullmatch(r'[0-9]{6}', symbol):
            raise ValueError('symbol must be a six-digit KRX stock code')
        if not isinstance(approved_symbols, list) or any(not isinstance(s, str) for s in approved_symbols):
            raise ValueError('approved_symbols must be a list of six-digit KRX stock codes')
        snap = Path(snapshot_path).resolve() if snapshot_path.strip() else None
        env = inspect_ws_triangle_from_snapshot(
            symbol,
            approved_or_held_symbols=approved_symbols,
            snapshot_path=snap,
            chart_bias=chart_bias,
        )
        return {'status': 'ok', **env.to_dict()}
    except (OSError, ValueError, TypeError) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def list_backlog_tool(status: str | None = None, *, backlog_root: Path | None = None) -> dict:
    """List Hermes->agy development backlog items and counts; read-only."""
    try:
        root = backlog_root.resolve() if backlog_root is not None else lessons_backlog.DEFAULT_BACKLOG_ROOT.resolve()
        return lessons_backlog.list_backlog_items(root, status=status)
    except (OSError, ValueError, TypeError) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def event_gap_options_tool(
    position: dict,
    event_info: dict,
    equity_krw: int,
    risk_per_trade_pct: str = '1.50',
) -> dict:
    """Build 2 CIO event-gap options without forced auto-liquidation; never authorizes orders."""
    try:
        return mnf_patterns.build_event_gap_options(
            position,
            event_info,
            equity_krw=equity_krw,
            risk_per_trade_pct=risk_per_trade_pct,
        )
    except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def compile_scenario_ir_tool(ir_doc: dict) -> dict:
    """Validate an Executable Scenario IR and compile its quant target config; no orders."""
    try:
        validated = scenario_ir.validate_ir(ir_doc)
        quant_cfg = scenario_ir.compile_to_quant(validated)
        return {
            'status': 'ok',
            'scenario_id': validated['scenario_id'],
            'ir_sha256': validated['ir_sha256'],
            'quant_config': quant_cfg,
            'order_authorized': False,
        }
    except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}


def main() -> None:
    mcp = import_module('mcp.server.fastmcp').FastMCP('mnf-observation')
    root = Path.home() / '.local/share/investment-os/kis-history'
    drafts = root.parent / 'mnf-screen-drafts'

    @mcp.tool()
    def get_mnf_replay(mode: str = 'full') -> dict:
        """Read the built-in synthetic no-order MNF lifecycle, full or outcome-blind."""
        return replay_summary(mode)

    @mcp.tool()
    def observe_mnf_history(dataset_id: str) -> dict:
        """Compare stored Samsung/KOSPI research bars. Not a trading signal or approval."""
        return history_observation(root, dataset_id)

    @mcp.tool()
    def create_mnf_screen_draft(dataset_ids: list[str], through_date: str) -> dict:
        """Screen 1–8 saved KIS history snapshots through YYYY-MM-DD and save an unreviewed local draft."""
        return draft_mnf_screen(root, drafts, dataset_ids, through_date)

    @mcp.tool()
    def get_mnf_screen_draft(draft_id: str) -> dict:
        """Read a previously saved research screen draft by its full ID; no approval or writes."""
        return read_mnf_screen_draft(drafts, draft_id)

    @mcp.tool()
    def get_mnf_scenario_seed(draft_id: str, symbol: str) -> dict:
        """Read the scenario evidence for a selected candidate in a saved screen draft."""
        return scenario_seed(drafts, draft_id, symbol)

    @mcp.tool()
    def survey_krx_market(
        through_date: str,
        sectors: list[str] | None = None,
        include_intraday: bool | None = None,
        all_sectors: bool = False,
        prep_pass: str = 'confirmed',
        compact: bool = True,
    ) -> dict:
        """Read-only MNF-F01 KRX market, VKOSPI and sector survey.

        include_intraday=None auto-enables only during KRX Mon-Fri 09:00-15:35 KST;
        compact=True deduplicates sector rows for low-token LLM consumption.
        """
        return market_survey_tool(
            through_date,
            sectors=sectors,
            include_intraday=include_intraday,
            all_sectors=all_sectors,
            prep_pass=prep_pass,
            compact=compact,
        )

    @mcp.tool()
    def screen_krx_symbols(
        symbols: list[str],
        through_date: str,
        min_avg_turnover_krw: str | None = None,
        include_intraday: bool = False,
        include_orderbook: bool = False,
        prep_pass: str = 'confirmed',
    ) -> dict:
        """Read-only MNF-F02 candidate screen on 1–12 KRX symbols via local KIS socket."""
        return screen_symbols_tool(
            symbols,
            through_date,
            min_avg_turnover_krw=min_avg_turnover_krw,
            include_intraday=include_intraday,
            include_orderbook=include_orderbook,
            prep_pass=prep_pass,
        )

    @mcp.tool()
    def size_mnf_plan(
        trigger: str,
        cap: str,
        protect: str,
        target: str,
        stress_exit: str,
        cost_per_unit: str,
        risk_budget: str,
        max_position_value: str,
        max_total_exposure: str,
        existing_exposure: str = '0',
        tranche_count: int = 1,
        max_portfolio_open_risk: str | None = None,
        existing_open_risk: str = '0',
        max_group_exposure: str | None = None,
        existing_group_exposure: str = '0',
        avg_daily_turnover_krw: str | None = None,
        max_adv_participation_pct: str | None = None,
        structural_risk_multiplier: str | None = None,
    ) -> dict:
        """Calculate exact MNF long quantity, tranches and R-multiple from price and risk limits."""
        spec = {
            'trigger': trigger, 'cap': cap, 'protect': protect, 'target': target,
            'stress_exit': stress_exit, 'cost_per_unit': cost_per_unit,
            'risk_budget': risk_budget, 'max_position_value': max_position_value,
            'max_total_exposure': max_total_exposure, 'existing_exposure': existing_exposure,
            'tranche_count': tranche_count,
        }
        if max_portfolio_open_risk is not None:
            spec['max_portfolio_open_risk'] = max_portfolio_open_risk
            spec['existing_open_risk'] = existing_open_risk
        elif existing_open_risk != '0':
            spec['existing_open_risk'] = existing_open_risk
        if max_group_exposure is not None:
            spec['max_group_exposure'] = max_group_exposure
            spec['existing_group_exposure'] = existing_group_exposure
        elif existing_group_exposure != '0':
            spec['existing_group_exposure'] = existing_group_exposure
        if avg_daily_turnover_krw is not None:
            spec['avg_daily_turnover_krw'] = avg_daily_turnover_krw
        if max_adv_participation_pct is not None:
            spec['max_adv_participation_pct'] = max_adv_participation_pct
        if structural_risk_multiplier is not None:
            spec['structural_risk_multiplier'] = structural_risk_multiplier
        return size_plan_tool(spec)

    @mcp.tool()
    def draft_mnf_plan(
        session_info: dict,
        market: dict,
        sectors: str,
        candidate: dict | None = None,
        entry_params: dict | None = None,
        risk_spec: dict | None = None,
        holdings: list[dict] | None = None,
        observe: list[dict] | None = None,
        excluded: list[dict] | None = None,
        prohibitions: list[str] | None = None,
        prepared_by: str = 'Investment OS AI draft',
        evidence: dict | None = None,
        mode: str = 'forward',
        no_entry_reason: str | None = None,
    ) -> dict:
        """Assemble an unapproved freeze-compatible Stage-1 MNF plan draft with exact risk sizing."""
        spec = {
            'session_info': session_info,
            'market': market,
            'sectors': sectors,
            'candidate': candidate,
            'entry_params': entry_params,
            'risk_spec': risk_spec,
            'prepared_by': prepared_by,
            'mode': mode,
        }
        if no_entry_reason is not None:
            spec['no_entry_reason'] = no_entry_reason
        if holdings is not None:
            spec['holdings'] = holdings
        if observe is not None:
            spec['observe'] = observe
        if excluded is not None:
            spec['excluded'] = excluded
        if prohibitions is not None:
            spec['prohibitions'] = prohibitions
        if evidence is not None:
            spec['evidence'] = evidence
        return draft_plan_tool(spec)

    @mcp.tool()
    def get_monitor_health() -> dict:
        """Read the live KIS WebSocket capability state; does not connect or issue keys."""
        return monitor_health()

    @mcp.tool()
    def analyze_mnf_week_review(monday: str, reveal_outcomes: bool = False) -> dict:
        """Analyze a Monday ISO week with dual-blind guarantees (B08/Z06); read-only."""
        return week_review_tool(monday, reveal_outcomes=reveal_outcomes)

    @mcp.tool()
    def check_portfolio_risk(spec: dict) -> dict:
        """Check portfolio Open R, common-factor concentration and circuit breakers; read-only."""
        return portfolio_risk_tool(spec)

    @mcp.tool()
    def inspect_krx_orderbook(symbol: str) -> dict:
        """Read live KRX 5-level orderbook spread and liquidity via local KIS socket."""
        return orderbook_tool(symbol)

    @mcp.tool()
    def record_lesson_learned(spec: dict) -> dict:
        """Append a 4-filter lesson record to the Stage-4 Lessons Ledger; never edits code."""
        return record_lesson_tool(spec)

    @mcp.tool()
    def propose_dev_backlog(spec: dict) -> dict:
        """Propose a development backlog item backed by verified lesson IDs for agy review."""
        from runtime.ops import daily_pipeline

        return propose_backlog_tool(spec, notify_store=daily_pipeline.DEFAULT_DAILY_STORE)

    @mcp.tool()
    def get_calibrated_analysis_registry() -> dict:
        """Read OOS-calibrated MNF analysis feature registry (REPORT_ONLY until promoted)."""
        return calibrated_analysis_registry_tool()

    @mcp.tool()
    def analyze_market_regime(data_cutoff: str = '', db_path: str = '') -> dict:
        """Analyze 2-axis Macro × Tactical Market Regime from the read-only PIT SQLite store."""
        return analyze_market_regime_tool(data_cutoff=data_cutoff, db_path=db_path)

    @mcp.tool()
    def analyze_symbol_fundamentals(symbol: str, data_cutoff: str = '', db_path: str = '') -> dict:
        """Analyze PIT fundamentals, Hard Gates, earnings quality, multiples, and DCF for a symbol."""
        return analyze_symbol_fundamentals_tool(symbol, data_cutoff=data_cutoff, db_path=db_path)

    @mcp.tool()
    def analyze_symbol_technicals(symbol: str, data_cutoff: str = '', db_path: str = '') -> dict:
        """Analyze 33 MNF techniques, 7 fakeout signals, PBV SR/air pockets, and 3-role MTF."""
        return analyze_symbol_technicals_tool(symbol, data_cutoff=data_cutoff, db_path=db_path)

    @mcp.tool()
    def inspect_ws_triangle(
        symbol: str,
        approved_symbols: list[str],
        chart_bias: str = 'NEUTRAL',
        snapshot_path: str = '',
    ) -> dict:
        """Inspect WS 3-screen triangle (Chart/Tape/Orderbook) strictly for approved/held symbols."""
        return inspect_ws_triangle_tool(
            symbol,
            approved_symbols=approved_symbols,
            chart_bias=chart_bias,
            snapshot_path=snapshot_path,
        )

    @mcp.tool()
    def list_dev_backlog(status: str | None = None) -> dict:
        """List Stage-4 Hermes->agy development backlog items and status counts."""
        return list_backlog_tool(status=status)

    @mcp.tool()
    def evaluate_event_gap_options(
        position: dict,
        event_info: dict,
        equity_krw: int,
        risk_per_trade_pct: str = '1.50',
    ) -> dict:
        """Generate 2 CIO options for an event/disclosure gap without forced auto-liquidation."""
        return event_gap_options_tool(position, event_info, equity_krw, risk_per_trade_pct=risk_per_trade_pct)

    @mcp.tool()
    def compile_scenario_ir(ir_doc: dict) -> dict:
        """Validate an Executable Scenario IR and emit its quant compiler config."""
        return compile_scenario_ir_tool(ir_doc)

    @mcp.tool()
    def read_account_balance() -> dict:
        """Read Gate D read-only account balance via local AF_UNIX socket (never orders)."""
        return read_account_balance_tool()

    @mcp.tool()
    def read_daily_fills(start_date: str, end_date: str) -> dict:
        """Read Gate D read-only daily orders/fills via local AF_UNIX socket (YYYYMMDD)."""
        return read_daily_fills_tool(start_date, end_date)

    @mcp.tool()
    def run_pre_open_brief(day: str = '', symbols: str = '', store: str = '') -> dict:
        """Run one-stop read-only pre-open briefing (KRX sectors, DART, ECB, KIS, Gate D)."""
        return pre_open_brief_tool(day=day, symbols=symbols, store=store)

    @mcp.tool()
    def run_intraday_check(day: str = '', symbols: str = '', store: str = '') -> dict:
        """Run one-stop read-only intraday check (WS snapshot, quotes/VI, Gate D fills)."""
        return intraday_check_tool(day=day, symbols=symbols, store=store)

    @mcp.tool()
    def run_post_close_review(day: str = '', symbols: str = '', store: str = '') -> dict:
        """Run one-stop read-only post-close review draft (indices, Gate D reconciliation)."""
        return post_close_review_tool(day=day, symbols=symbols, store=store)

    mcp.run(transport='stdio')


def _parse_symbols_csv(raw: str) -> list[str] | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    parts = [p.strip() for p in raw.replace(',', ' ').split() if p.strip()]
    if not parts or any(not re.fullmatch(r'[0-9]{6}', s) for s in parts) or len(parts) > 20:
        raise ValueError('symbols must be 1..20 six-digit KRX codes')
    return parts


def read_account_balance_tool(*, exec_socket: str | Path | None = None, socket_caller=None) -> dict:
    """Read Gate D read-only account balance via local AF_UNIX socket (zero order capability)."""
    from runtime.ops import daily_pipeline

    return daily_pipeline._read_account_balance(
        exec_socket or daily_pipeline.EXEC_SOCKET, caller=socket_caller
    )


def read_daily_fills_tool(
    start_date: str, end_date: str, *, exec_socket: str | Path | None = None, socket_caller=None
) -> dict:
    """Read Gate D read-only daily orders/fills via local AF_UNIX socket."""
    from runtime.ops import daily_pipeline

    if not (re.fullmatch(r'[0-9]{8}', start_date) and re.fullmatch(r'[0-9]{8}', end_date) and start_date <= end_date):
        return {'status': 'invalid_request', 'reason': 'dates must be YYYYMMDD with start <= end', 'order_authorized': False}
    return daily_pipeline._read_daily_fills(
        exec_socket or daily_pipeline.EXEC_SOCKET, start_date, end_date, caller=socket_caller
    )


def pre_open_brief_tool(day: str = '', symbols: str = '', store: str = '') -> dict:
    """Run one-stop read-only pre-open briefing pipeline."""
    from runtime.ops import daily_pipeline

    target_store = Path(store).resolve() if store.strip() else daily_pipeline.DEFAULT_DAILY_STORE
    parsed_syms = _parse_symbols_csv(symbols)
    return daily_pipeline.run_pre_open_brief(
        target_store, day.strip() or None, symbols=parsed_syms, notify=False, prefer_cached_ingest=True
    )


def intraday_check_tool(day: str = '', symbols: str = '', store: str = '') -> dict:
    """Run one-stop read-only intraday check pipeline."""
    from runtime.ops import daily_pipeline

    target_store = Path(store).resolve() if store.strip() else daily_pipeline.DEFAULT_DAILY_STORE
    parsed_syms = _parse_symbols_csv(symbols)
    return daily_pipeline.run_intraday_check(target_store, day.strip() or None, symbols=parsed_syms)


def post_close_review_tool(day: str = '', symbols: str = '', store: str = '') -> dict:
    """Run one-stop read-only post-close review draft pipeline."""
    from runtime.ops import daily_pipeline

    target_store = Path(store).resolve() if store.strip() else daily_pipeline.DEFAULT_DAILY_STORE
    parsed_syms = _parse_symbols_csv(symbols)
    return daily_pipeline.run_post_close_review(target_store, day.strip() or None, symbols=parsed_syms, notify=False)


if __name__ == '__main__':
    main()
