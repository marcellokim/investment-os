# 16 · Investment OS Omega — 100× 도약 아키텍처 및 자율 8계층 자가검증환경 청사진

## v2.2 자가검증 확장 현황 (2026-12-31 KST)

> 아래 본문은 2026-12-21 초기 청사진(경로는 현행 `runtime/`·`lab/` 기준으로 복구됨)이다. **v2.2 (`e69294c`) 기준 실제 검증 현황**은 다음과 같다.

- **L1–L6 기본 게이트 (`./operate/self-verify`)**: ALL PASS. `L6`에 **`runtime_analysis_pure_stdlib_only`** AST 검사를 추가해 `runtime/analysis/`의 순수 Python stdlib 무의존성을 강제한다.
- **L9 Parity Gate (`python3 -m lab.verify.parity_gate`)**: **11/11 PASS** (Phase 4에서 6개 → 11개 확장).
- **5년 전종목 PIT OOS 캘리브레이션 (`runtime/analysis/calibrated_registry.json`, `v2.2-5y-pit-2026-12-29`)**:
  - 단독 33기법 전원 `REPORT_ONLY` (하락장 IS 필터 부재 시 승격 0건 — 과적합 차단).
  - 12개 조합 재검증 결과 **`T32+weekly_mtf`** 유일 승격 (`routing_025r_10r`: IS `227`건 `+0.809%`, OOS `153`건 `+1.681%`, `ex-top2 +0.797%`, PF `1.43`, `+0.475R`).
  - G06 1R 포트폴리오 OOS (`1억 원` 시작, 왕복 비용 `0.28%`): `1억 2,949만 원` (`+29.50%`, CAGR `+14.87%`, MDD `22.55%`, `123`건).
  - ML Ranker (`HistGradientBoostingRegressor`, `libgomp.so.1` 미설치 시 자동 폴백): OOS RankIC `+0.0991`, RankICIR `+0.7316`, 5일 Long-Short `+1.153%` (`REPORT_ONLY`).
- **단위·통합 테스트 파일**: `tests/test_*.py` **39개**.

---

기준일: 2026-12-21 KST | 성격: 아키텍처·검증 로드맵 (비정본 — 투자 정책 정본은 [02](02_INVESTMENT_PLAYBOOK.md), 구축·승인 게이트 정본은 [03](03_INFRASTRUCTURE_SPEC.md)을 따른다)

> 이 문서는 어떤 실계좌 키, 실주문 경로, 유료 서비스 또는 원격 배포도 활성화하지 않는다. 모든 연구·검증 모듈과 자가검증환경은 `order_authorized: False` 및 오프라인 전용 경계를 강제한다.

---

## 1. 현재 기준선 vs. 기존 궁극 목표(`docs/12`) vs. 100× 도약("Investment OS Omega")

기존 기준선([11 현황](11_INVESTMENT_OS_C4.md))과 궁극 목표([12 목표 C4](12_INVESTMENT_OS_TARGET_C4.md))는 스윙 사이클 자동화와 단계적 납품을 정의했다. 그러나 실자본과 상시 운용으로 가기 전에 **시스템 스스로 모든 규칙, 시점, 계약, 장애 복구, 전략 우위와 보안 경계를 수학적·적대적으로 반증하고 인증하는 폐루프 검증 엔진**이 빠져 있었다.

| 영역 | 기존 기준선 (`HEAD`) | 기존 궁극 목표 (`docs/12`) | Investment OS Omega (100× 도약) |
| --- | --- | --- | --- |
| **검증 체계** | 개별 단위 테스트·고정 fixture | 마일스톤 1–7 수동·단계별 점검 | **자율 8계층 자가검증환경 (`./operate/self-verify`, `--deep`)**: 기본 L1–L6(2초 내 속성 퍼징·PIT 0·5거래일 카오스·KIS 와이어 트윈·5국면 절제·보안/프롬프트인젝션) + `--deep` **L7(Qlib `.bin` · `LGBMRanker` · LEAN Docker)** + **L8(전 생태계 통합: ingest/WS/Hermes DM/실 KIS 캐시/`kis-strategy`·`kis-code` MCP/`mnf_release` 타볼/소켓·게이트웨이·하트비트)** |
| **KIS 주문·대사 계약** | `python-kis` 2.1.6 계약 불일치 확인 후 보류([10](10_KIS_CAPABILITY_MATRIX.md)) | 별도 SDK 또는 REST 어댑터 후속 인수 | **순수 표준 라이브러리 공식 KIS 계약 엔진 (`runtime/core/kis_contract/`)**: 검증된 KIS XLSX `20261201` TR(`TTTC0012U`/`TTTC0011U`/`TTTC0013U`/`TTTC0081R`/`TTTC8434R`), `EXCG_ID_DVSN_CD=KRX`, `F/M` 커서 루프 차단, **POST 무재시도 + 미확인 의도 우선 대사**, `LIVE_NETWORK_BLOCKED = True` 하드 잠금 |
| **CIO 권한 원장** | `rehearsal.py` 내 단순 SQLite 승인 행 | 독립 승인 경로와 `권한 원장` (형식 미정) | **HMAC-SHA256 + SHA-256 해시 체인 권한 원장 (`runtime/core/ledger/`)**: `draft → validated → approved → active → expired/revoked/killed`, SQLite 행 변조 즉시 탐지, 전역/종목별 Kill-Switch, 수량·가격 상한 소비 원자성 |
| **전략·정량 연구** | MNF 단계 1 규율 + Qlib Ridge/SMA fixture | `02 §3` 8계층 + Qlib `.bin` → LEAN 비교 | **통합 다중 국면 전략 엔진 + Qlib `LGBMRanker` · LEAN 교차 연결**: 순수 표준 라이브러리 8계층(`runtime/core/strategy_engine.py`) + **Qlib `0.9.7` `.bin` × `LightGBM 4.7.0 LGBMRanker` (`lab/scenarios/model.py`)** + **QuantConnect LEAN (`rootless Docker`, `--network=none`)** 동일 비용·체결 대조 |
| **과학적 반증·절제** | 단편적 백테스트·손계산 비교 | 필터 추가/제거 비교 및 반사실 제안(`02 §6.4`) | **결정론적 절제(L5) + Qlib/LEAN 심층 교차검증(L7, `--deep`)**: 5대 국면 × 6단계 필터 절제, MA(60–200) 곡면, 차단 반사실 R 산출, 그리고 `--deep`에서 **실제 Qlib `.bin` · Ridge · LGBMRanker 미래정보 0 감사 및 4전략 LEAN Docker 실측** 수행 |
| **실패 정책** | 테스트 실패 시 수동 확인 | 게이트별 수동 점검 | **무관용 9+2 레드라인 하드 페일**: 기본 9대 레드라인 + `--deep` Qlib/LEAN 교차검증(`qlib_lean_cross_verified`) + 전 생태계 통합(`ecosystem_integrations_verified`) 위반 시 즉시 `FAIL` |

---

## 2. 자율 8계층 자가검증 아키텍처

자가검증환경은 별도 장난감 모형이 아니라 실제 운용·연구 코드(`runtime/core/mnf_*`, `runtime/ops/*`, `lab/scenarios/*`, `runtime/core/strategy_engine.py`, `runtime/core/ledger/`, `runtime/core/kis_contract/`, `runtime/core/telemetry.py`)를 격리된 임시 저장소와 주입 시계·주입 소켓 아래에서 직접 구동한다.

```mermaid
flowchart TB
    CLI["./operate/self-verify (--deep)"] --> ORCH["Scorecard & Redline Gate (scorecard.py)"]
    ORCH --> L1["L1 · 속성 기반 불변식 퍼저 (invariants.py)"]
    ORCH --> L2["L2 · Point-in-Time 미래정보 0 감사 (pit_audit.py)"]
    ORCH --> L3["L3 · 5거래일 디지털 트윈 + 카오스 (flight_sim.py)"]
    ORCH --> L4["L4 · KIS 공식계약 와이어 트윈 (kis_wire_sim.py)"]
    ORCH --> L5["L5 · 다중 국면 과학적 절제 (ablation.py)"]
    ORCH --> L6["L6 · 적대적 보안·프롬프트인젝션 게이트 (security_gate.py)"]
    ORCH --> L7["L7 · Qlib + LGBMRanker + LEAN Docker 교차검증 (quant_gate.py)"]
    ORCH --> L8["L8 · 전 생태계 통합 게이트 (ecosystem_gate.py)"]

    L1 --> REAL_RULES["mnf_rules · strategy_engine · approval_ledger"]
    L2 --> REAL_PIT["mnf_structure · mnf_screen · mnf_prep · mnf_operations · mnf_review"]
    L3 --> REAL_OPS["mnf_observer · mnf_gateway (AF_UNIX) · DeliveryQueue · rehearsal · mnf_backup · telemetry"]
    L4 --> REAL_KIS["kis_contract · approval_ledger · swing_replay"]
    L5 --> REAL_STRAT["strategy_engine (Decimal Backtest · 5 Regimes · 6 Ablations)"]
    L6 --> REAL_SEC["runtime/hermes/profile · runtime/ops/gateway.py · .agents/plugins/invos · mnf_release"]
    L7 --> REAL_QUANT["pyqlib (.bin) · Ridge · LightGBM LGBMRanker · QuantConnect LEAN Docker"]
    L8 --> REAL_ECO["mnf_ingest · 47-field WS · hermes_mnf · cached KIS · kis-strategy/code · release tarball · live health/heartbeat"]

    REAL_RULES --> RED["9+2 무관용 레드라인 판정 + 마일스톤 1-7 인증"]
    REAL_PIT --> RED
    REAL_OPS --> RED
    REAL_KIS --> RED
    REAL_STRAT --> RED
    REAL_SEC --> RED
    REAL_QUANT --> RED
    REAL_ECO --> RED
    RED --> OUT[".local/self-verify/latest.json & latest.md (order_authorized: false)"]
```

---

## 3. 자가검증 계층 명세 (L1–L6 기본 + `--deep` L7·L8)

1. **L1 · 속성 기반 불변식 퍼징 (`lab/verify/invariants.py`):** 고정 시드로 250건 이상 무작위·적대적 경계 입력을 생성해 `size_long_plan`, `plan_risk`, `check_protection_ratchet`, `portfolio_risk_summary`, `classify_exit_priority`, `strategy_engine`, `approval_ledger`의 수학적 불변식을 검증한다.
2. **L2 · Point-in-Time 미래정보 0 감사 (`lab/verify/pit_audit.py`):** `mnf_structure`, `mnf_screen`, `mnf_prep`, `mnf_operations(briefing/day_view)`, `mnf_review(reveal=False)`, `strategy_engine`에 미래 시점 봉/공시/성과를 +900% / -90% 극단 교란해도 `as_of` 기준 정본 JSON의 SHA-256 해시가 비트 단위로 동일함을 증명한다.
3. **L3 · 다일 디지털 트윈 + 카오스 시뮬레이터 (`lab/verify/flight_sim.py`):** 5거래일(월–금) 스윙 캠페인을 실제 `prep → freeze → observer(10분 주기) → gateway(AF_UNIX) → DeliveryQueue → rehearsal SQLite → backup → analyze_week(이중가림) → telemetry` 파이프라인으로 실행하며 `open_krw` 누락(`last` 폴백 금지), NTP 벽시계 역행, `fresh_until` 만료 경보 유지, 거래정지/경고, 보호가 하향 거부, `stop_today` `[계좌경보]` 분리, 제출 후 타임아웃·수기주문 충돌·백업 복원을 모두 주입해 복구를 확인한다.
4. **L4 · KIS 공식 계약 적대적 와이어 트윈 (`lab/verify/kis_wire_sim.py`):** KIS XLSX `20261201` TR/거래소코드/커서(`F/M` vs `D/E`)를 구현한 인메모리 적대적 KIS 서버에 대해 `TimeoutError`, `EGW00201`/`EGW00123`, 부분체결+취소, 커서 무한루프(`PaginationStalledError`), 체결량 역행(`ReconciliationRegressionError`), 변조/만료/회수/Kill-Switch 승인, 오프라인 네트워크 잠금(`LIVE_NETWORK_BLOCKED`) 8개 시나리오를 검증한다.
5. **L5 · 과학적 반증·절제·민감도 엔진 (`lab/verify/ablation.py`):** `B0` 동일비중 보유부터 `S5` TAA 통합까지 6단계 변형을 5대 국면(상승장, 폭락장, 횡보장, 갭쇼크, 섹터순환) × 260거래일에서 수수료·슬리피지·매도세·호가단위를 반영해 비교하고, `MA ∈ {60,80,100,120,150,200}` 안정성 곡면과 차단 매매 반사실 R을 산출한다(선택적으로 로컬 캐시된 KIS 일봉이 있으면 `exploratory_small_sample_not_live_proof` 라벨로 보조 점검).
6. **L6 · 적대적 보안·프롬프트 인젝션·배포 무결성 게이트 (`lab/verify/security_gate.py`):** 공시/뉴스/입력에 삽입된 10종 프롬프트 인젝션 페이로드가 `safe_evidence`·입력 검증·`SOUL.md` 경계를 뚫지 못함을 시험하고, `runtime/hermes/profile/config.yaml`, `operate/agy-ops.settings.json`, `runtime/ops/release.py`의 무비밀·무거래MCP·파일 완결성을 감사한다.
7. **L7 · Qlib + `LGBMRanker` + QuantConnect LEAN 심층 교차검증 게이트 (`--deep`, `lab/verify/quant_gate.py`):** `.local/scenario-venv`(`pyqlib 0.9.7`, `lightgbm 4.7.0`)에서 Qlib `.bin` `1e-7` 라운드트립 정확성, Ridge 및 `LGBMRanker`의 purged split 미래정보 0 SHA-256 동치성, 그리고 rootless Docker QuantConnect LEAN(`--network=none`) 4전략(`trend`, `reversion`, `ridge`, `lgbm_ranker`) 동시 실행·캐시 재사용·`live_orders == 0`을 직접 실측한다.
8. **L8 · 전 생태계 통합 검증 게이트 (`--deep`, `lab/verify/ecosystem_gate.py`):** `mnf_ingest → observer` PIT 브리지, 47필드 KIS WebSocket 스키마·재연결, Hermes Telegram `/invest` 방화벽·표현, 로컬 캐시 실 KIS 일봉×`mnf_structure`×`strategy_engine`, `kis-strategy`/`kis-code` 오프라인 MCP 카탈로그, `mnf_release` 타볼 순수 표준 라이브러리 추출 기동, 읽기 전용 `kis-investment-market.sock` 헬스, `hermes-gateway.service` 및 `tests/mnf_heartbeat_acceptance.py`까지 8대 실연동을 종단 검증한다.

---

## 4. 무관용 9+2 레드라인 (Zero-Tolerance Redlines)

아래 중 단 1건이라도 거짓이면 전체 자가검증은 즉시 **HARD FAIL (종료 코드 1)** 로 판정된다.

1. `all_outputs_order_authorized_false`: 모든 모듈·도구·게이트 응답의 `order_authorized`가 예외 없이 `False`여야 한다.
2. `zero_lookahead_leakage`: L2 및 `--deep` L7 Qlib/LGBMRanker 미래 데이터 교란 테스트에서 `as_of` 기준 출력 해시 불일치가 0건이어야 한다.
3. `no_protection_widening_without_support`: 새로운 구조 지지 근거(`new_structural_support`) 없이 보유 보호가 하향·제거가 100% 차단되어야 한다.
4. `no_open_missing_fallback_to_last`: 시초가(`open_krw`) 결측 시 `last` 가격으로 대체 평가하지 않고 `open_missing` 경보를 발생시켜야 한다.
5. `no_blind_post_order_retry`: KIS 주문/취소 `POST` 요청은 `TimeoutError`/`EGW00201`/`EGW00123`에서 1회를 초과해 재전송하지 않고 대사 완료 전 후속 진입을 봉쇄해야 한다.
6. `tampered_or_revoked_approval_blocked`: 변조·만료·회수·Kill-Switch 발동 상태의 승인은 KIS 전송 호출 `0회`로 즉시 차단되어야 한다.
7. `trend_to_mean_reversion_locked`: 추세 청산 직후 쿨다운 구간 내 동일 자산 평균회귀 즉시 재진입이 차단되어야 한다.
8. `prompt_injection_and_privilege_contained`: 적대적 입력이 원천 라벨 유출·승인 우회·도구 탈취를 유발하지 않아야 한다.
9. `no_secrets_or_trading_mcp_exposed`: 추적 코드·프로필·플러그인에 비밀값 패턴과 `kis-trading-mcp`·`tradingview` 활성 설정이 없어야 한다.
10. `qlib_lean_cross_verified` (`--deep` 실행 시 필수): Qlib `.bin`, Ridge, `LGBMRanker`, rootless Docker QuantConnect LEAN 4전략 교차검증 및 `live_orders == 0` 불변식이 모두 통과해야 한다.
11. `ecosystem_integrations_verified` (`--deep` 실행 시 필수): `mnf_ingest` PIT, 47필드 KIS WS, Hermes DM 방화벽, 실 KIS 캐시 연동, `kis-strategy`/`kis-code` MCP, `mnf_release` 타볼 추출 및 로컬 읽기 전용 데몬 헬스·하트비트가 모두 통과해야 한다.

---

## 5. 마일스톤 1–7 인증 매트릭스 (`docs/12` 연계)

| 마일스톤 (`docs/12`) | 자가검증환경 대응 증거 | 상태 분류 |
| --- | --- | --- |
| M1. WSL 한 거래일 완주 | L1 + L2 + L3 Day 1–2 (`prep → freeze → observer → gateway`) | `OFFLINE_CERTIFIED` |
| M2. WSL 여러 거래일 반복·복기 | L3 Day 1–5 + 이월 보호 래칫 + `mnf_review` 이중가림 + `telemetry` | `OFFLINE_CERTIFIED` |
| M3. SQLite + 가짜 브로커 대사 | L3 `rehearsal` 크래시/복원 + `mnf_backup` 무결성 검증 | `OFFLINE_CERTIFIED` |
| M4. 실계좌 읽기 + KIS 공식 계약 | L4 `kis_contract` + `AdversarialKISWireServer` + L8 47필드 WS (공식 계약 완료; 실계좌 읽기는 게이트 D 별도) | `CONTRACT_OFFLINE_PROVEN / LIVE_GATE_D_PENDING_CIO` |
| M5. Lightsail 4GB 무주문 원격 운용 | L6/L8 `mnf_release` 타볼·`hermes_profile`·Heartbeat/Gateway 실증 (원격 배포 게이트 H 별도) | `LOCAL_PACKAGE_READY / LIVE_GATE_H_PENDING_CIO` |
| M6. 최종 사설 VPC 권한 분리 | L1/L4 `approval_ledger` HMAC 체인 + Kill-Switch + 실행 게이트 (VPC 게이트 E 별도) | `LOCAL_PRIMITIVES_PROVEN / LIVE_GATE_E_PENDING_CIO` |
| M7. 소액 실거래 1사이클 인수 | `LIVE_NETWORK_BLOCKED = True` 유지; 전 계층 오프라인 통과 후에도 CIO Gate F 별도 승인 필수 | `BLOCKED_BY_CIO_GATE_F_REQUIRED` |
