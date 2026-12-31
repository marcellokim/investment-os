---
name: kis-research-toolkit
description: >-
  Use when querying KIS Open API documentation, inspecting offline KIS strategy
  presets/indicators/YAML, reading approved local KIS market snapshots or daily
  history samples, or running isolated MNF/Lean research observations without any
  broker account or order access.
---

# KIS Research Toolkit (Read-Only / No-Order Boundary)

Reference `docs/09_KIS_LOCAL_SETUP.md` and `docs/10_KIS_CAPABILITY_MATRIX.md` for verified contracts and evidence boundaries.

## Available Isolated MCP Tools

- **`kis-code`** (4 approved offline catalog tools only): `search_auth_api`, `search_domestic_stock_api`, `search_overseas_stock_api`, `search_etfetn_api`.
- **`kis-strategy`** (4 offline tools only): `list_presets`, `list_indicators`, `get_preset_yaml`, `validate_yaml` (inline YAML only, no file paths).
- **`kis-market`** (local `kis-investment-market.socket` reader): `market_status`, `read_krx_quote`, `read_krx_index_snapshot`, `read_krx_index_daily`, `read_krx_calendar_day`, `read_krx_weekly_history`, `read_krx_minute_history`, `read_krx_investor_flow`, `read_krx_investor_flow_daily`, `read_krx_investor_leaders`, `save_krx_history_sample`, `save_recent_krx_history`.
- **`kis-exec`** (CIO-approved v2.4 hardened narrow MCP, `--mode vts-paper-only` ONLY): `submit_approved_intent`, `reconcile_account_status`, `cancel_open_order`, `trigger_kill_switch`, `read_account_snapshot`. Strictly restricted to KIS VTS paper host (`openapivts.koreainvestment.com:29443`) backed by HMAC `approval_ledger` and kill-switch (`LIVE_NETWORK_BLOCKED = True`). Real-money host is permanently blocked.
- **`kis-research`** (isolated rootless Lean): `run_history_sample`, `get_research_run`.
- **`mnf-observation`** (32 local no-order MNF research, read-only Gate D, v2.2 analysis & v2.3 UX tools, `order_authorized: false`): `get_mnf_replay`, `observe_mnf_history`, `create_mnf_screen_draft`, `get_mnf_screen_draft`, `get_mnf_scenario_seed`, `survey_krx_market`, `screen_krx_symbols`, `inspect_krx_orderbook`, `size_mnf_plan`, `check_portfolio_risk`, `draft_mnf_plan`, `analyze_mnf_week_review`, `get_monitor_health`, `record_lesson_learned`, `propose_dev_backlog`, `list_dev_backlog`, `evaluate_event_gap_options`, `compile_scenario_ir`, `read_account_balance`, `read_daily_fills`, `run_pre_open_brief`, `run_intraday_check`, `run_post_close_review`, `get_calibrated_analysis_registry`, `analyze_market_regime`, `analyze_symbol_fundamentals`, `analyze_symbol_technicals`, `inspect_ws_triangle`, `inspect_symbol_card`, `prepare_plan_card`, `get_daily_executive_brief`, `manage_ux_action`.

## Prohibited Actions

- Never register or invoke vendor `kis-trading-mcp` (permanently prohibited due to remote code download + `eval()`) or any real-money order/amend/cancel endpoint.
- Never request, read, print, or store KIS `APP KEY`, `APP SECRET`, or tokens in chat, Git, or logs.
- Never treat retrieval timestamps (`fetched_at`) as exchange execution timestamps or mix intraday snapshots with confirmed daily closes.
- Keep `tradingview` disabled unless the CIO explicitly re-approves it.
