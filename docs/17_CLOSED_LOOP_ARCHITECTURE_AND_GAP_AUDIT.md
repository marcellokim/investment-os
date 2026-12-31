# 17 · 이중 루프 폐루프 아키텍처 · MNF/오픈소스 활용 감사 · AlgoLab KIS 맹점 및 KIS 실행/WS 재활용 설계

## v2.2 격차 해소 현황 (2026-12-31 KST)

> 아래 본문은 2026-12-24 감사 스냅샷(경로는 현행 `runtime/`·`lab/` 기준으로 복구됨)이다. **v2.2 (`e69294c`) 기준 6대 MNF 방법론 격차 해소 상태**는 다음과 같다.

| 격차 항목 | 2026-12-24 감사 상태 | 2026-12-31 v2.2 현재 상태 |
| --- | --- | --- |
| **1. MNF 원문 코퍼스 학습** | `220 / 6,681`편 (`3.3%`) | **완료** (`6,744 / 6,744`편 전수 Aside v1.0.0 통합: `mnf-ai-spec.md`, `mnf-ai-rules.json`) |
| **2. 33기법 + 시장국면 + 펀더멘털 + 3-스크린 미시구조** | 텍스트 태그만 존재, 판독기 부재 | **완료** (`runtime/analysis/` 순수 stdlib 9모듈: `market_regime`, `fundamental`, `technical` 33기법+MTF, `microstructure` 3-스크린·허매수 필터) |
| **3. KRX / OpenDART / FRED / ECOS & 5년 PIT DB** | 키 미연결, 장기 DB 부재 | **완료** (`.local/datasets/krx-pit-5y/pit.sqlite3`, `3,210,955` OHLCV, `2,987`종목/상폐 `315`, OpenDART `103,547`, 매크로 `14,809`/FRED 12+ECOS 6, 오류 `0`건) |
| **4. 5년 OOS 검증 및 파라미터 승격** | 미검증 | **완료** (`T32+weekly_mtf` 유일 승격 `routing_025r_10r`, G06 1R OOS `+29.50%`, ML RankIC `+0.0991`, 단독 33기법 `REPORT_ONLY`) |
| **5. `L9` Parity 게이트 & `L6` AST 무의존성** | 미구축 | **완료** (`L9` **11/11 PASS**, `L6 runtime_analysis_pure_stdlib_only` PASS, 테스트 파일 `39`개) |
| **6. Hermes 28도구 + 텔레그램 `.md` 번들 + 타이머** | `Jobs: 0`, 번들 미연결 | **완료** (`hermes-gateway.service` `active`, 28도구, `.md` 번들 실수신·멱등성 검증, 사용자 타이머 4개 활성) |
| **잔여 게이트 (별도 승인/실측 대기)** | — | ① 다음 거래일 장 개장 실측(`08:10`/`08:50`/`15:50`/`15:55`) ② Lightsail 원격 이관(Gate H) ③ 실거래·주문 실행 경로(Gate E/F, 현재 `kis-exec: enabled: false`, `order_authorized: false`) |

---

- **기준 시각:** 2026-12-24 KST
- **문서 성격:** 아키텍처 설계·구현 감사·맹점 대조·로드맵 정본 보조 기록. [02 투자 정본](02_INVESTMENT_PLAYBOOK.md)과 [03 인프라 정본](03_INFRASTRUCTURE_SPEC.md)을 수정하거나 대체하지 않는다. 계좌 연결, 실거래, 유료 배포, `KIS Trading MCP`·`python-kis`·실전 `KIS WS` 운영 활성화는 **CIO 별도 승인 게이트(D/H/E/F)** 전까지 잠금(`order_authorized: False`) 상태다.

---

## 0. 핵심 설계 철학: 과잉 보수주의 탈피와 단일 혁신 구조 (`Executable Scenario IR`)

이 프로젝트의 목표는 "실패하지 않는 빈 껍데기"가 아니라 **기존 레거시 퀀트·자동매매 구조를 뒤집는 과감한 혁신 구조("바다를 끓이는" 설계)**다. 단, 대담한 혁신은 **파산만 물리적으로 막는 3개의 얇은 기계적 생존 안전핀** 위에서 최대 속도로 실행한다.

### 0.1 3대 기계적 생존 안전핀 vs 과감한 혁신 영역

| 구분 | 포함 항목 | 설계 원칙 |
| --- | --- | --- |
| **절대 풀지 않는 3대 생존 안전핀**<br/>(파산 방지용 최소 물리 핀) | ① 자본·손실 상한(`1R`·일일/총노출 한도) + 독립 Kill-Switch<br/>② POST 1회 제한·대사 우선(중복/반대 포지션 버그 차단)<br/>③ 자격증명 격리·CIO 승인 게이트([03 §8](03_INFRASTRUCTURE_SPEC.md)) | 이 3개 물리 핀만 지키면 계좌가 한 번에 파산할 수 없다. |
| **과감하게 감수·돌파할 혁신 영역**<br/>(3대 안전핀 안쪽의 최대 속도 혁신) | ① 매매 아이디어→백테스트→실시간 감지→실행 자동화 마찰 제거<br/>② 전 시장 2초 자동 스캔·선제 제안형 **Co-CIO Hermes** 오케스트레이션<br/>③ 탐색적 소액 리스크 감수(`0.25R` 탐색·선제 실행) 및 **전략·예산 단위 위임(`Strategy-Scoped Mandate`, 향후 [02](02_INVESTMENT_PLAYBOOK.md)·[03](03_INFRASTRUCTURE_SPEC.md) 정본 개정·CIO 승인 검토 대상)** | 3대 안전핀 안쪽에서는 "모호하면 전부 `block`" 같은 관료적 소극성을 걷어낸다. |

### 0.2 모든 레거시를 뒤집는 단일 혁신 구조: `Executable Scenario IR`

현재 하나의 매매 아이디어는 **6개 포맷**(`MNF Draft JSON` · `Qlib/LEAN YAML` · [strategy_engine.py](../runtime/core/strategy_engine.py) · [mnf_observer.py](../runtime/ops/observer.py) · [kis_contract.py](../runtime/core/kis_contract/) · [mnf_review.py](../runtime/core/mnf_review.py))으로 분절돼 있어 수동 번역 비용, 백테스트↔실전 괴리(Parity 오류), 보수적 작동 마비를 낳는다. 이를 **`Executable Scenario IR` (단일 실행 중간표현 컴파일러)** 하나로 통합한다 (`One IR -> 4 Targets`).

```mermaid
flowchart TB
    IR["Executable Scenario IR (단일 진실 원천: 가설·셋업·트리거·무효·위험·만료)"] --> T1["1. Quant Compiler (Qlib + LEAN + 시작일 민감도 + Ablation)"]
    IR --> T2["2. Live Detector (47필드 KIS WS + 주·일·분봉 MTF + 33기법 실시간 판독)"]
    IR --> T3["3. Execution State Machine (HMAC Ledger + kis_contract + Narrow MCP 무개입 이행)"]
    IR --> T4["4. Attribution and Evolution (조항별 결과 귀속 + Lessons Learned + agy 패치 백로그)"]
```

| 타깃 | 컴파일 대상 및 제거되는 레거시 병목 |
| --- | --- |
| **1. `IR -> Quant Compiler`** | 단일 IR에서 `Qlib` 피처·`LGBMRanker`/`Ridge`·`LEAN` 백테스트·시작일 롤링 민감도·Ablation을 즉시 생성·실행한다(별도 YAML 재작성 제거). |
| **2. `IR -> Live Detector`** | 백테스트와 완전히 같은 코드·피처 정의로 `KIS WS`(47필드)·주/일/분봉 MTF·33개 매매기법 셋업을 실시간 감시해 **백테스트↔실전 Parity 100%**를 보장한다. |
| **3. `IR -> Execution State Machine`** | CIO가 IR(및 `approval_ledger` HMAC 예산)을 승인하면 진입·분할·단조 트레일링·청산·대사를 추가 개입 없이 끝까지 집행한다. |
| **4. `IR -> Attribution & Evolution`** | 거래 종료 후 손익·이탈을 IR의 개별 조항(가설/필터/트리거/사이징/집행)에 1:1 귀속시켜 `Lessons Learned`와 **Hermes→`agy` 실행 가능 백로그·코드 패치 초안**을 자동 생성한다. |

### 0.3 과잉 보수주의 탈피 4대 전환

| 기존 보수적 병목 | 과감한 혁신 전환 | 적용 조건 / 거버넌스 |
| --- | --- | --- |
| 모호하면 무조건 차단 / `entry: null` 강제 | 정량 가능 조건만 분리해 즉시 백테스트·감시, 불확실성은 **탐색적 소액 한도(예: `0.25R`)** 옵션으로 제시 | CIO 승인 하에 탐색 vs 보수 모드 선택(정책 변경 시 정본 [02](02_INVESTMENT_PLAYBOOK.md) 개정 절차 선행) |
| 사람이 1–12종목 수동 입력 후 `screen` | KRX 전종목 2초 압축 + MTF·33기법 자동 스캐너가 매일 선제 후보·반례 브리핑 생성 | `order_authorized: False` 유지 상태에서 선제 발굴 자동화 |
| 질문해야만 답하는 수동 챗봇 Hermes | 장전·장중·장후 능동 오케스트레이터 + 시나리오 백로그 발의형 **Co-CIO** | 자가 코드 수정 금지(`agy` 경유 백로그만 발행) |
| 6개 분절 포맷 수작업 동기화 | **`Executable Scenario IR`** 단일 진실 원천에서 백테스트·실전감지·실행·복기 동시 컴파일 | 전 타깃 `L1–L8` Parity 자가검증 통과 필수 |

---

## 1. 이중 루프 폐루프 시나리오 아키텍처 (Dual-Loop Closed-Loop Scenario Architecture)

CIO의 투자 의사결정과 시스템 유지보수를 **운용 루프(Stage 1–4, Hermes 주도)**와 **엔지니어링 루프(Stage 5, Antigravity CLI `agy` 주도)**로 분리한다. 운용 에이전트(Hermes)는 장중·장후 자가 코드 수정을 하지 않고, 구조화된 **Lessons Learned**와 **개발 백로그 티켓**만 발행해 인간 CIO와 `agy`의 검증을 거쳐 승격한다.

```mermaid
flowchart LR
    S1["Stage 1: Scenario Specification (가설 명세화)"] --> S2["Stage 2: Quantitative Calibration (백테스트·절제 정교화)"]
    S2 -->|"CIO 승인·동결 (plan_sha256)"| S3["Stage 3: Conditional Execution (조건부 이행·대사)"]
    S3 --> S4["Stage 4: Post-Mortem and Triage (교훈 증류·백로그 적재)"]
    S4 -->|"교훈 참조"| S1
    S4 -.->|"Dev Backlog (Hermes to agy)"| S5["Stage 5: Offline Engineering (개발·자가검증·배포)"]
    S5 -.->|"검증 릴리스 (mnf_release)"| S3
```

### 1.1 공식 5단계 워크플로 계약

| 단계 | 정식 영문명 / 국문명 | 핵심 수행 내용 | 핵심 산출물 (Artifact) |
| --- | --- | --- | --- |
| **Stage 1** | **Hypothesis Structuring & Scenario Specification**<br/>(가설 구조화 및 시나리오 명세화) | CIO의 예측·아이디어를 표준 스키마(가설·수익 원천·무효화 조건·기간·진입/보호/목표가·정량/재량 경계)로 변환한다. 실데이터로 유동성·호가·강제 제외·위험 수량(`size`)을 즉시 대조해 결함 시 보류한다. | `Scenario Draft` (`draft`, 미승인 초안) |
| **Stage 2** | **Quantitative Backtesting & Calibration**<br/>(정량 검증·절제·정교화) | 가설 유형별 3대 검증([02 §5](02_INVESTMENT_PLAYBOOK.md))을 수행한다: ① 정량 규칙 → PIT 백테스트·OOS·Ablation(`Qlib`·`LEAN`) ② 맥락 가설 → 반례 포함 유사 사례 대조(Historical Analogy) ③ 신규 패턴 → 전진 모의 관찰(Forward Validation). 증분 기여 없는 복잡 필터는 폐기 후 계약을 동결한다. | `Validation Report` + `Frozen Scenario Contract` (`plan_sha256`, `validated`) |
| **Stage 3** | **Deterministic Conditional Execution & Reconciliation**<br/>(결정론적 조건부 이행 및 대사) | CIO 명시적 승인(`Permission Ledger` HMAC·유효기간) 하에 장중·다일·특정 기간·조건별 상태 머신을 이행한다. 우선순위는 [03 §7.3](03_INFRASTRUCTURE_SPEC.md) 기준 **긴급 차단·위험 한도 → 보호·청산 → 기존 보유 관리 → 신규 진입**이다. 장애·결측·타임아웃 시 신규 차단 및 **대사 우선(Reconcile-First)**을 강제하고 예외만 CIO에 상신한다. | `Operations Ledger` (관측·판정·의도·체결·대사 원장) |
| **Stage 4** | **Dual-Blind Post-Mortem, Lessons Distillation & Backlog Triage**<br/>(이중가림 복기·교훈 증류·백로그 적재) | ① 손익 가림(`B08`) 상태에서 프로세스 준수·생존 위반을 먼저 판정한 뒤 결과를 공개해 가설·판단·집행·운을 분리한다. ② 원시 로그 대신 **재사용 가능한 교훈(Lessons Learned)**만 정본 저장한다. ③ 반복 결측·규칙 누락·버그·수작업 병목을 **Hermes가 `agy`용 개발 백로그 티켓**으로 적재한다(자가 코드 수정 금지). | `Lessons Learned Ledger` + `Engineering Backlog Queue` |
| **Stage 5** | **Offline Engineering, Self-Verification & Release Maintenance**<br/>(오프라인 개발·자가검증·배포 유지보수) | CIO가 **Antigravity CLI (`agy`)**로 백로그를 선별해 코드·규칙·백테스트를 개발·보수한다. `./operate/self-verify --deep` 및 단위·Qlib/LEAN 전체 회귀 통과 후 `main`에 반영하고 불변 패키지([mnf_release.py](../runtime/ops/release.py))로 Hermes 런타임에 배포한다. | `Verified Release` (`git commit` + `mnf_release` 타르볼) |

### 1.2 전 과정 4계층 의사결정 권한 배분 (Decision Authority Matrix)

정본 [02 §4.3](02_INVESTMENT_PLAYBOOK.md)에 따라 Stage 1–5 전 과정의 판단을 4개 권한 계층으로 분리한다.

| 권한 계층 | 정식 용어 | 담당 주체 | 결정·처리 범위 | 불가침 원칙 |
| --- | --- | --- | --- | --- |
| **Layer 1** | **Deterministic Rule & Formula Layer**<br/>(결정론적 수식·규칙) | 코드 (순수 Python) | 가격 불변식(`stress_exit <= protect < trigger <= cap < target`), 수량 사이징, Open R·집중·ADV 한도, 120/60SMA·RS·ATR·단조 트레일링, 호가단위·결측 차단, 대사, Kill-Switch | 100% 재현성, 예외 우회 금지(Hard Constraint) |
| **Layer 2** | **Empirical Calibration Layer**<br/>(실증·백테스트 보정) | Quant 엔진 (`Qlib`·`LEAN`·`Ablation`) | 필터 채택/폐기, Lookback·손익비·보유일수 민감도 범위, `Ridge`/`LGBMRanker` 상대강도 점수, 국면별 기대값·MDD 기준 | PIT·OOS 검증 통과 후 **버전 고정 파라미터**만 반영(장중 자동 튜닝 금지) |
| **Layer 3** | **Verifiable LLM Advisory Layer**<br/>(검산 가능 LLM 보조) | Hermes / LLM | 비정형 예측 → 표준 시나리오 구조화, 공시·리포트 근거 추출, 반증 질문 생성, 선택지 압축 비교, 복기 요약, **교훈 초안·개발 백로그 티켓 작성** | `order_authorized: False`, 원문·코드 대조 실패 시 `미확인` 처리 |
| **Layer 4** | **Human Governance Layer**<br/>(CIO 재량·권한 승인) | CIO (사용자) | 시장 국면·공시 중요도 등 비정형 재량 판단, 시나리오 채택/승인/회수, Kill-Switch, 교훈의 정본 규칙 승격, 백로그 개발 우선순위·배포 승인 | 연구 검토(`reviewed`) ≠ 주문 실행 권한(`Permission Ledger`) |

### 1.3 Stage 3·4·5 세부 운영 계약

- **Stage 3 4가지 이행 시간축(Execution Horizon):**
  - **Intraday (장중):** 시초가 갭 확인(`open_missing` 시 `last` 대체 금지), 10분 주기 감시, `afternoon_risk`(14:30), `overnight_risk`(15:20).
  - **Multi-Day Swing (수일 보유):** 익일 장전 전일 확정 종가 보호 대사, 단조 상향 트레일링(새 지지 근거 없는 완화 차단), `reaction_deadline` 시간 손절, `watch` 상태 추가매수 차단.
  - **Time-Boxed Window (특정 기간):** 시나리오 `expires_at` 도달 시 신규 진입 자동 만료 및 재검토.
  - **Event/Condition-Driven (특정 조건):** 거래정지·시장경고·정정공시·시장 허가 하향 시 신규 진입 자동 차단(기존 보유 보호는 독립 유지).
- **Stage 4 `Lessons Learned` 4대 필수 필터 (단순 손익·일회성 운 저장 금지):**
  1. **Root Cause Tag:** `M`(시장국면) / `S`(구조판독) / `E`(진입규칙) / `R`(위험사이징) / `X`(집행·대사) / `D`(데이터결측) / `O`(운용오버헤드).
  2. **Traceability:** `plan_sha256` · `record_id` · 관측 시각 · 반례 연결.
  3. **Applicability:** 성립하는 국면·조건과 명시적 예외 범위.
  4. **Disposition:** `keep_as_note`(참고) / `propose_prohibition`(다음 주 금지규칙 후보) / `spawn_dev_backlog`(코드·규칙 백로그 발행).
- **Stage 4 → Stage 5 `Hermes → agy` 개발 백로그 표준 스키마:**
  - 필수 필드: `backlog_id`, `created_at_kst`, `source_stage`, `category`(`rule_gap`/`data_gap`/`bug`/`automation`/`calibration`), `evidence_refs`(`plan_id`/`record_id`/`lesson_id`), `problem_statement`, `proposed_spec`, `acceptance_criteria`, `priority`, `status`(`proposed` → `agy`에서 `accepted`/`implemented`/`rejected`).

---

## 2. MNF 직장인 스윙 방법론 구현도 감사 (`2026-12-24 KST`)

`runtime/`·`lab/` 핵심 모듈 총 `10,723`줄(실측 `wc -l`)을 [MNF 정제 설계](../lab/study/investor-methods/mnf-stage1-system-synthesis.md)와 대조해 세 층위로 분리 평가한다.

| 층위 | 현 달성도 (추정 근거) | 실제 구현 및 누락 내역 |
| --- | --- | --- |
| **A. 원문 학습 범위** | **약 3.3%** (`220 / 6,681`편) | 본문 근거 `209`편 + 목차 `11`편 열람 완료. **미열람 고신호 카테고리:** `리스크관리`(63편 중 2편), `직장인 스윙`(340편), `루틴`(239편), `장세분석`(208편), `추세/MTF`(93편), `진입·손절·익절`(79편), `기업·공시`(210편). |
| **B. 뇌동매매 방지·생존 울타리 (L0·L4·L5)** | **약 80–85%** | [mnf_rules.py](../runtime/core/mnf_rules.py)(3중+ADV+그룹 한도 사이징, 보호가 하향 금지 래칫, 서킷브레이커), [mnf_operations.py](../runtime/core/mnf_operations.py)(`Decimal`, `watch` 추가매수 차단), [mnf_review.py](../runtime/core/mnf_review.py)(이중가림 복기·`Z06`·생존위반 최상단 분리), [approval_ledger.py](../runtime/core/ledger/)(HMAC 승인·해시체인·Kill-Switch), [kis_contract.py](../runtime/core/kis_contract/)(POST 무재시도·대사 우선) 완비. |
| **C. MNF 매매 방법론 본체 (L1·L2·L3·동적 보유)** | **약 35–45%** | **핵심 공백 구간.** 아래 6대 본체 공백 존재. |

### 2.1 MNF 매매 본체 6대 공백

1. **매매기법 33편 판독기 부재:** [mnf-trading-techniques.md](../lab/study/investor-methods/mnf-trading-techniques.md)의 돌파(전고점/박스/신고가/재돌파/리테스트/가짜돌파 7징후), 눌림목(첫눌림/20일선/장대양봉 뒤), 수렴·재개가 `entry.technique` 텍스트 태그로만 남고 자동 구조 판독 코드가 없다(현재 진입 판정은 단일 `{basis, op, price}` 부등식 1건).
2. **멀티 타임프레임(주봉 → 일봉 → 분봉) 전무:** MNF 핵심인 주봉 방향 → 일봉 구조·무효 → 분봉 실행(시초 3–5분 안착·VWAP)이 없다. 현재 KIS 소켓은 ~80봉 일봉과 현재가 스냅샷만 지원하며 주봉·분봉(`FHKST03010200`/`FHKST03010230`)은 [10 기능 매트릭스](10_KIS_CAPABILITY_MATRIX.md)에 명세만 있고 미구현이다.
3. **시장 허가(L1) 6축 & 전종목 Top-Down(L2) 반쪽:** `survey`에 대장주 방어율·셋업 성공률·수급 지속 판독이 없고 등급(`A/B/C/D`)은 수동 입력이다. `screen`은 종목 1–12개를 수동 입력해야 하며, 전종목 2초 압축 함수([mnf_ingest.py](../runtime/ops/ingest.py))는 `KRX_API_KEY` 미연결로 실운용 0회다.
4. **공시·이벤트·매크로 입력 단절:** OpenDART 정정공시 수집기가 구현됐으나 `OPENDART_API_KEY` 미연결. 야간 미국장·`ECOS`·`FRED` 미연결이며 `ECB`는 `2026-12-24` 조회 시 `provider transport failed`를 반환했다.
5. **보유 중 동적 관리 미완:** 보유 4상태 스키마는 존재하나 **부분 청산 후 잔량 목적·보호·기한 재설계**, **청산 5우선순위 중 ②다층 훼손·④시간+상대강도 상실 자동 감지**, **손절 후 재돌파의 새 거래 연결**이 미구현이다.
6. **실거래일 연속 운용 검증 0회:** `mnf-forward-pilot-*` 타이머 3개 모두 정지(`NEXT: -`) 상태이며 10분 주기 `mnf_observer` 상시 서버(Lightsail)도 미배치다.

---

## 3. 설치된 오픈소스 및 외부 시스템 활용도 감사

| 시스템 / 패키지 (확인 버전) | 현재 상태 | 추정 활용도 | 진단 및 공백 |
| --- | --- | --- | --- |
| **KIS Open API REST** (`kis-investment-market`) | 실전 읽기 소켓 가동 중 | **~30%** | 현재가·80봉 일봉·업종·5호가·개장일만 연결. 주봉·분봉(`0200`/`0230`)·투자자별 수급·해외주식 미연결. |
| **Hermes `v1.0.8` + Telegram** | 서비스 활성, 30 MCP 도구 연결 | **~25%** | 프로필·DM 연결 완료, `Jobs: 0`, Cron/Heartbeat 미가동. 일상 MNF 루틴·백로그 발행 아직 미운용. |
| **Antigravity CLI (`agy`)** | 개발·연구 주축 | **~90%** | 코드·테스트·자가검증(`L1–L8`)·플러그인(`invos`) 정상 가동 중. |
| **`pyqlib` `0.9.7` + `lightgbm` `4.7.0` + `scikit-learn` `1.9.1`** | `.local/scenario-venv` 설치 | **~20%** | `L7` 자가검증 및 단발 시뮬(`79`봉)에만 사용. Stage 1 초안→YAML 자동 컴파일, 장기 롤링/Alpha 피처 미연동. |
| **QuantConnect LEAN Docker (14GB) + KIS Backtester/Strategy Builder** | rootless Docker 설치 | **~20%** | [scenario_lean.py](../lab/scenarios/scenario_lean.py)에서 일봉을 3개 분봉(`09:01/15:28/15:29`)으로 쪼개 돌리는 용도. 실제 분봉 체결·시초 안착 미검증. Strategy Builder는 `kis-strategy` 프리셋 10개 조회만 노출. |
| **`finance-datareader` `0.9.202` + `pykrx` `1.2.8`** | `.local/scenario-venv` 설치 | **~5%** | 설치만 되고 실전·연구 파이프라인 미연결(수급 `pykrx` 빈 dict 유지 중). 1–3년 KRX+수급+상폐포함 데이터셋 미구축. |
| **KRX Open API + OpenDART** | [mnf_inputs.py](../runtime/ops/inputs.py)·[mnf_ingest.py](../runtime/ops/ingest.py) 구현 | **~10%** | 단발 검증만 통과, 런타임 환경/암호화 키 미연결로 실측 시 `null`/`[]`. |
| **`kis-code` / `kis-ai-extensions` / `Aside`** | 로컬 설치 / MCP 등록 | **~15%** | `kis-code` 4개 문서 검색만 가끔 사용. `Aside`는 초기 독해 이후 일상 리서치 루프 미연결. |
| **KIS Trading MCP / `KIS WS (ws://)` / `python-kis`** | 설치·검토 후 **차단** | **0% (보류 중)** | 기존 보안·계약·전송 결함 때문에 차단 중이나 **조건 충족 시 핵심 활용 대상(아래 5장 설계)**. |
| **`TA-Lib`·`pandas-ta`·`vectorbt`·`QuantStats`·`Alphalens`·`TradingView`** | 미설치 / 비활성 | **0%** | 비교 메모([10 매트릭스](10_KIS_CAPABILITY_MATRIX.md), [06 외부 도구](06_EXTERNAL_TOOLS.md))만 유지(`02 §1.3` 과잉 도구 방지 원칙상 즉시 도입 불필요). |

---

## 4. AlgoLab 공개 사례 52건 + 기술 글 10건 KIS 맹점 대조표

[AlgoLab 사례 원장](../lab/study/algolab-case-review.md)의 52건 + 기술 글 10건을 현 코드(`runtime/`, `lab/`)와 대조한 결과다.

### 4.1 이미 구현·차단 완료된 맹점 (10건)

1. 신형 TR(`TTTC0012U`/`0011U`/`0013U`/`0081R`/`8434R`) 및 필수 `EXCG_ID_DVSN_CD="KRX"` 강제 (`[61]`, [kis_contract.py](../runtime/core/kis_contract/)).
2. 주문 `ReadTimeout`·`EGW00201`·`EGW00123` 시 POST 재시도 전면 금지 및 `uncertain_pending_reconcile` → `TTTC0081R` 대사 우선 (`[22]`, `[58]`, [kis_contract.py](../runtime/core/kis_contract/)).
3. `F/M` 연속조회 커서 정체(`PaginationStalledError`), 누적량 역행(`ReconciliationRegressionError`), 수기 주문 혼입(`untracked_orders`) 감지 (`[28]`, `[63]`).
4. 부분체결 + 취소(`active == 0`)와 전량체결/보유0 분리 (`[18]`, `[28]`, `[50]`, [rehearsal.py](../lab/scenarios/rehearsal.py)).
5. 일봉 100행 / 업종 50행 조용한 절단 방지 및 날짜 불일치 거부 (`[57]`, [kis_quote_check.py](../runtime/broker/kis_quote_check.py)).
6. API 장애·결측과 정상 `신호 없음/빈 잔고` 분리 (`[14]`, `[24]`, [mnf_observer.py](../runtime/ops/observer.py)).
7. 거래대금 `acml_tr_pbmn`(원) vs 지수 공급자 단위 분리 (`[30]`, [kis_quote_check.py](../runtime/broker/kis_quote_check.py)).
8. WS `H0STCNT0` 47필드(`MARKET_CLS_CODE`) 검증·재접속 갭 보존·평문 `ws://` 차단 (`[77]`, [kis_market_stream.py](../runtime/broker/kis_market_stream.py)).
9. 전략 로직과 중앙 위험 한도·TAA 우선순위·HMAC 승인원장 분리 (`[10]`, `[19]`, `[51]`, [mnf_rules.py](../runtime/core/mnf_rules.py), [strategy_engine.py](../runtime/core/strategy_engine.py), [approval_ledger.py](../runtime/core/ledger/)).
10. `fcntl.flock` 파일 잠금([data.py](../lab/scenarios/data.py)) + 단일 멀티플렉스 데몬 (`[59]` 일부).

### 4.2 아직 코드에 빠져 있는 핵심 KIS 맹점 (8건 · 미반영)

| # | AlgoLab 출처 | 현재 코드의 실제 구멍 | 실전 발생 위험 | 보완 설계 위치 |
| --- | --- | --- | --- | --- |
| **1** | **KRX 호가단위(Tick Size) 거절 (`[53]`)** | [kis_quote_check.py](../runtime/broker/kis_quote_check.py)가 `tick_size_krw`를 파싱만 하고 [mnf_rules.py](../runtime/core/mnf_rules.py)·[mnf_prep.py](../runtime/ops/mnf_prep/)·[kis_contract.py](../runtime/core/kis_contract/)에서 가격의 호가단위 배수 검사를 하지 않음. | 실전 매수·손절 정정 주문 시 호가단위 오류로 즉시 거절(손절 실패). | `size_long_plan`, `build_plan_draft`, `build_cash_order_request` |
| **2** | **VI(`vi_cls_code`)·±30% 가격제한폭 (`[78]`, `[21]`)** | `vi_cls_code`를 파싱만 하고 `screen`·`observer`·`kis_contract`·`LEAN` 시뮬에서 VI 중 진입 차단이나 상·하한가 체결 불가를 반영하지 않음. | 백테스트 수익률 과대평가 및 VI 직후 왜곡 체결. | `mnf_prep.screen_symbols`, `mnf_observer`, `scenario_lean.py` |
| **3** | **표시 가격 ≠ 수량별 5호가 깊이 (`[54]`, `[77]`)** | `orderbook_liquidity`가 참고 출력에 머물고 `size_long_plan`·진입 검증에서 주문 수량 대비 1–5호가 잔량 및 예상 체결 슬리피지 차단이 없음. | 중소형주에서 `cap` 초과 체결 또는 급격한 슬리피지. | `mnf_rules.size_long_plan`, `mnf_prep` |
| **4** | **실행기 상태 비영속·재기동 락 부재 (`[16]`, `[23]`, `[41]`, `[42]`, `[59]`)** | [kis_contract.py](../runtime/core/kis_contract/)의 `intents`/`orders`/`uncertain_intents`가 메모리 dict 전용. OS 단일 인스턴스 락과 "재기동 직후 신규 잠금 → 브로커 대사 후 해제"가 영속 SQLite와 미결합. | 프로세스 크래시·재시작 시 미확인 의도 유실 → 중복 매수 또는 반대 포지션. | `runtime/core/kis_contract/` + SQLite 영속 상태기계 + `flock` |
| **5** | **백테스트 시작일 민감도 & 극단 거래 편중 (`[60]`, `[78]`)** | [ablation.py](../lab/verify/ablation.py)는 MA 기간 민감도만 검사. 시작일 롤링 민감도와 상위 1–2건 대박 거래 제외 성과(`outlier_dependency`) 검사가 없음. | 특정 시작일·소수 아웃라이어에 과최적화된 가설 채택. | `lab/verify/ablation.py` |
| **6** | **증분(실시간) vs 배치(백테스트) 지표 일치 (`[46]`)** | 장중 `observer`/`strategy_engine` 계산과 `Qlib`/`LEAN` 배치 계산 간 동일 시점 지표·신호 100% 일치(Parity) 회귀 테스트가 없음. | 백테스트 신호와 실전 진입·청산 괴리. | `lab/verify/` 신규 Parity 게이트 |
| **7** | **세션·동시호가·시간외/NXT 주문 경계 (`[11]`, `[39]`, `[44]`, `[45]`)** | `kis_contract.py`가 정규장 `00`(지정가) `KRX`만 점검. 동시호가(`08:50–09:00`, `15:20–15:30`)·시간외 단일가·미체결 자동 이월 금지 강제가 없음. | 장 마감 전후 주문 거절 또는 의도치 않은 시간외 체결. | `runtime/core/kis_contract/` 세션 가드 |
| **8** | **호출 한도 큐·분봉 캐시·체결시각 사실/추정 분리 (`[12]`, `[14]`, `[36]`)** | [kis_market_service.py](../runtime/broker/kis_market_service.py)가 단순 `sleep(1)` 직렬 대기. [mnf_review.py](../runtime/core/mnf_review.py)에 브로커 실체결시각 vs 분봉 추정시각 구분 필드가 없음. | 다종목 분봉 감시 병목 및 복기 시 체결 시점 왜곡. | `kis_market_service.py` 토큰버킷/캐시, `mnf_review.py` |

---

## 5. `python-kis`, `KIS Trading MCP`, `KIS WS (ws://)` 안전 재활용 설계

CIO 지침에 따라 위 세 구성요소를 **영구 폐기하지 않고**, 검증된 맹점·보안 결함을 통제 계층으로 감싼 뒤 단계별 게이트(Gate D/E/F)에 맞춰 재활용한다.

### 5.1 `python-kis` — 코드 수준 KIS SDK 재활용 전략

- **현 상태 및 검증된 차단 근거 ([tests/kis_contract_probe.py](../tests/kis_contract_probe.py)):**
  - `python-kis 2.1.6`을 오프라인 가짜 전송으로 검사한 결과, 구형 TR(`TTTC0802U`/`TTTC0801U`/`TTTC0803U`/`TTTC8001R`) 사용, `EXCG_ID_DVSN_CD` 누락, `EGW00201`/`EGW00123`에서 POST 자동 재시도 문제를 확인했다([10 기능 매트릭스](10_KIS_CAPABILITY_MATRIX.md)).
- **안전 재활용 경로:**
  1. **주문·대사 코어와 SDK 어댑터 분리:** `approval_ledger` HMAC 검증, POST 무재시도, `F/M` 페이지네이션 정체·누적 역행 차단 등 불변식은 순수 표준 라이브러리 [kis_contract.py](../runtime/core/kis_contract/)가 계속 소유한다.
  2. **신규 패치 버전 재감사 또는 부분 차용:** `Soju06/python-kis` 최신 릴리스가 `TTTC0012U`/`0011U`/`0013U`/`0081R` + `EXCG_ID_DVSN_CD="KRX"` 및 주문 POST 무재시도를 준수하면 `tests/kis_contract_probe.py` 통과를 전제로 읽기·세션·WS 계층에 활용하거나, 주문 어댑터로 연결 시에도 `kis_contract` 가드레일(직접 1회 POST·대사 우선) 아래에서만 호출한다.

### 5.2 `KIS Trading MCP` → **Narrow Execution MCP (`runtime/broker/kis_exec_mcp.py`, 예정)** 로 안전 전환

- **원형 그대로 Hermes에 연결할 수 없는 실제 근거 (`~/.local/share/investment-os/kis-trading-mcp-f098dc7/tools/base.py` 실측):**
  1. **`ApiExecutor` 원격 동적 실행:** 실행 시 GitHub `main` 브랜치에서 코드를 내려받아 로컬에서 실행하며 `eval(_expr)` 패턴을 포함한다.
  2. **조회·주문 권한 혼합 및 무제한 파라미터:** `domestic_stock` 같은 포괄 도구로 임의 종목·수량·가격 주문이 가능하고 로컬 HOME에 설정을 기록한다.
  3. **프롬프트 인젝션 취약성 (`03 §7.5`):** 외부 뉴스·공시·웹 본문을 읽는 Hermes LLM 세션에 무제한 주문 도구를 그대로 주면, 악성 문서의 지시문 하나로 임의 주문이 나갈 수 있다.
- **CIO 의도("Hermes가 MCP로 거래까지 오케스트레이션")를 100% 살리는 안전 대체 설계:**
  - 원형 `kis-trading-mcp-f098dc7` 대신 **`runtime/broker/kis_exec_mcp.py` (Narrow Execution MCP, Gate D/E/F 통과 후 별도 실행 서비스 경유)** 를 구축해 Hermes에 제공한다.
  - 노출 도구는 오직 4종(또는 계좌 읽기 1종 추가)의 **승인 참조 기반 narrow API**로 제한한다:
    1. `submit_approved_intent(approval_id, plan_sha256, trigger_evidence_id)`: 종목·매매구분·수량·상한가·만료를 **LLM 인자로 받지 않고** `approval_ledger`에 CIO가 사전 서명(`HMAC`)해 둔 범위만 실행.
    2. `reconcile_account_status()`: 미체결·체결·잔고 대사 및 불확실 의도 해소.
    3. `cancel_open_order(approval_id, odno)`: 미체결 취소(`TTTC0013U`)만 허용.
    4. `trigger_kill_switch(scope, reason)`: 긴급 중단 발동.
  - **결과:** Hermes는 MCP만으로 진입 실행·취소·대사·긴급중단까지 주도하되, 프롬프트 인젝션이나 LLM 환각이 발생해도 CIO가 승인하지 않은 종목·수량·가격 변경은 수학적으로 불가능하다.

### 5.3 `KIS WS` (`ws://` / `wss://`) — 분리된 실시간 시세·체결 통보 재활용

- **현 상태 및 근거:** 공식 XLSX `20261201` 시트 167은 `ws://ops.koreainvestment.com:21000` (모의 `31000`)을 명시하며, 공식 Backtester WS 파서는 47번째 필수 필드 `MARKET_CLS_CODE`가 누락돼 있었다. [kis_market_stream.py](../runtime/broker/kis_market_stream.py)에는 47필드 검증·46필드 거부·`PINGPONG`·재접속 `gap` 보존 상태 머신이 이미 구현돼 있다.
- **안전 재활용 경로 (3단계):**
  1. **TLS(`wss://`) 핸드셰이크 실증 우선:** `wss://ops.koreainvestment.com:21000` 지원 여부를 1차 실측한다. 미지원 확정 시 CIO의 명시적 전송 위험 승인 아래 **공개 시세 TR(`H0STCNT0` 체결가·`H0STASP0` 호가) 전용**으로만 격리 수신을 검토한다(평문 `ws://`에 주문·계좌 키 혼용 금지).
  2. **독립 WS 수신 데몬 + REST 갭 보정:** 기존 `kis-investment-market`과 결합해 장중 `KrxSubscription` 데몬으로 47필드 실시간 틱/5호가를 받고, 단절(`gap=True`) 발생 시 REST 분봉·체결가로 빈 구간을 복구한 뒤 `fresh` 상태를 재개한다.
  3. **비공개 체결통보(`H0STCNI0`/`H0STCNI9`) 분리:** AES 암호화 체결통보는 REST 주문·대사 서비스([kis_contract.py](../runtime/core/kis_contract/)) 내부에서만 Gate D/E/F 이후 수신하며, 수신 여부와 무관하게 `TTTC0081R` REST 대사를 정본으로 유지한다.

---

## 6. 통합 3축 실행 로드맵 & `2026-12-24` 실전 KRX 기준선

지금까지의 진단을 바탕으로 **새 도구를 난립시키지 않고**, 아래 3축이 모두 **`Executable Scenario IR`** 단일 통합 척추(Section 0.2) 위로 수렴하도록 순서대로 구축한다.

1. **축 1 · 데이터·도구 혈관 100% 연결:** `KRX_API_KEY`·`OPENDART_API_KEY` 안전 저장 연결 → 전종목 2초 업종·대장주 압축 실가동 + KIS 소켓 주봉·분봉(`FHKST03010200`/`0230`)·수급 추가 + `FDR`/`pykrx`/KRX 장기(1–3년) 데이터셋 구축 + `KIS WS` `wss://` TLS 실증.
2. **축 2 · AlgoLab 8대 맹점 봉합 + 실행/MCP 계약 고도화:** 호가단위 검증, VI/±30% 가격제한, 5호가 깊이 슬리피지 게이트, `kis_contract.py` SQLite 영속·재기동 대사 락, `ablation.py` 시작일 민감도·극단거래 제외·증분↔배치 Parity 테스트(`L1–L8` 확장), `python-kis` 재감사 및 오프라인 `runtime/broker/kis_exec_mcp.py` 구축·검증.
3. **축 3 · MNF 본체 100% + 5단계 폐루프 탑재:** MNF 미열람 핵심 카테고리(`리스크관리`·`직장인 스윙`·`장세분석`·`추세/MTF`·`진입·손절·익절`) 보강 → `runtime/core/mnf_setups.py`(기법 33편·MTF·시장 6축·동적 보유 5우선순위) → `Stage 1→2` 시나리오-백테스트 자동 컴파일러 & `Stage 4` `Lessons Learned Ledger` + `Hermes → agy` 개발 백로그 큐 완결 → CIO Gate D/H/E/F 단계적 승격.

- **직전 실전 KRX 기준선 (`2026-12-24 KST`, Git 미추적 격리 검증):** `.local/live-sim-2026-12-24/report.md`에서 실시간 KIS 소켓(`KOSPI 5246.43`, `VKOSPI 41.00`, `005380 @ 326,500`), Hermes `v1.0.8` + 30 MCP 도구, `LGBMRanker` + rootless Docker QuantConnect LEAN(`+8.54%`, `MDD 3.03%`, OOS `2026-11-26..12-23`), 체결 트윈·관측기·가짜 브로커 리허설을 모두 `order_authorized: False`, `live_orders: 0` 조건으로 종단 확인했다.
