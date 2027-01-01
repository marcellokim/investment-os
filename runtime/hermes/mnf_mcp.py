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


def week_review_tool(monday: str, reveal_outcomes: bool = False, *, root: Path | None = None, store: Path | None = None) -> dict:
    """Read-only dual-blind weekly review analysis (B08/Z06); never authorizes orders."""
    try:
        root_path = root.resolve() if root is not None else DEFAULT_ROOT.resolve()
        res = run_analyze_week(root_path, monday, reveal_outcomes=reveal_outcomes)
    except (OSError, KeyError, ValueError, TypeError, InvalidOperation) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}
    try:
        from runtime.analysis.report_builder import build_weekly_review_card
        from runtime.ops import daily_pipeline, ux_state

        card = build_weekly_review_card(res)
        detail_aid = ''
        if store is not None:
            target_store = Path(store).resolve()
            detail_rec = ux_state.register_pending_action(
                target_store,
                kind='detail_view',
                payload={
                    'day': monday,
                    'phase': 'weekly_review',
                    'detail_markdown': card['detail_markdown'],
                    'report_filename': f'InvestmentOS_주간복기_{monday}.md',
                    'report_title': f'주간 복기 요약 ({monday})',
                },
                detail_text=card['detail_text'],
                ttl_minutes=720,
            )
            detail_aid = detail_rec['action_id']
            card = build_weekly_review_card(res, detail_action_id=detail_aid)
            ux_state.enqueue_reply_ui(target_store, buttons=card['inline_buttons'], caption=f'{monday} 주간 복기')
        else:
            target_store = daily_pipeline.DEFAULT_DAILY_STORE
            if target_store.parent.is_dir():
                detail_rec = ux_state.register_pending_action(
                    target_store,
                    kind='detail_view',
                    payload={
                        'day': monday,
                        'phase': 'weekly_review',
                        'detail_markdown': card['detail_markdown'],
                        'report_filename': f'InvestmentOS_주간복기_{monday}.md',
                        'report_title': f'주간 복기 요약 ({monday})',
                    },
                    detail_text=card['detail_text'],
                    ttl_minutes=720,
                )
                detail_aid = detail_rec['action_id']
                card = build_weekly_review_card(res, detail_action_id=detail_aid)
                ux_state.enqueue_reply_ui(target_store, buttons=card['inline_buttons'], caption=f'{monday} 주간 복기')
        res['html_text'] = card['html_text']
        res['inline_buttons'] = card['inline_buttons']
        res['detail_action_id'] = detail_aid
    except (OSError, ValueError, RuntimeError):
        pass
    return res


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


def list_backlog_tool(status: str | None = None, *, backlog_root: Path | None = None, store: Path | None = None) -> dict:
    """List Hermes->agy development backlog items and counts; read-only."""
    try:
        root = backlog_root.resolve() if backlog_root is not None else lessons_backlog.DEFAULT_BACKLOG_ROOT.resolve()
        res = lessons_backlog.list_backlog_items(root, status=status)
    except (OSError, ValueError, TypeError) as exc:
        return {'status': 'invalid_request', 'reason': str(exc), 'order_authorized': False}
    try:
        from runtime.analysis.report_builder import build_backlog_board_card
        from runtime.ops import daily_pipeline, ux_state

        card = build_backlog_board_card(res)
        detail_aid = ''
        target_store = Path(store).resolve() if store is not None else (
            daily_pipeline.DEFAULT_DAILY_STORE if daily_pipeline.DEFAULT_DAILY_STORE.parent.is_dir() else None
        )
        if target_store is not None:
            detail_rec = ux_state.register_pending_action(
                target_store,
                kind='detail_view',
                payload={
                    'day': datetime.now(KST).date().isoformat(),
                    'phase': 'backlog',
                    'detail_markdown': card['detail_markdown'],
                    'report_filename': 'InvestmentOS_개발백로그.md',
                    'report_title': 'Hermes → agy 개발 백로그 요약',
                },
                detail_text=card['detail_text'],
                ttl_minutes=720,
            )
            detail_aid = detail_rec['action_id']
            card = build_backlog_board_card(res, detail_action_id=detail_aid)
            if card['inline_buttons']:
                ux_state.enqueue_reply_ui(target_store, buttons=card['inline_buttons'], caption='개발 백로그 빠른 실행')
        res['html_text'] = card['html_text']
        res['inline_buttons'] = card['inline_buttons']
        res['detail_action_id'] = detail_aid
    except (OSError, ValueError, RuntimeError):
        pass
    return res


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

    @mcp.tool()
    def inspect_symbol_card(query: str, data_cutoff: str = '', render_chart: bool = True) -> dict:
        """One-shot Korean analyst symbol inspection: resolves Korean name, live quote, fundamentals, 33 techniques/MTF, structural levels, dark PNG chart, and queues inline buttons."""
        return inspect_symbol_card_tool(query, data_cutoff=data_cutoff, render_chart=render_chart)

    @mcp.tool()
    def prepare_plan_card(
        query: str,
        risk_r: float | None = None,
        stop_price_krw: int | None = None,
        entry_cap_krw: int | None = None,
        target_price_krw: int | None = None,
    ) -> dict:
        """Build a plan draft card sized to live Gate D cash & strategy/brake risk caps (keep risk_r=None unless user overrides)."""
        return prepare_plan_card_tool(
            query,
            risk_r=risk_r,
            stop_price_krw=stop_price_krw,
            entry_cap_krw=entry_cap_krw,
            target_price_krw=target_price_krw,
        )

    @mcp.tool()
    def get_daily_executive_brief(phase: str = 'pre_open', day: str = '') -> dict:
        """One-shot executive daily brief (holdings + strict promoted T32+weekly_mtf + zero-day references + Top 1-3 chart PNGs + inline buttons)."""
        return get_daily_executive_brief_tool(phase=phase, day=day)

    @mcp.tool()
    def manage_ux_action(
        action: str,
        action_id: str = '',
        note: str = '',
        risk_r: float | None = None,
        stop_price_krw: int | None = None,
        backlog_id: str = '',
    ) -> dict:
        """Manage pending UX actions, natural-language draft edits, plan freeze, post-close review, or backlog triage (order_authorized: false)."""
        return manage_ux_action_tool(
            action,
            action_id=action_id,
            note=note,
            risk_r=risk_r,
            stop_price_krw=stop_price_krw,
            backlog_id=backlog_id,
        )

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


# ---------------------------------------------------------------------------
# v2.3 One-Shot Analyst UX Tools (order_authorized: False)
# ---------------------------------------------------------------------------

def _safe_quote_for_symbol(symbol: str, *, market_socket: str | Path | None = None, socket_caller=None) -> dict | None:
    from runtime.ops import daily_pipeline

    try:
        res = daily_pipeline._safe_socket_call(
            market_socket or daily_pipeline.MARKET_SOCKET,
            {'op': 'quote', 'symbol': symbol},
            caller=socket_caller,
            timeout=5.0,
        )
        return res if isinstance(res, dict) and res.get('status') == 'ok' else None
    except (OSError, ValueError, RuntimeError):
        return None


def inspect_symbol_card_tool(
    query: str,
    data_cutoff: str = '',
    render_chart: bool = True,
    *,
    store: Path | None = None,
    pit_db_path: Path | None = None,
    socket_caller=None,
) -> dict:
    """One-shot Korean analyst symbol inspection with chart PNG and inline buttons."""
    from runtime.analysis.daily_scanner import compute_structural_levels
    from runtime.analysis.fundamental import analyze_symbol_fundamentals_from_pit
    from runtime.analysis.pit_reader import DEFAULT_PIT_DB, latest_trading_day, open_readonly
    from runtime.analysis.report_builder import _VETO_KO, _format_strategy_ko, build_symbol_inspect_card, format_mtf_korean
    from runtime.analysis.technical import analyze_symbol_technicals_from_pit
    from runtime.ops import chart_renderer, daily_pipeline, ux_state

    target_store = Path(store).resolve() if store is not None else daily_pipeline.DEFAULT_DAILY_STORE
    db = Path(pit_db_path) if pit_db_path is not None else DEFAULT_PIT_DB
    resolved = ux_state.resolve_symbol(query, db_path=db)
    if resolved is None:
        return {
            'status': 'not_found',
            'query': query,
            'message': f"'{query}'에 해당하는 KRX 종목을 찾지 못했습니다.",
            'order_authorized': False,
        }
    sym = resolved['symbol']
    name = resolved['name']
    conn = open_readonly(db)
    bars: list[dict] = []
    eff_day = data_cutoff.strip()
    if conn is not None:
        try:
            eff_day = latest_trading_day(conn, on_or_before=eff_day) if eff_day else (latest_trading_day(conn) or eff_day)
            if eff_day:
                rows = conn.execute(
                    'SELECT day, open, high, low, close, volume FROM daily_ohlcv WHERE symbol = ? AND day <= ? ORDER BY day DESC LIMIT 60',
                    (sym, eff_day),
                ).fetchall()
                bars = [dict(r) for r in reversed(rows)]
        finally:
            conn.close()

    live_q = _safe_quote_for_symbol(sym, socket_caller=socket_caller)
    cur_px = float((live_q or {}).get('price_krw') or (bars[-1]['close'] if bars else 0) or 0)
    prev_px = float(bars[-2]['close']) if len(bars) >= 2 and float(bars[-2]['close'] or 0) > 0 else cur_px
    chg_pct = round((cur_px / prev_px - 1.0) * 100.0, 2) if prev_px > 0 else 0.0
    if live_q and live_q.get('change_pct') is not None:
        try:
            chg_pct = float(live_q['change_pct'])
        except (ValueError, TypeError):
            pass

    fnd = analyze_symbol_fundamentals_from_pit(sym, eff_day, db_path=db).to_dict() if eff_day else {'verdict': 'UNKNOWN', 'hard_veto_reasons': [], 'rule_ids': []}
    tec = analyze_symbol_technicals_from_pit(sym, eff_day, db_path=db).to_dict() if eff_day else {'verdict': 'UNKNOWN', 'evidence': {}, 'rule_ids': []}
    levels = compute_structural_levels(bars, cur_px if cur_px > 0 else None)

    t_ev = tec.get('evidence') or {}
    mtf_raw = str((t_ev.get('mtf_3role') or {}).get('status') or 'UNCONFIRMED')
    mtf_ko = format_mtf_korean(t_ev.get('mtf_3role'))
    fnd_ko = '통과' if fnd.get('verdict') != 'HARD_VETO' else '주의(재무 차단)'
    veto_list = [_VETO_KO.get(str(v), str(v)) for v in (*(fnd.get('hard_veto_reasons') or []), *(tec.get('hard_veto_reasons') or []))]
    promoted_ids = list(t_ev.get('routing_promoted_ids') or [])
    is_prom = bool(promoted_ids) and not veto_list
    signal_ko = _format_strategy_ko(promoted_ids[0]) if promoted_ids else ('참고 · 관찰' if not veto_list else '주의 · 보류')
    quote_src = 'live_kis' if live_q else 'pit_close'

    real_cash = 0
    try:
        acct = daily_pipeline._read_account_balance(daily_pipeline.EXEC_SOCKET, caller=socket_caller)
        if acct.get('status') == 'ok':
            real_cash = int(float(str(acct.get('cash_krw') or 0).replace(',', '')))
    except (OSError, ValueError, TypeError, RuntimeError):
        real_cash = 0

    card = build_symbol_inspect_card(
        sym,
        name=name,
        cutoff_day=eff_day,
        price_krw=cur_px,
        change_pct=chg_pct,
        quote_source=quote_src,
        fundamental=fnd,
        technical=tec,
        structural_levels=levels,
        real_cash_krw=real_cash,
        sector_name=resolved.get('sector_name', ''),
        market=resolved.get('market', ''),
        is_promoted=is_prom,
        veto_reasons_korean=veto_list,
    )

    chart_path = ''
    media_dir = ''
    if render_chart and eff_day:
        out_png = target_store / 'charts' / eff_day / f'{sym}_inspect.png'
        c_res = chart_renderer.render_symbol_chart_png(
            sym, out_png, cutoff_day=eff_day, pit_db_path=db, levels=levels,
            badges={'mtf': mtf_ko, 'fundamental': fnd_ko}, quote_override=live_q,
        )
        chart_path = str(c_res.get('path') or '')
        if chart_path:
            media_dir = f'MEDIA:{chart_path}'

    detail_lines = [
        f'<b>🔍 상세 근거 · {name}({sym})</b>',
        f'기준일: <code>{eff_day or "미확인"}</code> · 실시간시세: <code>{"연결" if live_q else "종가폴백"}</code>',
        f'재무: <code>{fnd.get("verdict")}</code> / veto=<code>{fnd.get("hard_veto_reasons") or []}</code>',
        f'기술: <code>{tec.get("verdict")}</code> / promoted=<code>{promoted_ids}</code> / mtf=<code>{mtf_raw}</code>',
        f'규칙: <code>{", ".join((list(fnd.get("rule_ids") or []) + list(tec.get("rule_ids") or []))[:12])}</code>',
        '<i>주문 권한 없음 (order_authorized: false)</i>',
    ]
    detail_rec = ux_state.register_pending_action(
        target_store, kind='detail_view', symbol=sym,
        payload={
            'symbol': sym,
            'day': eff_day or datetime.now(KST).date().isoformat(),
            'cutoff_day': eff_day,
            'phase': 'symbol_research',
            'detail_markdown': card['detail_markdown'],
            'report_filename': f'InvestmentOS_종목리포트_{name}_{sym}_{eff_day or "latest"}.md',
            'report_title': f'{name}({sym}) 종목 리서치 요약',
        },
        detail_text='\n'.join(detail_lines), chart_path=chart_path,
    )
    buttons = [[
        {'text': '📝 계획 초안', 'callback_data': f'invos:draft:{sym}'},
        {'text': '🔍 상세 근거', 'callback_data': f'invos:detail:{detail_rec["action_id"]}'},
    ]]
    ux_state.enqueue_reply_ui(target_store, buttons=buttons, caption=f'{name}({sym}) 빠른 실행', chart_path=chart_path)

    return {
        'status': 'ok',
        'symbol': sym,
        'name': name,
        'label': f'{name}({sym})',
        'sector_name': resolved.get('sector_name', ''),
        'price_krw': int(round(cur_px)),
        'price_text': ux_state.format_krw(cur_px),
        'change_pct': chg_pct,
        'quote_source': quote_src,
        'cutoff_day': eff_day,
        'summary_badge': signal_ko,
        'mtf_korean': mtf_ko,
        'fundamental_korean': fnd_ko,
        'is_promoted': is_prom,
        'veto_reasons_korean': veto_list,
        'structural_levels': levels,
        'html_text': card['html_text'],
        'detail_markdown': card['detail_markdown'],
        'detail_action_id': detail_rec['action_id'],
        'chart_path': chart_path,
        'media_directive': media_dir,
        'inline_buttons': buttons,
        'order_authorized': False,
    }


def prepare_plan_card_tool(
    query: str,
    risk_r: float | None = None,
    stop_price_krw: int | None = None,
    entry_cap_krw: int | None = None,
    target_price_krw: int | None = None,
    *,
    initial_protect_stop_krw: int | None = None,
    initial_risk_r: float | None = None,
    enqueue_ui: bool = True,
    store: Path | None = None,
    pit_db_path: Path | None = None,
    socket_caller=None,
) -> dict:
    """Build a single-tier plan draft sized strictly to live Gate D cash & strategy risk cap."""
    from runtime.analysis.daily_scanner import compute_structural_levels
    from runtime.analysis.fundamental import analyze_symbol_fundamentals_from_pit
    from runtime.analysis.pit_reader import DEFAULT_PIT_DB, latest_trading_day, open_readonly
    from runtime.analysis.report_builder import _VETO_KO, _calc_shares, _format_strategy_rationale_ko, build_plan_draft_card, build_symbol_research_markdown
    from runtime.analysis.technical import analyze_symbol_technicals_from_pit
    from runtime.ops import counter_thesis, daily_pipeline, ux_state

    target_store = Path(store).resolve() if store is not None else daily_pipeline.DEFAULT_DAILY_STORE
    db = Path(pit_db_path) if pit_db_path is not None else DEFAULT_PIT_DB
    resolved = ux_state.resolve_symbol(query, db_path=db)
    if resolved is None:
        return {'status': 'not_found', 'query': query, 'order_authorized': False}
    sym, name = resolved['symbol'], resolved['name']

    r_val = max(0.1, min(2.0, float(risk_r if risk_r is not None else 0.5)))
    conn = open_readonly(db)
    bars: list[dict] = []
    eff_day = ''
    if conn is not None:
        try:
            eff_day = latest_trading_day(conn) or ''
            if eff_day:
                rows = conn.execute(
                    'SELECT day, open, high, low, close, volume FROM daily_ohlcv WHERE symbol = ? AND day <= ? ORDER BY day DESC LIMIT 30',
                    (sym, eff_day),
                ).fetchall()
                bars = [dict(r) for r in reversed(rows)]
        finally:
            conn.close()

    live_q = _safe_quote_for_symbol(sym, socket_caller=socket_caller)
    cur_px = float((live_q or {}).get('price_krw') or (bars[-1]['close'] if bars else 0) or 0)
    prev_px = float(bars[-2]['close']) if len(bars) >= 2 and float(bars[-2]['close'] or 0) > 0 else cur_px
    chg_pct = round((cur_px / prev_px - 1.0) * 100.0, 2) if prev_px > 0 else 0.0
    if live_q and live_q.get('change_pct') is not None:
        try:
            chg_pct = float(live_q['change_pct'])
        except (ValueError, TypeError):
            pass
    levels = compute_structural_levels(bars, cur_px if cur_px > 0 else None)

    cap_px = int(entry_cap_krw or levels.get('entry_cap_krw') or round(cur_px))
    stop_px = int(stop_price_krw or levels.get('protect_stop_krw') or round(cap_px * 0.95))
    if stop_px >= cap_px:
        stop_px = max(1, int(round(cap_px * 0.95)))
    tgt_px = int(target_price_krw or levels.get('target_1_krw') or round(cap_px + 2.5 * (cap_px - stop_px)))
    stop_pct = round((stop_px / cap_px - 1.0) * 100.0, 1) if cap_px > 0 else 0.0
    tgt_pct = round((tgt_px / cap_px - 1.0) * 100.0, 1) if cap_px > 0 else 0.0

    acct = daily_pipeline._read_account_balance(daily_pipeline.EXEC_SOCKET, caller=socket_caller)
    try:
        real_cash = int(float(str(acct.get('cash_krw') or 0).replace(',', ''))) if acct.get('status') == 'ok' else 0
    except (ValueError, TypeError):
        real_cash = 0

    real_qty, real_loss, real_cost = _calc_shares(real_cash, r_val, cap_px, stop_px) if real_cash > 0 else (0, 0, 0)
    real_weight = round((real_cost / real_cash) * 100.0, 1) if real_cash > 0 else 0.0
    risk_budget = int(real_cash * 0.015 * r_val)
    per_share_risk = max(1, cap_px - stop_px)

    fnd: dict = {}
    tec: dict = {}
    if eff_day:
        try:
            fnd = analyze_symbol_fundamentals_from_pit(sym, eff_day, db_path=db).to_dict()
            tec = analyze_symbol_technicals_from_pit(sym, eff_day, db_path=db).to_dict()
        except (OSError, ValueError, RuntimeError, TypeError):
            fnd, tec = {}, {}
    veto_list = [_VETO_KO.get(str(v), str(v)) for v in (*(fnd.get('hard_veto_reasons') or []), *(tec.get('hard_veto_reasons') or []))]
    matched_pols = list(((tec.get('evidence') or {}).get('matched_strategy_policies') or []))
    is_prom = bool(((tec.get('evidence') or {}).get('routing_promoted_ids') or [])) and not veto_list
    if risk_r is None and matched_pols:
        max_cap_r = max(float(p.get('routing_risk_cap_r', 0.25)) for p in matched_pols)
        r_val = 0.25 if max_cap_r <= 0.25 else 0.5
    brake = ux_state.evaluate_emergency_brake(target_store)
    if risk_r is None and float(brake.get('sizing_multiplier', 1.0)) < 1.0:
        r_val = round(max(0.125, r_val * float(brake['sizing_multiplier'])), 3)
    real_qty, real_loss, real_cost = _calc_shares(real_cash, r_val, cap_px, stop_px) if real_cash > 0 else (0, 0, 0)
    real_weight = round((real_cost / real_cash) * 100.0, 1) if real_cash > 0 else 0.0
    risk_budget = int(real_cash * 0.015 * r_val)

    prom_ids_plan = list(((tec.get('evidence') or {}).get('routing_promoted_ids') or []))
    strat_rationale = _format_strategy_rationale_ko(str(prom_ids_plan[0])) if prom_ids_plan else ''
    ct_bullets: list[str] = []
    if eff_day:
        try:
            ct_res = counter_thesis.generate_counter_thesis(
                sym,
                name=name,
                day_iso=eff_day,
                fundamental=fnd,
                technical=tec,
                structural_levels=levels,
                store=target_store,
            )
            ct_bullets = list(ct_res.get('bullets') or [])[:2]
        except Exception:
            ct_bullets = []

    plan_levels = {
        **levels,
        'entry_cap_krw': cap_px,
        'protect_stop_krw': stop_px,
        'target_1_krw': tgt_px,
        'stop_pct': stop_pct,
        'target_pct': tgt_pct,
    }
    sym_md = build_symbol_research_markdown(
        sym,
        name=name,
        cutoff_day=eff_day,
        price_krw=cur_px,
        change_pct=chg_pct,
        quote_source='live_kis' if live_q else 'pit_close',
        fundamental=fnd,
        technical=tec,
        structural_levels=plan_levels,
        real_cash_krw=real_cash,
        risk_r=r_val,
        sector_name=resolved.get('sector_name', ''),
        market=resolved.get('market', ''),
        is_promoted=is_prom,
        veto_reasons_korean=veto_list,
    )

    draft_payload = {
        'symbol': sym,
        'name': name,
        'day': eff_day or datetime.now(KST).date().isoformat(),
        'close_krw': int(round(cur_px)) if cur_px > 0 else 0,
        'risk_r': r_val,
        'real_cash_krw': real_cash,
        'entry_cap_krw': cap_px,
        'protect_stop_krw': stop_px,
        'target_1_krw': tgt_px,
        'stop_pct': stop_pct,
        'target_pct': tgt_pct,
        'real_qty': real_qty,
        'real_max_loss_krw': real_loss,
        'real_total_cost_krw': real_cost,
        'real_weight_pct': real_weight,
        'risk_budget_krw': risk_budget,
        'risk_per_share_krw': per_share_risk,
        'initial_protect_stop_krw': int(initial_protect_stop_krw or stop_px),
        'initial_risk_r': float(initial_risk_r if initial_risk_r is not None else r_val),
        'counter_thesis': ct_bullets,
        'strategy_rationale': strat_rationale,
        'expires_at': '다음 거래일 장 마감 (15:30 KST)',
        'order_authorized': False,
    }
    for _k in ('max_entry_gap_pct', 'cancel_above_open_krw', 'partial_tp1_krw', 'partial_tp1_fraction', 'time_stop_bars'):
        if levels.get(_k) is not None:
            draft_payload[_k] = levels[_k]
    rec = ux_state.register_pending_action(
        target_store, kind='plan_freeze', symbol=sym, payload=draft_payload, ttl_minutes=30,
    )
    detail_rec = ux_state.register_pending_action(
        target_store,
        kind='detail_view',
        symbol=sym,
        payload={
            'symbol': sym,
            'day': eff_day or datetime.now(KST).date().isoformat(),
            'phase': 'symbol_research',
            'detail_markdown': sym_md,
            'report_filename': f'InvestmentOS_종목리포트_{name}_{sym}_{eff_day or "latest"}.md',
            'report_title': f'{name}({sym}) 종목 리서치 요약',
        },
        detail_text=(
            f'<b>🔍 계획 초안 상세 · {name}({sym})</b>\n'
            f'리스크: <code>{r_val}R</code> · 상한: <code>{cap_px:,}</code> · 손절: <code>{stop_px:,}</code>\n'
            '<i>주문 권한 없음 (order_authorized: false)</i>'
        ),
        ttl_minutes=240,
    )
    card = build_plan_draft_card(
        draft_payload,
        action_id=rec['action_id'],
        detail_action_id=detail_rec['action_id'],
        detail_markdown=sym_md,
    )
    ux_state.update_pending_action(target_store, rec['action_id'], detail_text=card['detail_text'])
    if enqueue_ui:
        ux_state.enqueue_reply_ui(
            target_store, buttons=card['inline_buttons'], caption=f'{name}({sym}) 계획 확정',
        )
    return {
        'status': 'ok',
        'action_id': rec['action_id'],
        'detail_action_id': detail_rec['action_id'],
        'draft': draft_payload,
        'html_text': card['html_text'],
        'inline_buttons': card['inline_buttons'],
        'order_authorized': False,
    }


def get_daily_executive_brief_tool(
    phase: str = 'pre_open',
    day: str = '',
    *,
    store: Path | None = None,
    pit_db_path: Path | None = None,
    socket_caller=None,
) -> dict:
    """One-shot conversational daily executive brief (queues inline buttons & chart PNGs)."""
    from runtime.ops import daily_pipeline, ux_state

    target_store = Path(store).resolve() if store is not None else daily_pipeline.DEFAULT_DAILY_STORE
    target_day = day.strip() or None
    if phase == 'post_close':
        res = daily_pipeline.run_post_close_review(
            target_store, target_day, socket_caller=socket_caller,
            notify=False, pit_db_path=pit_db_path, executive_mode=True, force_holiday=True,
        )
    else:
        res = daily_pipeline.run_pre_open_brief(
            target_store, target_day, socket_caller=socket_caller,
            notify=False, pit_db_path=pit_db_path, executive_mode=True, force_holiday=True,
            prefer_cached_ingest=True,
        )
    ec = res.get('executive_card') or {}
    if ec.get('inline_buttons'):
        ux_state.enqueue_reply_ui(
            target_store, buttons=ec['inline_buttons'], caption='브리핑 빠른 실행',
            chart_path=(ec.get('chart_paths') or [''])[0],
        )
    return {
        'status': 'ok',
        'phase': phase,
        'day': res.get('day'),
        'html_text': ec.get('html_text', ''),
        'inline_buttons': ec.get('inline_buttons', []),
        'chart_paths': ec.get('chart_paths', []),
        'media_directive': f'MEDIA:{ec["chart_paths"][0]}' if ec.get('chart_paths') else '',
        'order_authorized': False,
    }


def manage_ux_action_tool(
    action: str,
    action_id: str = '',
    note: str = '',
    risk_r: float | None = None,
    stop_price_krw: int | None = None,
    backlog_id: str = '',
    *,
    store: Path | None = None,
    backlog_root: Path | None = None,
) -> dict:
    """Manage pending drafts, freezes, reviews, and backlog triage."""
    from runtime.ops import daily_pipeline, ux_state

    target_store = Path(store).resolve() if store is not None else daily_pipeline.DEFAULT_DAILY_STORE
    act = str(action or '').strip()

    if act == 'revise_active':
        rec = ux_state.get_pending_action(target_store, action_id)
        if not rec:
            return {'status': 'not_found', 'reason': 'action expired or missing', 'order_authorized': False}
        payload = dict(rec.get('payload') or {})
        if rec.get('kind') == 'plan_freeze':
            orig_stop = int(payload.get('initial_protect_stop_krw') or payload.get('protect_stop_krw') or 0)
            orig_r = float(payload.get('initial_risk_r') or payload.get('risk_r') or 0.5)
            if (stop_price_krw is not None and orig_stop > 0 and int(stop_price_krw) < orig_stop) or (
                risk_r is not None and float(risk_r) > orig_r + 1e-6
            ):
                return {
                    'status': 'rule_blocked',
                    'reason': 'stop_lower_or_size_increase_blocked',
                    'message_ko': '🛡 원칙 보호: 손절선을 처음보다 낮추거나 비중을 늘릴 수 없어요. (손절 올리기·비중 줄이기만 가능)',
                    'order_authorized': False,
                }
            return prepare_plan_card_tool(
                str(payload.get('symbol') or rec.get('symbol') or ''),
                risk_r=float(risk_r if risk_r is not None else payload.get('risk_r', 0.5)),
                stop_price_krw=stop_price_krw,
                entry_cap_krw=payload.get('entry_cap_krw'),
                target_price_krw=payload.get('target_1_krw'),
                initial_protect_stop_krw=orig_stop if orig_stop > 0 else None,
                initial_risk_r=orig_r,
                store=target_store,
            )
        if rec.get('kind') == 'post_close_review':
            payload['note'] = note.strip()
            ux_state.update_pending_action(target_store, action_id, payload=payload, ttl_minutes=720)
            return {'status': 'ok', 'action_id': action_id, 'note': payload['note'], 'order_authorized': False}
        return {'status': 'invalid_request', 'reason': f'unsupported kind: {rec.get("kind")}', 'order_authorized': False}

    if act == 'rest_day':
        day_iso = str(note or datetime.now(KST).date().isoformat()).strip()
        res = ux_state.set_rest_day(target_store, day_iso)
        return {'status': 'ok', **res, 'order_authorized': False}

    if act == 'confirm_freeze':
        rec = ux_state.get_pending_action(target_store, action_id)
        if not rec or rec.get('kind') != 'plan_freeze':
            return {'status': 'not_found', 'reason': 'plan_freeze action missing or expired', 'order_authorized': False}
        payload = dict(rec.get('payload') or {})
        path = ux_state.save_frozen_plan_record(target_store, str(payload.get('day') or datetime.now(KST).date().isoformat()), payload)
        ux_state.update_pending_action(target_store, action_id, status='confirmed')
        return {'status': 'ok', 'frozen_path': str(path), 'order_authorized': False}

    if act == 'confirm_review':
        rec = ux_state.get_pending_action(target_store, action_id)
        if not rec or rec.get('kind') != 'post_close_review':
            return {'status': 'not_found', 'reason': 'post_close_review action missing or expired', 'order_authorized': False}
        payload = dict(rec.get('payload') or {})
        adherence = 'deviation' if '이탈' in note else 'followed'
        rev_day = str(payload.get('day') or datetime.now(KST).date().isoformat())
        review_rec = {'adherence': adherence, 'note': note.strip() or payload.get('note', ''), 'is_rest_day': ux_state.is_rest_day(target_store, rev_day)}
        path = ux_state.save_post_close_review_record(target_store, rev_day, review_rec)
        ux_state.sync_daily_review_to_weekly_ledger(target_store, rev_day, review_rec)
        ux_state.update_pending_action(target_store, action_id, status='confirmed')
        return {
            'status': 'ok',
            'day': rev_day,
            'review_path': str(path),
            'outcome_reveal_html': payload.get('outcome_reveal_html', ''),
            'outcome_reveal_markdown': payload.get('outcome_reveal_markdown', ''),
            'order_authorized': False,
        }

    if act == 'cancel':
        ux_state.update_pending_action(target_store, action_id, status='cancelled')
        return {'status': 'ok', 'action_id': action_id, 'order_authorized': False}

    if act in {'backlog_accept', 'backlog_reject'}:
        if not backlog_id.strip():
            return {'status': 'invalid_request', 'reason': 'backlog_id required', 'order_authorized': False}
        new_status = 'accepted' if act == 'backlog_accept' else 'rejected'
        b_root = Path(backlog_root).resolve() if backlog_root is not None else lessons_backlog.DEFAULT_BACKLOG_ROOT
        try:
            item = lessons_backlog.transition_backlog_item(
                b_root, backlog_id.strip(), new_status, actor='cio_telegram', reason=note.strip() or new_status
            )
            return {'status': 'ok', 'item': item, 'code_edit_authorized': False, 'order_authorized': False}
        except (OSError, ValueError) as exc:
            return {'status': 'invalid_request', 'reason': str(exc), 'code_edit_authorized': False, 'order_authorized': False}

    return {'status': 'invalid_request', 'reason': f'unknown action: {act}', 'order_authorized': False}


if __name__ == '__main__':
    main()
