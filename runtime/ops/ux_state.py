"""Pure-stdlib UX state store, Korean symbol resolver, and KRX holiday guard.

Manages:
- Native Korean symbol resolution against `pit.sqlite3` `symbols_meta`
- KRX holiday/weekend silence checks (`is_krx_open_day`)
- Private (`0600`) `<store>/ux_state.json` holding 30-min TTL pending actions,
  active natural-language edit pointer, intraday alert cooldown/mute,
  and conversational inline-button sidechannel (`enqueue_reply_ui` / `pop_fresh_reply_ui`)
- Ledger writers for frozen plans, dual-blind post-close reviews, and intraday decisions

Never authorizes orders (`order_authorized: False`).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import secrets
import sqlite3
from typing import Any, Callable

from runtime.analysis.pit_reader import DEFAULT_PIT_DB, open_readonly
from runtime.broker import ipc as _ipc
from runtime.broker.kis_market_service import ADDRESS as MARKET_SOCKET
from runtime.core.common import SEOUL, locked, now, read, session, timestamp, write

DEFAULT_ACTION_TTL_MINUTES = 30
DEFAULT_ALERT_COOLDOWN_MINUTES = 30

ALLOWED_ACTION_KINDS = frozenset({
    "plan_freeze",
    "post_close_review",
    "cio_decision",
    "backlog_triage",
    "detail_view",
    "intraday_alert",
})

_ALIASES: dict[str, str] = {
    "삼전": "005930",
    "삼성전자": "005930",
    "삼성": "005930",
    "하닉": "000660",
    "하이닉스": "000660",
    "sk하이닉스": "000660",
    "현차": "005380",
    "현대차": "005380",
    "현대자동차": "005380",
    "네이버": "035420",
    "naver": "035420",
    "카카오": "035720",
    "카뱅": "323410",
    "카카오뱅크": "323410",
    "에코프로": "086520",
    "한화에어로": "012450",
    "한화에어로스페이스": "012450",
    "기아": "000270",
    "기아차": "000270",
    "셀트리온": "068270",
    "kb금융": "105560",
    "포스코홀딩스": "005490",
    "posco홀딩스": "005490",
    "lg엔솔": "373220",
    "lg에너지솔루션": "373220",
}

_FIXED_HOLIDAYS_MM_DD = frozenset({
    "01-01",
    "03-01",
    "05-01",
    "05-05",
    "06-06",
    "08-15",
    "10-03",
    "10-09",
    "12-25",
    "12-31",
})

_SYMBOL_META_CACHE: dict[str, list[dict[str, Any]]] = {}


def _load_symbol_meta(db_path: Path | None = None) -> list[dict[str, Any]]:
    target = Path(db_path) if db_path is not None else DEFAULT_PIT_DB
    if not target.is_file():
        return []
    key = str(target.resolve())
    try:
        mtime = target.stat().st_mtime_ns
    except OSError:
        mtime = 0
    cache_key = f"{key}:{mtime}"
    if cache_key in _SYMBOL_META_CACHE:
        return _SYMBOL_META_CACHE[cache_key]
    conn = open_readonly(target)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT symbol, name, market, sector_name, is_delisted FROM symbols_meta ORDER BY is_delisted ASC, symbol ASC"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    items = [
        {
            "symbol": str(r["symbol"]),
            "name": str(r["name"] or r["symbol"]),
            "market": str(r["market"] or ""),
            "sector_name": str(r["sector_name"] or ""),
            "is_delisted": int(r["is_delisted"] or 0),
        }
        for r in rows
    ]
    _SYMBOL_META_CACHE.clear()
    _SYMBOL_META_CACHE[cache_key] = items
    return items


def _normalize_query(raw: str) -> str:
    return re.sub(r"[\s\(\)\[\]·_-]+", "", raw.strip()).lower()


def resolve_symbol(query: str, *, db_path: Path | None = None) -> dict[str, Any] | None:
    """Resolve a 6-digit KRX code, Korean name, or common alias via `symbols_meta`."""
    if not isinstance(query, str) or not query.strip():
        return None
    stripped = query.strip()
    meta = _load_symbol_meta(db_path)
    by_code = {row["symbol"]: row for row in meta}

    # 1. Exact 6-digit code
    code_match = re.search(r"\b([0-9]{6})\b", stripped)
    if code_match:
        code = code_match.group(1)
        if code in by_code:
            return dict(by_code[code])
        return {"symbol": code, "name": code, "market": "", "sector_name": "", "is_delisted": 0}

    norm = _normalize_query(stripped)
    if not norm:
        return None

    # 2. Alias map (live priority)
    if norm in _ALIASES:
        code = _ALIASES[norm]
        if code in by_code:
            return dict(by_code[code])
        return {"symbol": code, "name": stripped, "market": "", "sector_name": "", "is_delisted": 0}

    # 3. Exact name match (is_delisted=0 prioritized by query ordering)
    for row in meta:
        if _normalize_query(row["name"]) == norm:
            return dict(row)

    # 4. Prefix / substring match (prefer listed and shorter names)
    candidates = [
        row for row in meta
        if norm in _normalize_query(row["name"])
    ]
    if candidates:
        candidates.sort(key=lambda r: (r["is_delisted"], not _normalize_query(r["name"]).startswith(norm), len(r["name"]), r["symbol"]))
        return dict(candidates[0])
    return None


def build_symbol_name_map(symbols: list[str] | tuple[str, ...], *, db_path: Path | None = None) -> dict[str, str]:
    meta = _load_symbol_meta(db_path)
    by_code = {row["symbol"]: row["name"] for row in meta}
    return {str(s): by_code.get(str(s), str(s)) for s in symbols}


def format_symbol_label(symbol: str, *, db_path: Path | None = None, names: dict[str, str] | None = None) -> str:
    code = str(symbol).strip()
    if names and code in names and names[code] and names[code] != code:
        return f"{names[code]}({code})"
    resolved = resolve_symbol(code, db_path=db_path)
    if resolved and resolved.get("name") and resolved["name"] != code:
        return f"{resolved['name']}({code})"
    return code


def format_krw(value: int | float | str | Decimal | None, *, compact_man: bool = False) -> str:
    """Format KRW amount with commas; returns '미확인' when missing."""
    if value is None or value == "":
        return "미확인"
    try:
        num = int(Decimal(str(value).replace(",", "").strip()).to_integral_value())
    except (InvalidOperation, ValueError, TypeError):
        return "미확인"
    if compact_man and abs(num) >= 10_000 and num % 10_000 == 0:
        return f"{num // 10_000:,}만 원"
    return f"{num:,}원"


def is_krx_open_day(
    day_iso: str,
    *,
    market_socket: str | Path = MARKET_SOCKET,
    caller: Callable[[str | Path, dict], dict] | None = None,
) -> tuple[bool, str]:
    """Return `(is_open, reason)`. Fails closed to fixed holiday set when socket unavailable."""
    day_str = session(day_iso)
    dt = date.fromisoformat(day_str)
    if dt.weekday() >= 5:
        return False, "weekend"
    mm_dd = day_str[5:]
    # Check local KIS calendar socket first (expects YYYY-MM-DD)
    payload = {"op": "calendar_day", "date": day_str}
    try:
        if caller is not None:
            reply = caller(market_socket, payload)
        else:
            reply = _ipc.call_unix_socket(market_socket, payload, timeout=5.0, validate_status=True)
        if isinstance(reply, dict) and reply.get("status") == "ok":
            open_flag = reply.get("market_open_day")
            opnd_yn = str(reply.get("opnd_yn") or "").upper()
            if open_flag is False or opnd_yn == "N":
                return False, "krx_holiday"
            if open_flag is True or opnd_yn == "Y":
                return True, "krx_open"
    except (OSError, ValueError, RuntimeError):
        pass
    if mm_dd in _FIXED_HOLIDAYS_MM_DD:
        return False, "fixed_holiday_fallback"
    return True, "weekday_open_fallback"


def previous_open_day(
    day_iso: str,
    *,
    pit_db_path: Path | None = None,
    market_socket: str | Path = MARKET_SOCKET,
    caller: Callable[[str | Path, dict], dict] | None = None,
) -> str:
    """Return the most recent prior KRX open trading day (skips weekends & holidays)."""
    cursor = date.fromisoformat(session(day_iso)) - timedelta(days=1)
    for _ in range(14):
        cand = cursor.isoformat()
        is_open, _reason = is_krx_open_day(cand, market_socket=market_socket, caller=caller)
        if is_open:
            return cand
        cursor -= timedelta(days=1)
    # Fallback to PIT DB latest trading day strictly before day_iso
    conn = open_readonly(pit_db_path)
    if conn is not None:
        try:
            row = conn.execute(
                "SELECT MAX(day) AS d FROM daily_ohlcv WHERE day < ?",
                (session(day_iso),),
            ).fetchone()
            if row and row["d"]:
                return str(row["d"])
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    return (date.fromisoformat(session(day_iso)) - timedelta(days=1)).isoformat()


def _state_path(store: Path) -> Path:
    return Path(store).resolve() / "ux_state.json"


def _empty_state() -> dict[str, Any]:
    return {
        "schema_version": "2.3",
        "pending_actions": {},
        "active_edits": {},
        "intraday_alerts": {},
        "intraday_mutes": {},
        "reply_ui_queue": [],
        "order_authorized": False,
    }


def _load_state_unlocked(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return _empty_state()
    try:
        data = read(path)
        if not isinstance(data, dict):
            return _empty_state()
        base = _empty_state()
        base.update(data)
        base["order_authorized"] = False
        return base
    except (OSError, ValueError):
        return _empty_state()


def _save_state_unlocked(path: Path, state: dict[str, Any]) -> None:
    state["order_authorized"] = False
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    write(path, state)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _gc_expired(state: dict[str, Any], ref_dt: datetime) -> None:
    actions = state.get("pending_actions") or {}
    keep_actions: dict[str, Any] = {}
    for aid, rec in actions.items():
        if not isinstance(rec, dict):
            continue
        exp = rec.get("expires_at")
        try:
            if exp and timestamp(exp) <= ref_dt:
                continue
        except ValueError:
            continue
        keep_actions[aid] = rec
    state["pending_actions"] = keep_actions

    edits = state.get("active_edits") or {}
    keep_edits: dict[str, Any] = {}
    for cid, rec in edits.items():
        if not isinstance(rec, dict):
            continue
        exp = rec.get("expires_at")
        try:
            if exp and timestamp(exp) <= ref_dt:
                continue
        except ValueError:
            continue
        if rec.get("action_id") in keep_actions:
            keep_edits[cid] = rec
    state["active_edits"] = keep_edits


def register_pending_action(
    store: Path,
    *,
    kind: str,
    payload: dict[str, Any],
    detail_text: str = "",
    symbol: str = "",
    chart_path: str = "",
    ttl_minutes: int = DEFAULT_ACTION_TTL_MINUTES,
    at: str | None = None,
) -> dict[str, Any]:
    if kind not in ALLOWED_ACTION_KINDS:
        raise ValueError(f"invalid action kind: {kind}")
    ref_iso = at or now()
    ref_dt = timestamp(ref_iso)
    exp_iso = (ref_dt + timedelta(minutes=max(1, int(ttl_minutes)))).astimezone(SEOUL).isoformat()
    action_id = secrets.token_hex(5)  # 10 hex chars
    record = {
        "action_id": action_id,
        "kind": kind,
        "symbol": str(symbol or ""),
        "payload": dict(payload or {}),
        "detail_text": str(detail_text or ""),
        "chart_path": str(chart_path or ""),
        "status": "pending",
        "created_at": ref_iso,
        "expires_at": exp_iso,
        "order_authorized": False,
    }
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        _gc_expired(st, ref_dt)
        st["pending_actions"][action_id] = record
        _save_state_unlocked(path, st)
    return record


def get_pending_action(store: Path, action_id: str, *, at: str | None = None) -> dict[str, Any] | None:
    if not isinstance(action_id, str) or not action_id.strip():
        return None
    ref_dt = timestamp(at or now())
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        _gc_expired(st, ref_dt)
        rec = st["pending_actions"].get(action_id.strip())
        _save_state_unlocked(path, st)
        return dict(rec) if isinstance(rec, dict) else None


def update_pending_action(
    store: Path,
    action_id: str,
    *,
    status: str | None = None,
    payload: dict[str, Any] | None = None,
    detail_text: str | None = None,
    ttl_minutes: int | None = None,
    at: str | None = None,
) -> dict[str, Any] | None:
    ref_iso = at or now()
    ref_dt = timestamp(ref_iso)
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        _gc_expired(st, ref_dt)
        rec = st["pending_actions"].get(action_id)
        if not isinstance(rec, dict):
            return None
        if status is not None:
            rec["status"] = status
        if payload is not None:
            rec["payload"] = dict(payload)
        if detail_text is not None:
            rec["detail_text"] = str(detail_text)
        if ttl_minutes is not None:
            rec["expires_at"] = (ref_dt + timedelta(minutes=max(1, int(ttl_minutes)))).astimezone(SEOUL).isoformat()
        rec["updated_at"] = ref_iso
        rec["order_authorized"] = False
        st["pending_actions"][action_id] = rec
        _save_state_unlocked(path, st)
        return dict(rec)


def set_active_edit(
    store: Path,
    chat_id: str | int,
    action_id: str,
    *,
    ttl_minutes: int = DEFAULT_ACTION_TTL_MINUTES,
    at: str | None = None,
) -> dict[str, Any] | None:
    ref_iso = at or now()
    ref_dt = timestamp(ref_iso)
    exp_iso = (ref_dt + timedelta(minutes=max(1, int(ttl_minutes)))).astimezone(SEOUL).isoformat()
    cid = str(chat_id)
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        _gc_expired(st, ref_dt)
        if action_id not in st["pending_actions"]:
            return None
        entry = {"action_id": action_id, "set_at": ref_iso, "expires_at": exp_iso}
        st["active_edits"][cid] = entry
        _save_state_unlocked(path, st)
        return entry


def get_active_edit(store: Path, chat_id: str | int, *, at: str | None = None) -> dict[str, Any] | None:
    ref_dt = timestamp(at or now())
    cid = str(chat_id)
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        _gc_expired(st, ref_dt)
        entry = st["active_edits"].get(cid)
        if not isinstance(entry, dict):
            return None
        rec = st["pending_actions"].get(entry.get("action_id", ""))
        if not isinstance(rec, dict):
            return None
        return {**entry, "action": dict(rec)}


def clear_active_edit(store: Path, chat_id: str | int) -> None:
    cid = str(chat_id)
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        if cid in st["active_edits"]:
            st["active_edits"].pop(cid, None)
            _save_state_unlocked(path, st)


def should_emit_intraday_alert(
    store: Path,
    *,
    day_iso: str,
    symbol: str,
    alert_kind: str,
    state_key: str,
    cooldown_minutes: int = DEFAULT_ALERT_COOLDOWN_MINUTES,
    at: str | None = None,
) -> bool:
    """Return True iff not muted today and outside cooldown window for same state."""
    ref_dt = timestamp(at or now())
    day = session(day_iso)
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        day_mutes = (st.get("intraday_mutes") or {}).get(day) or []
        if f"{symbol}:{alert_kind}" in day_mutes or f"{symbol}:*" in day_mutes:
            return False
        alert_key = f"{day}:{symbol}:{alert_kind}"
        prev = (st.get("intraday_alerts") or {}).get(alert_key)
        if isinstance(prev, dict):
            if prev.get("state_key") == state_key:
                try:
                    last_dt = timestamp(prev["sent_at"])
                    if (ref_dt - last_dt).total_seconds() < cooldown_minutes * 60:
                        return False
                except (KeyError, ValueError):
                    pass
    return True


def record_intraday_alert_sent(
    store: Path,
    *,
    day_iso: str,
    symbol: str,
    alert_kind: str,
    state_key: str,
    at: str | None = None,
) -> None:
    ref_iso = at or now()
    day = session(day_iso)
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        st.setdefault("intraday_alerts", {})[f"{day}:{symbol}:{alert_kind}"] = {
            "state_key": state_key,
            "sent_at": ref_iso,
        }
        _save_state_unlocked(path, st)


def mute_intraday_today(
    store: Path,
    *,
    day_iso: str,
    symbol: str,
    alert_kind: str = "",
) -> None:
    day = session(day_iso)
    token = f"{symbol}:{alert_kind}" if alert_kind else f"{symbol}:*"
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        mutes = st.setdefault("intraday_mutes", {})
        arr = list(mutes.get(day) or [])
        if token not in arr:
            arr.append(token)
        mutes[day] = arr
        _save_state_unlocked(path, st)


def enqueue_reply_ui(
    store: Path,
    *,
    buttons: list[list[dict[str, str]]],
    caption: str = "",
    chart_path: str = "",
    at: str | None = None,
) -> dict[str, Any]:
    """Queue inline buttons from unshare-isolated MCP tool for plugin `on_stream_end`."""
    ref_iso = at or now()
    item = {
        "buttons": buttons,
        "caption": str(caption or "빠른 실행"),
        "chart_path": str(chart_path or ""),
        "queued_at": ref_iso,
        "order_authorized": False,
    }
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        q = list(st.get("reply_ui_queue") or [])
        q.append(item)
        st["reply_ui_queue"] = q[-5:]
        _save_state_unlocked(path, st)
    return item


def pop_fresh_reply_ui(
    store: Path,
    *,
    max_age_seconds: int = 90,
    at: str | None = None,
) -> dict[str, Any] | None:
    ref_dt = timestamp(at or now())
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        q = list(st.get("reply_ui_queue") or [])
        if not q:
            return None
        st["reply_ui_queue"] = []
        _save_state_unlocked(path, st)
    for item in reversed(q):
        try:
            q_dt = timestamp(item["queued_at"])
            if (ref_dt - q_dt).total_seconds() <= max_age_seconds:
                return item
        except (KeyError, ValueError, TypeError):
            continue
    return None


def save_frozen_plan_record(store: Path, day_iso: str, draft_payload: dict[str, Any]) -> Path:
    day = session(day_iso)
    store_p = Path(store).resolve()
    target = store_p / "frozen_plans" / f"{day}.json"
    record = {
        **dict(draft_payload),
        "day": day,
        "status": "frozen_research_only",
        "frozen_at": now(),
        "order_authorized": False,
    }
    with locked(target.parent):
        write(target, record)
    if record.get("symbol"):
        save_active_plan(store_p, record)
    return target


def _active_plans_path(store: Path) -> Path:
    return Path(store).resolve() / "active_plans.json"


def save_active_plan(store: Path, plan_payload: dict[str, Any]) -> dict[str, Any]:
    """Upsert a symbol-keyed active swing plan (persists multi-symbol & multi-day)."""
    sym = str(plan_payload.get("symbol") or "").strip()
    if not sym:
        return {}
    path = _active_plans_path(store)
    rec = {
        **dict(plan_payload),
        "symbol": sym,
        "status": "active",
        "updated_at": now(),
        "order_authorized": False,
    }
    with locked(path.parent):
        cur: dict[str, Any] = {"schema_version": "2.9", "plans": {}, "order_authorized": False}
        if path.is_file():
            try:
                loaded = read(path)
                if isinstance(loaded, dict) and isinstance(loaded.get("plans"), dict):
                    cur = loaded
            except (OSError, ValueError):
                pass
        plans = dict(cur.get("plans") or {})
        plans[sym] = rec
        cur["plans"] = plans
        cur["order_authorized"] = False
        write(path, cur)
    return rec


def load_active_plans(store: Path) -> dict[str, dict[str, Any]]:
    """Load all active multi-day swing plans keyed by symbol."""
    path = _active_plans_path(store)
    if not path.is_file():
        return {}
    try:
        loaded = read(path)
        plans = loaded.get("plans") if isinstance(loaded, dict) else None
        return {str(k): dict(v) for k, v in plans.items() if isinstance(v, dict)} if isinstance(plans, dict) else {}
    except (OSError, ValueError):
        return {}


def close_active_plan(store: Path, symbol: str) -> bool:
    """Remove a closed symbol from `active_plans.json`."""
    sym = str(symbol or "").strip()
    path = _active_plans_path(store)
    if not sym or not path.is_file():
        return False
    with locked(path.parent):
        try:
            loaded = read(path)
        except (OSError, ValueError):
            return False
        plans = dict((loaded or {}).get("plans") or {})
        if sym not in plans:
            return False
        plans.pop(sym, None)
        loaded["plans"] = plans
        loaded["order_authorized"] = False
        write(path, loaded)
    return True


def sync_daily_review_to_weekly_ledger(
    store: Path,
    day_iso: str,
    review_payload: dict[str, Any],
) -> Path:
    """Mirror confirmed Telegram daily review into a weekly-review-compatible JSONL log."""
    day = session(day_iso)
    dt = date.fromisoformat(day)
    iso = dt.isocalendar()
    week_key = f"{iso.year}-W{iso.week:02d}"
    target = Path(store).resolve() / "weekly_reviews_feed" / f"{week_key}.jsonl"
    rec = {
        "day": day,
        "week_key": week_key,
        "adherence": str(review_payload.get("adherence") or "followed"),
        "note": str(review_payload.get("note") or ""),
        "is_rest_day": bool(review_payload.get("is_rest_day", False)),
        "recorded_at": now(),
        "order_authorized": False,
    }
    with locked(target.parent):
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        try:
            target.chmod(0o600)
        except OSError:
            pass
    return target


def load_frozen_plan_record(store: Path, day_iso: str) -> dict[str, Any] | None:
    day = session(day_iso)
    target = Path(store).resolve() / "frozen_plans" / f"{day}.json"
    if not target.is_file():
        return None
    try:
        data = read(target)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def save_post_close_review_record(store: Path, day_iso: str, review_payload: dict[str, Any]) -> Path:
    day = session(day_iso)
    target = Path(store).resolve() / "post_close_reviews" / f"{day}.json"
    record = {
        **dict(review_payload),
        "day": day,
        "recorded_at": now(),
        "order_authorized": False,
    }
    with locked(target.parent):
        write(target, record)
    return target


def save_intraday_decision_record(store: Path, day_iso: str, decision_payload: dict[str, Any]) -> Path:
    day = session(day_iso)
    target = Path(store).resolve() / "decisions" / f"{day}.jsonl"
    record = {
        **dict(decision_payload),
        "day": day,
        "recorded_at": now(),
        "order_authorized": False,
    }
    with locked(target.parent):
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        try:
            target.chmod(0o600)
        except OSError:
            pass
    return target


def record_closed_trade_outcome(
    store: Path,
    *,
    symbol: str,
    day_iso: str,
    pnl_pct: float,
    strategy_id: str = "",
) -> dict[str, Any]:
    """Persist a closed-trade outcome in `0600` `ux_state.json` and update consecutive loss streak."""
    path = _state_path(store)
    day = session(day_iso)
    sym = str(symbol or "").strip()
    pnl = round(float(pnl_pct), 4)
    ts = now()
    entry = {
        "symbol": sym,
        "day": day,
        "pnl_pct": pnl,
        "strategy_id": str(strategy_id or "").strip(),
        "recorded_at": ts,
    }
    with locked(path.parent):
        state = _load_state_unlocked(path)
        outcomes = list(state.get("closed_trade_outcomes") or [])
        outcomes.append(entry)
        outcomes = outcomes[-30:]
        streak = 0
        for row in reversed(outcomes):
            if float(row.get("pnl_pct", 0.0)) <= 0.0:
                streak += 1
            else:
                break
        state["closed_trade_outcomes"] = outcomes
        state["consecutive_losses"] = streak
        state["loss_streak_updated_at"] = ts
        state["order_authorized"] = False
        _save_state_unlocked(path, state)
    return {
        "consecutive_losses": streak,
        "last_updated": ts,
        "recent_outcomes": outcomes[-10:],
        "order_authorized": False,
    }


def get_recent_loss_streak(store: Path) -> dict[str, Any]:
    """Read current consecutive-loss streak from `ux_state.json` (fails closed to 0)."""
    path = _state_path(store)
    if not path.is_file():
        return {"consecutive_losses": 0, "last_updated": "", "recent_outcomes": [], "order_authorized": False}
    try:
        state = _load_state_unlocked(path)
    except (OSError, ValueError):
        return {"consecutive_losses": 0, "last_updated": "", "recent_outcomes": [], "order_authorized": False}
    outcomes = list(state.get("closed_trade_outcomes") or [])
    streak = 0
    for row in reversed(outcomes):
        try:
            if float(row.get("pnl_pct", 0.0)) <= 0.0:
                streak += 1
            else:
                break
        except (TypeError, ValueError):
            break
    return {
        "consecutive_losses": streak,
        "last_updated": str(state.get("loss_streak_updated_at") or ""),
        "recent_outcomes": outcomes[-10:],
        "order_authorized": False,
    }


def _parse_krw_number(raw: Any) -> float | None:
    if raw in (None, "", "-"):
        return None
    cleaned = str(raw).replace(",", "").strip()
    try:
        val = float(cleaned)
    except ValueError:
        return None
    return val if val == val and abs(val) != float("inf") else None


def get_forward_test_status(
    store: Path,
    today_iso: str | None = None,
    *,
    start_day: str = "2027-01-04",
    total_days: int = 30,
) -> dict[str, Any]:
    """Return informational 30-trading-day forward-observation progress (never blocks)."""
    path = _state_path(store)
    eff_start = start_day
    eff_total = max(1, int(total_days))
    if path.is_file():
        try:
            st = _load_state_unlocked(path)
            ft = st.get("forward_test") if isinstance(st.get("forward_test"), dict) else {}
            if isinstance(ft.get("start_day"), str) and ft["start_day"].strip():
                eff_start = ft["start_day"].strip()
            if isinstance(ft.get("total_days"), int) and ft["total_days"] >= 1:
                eff_total = int(ft["total_days"])
        except (OSError, ValueError):
            pass

    ref_str = session(today_iso or now()[:10])
    d_start = date.fromisoformat(eff_start)
    d_ref = date.fromisoformat(ref_str)
    if d_ref < d_start:
        elapsed = 0
    else:
        elapsed = sum(
            1 for i in range((d_ref - d_start).days + 1)
            if (d_start + timedelta(days=i)).weekday() < 5
        )
    remaining = max(0, eff_total - elapsed)
    completed = elapsed >= eff_total
    if d_ref < d_start:
        label = f"전진 관찰 시작 예정 ({eff_start} · 총 {eff_total}거래일)"
    elif completed:
        label = f"전진 관찰 {eff_total}/{eff_total}일 완료 · 복기 시점"
    else:
        label = f"전진 관찰 {elapsed}/{eff_total}일차 (규칙 유지 권장)"
    return {
        "active": (d_ref >= d_start and not completed),
        "start_day": eff_start,
        "today": ref_str,
        "elapsed_days": elapsed,
        "total_days": eff_total,
        "remaining_days": remaining,
        "completed": completed,
        "label_ko": label,
        "order_authorized": False,
    }


def set_rest_day(
    store: Path,
    day_iso: str,
    *,
    reason: str = "user_rest",
) -> dict[str, Any]:
    """Record a 1-tap rest day (mutes intraday new-entry alerts; keeps holding protection)."""
    day = session(day_iso)
    ts = now()
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        r_days = dict(st.get("rest_days") or {})
        r_days[day] = {"recorded_at": ts, "reason": str(reason or "user_rest")[:60]}
        # Keep latest 60 entries
        if len(r_days) > 60:
            for old_k in sorted(r_days.keys())[:-60]:
                r_days.pop(old_k, None)
        st["rest_days"] = r_days
        st["order_authorized"] = False
        _save_state_unlocked(path, st)
    return {"day": day, "is_rest_day": True, "recorded_at": ts, "order_authorized": False}


def clear_rest_day(store: Path, day_iso: str) -> dict[str, Any]:
    """Cancel a previously tapped rest day so intraday entry alerts resume."""
    day = session(day_iso)
    path = _state_path(store)
    with locked(path.parent):
        st = _load_state_unlocked(path)
        r_days = dict(st.get("rest_days") or {})
        r_days.pop(day, None)
        st["rest_days"] = r_days
        st["order_authorized"] = False
        _save_state_unlocked(path, st)
    return {"day": day, "is_rest_day": False, "order_authorized": False}


def is_rest_day(store: Path, day_iso: str) -> bool:
    """Return True iff user tapped rest day for `day_iso` (default False = normal day)."""
    day = session(day_iso)
    path = _state_path(store)
    if not path.is_file():
        return False
    try:
        st = _load_state_unlocked(path)
        r_days = st.get("rest_days") or {}
        return day in r_days
    except (OSError, ValueError):
        return False


def reconcile_post_close_fills(
    store: Path,
    *,
    day_iso: str,
    account: dict[str, Any],
    daily_fills: dict[str, Any],
    frozen_plan: dict[str, Any] | None = None,
    active_plans: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Reconcile Gate D fills vs active/frozen plans to track slippage, drawdown, streak & violation profits."""
    day = session(day_iso)
    path = _state_path(store)
    matched_today: list[dict[str, Any]] = []
    unplanned_today: list[dict[str, Any]] = []
    violation_profits_today: list[dict[str, Any]] = []
    closed_outcomes_today: list[dict[str, Any]] = []

    plan_map: dict[str, dict[str, Any]] = {}
    if isinstance(active_plans, dict):
        for k, v in active_plans.items():
            if isinstance(v, dict):
                plan_map[str(k)] = v
    if isinstance(frozen_plan, dict) and frozen_plan.get("symbol"):
        plan_map.setdefault(str(frozen_plan["symbol"]), frozen_plan)

    holding_pnl: dict[str, float] = {}
    holding_qty: dict[str, float] = {}
    holding_avg_px: dict[str, float] = {}
    if isinstance(account, dict) and account.get("status") == "ok":
        for h in (account.get("holdings") or []):
            if not isinstance(h, dict):
                continue
            hs = str(h.get("symbol") or "").strip()
            if not hs:
                continue
            pnl_v = _parse_krw_number(h.get("eval_pnl_pct"))
            if pnl_v is not None:
                holding_pnl[hs] = pnl_v
            qty_v = _parse_krw_number(h.get("qty"))
            if qty_v is not None:
                holding_qty[hs] = qty_v
            avg_v = _parse_krw_number(h.get("avg_price_krw"))
            if avg_v is not None and avg_v > 0:
                holding_avg_px[hs] = avg_v

    with locked(path.parent):
        st = _load_state_unlocked(path)

        # 1. Update live account peak & drawdown
        peak_krw = _parse_krw_number(st.get("equity_peak_krw")) or 0.0
        dd_pct = float(_parse_krw_number(st.get("account_drawdown_pct")) or 0.0)
        if isinstance(account, dict) and account.get("status") == "ok":
            eq = _parse_krw_number(account.get("total_eval_krw")) or _parse_krw_number(account.get("cash_krw")) or 0.0
            if eq > 0:
                if eq > peak_krw:
                    peak_krw = eq
                dd_pct = round(max(0.0, (peak_krw - eq) / peak_krw * 100.0), 2) if peak_krw > 0 else 0.0
        st["equity_peak_krw"] = int(round(peak_krw)) if peak_krw > 0 else 0
        st["account_drawdown_pct"] = dd_pct

        # 2. Reconcile executed buy & sell fills against active plans
        slip_log = list(st.get("fill_slippage_log") or [])
        seen_keys = {f"{x.get('day')}:{x.get('symbol')}:{x.get('odno')}" for x in slip_log}
        viol_log = list(st.get("violation_profits") or [])
        seen_viol = {f"{x.get('day')}:{x.get('symbol')}:{x.get('reason')}" for x in viol_log}
        recorded_sells = set(st.get("recorded_sell_keys") or [])

        if isinstance(daily_fills, dict) and daily_fills.get("status") == "ok":
            for r in (daily_fills.get("rows") or []):
                if not isinstance(r, dict):
                    continue
                side = str(r.get("side") or "").strip()
                is_buy = ("매수" in side) or (side.upper() in {"BUY", "02"})
                is_sell = ("매도" in side) or (side.upper() in {"SELL", "01"})
                ccld_qty = _parse_krw_number(r.get("ccld_qty")) or 0.0
                # Use actual average execution price (`avg_prvs`) before falling back to order price (`ord_unpr`)
                actual_px = _parse_krw_number(r.get("avg_prvs")) or _parse_krw_number(r.get("ord_unpr")) or 0.0
                sym = str(r.get("symbol") or "").strip()
                if not sym or ccld_qty <= 0 or actual_px <= 0:
                    continue
                odno = str(r.get("odno") or "")
                name = str(r.get("name") or sym)
                if is_buy:
                    plan = plan_map.get(sym)
                    fp_ref_px = _parse_krw_number(
                        plan.get("entry_cap_krw") or plan.get("close_krw")
                    ) if isinstance(plan, dict) else None
                    if plan is not None and fp_ref_px and fp_ref_px > 0:
                        slip_pct = round((actual_px / fp_ref_px - 1.0) * 100.0, 3)
                        rec = {
                            "day": day,
                            "symbol": sym,
                            "name": name,
                            "odno": odno,
                            "planned_price_krw": int(round(fp_ref_px)),
                            "actual_price_krw": int(round(actual_px)),
                            "qty": int(round(ccld_qty)),
                            "slippage_pct": slip_pct,
                        }
                        matched_today.append(rec)
                        dedup_k = f"{day}:{sym}:{odno}"
                        if dedup_k not in seen_keys:
                            slip_log.append(rec)
                            seen_keys.add(dedup_k)
                    else:
                        u_rec = {
                            "day": day,
                            "symbol": sym,
                            "name": name,
                            "actual_price_krw": int(round(actual_px)),
                            "qty": int(round(ccld_qty)),
                        }
                        unplanned_today.append(u_rec)
                        pnl_cur = holding_pnl.get(sym)
                        if pnl_cur is not None and pnl_cur > 0:
                            v_rec = {
                                "day": day,
                                "symbol": sym,
                                "name": name,
                                "eval_pnl_pct": round(pnl_cur, 2),
                                "reason": "unplanned_entry_profit",
                            }
                            violation_profits_today.append(v_rec)
                            vk = f"{day}:{sym}:unplanned_entry_profit"
                            if vk not in seen_viol:
                                viol_log.append(v_rec)
                                seen_viol.add(vk)
                elif is_sell:
                    sell_key = f"{day}:{sym}:{odno}"
                    if sell_key in recorded_sells:
                        continue
                    plan = plan_map.get(sym)
                    cost_px = holding_avg_px.get(sym) or (
                        _parse_krw_number(plan.get("entry_cap_krw") or plan.get("close_krw")) if isinstance(plan, dict) else None
                    )
                    if cost_px and cost_px > 0:
                        realized_pct = round((actual_px / cost_px - 1.0) * 100.0, 3)
                        closed_outcomes_today.append({
                            "symbol": sym,
                            "day": day,
                            "pnl_pct": realized_pct,
                            "strategy_id": str((plan or {}).get("primary_strategy_id") or ""),
                        })
                        recorded_sells.add(sell_key)

        slip_log = slip_log[-20:]
        viol_log = viol_log[-20:]
        st["fill_slippage_log"] = slip_log
        st["violation_profits"] = viol_log
        st["recorded_sell_keys"] = sorted(recorded_sells)[-60:]
        st["order_authorized"] = False
        _save_state_unlocked(path, st)

    # Record closed sell outcomes to feed live loss-streak emergency brake
    for out_row in closed_outcomes_today:
        record_closed_trade_outcome(
            store,
            symbol=out_row["symbol"],
            day_iso=out_row["day"],
            pnl_pct=out_row["pnl_pct"],
            strategy_id=out_row["strategy_id"],
        )
        if account.get("status") == "ok" and holding_qty.get(out_row["symbol"], 0.0) <= 0.0:
            close_active_plan(store, out_row["symbol"])

    avg_slip = (
        round(sum(float(x["slippage_pct"]) for x in slip_log) / len(slip_log), 3)
        if slip_log
        else None
    )
    return {
        "day": day,
        "matched_fills_today": matched_today,
        "unplanned_fills_today": unplanned_today,
        "violation_profits": violation_profits_today,
        "closed_outcomes_today": closed_outcomes_today,
        "slippage_samples": len(slip_log),
        "avg_slippage_pct": avg_slip,
        "equity_peak_krw": int(round(peak_krw)) if peak_krw > 0 else 0,
        "account_drawdown_pct": dd_pct,
        "order_authorized": False,
    }


def evaluate_emergency_brake(store: Path) -> dict[str, Any]:
    """Evaluate lightweight v2.8 emergency brake (never hides candidates; halves size on alert)."""
    streak_info = get_recent_loss_streak(store)
    streak = int(streak_info.get("consecutive_losses") or 0)
    dd_pct = 0.0
    slip_log: list[dict[str, Any]] = []
    path = _state_path(store)
    if path.is_file():
        try:
            st = _load_state_unlocked(path)
            dd_pct = float(_parse_krw_number(st.get("account_drawdown_pct")) or 0.0)
            slip_log = list(st.get("fill_slippage_log") or [])
        except (OSError, ValueError):
            pass

    avg_slip = (
        round(sum(float(x.get("slippage_pct", 0.0)) for x in slip_log) / len(slip_log), 3)
        if slip_log
        else None
    )
    reasons: list[str] = []
    if streak >= 8:
        reasons.append(f"연속 {streak}회 손절")
    if dd_pct >= 15.0:
        reasons.append(f"실계좌 고점 대비 -{dd_pct:.1f}%")
    if len(slip_log) >= 3 and avg_slip is not None and avg_slip > 0.8:
        reasons.append(f"실체결 괴리 평균 +{avg_slip:.2f}%")

    if reasons:
        return {
            "level": "emergency",
            "sizing_multiplier": 0.5,
            "reasons": reasons,
            "banner_ko": f"🚨 비상 경고 ({' · '.join(reasons)}) · 추천 수량 절반 감량 · 전략 점검 권장",
            "consecutive_losses": streak,
            "account_drawdown_pct": dd_pct,
            "avg_slippage_pct": avg_slip,
            "slippage_samples": len(slip_log),
            "order_authorized": False,
        }
    if streak >= 5:
        r_txt = f"연속 {streak}회 손절"
        return {
            "level": "caution",
            "sizing_multiplier": 0.5,
            "reasons": [r_txt],
            "banner_ko": f"⚠️ 주의 ({r_txt}) · 추천 수량 절반 감량",
            "consecutive_losses": streak,
            "account_drawdown_pct": dd_pct,
            "avg_slippage_pct": avg_slip,
            "slippage_samples": len(slip_log),
            "order_authorized": False,
        }
    return {
        "level": "normal",
        "sizing_multiplier": 1.0,
        "reasons": [],
        "banner_ko": "",
        "consecutive_losses": streak,
        "account_drawdown_pct": dd_pct,
        "avg_slippage_pct": avg_slip,
        "slippage_samples": len(slip_log),
        "order_authorized": False,
    }
