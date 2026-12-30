"""Stage 4 closed-loop Lessons Ledger and Hermes -> agy development backlog queue.

Pure Python 3.12 stdlib. Enforces 4 mandatory filters on every lesson so raw PnL
noise cannot pollute policy or engineering queues. Hermes may ONLY record lessons
and propose backlog items (`code_edit_authorized: False`); transitions to
`accepted`/`implemented`/`rejected` require explicit CIO/agy governance.
"""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re

from runtime.core.common import encoded, locked, now, read, write

DEFAULT_BACKLOG_ROOT = Path(__file__).resolve().parents[2] / "backlog"

ROOT_CAUSE_TAGS = frozenset({"M", "S", "E", "R", "X", "D", "O"})
DISPOSITIONS = frozenset({"keep_as_note", "propose_prohibition", "spawn_dev_backlog"})
BACKLOG_STATUSES = frozenset({"proposed", "accepted", "implemented", "rejected"})
TARGET_AREAS = frozenset({"research", "ops", "strategy", "data", "verification", "docs", "analysis"})
SEVERITIES = frozenset({"low", "medium", "high", "critical"})
TRACE_KEYS = frozenset({"scenario_id", "day", "decision_id", "run_id", "commit"})

VALID_TRANSITIONS = {
    "proposed": frozenset({"accepted", "rejected"}),
    "accepted": frozenset({"implemented", "rejected"}),
    "implemented": frozenset(),
    "rejected": frozenset(),
}

COMMIT_SHA_RE = re.compile(r"[0-9a-f]{7,40}")
BACKLOG_ID_RE = re.compile(r"BL-[0-9]{8}-[a-f0-9]{8}")
NOISE_ONLY_RE = re.compile(r"^(?:unlucky|luck|random|pnl|profit|loss|운|수익|손실)[!.\s]*$", re.IGNORECASE)


def _compact_day(ts: str) -> str:
    digits = "".join(ch for ch in ts[:10] if ch.isdigit())
    return digits if len(digits) == 8 else "00000000"


def _validate_lesson_entry(entry: object) -> dict:
    if not isinstance(entry, dict):
        raise ValueError("lesson entry must be an object")

    # Filter 1: root cause tag
    tag = entry.get("root_cause_tag")
    if not isinstance(tag, str) or tag not in ROOT_CAUSE_TAGS:
        raise ValueError(f"root_cause_tag must be one of {sorted(ROOT_CAUSE_TAGS)}")

    # Filter 2: traceability
    trace = entry.get("traceability")
    if not isinstance(trace, dict) or not trace:
        raise ValueError("traceability must be a non-empty object")
    clean_trace = {}
    for k, v in trace.items():
        if k in TRACE_KEYS and isinstance(v, str) and v.strip():
            clean_trace[k] = v.strip()
    if not clean_trace:
        raise ValueError(f"traceability requires at least one non-empty key in {sorted(TRACE_KEYS)}")

    # Filter 3: applicability & non-noise summary
    applicability = entry.get("applicability")
    if not isinstance(applicability, str) or len(applicability.strip()) < 10:
        raise ValueError("applicability must explain reusable conditions (>= 10 chars)")
    if NOISE_ONLY_RE.fullmatch(applicability.strip()):
        raise ValueError("noise-only applicability rejected")

    summary = entry.get("summary")
    if not isinstance(summary, str) or len(summary.strip()) < 8:
        raise ValueError("summary must be >= 8 characters")
    if NOISE_ONLY_RE.fullmatch(summary.strip()):
        raise ValueError("noise-only summary rejected")

    # Filter 4: disposition
    disposition = entry.get("disposition")
    if not isinstance(disposition, str) or disposition not in DISPOSITIONS:
        raise ValueError(f"disposition must be one of {sorted(DISPOSITIONS)}")

    clean = {
        "root_cause_tag": tag,
        "traceability": clean_trace,
        "applicability": applicability.strip(),
        "summary": summary.strip(),
        "disposition": disposition,
    }
    if "source" in entry and isinstance(entry["source"], str) and entry["source"].strip():
        clean["source"] = entry["source"].strip()
    if "notes" in entry and isinstance(entry["notes"], str) and entry["notes"].strip():
        clean["notes"] = entry["notes"].strip()
    return clean


def record_lesson(
    backlog_root: Path,
    entry: dict,
    *,
    recorded_at: str | None = None,
) -> dict:
    """Validate 4 mandatory filters and append an immutable JSONL record."""
    root = Path(backlog_root)
    clean = _validate_lesson_entry(entry)
    ts = recorded_at or now()
    digest_hex = sha256(encoded({**clean, "recorded_at": ts})).hexdigest()[:8]
    lesson_id = f"LSN-{_compact_day(ts)}-{digest_hex}"
    record = {
        "lesson_id": lesson_id,
        "recorded_at": ts,
        **clean,
        "order_authorized": False,
    }
    line = json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    with locked(root):
        ledger = root / "lessons.jsonl"
        with ledger.open("a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
    return record


def load_lessons(backlog_root: Path) -> list[dict]:
    """Load all recorded lessons from append-only `lessons.jsonl`."""
    ledger = Path(backlog_root) / "lessons.jsonl"
    if not ledger.is_file():
        return []
    rows = []
    for raw in ledger.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        rows.append(json.loads(line))
    return rows


def propose_backlog_item(
    backlog_root: Path,
    spec: dict,
    *,
    created_at: str | None = None,
) -> dict:
    """Create a `proposed` backlog item referencing verified lesson IDs."""
    root = Path(backlog_root)
    if not isinstance(spec, dict):
        raise ValueError("backlog spec must be an object")

    title = spec.get("title")
    if not isinstance(title, str) or len(title.strip()) < 6:
        raise ValueError("title must be >= 6 characters")

    problem = spec.get("problem_statement")
    if not isinstance(problem, str) or len(problem.strip()) < 12:
        raise ValueError("problem_statement must be >= 12 characters")

    target_area = spec.get("target_area")
    if not isinstance(target_area, str) or target_area not in TARGET_AREAS:
        raise ValueError(f"target_area must be one of {sorted(TARGET_AREAS)}")

    ev_ids = spec.get("evidence_lesson_ids")
    if not isinstance(ev_ids, list) or not ev_ids or not all(isinstance(i, str) and i.strip() for i in ev_ids):
        raise ValueError("evidence_lesson_ids must be a non-empty list of lesson IDs")
    ev_ids_clean = list(dict.fromkeys(i.strip() for i in ev_ids))

    criteria = spec.get("acceptance_criteria")
    if not isinstance(criteria, list) or not criteria or not all(isinstance(c, str) and c.strip() for c in criteria):
        raise ValueError("acceptance_criteria must be a non-empty list of strings")
    criteria_clean = [c.strip() for c in criteria]

    proposed_by = str(spec.get("proposed_by", "hermes")).strip() or "hermes"

    severity = spec.get("severity", "medium")
    if not isinstance(severity, str) or severity not in SEVERITIES:
        raise ValueError(f"severity must be one of {sorted(SEVERITIES)}")

    affected_files_clean: list[str] = []
    if "affected_files" in spec and spec["affected_files"] is not None:
        raw_files = spec["affected_files"]
        if not isinstance(raw_files, list) or not all(isinstance(p, str) and p.strip() for p in raw_files):
            raise ValueError("affected_files must be a list of non-empty relative paths")
        for p in raw_files:
            rel = p.strip()
            if rel.startswith("/") or ".." in Path(rel).parts:
                raise ValueError(f"affected_files entry must be a safe relative path: {rel}")
            affected_files_clean.append(rel)

    proposed_patch_spec = None
    if "proposed_patch_spec" in spec and spec["proposed_patch_spec"] is not None:
        val = spec["proposed_patch_spec"]
        if not isinstance(val, str) or not val.strip():
            raise ValueError("proposed_patch_spec must be a non-empty string")
        proposed_patch_spec = val.strip()

    reproduction_ref = None
    if "reproduction_ref" in spec and spec["reproduction_ref"] is not None:
        val = spec["reproduction_ref"]
        if not isinstance(val, str) or not val.strip():
            raise ValueError("reproduction_ref must be a non-empty string")
        reproduction_ref = val.strip()

    ts = created_at or now()

    with locked(root):
        known_ids = {row["lesson_id"] for row in load_lessons(root) if isinstance(row.get("lesson_id"), str)}
        missing = [lid for lid in ev_ids_clean if lid not in known_ids]
        if missing:
            raise ValueError(f"unknown evidence_lesson_ids: {missing}")

        digest_hex = sha256(
            encoded({"title": title.strip(), "evidence": ev_ids_clean, "created_at": ts})
        ).hexdigest()[:8]
        backlog_id = f"BL-{_compact_day(ts)}-{digest_hex}"
        item = {
            "backlog_id": backlog_id,
            "title": title.strip(),
            "problem_statement": problem.strip(),
            "evidence_lesson_ids": ev_ids_clean,
            "target_area": target_area,
            "acceptance_criteria": criteria_clean,
            "severity": severity,
            "proposed_by": proposed_by,
            "status": "proposed",
            "implemented_commit": None,
            "code_edit_authorized": False,
            "order_authorized": False,
            "created_at": ts,
            "updated_at": ts,
            "history": [{"at": ts, "actor": proposed_by, "from": None, "to": "proposed", "reason": "initial proposal"}],
        }
        if affected_files_clean:
            item["affected_files"] = affected_files_clean
        if proposed_patch_spec is not None:
            item["proposed_patch_spec"] = proposed_patch_spec
        if reproduction_ref is not None:
            item["reproduction_ref"] = reproduction_ref
        write(root / "items" / f"{backlog_id}.json", item)
    return item


def should_auto_spawn_backlog(event: dict) -> dict:
    """Deterministically decide whether an operational/analysis anomaly warrants a backlog ticket."""
    if not isinstance(event, dict):
        raise ValueError("event must be an object")
    kind = str(event.get("kind") or "").strip()
    repeat_count = event.get("repeat_count", 1)
    if type(repeat_count) is not int or repeat_count < 0:
        repeat_count = 1
    severity = str(event.get("severity") or "low").strip().lower()
    if severity not in SEVERITIES:
        severity = "medium"
    module = str(event.get("module") or "").strip()

    target_area = "analysis" if module.startswith("analysis") or kind in {"pit_violation", "hard_gate_exception"} else "ops"
    if kind == "parity_failure":
        target_area = "verification"

    spawn = False
    reason = "below_auto_spawn_threshold"
    suggested_severity = severity

    if kind in {"parity_failure", "pit_violation", "hard_gate_exception"}:
        spawn = True
        reason = f"critical_invariant_event:{kind}"
        suggested_severity = "critical" if kind == "pit_violation" else ("high" if severity in {"low", "medium"} else severity)
    elif kind == "ws_stale_repeated" and repeat_count >= 2:
        spawn = True
        reason = f"ws_stale_repeated:{repeat_count}"
        suggested_severity = "high" if repeat_count >= 4 else "medium"
    elif kind == "data_missing_repeated" and repeat_count >= 3:
        spawn = True
        reason = f"data_missing_repeated:{repeat_count}"
        suggested_severity = "medium"
    elif severity in {"high", "critical"}:
        spawn = True
        reason = f"severity_threshold:{severity}"

    return {
        "spawn": spawn,
        "reason": reason,
        "suggested_target_area": target_area,
        "suggested_severity": suggested_severity,
        "order_authorized": False,
    }


def list_backlog_items(backlog_root: Path, *, status: str | None = None) -> dict:
    """List backlog items with optional status filter and summary counts."""
    if status is not None and status not in BACKLOG_STATUSES:
        raise ValueError(f"status must be one of {sorted(BACKLOG_STATUSES)}")
    items_dir = Path(backlog_root) / "items"
    items: list[dict] = []
    counts = {s: 0 for s in sorted(BACKLOG_STATUSES)}
    if items_dir.is_dir():
        for path in sorted(items_dir.glob("*.json")):
            item = read(path)
            st = item.get("status")
            if st in counts:
                counts[st] += 1
            if status is None or st == status:
                items.append(item)
    return {
        "status": "ok",
        "counts": counts,
        "items": items,
        "order_authorized": False,
    }


def transition_backlog_item(
    backlog_root: Path,
    backlog_id: str,
    new_status: str,
    *,
    actor: str = "cio",
    reason: str = "",
    implemented_commit: str | None = None,
    at: str | None = None,
) -> dict:
    """Advance a backlog item along `VALID_TRANSITIONS`; `implemented` requires a commit SHA."""
    if not isinstance(backlog_id, str) or not BACKLOG_ID_RE.fullmatch(backlog_id):
        raise ValueError("invalid backlog_id")
    if new_status not in BACKLOG_STATUSES:
        raise ValueError(f"new_status must be one of {sorted(BACKLOG_STATUSES)}")
    if new_status == "implemented":
        if not isinstance(implemented_commit, str) or not COMMIT_SHA_RE.fullmatch(implemented_commit):
            raise ValueError("implemented status requires a valid git commit SHA (7..40 hex chars)")

    root = Path(backlog_root)
    item_path = root / "items" / f"{backlog_id}.json"
    ts = at or now()
    with locked(root):
        if not item_path.is_file():
            raise ValueError(f"backlog item not found: {backlog_id}")
        item = read(item_path)
        current = item.get("status")
        if new_status not in VALID_TRANSITIONS.get(current, frozenset()):
            raise ValueError(f"invalid transition: {current} -> {new_status}")
        item["status"] = new_status
        item["updated_at"] = ts
        if new_status == "implemented":
            item["implemented_commit"] = implemented_commit
        entry = {
            "at": ts,
            "actor": actor,
            "from": current,
            "to": new_status,
            "reason": reason.strip(),
        }
        if new_status == "implemented":
            entry["commit"] = implemented_commit
        item.setdefault("history", []).append(entry)
        write(item_path, item)
    return item
