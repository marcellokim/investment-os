"""Freeze Markdown discretionary plans and review them without outcome exposure."""

from pathlib import Path

from runtime.core.common import digest, locked, now, read, timestamp, write
from runtime.core.common import NAME, integer, text


def _path(root, identity, version):
    if not NAME.fullmatch(identity):
        raise ValueError("invalid scenario ID")
    return root / "journal" / identity / f"v{integer(version, 1, 1000000)}"


def freeze(root, identity, version, source, expires):
    path = _path(root, identity, version)
    expires = timestamp(expires).isoformat()
    with Path(source).open("rb") as handle:
        raw = handle.read(65537)
    plan = raw.decode()
    if len(raw) > 65536 or not plan.startswith(f"# {identity}-v{version}\n") or "manual_required" not in plan:
        raise ValueError("expected a Markdown plan with a matching H1 and manual_required")
    payload = {"scenario_id": identity, "version": version, "expires": expires, "plan": plan}
    with locked(path):
        receipt = path / "plan.json"
        if receipt.exists():
            previous = read(receipt)
            if previous["plan_sha256"] != digest(payload):
                raise ValueError("plan is frozen; increment the version")
            return previous
        value = {**payload, "plan_sha256": digest(payload), "frozen_at": now(), "status": "manual_required"}
        write(receipt, value)
        return value


def record(root, identity, version, kind, event):
    path = _path(root, identity, version)
    if kind not in {"observation", "blind_review", "outcome"}:
        raise ValueError("unknown journal record")
    with locked(path):
        plan = read(path / "plan.json")
        at = timestamp(event["at"])
        if not text(event.get("source")) or not text(event.get("notes")):
            raise ValueError("observation source and notes are required")
        if at > timestamp(now()) or at < timestamp(plan["frozen_at"]):
            raise ValueError("journal records require an observation after plan freeze and by now")
        if kind == "observation" and at > timestamp(plan["expires"]):
            raise ValueError("observation is beyond frozen expiry")
        linked = {**event, "at": at.isoformat(), "kind": kind, "plan_sha256": plan["plan_sha256"]}
        path = path / kind / f"{digest(linked)}.json"
        if not path.exists():
            write(path, {**linked, "recorded_at": now()})
    return {"scenario_id": identity, "version": version, "record_id": path.stem, "kind": kind}


def review(root, identity, version, *, reveal=False):
    path = _path(root, identity, version)
    plan = read(path / "plan.json")
    value = {**plan, "review": "outcome_blind",
             "observations": [read(p) for p in sorted((path / "observation").glob("*.json"))]}
    if reveal:
        assessments = [read(p) for p in sorted((path / "blind_review").glob("*.json"))]
        if not assessments:
            raise ValueError("record the outcome-blind assessment before revealing outcomes")
        value.update(review="outcomes_revealed", blind_assessments=assessments,
                     outcomes=[read(p) for p in sorted((path / "outcome").glob("*.json"))])
    return value
