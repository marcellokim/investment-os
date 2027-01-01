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
    # Check local KIS calendar socket first
    payload = {"op": "calendar_day", "date": day_str.replace("-", "")}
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
    target = Path(store).resolve() / "frozen_plans" / f"{day}.json"
    record = {
        **dict(draft_payload),
        "day": day,
        "status": "frozen_research_only",
        "frozen_at": now(),
        "order_authorized": False,
    }
    with locked(target.parent):
        write(target, record)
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
