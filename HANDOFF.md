# Investment OS · HANDOFF (v2.9 E2E 연결 결함 전수 수리 · `14.8배` 고속 스캔 · 차트/UX/운영 타이머 완결)

- **최종 갱신**: 2027-01-02 KST (`v2.8` → **`v2.9`**)
- **정본 상태**:
  - 투자 철학·판단·연구: [docs/02_INVESTMENT_PLAYBOOK.md](docs/02_INVESTMENT_PLAYBOOK.md) (변경 **0줄**)
  - 구축·보안·배포: [docs/03_INFRASTRUCTURE_SPEC.md](docs/03_INFRASTRUCTURE_SPEC.md) (§8 CIO 지시 개정: **VTS 모의투자 옵션 완전 제외 · `kis-exec: enabled: false`**, 실거래 호스트 및 vendor `kis-trading-mcp` 영구 금지)
- **과거 이력 아카이브 (M1–M3 상세)**: [docs/archive/HANDOFF-2026-12-milestone1-3.md](docs/archive/HANDOFF-2026-12-milestone1-3.md)
- **주요 커밋 체인 (v2.2–v2.3)**:
  - `7c24116`: Phase 0–1 — `runtime/analysis/` 기반, 5년 전종목 PIT 저장소, 분봉 누적기, 텔레그램 번들/백로그 확장, `L6` AST 게이트
  - `aca7907`: `ECOS_M2` 통계코드 수정(`161Y005/M/BBHS00`), Phase 2 — 시장국면·펀더멘털 Hard Gate 엔진
  - `0ec7045`: Phase 3 — MNF 33기법 엔진, Scenario IR v1.1, 5년 PIT OOS 절제·ML Ranker
  - `83936be`: Phase 4 — WS 링버퍼, 3-스크린 미시구조 삼각검증, 리포트 빌더, 일일 번들 배선, `L9` 11/11 게이트
  - `e69294c`: Track A+B — Hermes 실프로필(`28`도구) 동기화, 텔레그램 `.md` 번들 실수신·멱등성 수정, **`T32+weekly_mtf` 승격**
  - `963d880`: 현행 문서·스킬 13개 v2.2 동기화
  - `b6ebdf3`–`a5f572a`: v2.3.4 증권사급 6개 터치포인트 HTML/`.md`, Hermes Co-CIO `gemini-4-neon` 바벨 업그레이드, MTF 주봉 한글 표기 수정
  - **v2.4 (`61d4119`)**: KIS 확장 조회(`FHPTJ04160001`/`FHPTJ04400000`, 실소켓 `ok` 확인) + `python-kis 2.1.6` + Top-300×5년 수급 PIT + QuantConnect Lean 교차검증 + 3패널 다크 PNG & Apache-2.0 `lightweight-charts` HTML
  - **v2.5 (`e892e0b`)**: **10년(`2017–2026`) 생존편향 제거 PIT DB 확장**(`5,980,346`행, 상폐 `499`, 오류 `0`) → **`lgbm_reg_v25` (`LGBMRegressor Huber`, Clean 26피처, 9/9 양수, NW `t=+26.82`)** 교체 + **`Bot 25%` 폭락 회피 Veto** 및 **`KS11 >= SMA60` 하락장 방어 게이트** 반영 + **VTS 모의투자 옵션 완전 제외 (`kis-exec: enabled: false`)**
  - **v2.6 (`b4ba694`)**: **2계층 Veto(`strategy_policies`) 분리** + **`T32` 스칼라↔벡터 패리티 버그 발견 및 `SWING_IB2_PIVOT` 정직 재분류** + **OpenDART 상폐 업종 백필(`0/499 → 499/499, 100%`)** + **MNF 38기법(`T01..T38`) 및 스윙 보완 9종 완결** + **10년 PIT 전략×Veto 매트릭스(30/30 패리티 PASS, 4전략 승격, 결합 G06 `+11.57% CAGR / 39.84% MDD / Calmar 0.290`)**
  - **v2.7 (`ee6368f`)**: **실제 청산일·정확한 ISO 주간 CB G06 시뮬레이터 수정**(기준선 `+20.70% / 42.82% / 0.483`) + **MNF 관리 규칙 `M1..M8` 10년 PIT 절제 검증**(30/30 패리티 PASS, **`M1_gap_2.5pct` 승격 `+23.17% CAGR / 41.89% MDD / Calmar 0.553`**, `M2..M8` `REPORT_ONLY`) + **장후 매일 `16:05 KST` PIT/지수/상위300 수급/ML 자동 누적기(`pit_daily_updater.py`, 6번째 타이머 활성)**
  - **v2.8 (`aea10b0`)**: **비상 브레이크**(5연패 주의·반감 / 8연패·실계좌 `-15%`·체결 괴리 `>0.8%` 비상·반감, 후보 숨김 없음) + **AI 반대 논리 생성기**(`runtime/ops/counter_thesis.py`, 뉴스 5건+Gemini 3.8 Flash+규칙 폴백+일일 캐시) + **`[😴 오늘 휴식]` 1탭** + **계획 수정 한 방향 가드** + **Gate D 실체결 괴리·위반 수익 자동 대사** + **30거래일(`2027-01-04~`) 전진 관찰 카운터**
  - **v2.9 (현재, Teamwork E2E 감사 전수 수리 · CIO `A, A, A`)**: **WS 데몬 크래시 루프(`300s→28800s`)·개장 대기·동적 재구독 수정** + **KIS 휴장일 `YYYY-MM-DD`·`previous_open_day`·분봉 아카이브 휴장 가드** + **ML 점수 SQLite+JSON 이중 동기화** + **다중·다일 `active_plans.json`(보유 중복 진입 알림 제거 · 매도 체결→연패 브레이크 자동 연결 · 시장가 `avg_prvs` 대사)** + **타이머 정렬(`15:55` 분봉→`16:05` PIT→`16:15` 장후 복기)** + **채팅 `risk_r=None` 우회 차단·유령 버튼 제거·`%→R` 파서·만료 알림 수정·휴식 취소 토글** + **라이브 Hermes 연구 MCP 3종 비활성(`enabled: false`)** + **스캐너 배치 선적재(`42s→2.83s`, `14.8배` 단축)·AI 반론 병렬·차트 180봉 SMA60/120 완성**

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
- **10년 전종목 PIT DB (`.local/datasets/krx-pit-5y/pit.sqlite3`, `1.4 GB`, gitignored; 5년 원본 `pit.sqlite3.bak-5y` 보존)**:
  - `daily_ohlcv`: `5,980,346` rows (`2017-01-02` ~ `2026-12-29`, `2,449` 거래일, 오류 `0`건)
  - `symbols_meta`: `3,171` 종목 (상장폐지 `499`, 관리이력 `688`, 금융업 `41`, 액면분할 `4,050`건 연속 소급 조정)
  - `index_ohlcv`: `12,436` rows (`KS11`·`KQ11` `2,450`, `US500`·`IXIC`·`SOXX` `2,512`)
  - `financials_pit`: `174,250` rows (`2016–2026` `rcept_dt` PIT, 오류 `0`건; OCF 포함 `1,367`) · `corporate_events`: `113` rows
  - `macro_pit`: `28,582` rows / `18` 계열 (FRED 12 = `20,845` + 한국은행 ECOS 6 = `7,736`, 오류 `0`건)
  - **ML 운영 모델 (`ml_rank_scores`, `lgbm_reg_v25`, Clean 26피처 · 생존편향 0)**:
    - 9폴드 Expanding Walk-Forward (`2018–2026`, Purge+Embargo ≥21거래일): **`2,818,261`** OOS행 적재, 최종 전진 모델 `.local/models/lgbm_reg_v25.txt` (`998,988`행 학습)
    - OOS RankIC **`+0.1233`** · 유지율 **`0.820`** · RankICIR **`+1.067`** · NW **`t=+26.82`** · Bonf **`p=0.0`** · **9/9 전 연도 양수** · Top10% `+0.248%` / Bot10% `-1.362%` / L/S **`+1.610%`**
    - 상위 Gain: `vol_std20` (`40,978.6`), `close_sma60_r` (`9,800.5`), `op_margin_pct` (`9,646.9`), `close_sma5_r` (`6,467.3`)
  - **10년 결합 위기 생존 검증 & v2.6 전략별 Veto 매트릭스 (`runtime/analysis/calibrated_registry.json`, `v2.6-10y-pit-2026-12-29`)**:
    - [v2.6 전략×Veto 매트릭스 보고서](lab/scenarios/krx-v26-strategy-veto-matrix-report.md) · [v2.5 결합 보고서](lab/scenarios/krx-v25-10y-combined-report.md) · [9폴드 ML 벤치마크](lab/scenarios/ml-anti-overfit-10y-benchmark.md) · [10년 MNF 스트레스 테스트](lab/scenarios/krx-10y-pit-mnf-report.md)
    - **패리티 감사 (`T32` 재분류):** `oos_ablation_5y.py` 벡터식 `ph_prev`/`pl_prev` 버그로 인해 `v2.5 T32`가 실제로는 **확장봉(`t-2`) + 2연속 인사이드바(`t-1, t`) HH/HL 확인(`SWING_IB2_PIVOT`)**임을 30건 패리티 검산으로 발견. `v2.6`에서 정직하게 분리(`SWING_IB2_PIVOT` 재등록, 진정한 연속 `UPTREND_HH_HL` `T32`는 `-0.502%` OOS로 `REPORT_ONLY` 강등) → **30/30 패리티 PASS (`0` 불일치)**
    - **업종 백필 (Choice 2B):** OpenDART `company.json` + 스팩/리츠/우선주 승계로 상폐 `0/499 → 499/499 (100.0%)`, 생존 `92.93%`, 전체 `94.04%` (`P06` 생존편향 없이 검증했으나 OOS `ex-top2 -0.056%`로 `REPORT_ONLY`)
    - **최종 승격 `strategy_policies` 4종 (`1A` `1.0R/3` 주력 vs `0.25R/2` 탐색, `3A` 전략별 하락장 게이트):**
      1. `SWING_IB2_PIVOT+weekly_mtf+ks11_sma60` (`1.00R/3`, ML Veto **OFF**, `ks11_sma60`): **`+7.78% CAGR`, `35.69% MDD`, Calmar `0.218`, `7/9` 양수**, OOS `259`건 `+1.788%` (`ex-top2 +0.707%`, PF `1.45`, `+0.413R`)
      2. `SWING_TREND_REVERSAL+mtf+ks11_sma60+ml_veto_bot25` (`0.25R/2`, ML Veto **ON**, `ks11_sma60`): **`+23.85% CAGR`, `45.98% MDD`, Calmar `0.519`, `4/9` 양수**, OOS `2,446`건 `+1.065%` (`ex-top2 +0.992%`, PF `1.30`, `+0.158R`)
      3. `T34+weekly_mtf+ks11_sma60+ml_veto_bot25` (`0.25R/2`, ML Veto **ON**, `ks11_sma60`): **`+12.24% CAGR`, `44.87% MDD`, Calmar `0.273`, `6/9` 양수**, OOS `8,109`건 `+0.944%` (`ex-top2 +0.898%`, PF `1.24`, `+0.154R`)
      4. `SWING_EARNINGS_PULLBACK+ks11_regime+ml_veto_bot25+t35` (`0.25R/2`, ML Veto **ON**, T35 과열 **ON**, `ks11_regime`): **`+5.83% CAGR`, `35.71% MDD`, Calmar `0.163`, `5/9` 양수**, OOS `411`건 `+1.549%` (`ex-top2 +1.149%`, PF `1.46`, `+0.251R`)
    - **v2.6 결합 4전략 G06 1R 포트폴리오 (`2018–2026`, 1억 원 시작, 근사 청산일):** `258,953,145 KRW` (`+11.57% CAGR`, `39.84% MDD`, `Calmar 0.290`, `982`건 / 탐색 `570`건, CB `1/28`)
    - **v2.7 관리 규칙 절제 검증 (`runtime/analysis/calibrated_registry.json`, `v2.7-10y-pit-2026-12-29`, [보고서](lab/scenarios/krx-v27-management-ablation-report.md)):**
      - **실제 청산일·ISO 주간 CB 기준선:** `513,015,837 KRW` (`+20.70% CAGR`, `42.82% MDD`, `Calmar 0.483`, `957`건, CB `5/1`, `7/9` 양수; IS `1.123 / 23.40%`, OOS `0.348 / 42.82%`)
      - **`M1_gap_2.5pct` 승격 (`PROMOTED`, IS+OOS+combo PASS):** **`611,616,160 KRW` (`+23.17% CAGR`, `41.89% MDD`, `Calmar 0.553`, `946`건, IS `1.762 / 16.90%`, OOS `0.402 / 40.85%`)** — 아침 시초가 `+2.5%` 초과 갭상승 시 매수 취소 (`cancel_above_open_krw`)
      - **`REPORT_ONLY` (코드 토글 준비 완료):** `M3_time_10d`(단독 `0.540`, `M1+M3` 결합 `+23.84% / 41.51% / 0.574` · OOS `0.437`), `M4_loss2_half`/`M5_3gear_half`(OOS MDD `35.52%`/`34.29%` · OOS Calmar `0.470`/`0.487`, IS 미달), `M2_tp1_2.5R`(OOS 결합 `0.320`), `M6_bounce_3d`(OOS 결합 `0.352`), `M7_ct_leader`(탈락), `M8_pyr`(OOS 음수 탈락)
  - **수급 PIT (`investor_flow_pit`)**: 상위 300종목 × 5년 **`300/300` 성공(`0` 실패), `326,004`행** (`2022-01-01 ~ 2026-12-29`, 생존편향 주의 명시)
  - **ML 랭커 점수 (`ml_rank_scores`)**: **`lgbm_ranker_v24`** (`LightGBM 4.7.0` native, 무-sudo `libgomp` 심볼릭링크, 30피처 = OHLCV 22 + OpenDART 4 + 수급 4), `552,194`행 적재
    - OOS RankIC `+0.0394` · RankICIR `+0.3546` · Top 10% 5일 순수익 `+1.180%` · Bottom 10% `-0.742%` · **L/S 스프레드 `+1.922%`**
    - 상위 Gain: `inst_5d_to` (`1,737.3`), `vol_std20` (`1,153.4`), `foreign_5d_to` (`877.0`), `pbr_log` (`792.5`)
  - Qlib 내보내기: `.local/datasets/krx-pit-5y/qlib_csv`
- **5년 PIT OOS 캘리브레이션 (`runtime/analysis/calibrated_registry.json`, `v2.4-5y-pit-ml-flow-2026-12-29`)**:
  - [v2.4 수급·ML OOS 보고서](lab/scenarios/krx-v24-flow-ml-report.md) · [Lean 교차검증 보고서](lab/scenarios/lean-crosscheck-report.md)
  - 분할: IS `2022-01-03`~`2024-12-30` / embargo `15`봉 / OOS `2025-01-23`~`2026-12-29`
  - 승격 유지: **`T32+weekly_mtf`** (`routing_025r_10r`): IS `265`건 `+0.808%`, OOS `153`건 `+1.681%`, `ex-top2 +0.798%`, PF `1.43`, `+0.475R`
  - 수급 결합 후보(`SWING_TREND_REVERSAL+mtf+ks11+flow_buy5d`): IS `637`건 `+0.762%`, OOS `709`건 `+3.893%` (`ex-top2 +3.614%`, PF `2.03`, `+0.590R`) — 상위 300 생존편향 한계로 **`CANDIDATE_FLOW_CAVEAT / REPORT_ONLY`** 유지
  - **G06 1R 포트폴리오 교차검증 (`T32+weekly_mtf`, 1억 원 시작)**:
    - 벡터 (`oos_ablation_5y`, `123`건): **`129,497,988 KRW`** (`+29.50%`, CAGR `+14.87%`, MDD `22.55%`)
    - QuantConnect Lean 오프라인 Docker (`80`종목·`80`건·`160`체결): **`110,215,713 KRW`** (`+10.22%`, CAGR `+5.35%`, MDD `25.28%`, `open_positions_remaining: 0`)
- **Hermes 실프로필 (`~/.hermes/profiles/invos/`) & 운영 서비스**:
  - `hermes-gateway.service`: `active`, `invos-ux` 네이티브 플러그인(`CallbackQueryHandler ^invos:`, VTS 모의주문 버튼 제거), `kis-market` **12도구**, `kis-exec: enabled: false`, `mnf-observation` **32도구** (`order_authorized: false`, `.env 0600`)
  - 텔레그램 임원용 HTML 카드 + **3패널 다크 PNG 차트**(캔들/PBV/SMA/ML+수급 배지 | 거래량 | 외인·기관 누적 순매수 or RSI14) + Apache-2.0 `lightweight-charts` 인터랙티브 HTML
  - 사용자 타이머 **6개** 활성(`systemd --user`, `Persistent=false`, KRX 휴장일 완전 침묵, `Asia/Seoul`): `invos-pre-open.timer` (`08:30 KST`), `invos-ws-intraday.timer` (`08:55 KST`), `invos-intraday-guard.timer` (`09:05–15:25 KST`, 10분 주기 예외 무소음 가드 + 다일 보유 보호), `invos-minute-archive.timer` (`15:55 KST`), `invos-pit-update.timer` (`16:05 KST`, 일봉·지수·상위300+보유 수급·ML 점수 SQLite 적재), **`invos-post-close.timer` (`16:15 KST`, PIT 갱신 직후 최신 종가 이중가림 복기)**
  - 루트 데몬: `kis-investment-market.{socket,service}` `active` (`kis_quote_check.py`/`kis_market_service.py` 확장 반영 시 `sudo install` 필요), `kis-investment-exec.socket` `active` (`account-read-only`, `dev_live_locked: true`, `order_authorized: false`)
- **검증 현황**: `./operate/self-verify` (`L1–L6` **PASS**, 9/9 redlines), `L9` (`lab/verify/parity_gate.py`) **11/11 PASS**, v2.8·v2.7·v2.6·v2.4·UX·exec·pipeline·mnf_mcp·phase0–4 단위 테스트 **87/87 PASS** (`test_v28_qualitative_guardrails` 포함), v2.7 & v2.6 10년 PIT 스칼라↔벡터 패리티 **각 30/30 PASS** (`0` 불일치), 라이브 `counter_thesis` Gemini+네이버뉴스 5건 `source: gemini` 확인, 로컬 Hermes 플러그인(`invos-ux`) 동기화 완료
- **보안**: SSH `PasswordAuthentication no`, `.env` `0600`, `PII`/`CANO` 스크럽 완료, `LIVE_NETWORK_BLOCKED = True`, vendor `kis-trading-mcp` 영구 차단, `invos:vts_order` 킬스위치 선차단 검증 완료

## 3. 다음 검증
1. 루트 `kis-investment-market` 데몬에 v2.4 확장 파일(`kis_quote_check.py`, `kis_market_service.py`) 반영 (`sudo install` + `systemctl restart`).
2. VTS 모의투자 실호출 테스트 시 `~/.hermes/profiles/invos/.env`(0600)에 `KIS_VTS_APP_KEY`, `KIS_VTS_APP_SECRET`, `KIS_VTS_CANO`, `KIS_VTS_ACNT_PRDT_CD` 추가.
3. 첫 개장일 실장 자동 실행(`08:30` 장전 · `08:55` WS · `09:05–15:25` 10분 예외 가드 · `15:45` 장후 이중가림 · `15:55` 분봉 누적) 및 `SWING_TREND_REVERSAL+mtf+ks11+flow_buy5d` VTS 전진 검증.
