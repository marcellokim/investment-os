# Investment OS · Stage 4 Lessons Ledger & Backlog Queue

This directory stores structured post-trade / post-review learning records and
engineering improvement proposals linking **Hermes (operations desk)** to
**Antigravity (`agy`, repository development)**.

## Boundaries

- **Hermes cannot edit repository code.** It may only append validated lessons
  (`lessons.jsonl`) and submit `proposed` backlog items (`items/BL-*.json`) via
  the `mnf-observation` MCP tools (`record_lesson_learned`,
  `propose_dev_backlog`, `list_dev_backlog`).
- **Every item carries `code_edit_authorized: false` and `order_authorized: false`.**
- Only explicit CIO acceptance (`accepted`) authorizes `agy` to implement the
  change and transition the item to `implemented` with a verified git commit SHA.

## Four Mandatory Lesson Filters

`runtime/core/lessons_backlog.py` rejects any record failing any filter:

1. `root_cause_tag` in `{M, S, E, R, X, D, O}` (Market / Strategy / Execution /
   Risk / Exception / Data / Operations).
2. `traceability`: non-empty object referencing at least one of `scenario_id`,
   `day`, `decision_id`, `run_id`, or `commit`.
3. `applicability` & `summary`: concrete reusable condition (>= 10 chars) and
   summary (>= 8 chars); noise-only tags (`luck`, `pnl`, `운`, etc.) are rejected.
4. `disposition` in `{keep_as_note, propose_prohibition, spawn_dev_backlog}`.

## v2.2 Extended Fields & Auto-Spawn Alert

- **`target_area`**: includes `"analysis"` for issues in `runtime/analysis/` engines
  (`market_regime`, `fundamental`, `technical`, `microstructure`, `report_builder`).
- **Triage metadata**: optional/structured `severity` (`critical` / `high` / `medium` / `low`),
  `affected_files`, `proposed_patch_spec`, and `reproduction_ref`.
- **Auto-spawn & immediate alert**: `should_auto_spawn_backlog()` flags qualifying recurring
  or critical defects during pipeline/post-close runs, and
  `runtime/ops/notify.py:send_backlog_alert` sends an immediate `[개발백로그]` Telegram alert
  (`code_edit_authorized: false`, `order_authorized: false`).

## Backlog Lifecycle

`proposed` -> `accepted` -> `implemented` (requires `commit` SHA)  
`proposed` -> `rejected`  
`accepted` -> `rejected`
