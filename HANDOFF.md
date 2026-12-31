# Investment OS · HANDOFF (v2.3 텔레그램 원툴 Co-CIO 프로덕트 UX 완료)

- **최종 갱신**: 2026-12-31 KST (v2.2 기준 `963d880` → v2.3 UX 확장)
- **정본 상태 (v2.2–v2.3 변경 0줄)**:
  - 투자 철학·판단·연구: [docs/02_INVESTMENT_PLAYBOOK.md](docs/02_INVESTMENT_PLAYBOOK.md) (`2026-12-28` CIO 승인 개정 반영 후 변경 0줄)
  - 구축·보안·배포: [docs/03_INFRASTRUCTURE_SPEC.md](docs/03_INFRASTRUCTURE_SPEC.md) (원본 변경 0줄 유지)
- **과거 이력 아카이브 (M1–M3 상세)**: [docs/archive/HANDOFF-2026-12-milestone1-3.md](docs/archive/HANDOFF-2026-12-milestone1-3.md)
- **주요 커밋 체인 (v2.2–v2.3)**:
  - `7c24116`: Phase 0–1 — `runtime/analysis/` 기반, 5년 전종목 PIT 저장소, 분봉 누적기, 텔레그램 번들/백로그 확장, `L6` AST 게이트
  - `aca7907`: `ECOS_M2` 통계코드 수정(`161Y005/M/BBHS00`), Phase 2 — 시장국면·펀더멘털 Hard Gate 엔진
  - `0ec7045`: Phase 3 — MNF 33기법 엔진, Scenario IR v1.1, 5년 PIT OOS 절제·ML Ranker
  - `83936be`: Phase 4 — WS 링버퍼, 3-스크린 미시구조 삼각검증, 리포트 빌더, 일일 번들 배선, `L9` 11/11 게이트
  - `e69294c`: Track A+B — Hermes 실프로필(`28`도구) 동기화, 텔레그램 `.md` 번들 실수신·멱등성 수정, **`T32+weekly_mtf` 승격**
  - `963d880`: 현행 문서·스킬 13개 v2.2 동기화
  - v2.3–v2.3.4: 텔레그램 원툴 Co-CIO UX (`ux_state`, `daily_scanner`, `chart_renderer` Malgun Gothic 2패널 PNG, `invos-ux` 네이티브 플러그인, `invos-intraday-guard` 타이머, `32`개 MCP 도구) + **전체 6개 터치포인트 390px 트리 HTML 카드 및 증권사급 `.md` 리서치 리포트 통일** (장전 모닝 리서치, 종목 1-샷 심층 리서치, 진입계획 초안 `0.25R/0.50R/1.00R` 비교표, 장후 이중가림 과정 복기 + 확정 후 성과 공개 `.md`, 장중 경보 + WS 3-스크린 삼각검증 `.md`, 주간 복기 이중가림/Z06 + `Hermes -> agy` 개발 백로그 트리아지 보드)

## 1. 물리 2-Plane 아키텍처
- **`runtime/`** (Hermes 실전 배포 전용, 순수 Python 3.12 stdlib + `python3-cryptography`, **`lab/` 역의존 0건 AST 강제**):
  - `runtime/analysis/` (순수 stdlib 9모듈 + `calibrated_registry.json`, `L6` `runtime_analysis_pure_stdlib_only` AST 강제): `__init__.py`, `schema.py`, `params.py`, `pit_reader.py`, `market_regime.py`(`MNF-MKT-001~035`), `fundamental.py`(`MNF-FND-001~031`, 지주사/금융업 폴백), `technical.py`(33기법 `T01..T33`+스윙 보완 3종, `T18`/`T24` `dedup_key="retest_prior_high"`, 확정 ISO 주봉 MTF), `microstructure.py`(3-스크린·허매수 필터·`TRIANGLE_MISMATCH_WAIT`), `report_builder.py`, `calibrated_registry.json`
  - `runtime/core/`: 공통 프리머티브(`common.py`), 분해된 원장(`ledger/`), 오프라인 잠금 계약(`kis_contract/`), 규칙·패턴(`P01_P08_TO_TECHNIQUE_MAP`)·IR v1.1(`scenario_ir.py`)·`lessons_backlog.py`(`"analysis"` 영역·`severity`·`should_auto_spawn_backlog`)·CLI(`mnf_cli.py`)
  - `runtime/broker/`: 통합 KIS TLS/Fernet/PII 스크럽(`kis_transport.py`), AF_UNIX IPC(`ipc.py`), 시세/실행 데몬, 공개 WS 링버퍼(`kis_ws_daemon.py`, `deque(maxlen=180)` 체결·`deque(maxlen=60)` 호가·`09:00–09:05` 시초봉·누적 VWAP), `sync_local_daemons.sh`
  - `runtime/ops/`: 수집(`ingest.py`, `--macro` 옵트인), FRED 12+ECOS 6+OpenDART(`inputs.py`), 분봉 누적기(`minute_accumulator.py`), 준비(`mnf_prep/`), 원스톱 파이프라인(`daily_pipeline.py`), 포맷터(`formatters.py`), 알림(`notify.py`, `send_daily_bundle`/`send_backlog_alert`, `doc_key = f"{key}:doc"` 멱등성), 배포(`release.py`)
  - `runtime/hermes/`: `mnf_mcp.py`(**32개** 읽기전용 도구, v2.3 1-샷 4종 포함), `kis_market_mcp.py`, 프로필 블루프린트(`profile/config.yaml`, `plugins/invos-ux/`, `kis-exec: enabled: false`), 로컬 타이머(`systemd/invos-*.{service,timer}`, `install_user_timers.sh`)
- **`lab/`** (`agy` 개발·연구·백테스트·검증 전용, 배포 패키지 제외):
  - `lab/scenarios/`: `krx_pit_5y.py`(7테이블 SQLite WAL + Qlib export), `oos_ablation_5y.py`, [5년 PIT 절제 리포트](lab/scenarios/krx-5y-pit-ablation-report.md), 기존 [3년 OOS v2 리포트](lab/scenarios/krx-3y-oos-v2-2026-12-29.md)
  - `lab/verify/`: `L1–L6` 자체 검증 게이트(`security_gate.py` AST 역의존 0건 + `runtime_analysis_pure_stdlib_only` + `kis-exec: enabled: false`), `L9` 정합 게이트(`parity_gate.py`, **11/11 PASS**), `ecosystem_gate.py`
  - `lab/mcp/`: `kis_code_mcp.py`, `kis_strategy_mcp.py`, `kis_research_mcp.py`
  - `lab/study/`: [연구 저널](lab/study/README.md), MNF 6,744편 정본 명세([mnf-ai-spec.md](lab/study/investor-methods/mnf-ai-spec.md), [mnf-ai-rules.json](lab/study/investor-methods/mnf-ai-rules.json)), [유료 데이터 피드 비교](lab/study/premium-data-feeds-comparison-2026-12-30.md)

## 2. 실측 완료 상태
- **5년 전종목 PIT DB (`.local/datasets/krx-pit-5y/pit.sqlite3`, `676 MB`, gitignored)**:
  - `daily_ohlcv`: `3,210,955` rows (`2022-01-03` ~ `2026-12-29`, `1,220` 거래일)
  - `symbols_meta`: `2,987` 종목 (상장폐지 `315`, 관리이력 `523`, 금융업 `41`)
  - `index_ohlcv`: `6,201` rows (`KS11`, `KQ11`, `US500`, `IXIC`, `SOXX`)
  - `financials_pit`: `103,547` rows (OCF 포함 `1,367`) · `corporate_events`: `113` rows
  - `macro_pit`: `14,809` rows / `18` 계열 (FRED 12 = `10,955` + 한국은행 ECOS 6 = `3,854`, `ECOS_M2`=`161Y005/M/BBHS00`, 오류 `0`건)
  - Qlib 내보내기: `.local/datasets/krx-pit-5y/qlib_csv`
- **5년 PIT OOS 캘리브레이션 (`runtime/analysis/calibrated_registry.json`, `v2.2-5y-pit-2026-12-29`)**:
  - 분할: IS `2022-01-03`~`2024-12-30` / embargo `15`봉 / OOS `2025-01-23`~`2026-12-29`
  - 단독 33기법 전원 `REPORT_ONLY` (하락장 IS 필터 부재로 단독 승격 0건 — 과적합 차단)
  - 12개 조합(`+weekly_mtf` / `+market_permit`) 재검증 결과 **`T32+weekly_mtf`** 유일 승격 (`routing_025r_10r`): IS `227`건 `+0.809%`, OOS `153`건 `+1.681%`, `ex-top2 +0.797%`, PF `1.43`, `+0.475R`
  - G06 1R 포트폴리오 OOS 시뮬레이션 (`1억 원` 시작, 왕복 비용 `0.28%`): `1억 2,949만 원` (`+29.50%`, CAGR `+14.87%`, MDD `22.55%`, `123`건)
  - ML Ranker (`HistGradientBoostingRegressor`, `libgomp.so.1` 미설치 시 자동 폴백): OOS RankIC `+0.0991`, RankICIR `+0.7316`, 5일 Long-Short `+1.153%` (`REPORT_ONLY`)
- **Hermes 실프로필 (`~/.hermes/profiles/invos/`) & 운영 서비스**:
  - `hermes-gateway.service`: `active`, `invos-ux` 네이티브 플러그인(`CallbackQueryHandler ^invos:` + `PendingEditFilter` + `on_stream_end`), `mnf-observation` MCP 도구 **32개** (`order_authorized: false`, `kis-exec: enabled: false`, `.env 0600`)
  - 텔레그램 임원용 HTML 카드 + 맑은고딕 2패널 다크 캔들 차트 PNG + 인라인 버튼(`send_executive_push`, `.md` 첨부 폐지)
  - 사용자 타이머 **5개** 활성(`systemd --user`, `Persistent=false`, KRX 휴장일 완전 침묵): `invos-pre-open.timer` (`08:30 KST`), `invos-ws-intraday.timer` (`08:55 KST`), `invos-intraday-guard.timer` (`09:05–15:25 KST`, 10분 주기 예외 무소음 가드), `invos-post-close.timer` (`15:45 KST`), `invos-minute-archive.timer` (`15:55 KST`)
  - 루트 데몬: `kis-investment-market.{socket,service}` `active`, `kis-investment-exec.socket` `active` (`account-read-only` 전용, `dev_live_locked: true`, `order_authorized: false`)
- **검증 현황**: `./operate/self-verify` (`L1–L6` PASS + `L6 runtime_analysis_pure_stdlib_only`), `L9` (`lab/verify/parity_gate.py`) **11/11 PASS**, 테스트 파일 **40개** (`test_v23_telegram_ux.py` 포함)
- **보안**: SSH `PasswordAuthentication no`, `ingest.env`/`invos/.env` `0600`, `PII`/`CANO` 스크럽 완료, `LIVE_NETWORK_BLOCKED = True`, `kis-trading-mcp` 부재

## 3. 다음 검증
1. 첫 개장일 실장 자동 실행(`08:30` 장전 · `08:55` WS · `09:05–15:25` 10분 예외 가드 · `15:45` 장후 이중가림 · `15:55` 분봉 누적) 및 텔레그램 버튼·자연어 수정 루프 실측.
2. `T32+weekly_mtf` 포워드 관찰 누적 및 장중 3-스크린(`TRIANGLE_MISMATCH_WAIT`/허매수 필터) 실측 점검.
3. 유료 데이터 피드 전환 조건 점검([유료 데이터 피드 비교](lab/study/premium-data-feeds-comparison-2026-12-30.md)), 원격 VPS 이관(Gate H) 및 실거래(Gate E/F) 별도 CIO 승인 대기.
