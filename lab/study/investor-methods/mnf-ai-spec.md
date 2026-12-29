# MNF 직장인 스윙매매 전수 정독 AI 최적화 통합 개발 명세서 (`6,744 / 6,744`편)

- **기준 시각:** 2026-12-26T01:12:12+09:00 (`Asia/Seoul`)
- **이중 출처 커버리지 (Honest Dual-Provenance):**
  - **Aside v1.0.0 정본 패키지 (`mnf-spec-v1/`):** `6,744 / 6,744`편 `full_text_reviewed` (`100.0%`, 미열람 `0`편) · 직접 게이트/패턴 인용 `59`편 · `3`경로 `14`게이트(`G00~G06`, `H01~H05`, `A01~A02`) · `8`패턴(`P01~P08`) · `57/57` 판정 벡터 통과
  - **agy 6도메인 심층 추출:** 기존 코어·기정독 `3,949`편(`814` + `3,135`) + Phase 1 미정독 대상 `2,795`편 중 `2038`편 직접 청크 정독(`757`편은 `task-1825` 인라인 프롬프트 절단 → Aside `6,744/6,744` 전수 완료본으로 보완), `6`도메인 고유 규칙 `228`건 · 가드레일 `113`건 · 미확정 파라미터 `115`건 · 고유 원문 ID `1566`건(무효 제거 `0`건)
- **문서 성격:** Investment OS `Executable Scenario IR` 개발 및 `/grill-me` 설계 인터뷰용 통합 정본 연구 명세. [02 투자 정본](../../docs/02_INVESTMENT_PLAYBOOK.md)·[03 인프라 정본](../../docs/03_INFRASTRUCTURE_SPEC.md)의 정책 변경이나 실계좌·주문 승인이 아니다 (`order_authorized: False`).
- **동반 정본 산출물:** [Aside v1.0.0 방법론 명세](mnf-spec-v1/MNF_methodology.md) · [Aside v1.0.0 게이트/패턴 계약](mnf-spec-v1/MNF_rules.json) · [6,744편 원문 상태/인용 원장](mnf-spec-v1/MNF_sources.jsonl) · [통합 기계 판독 규칙 JSON](mnf-ai-rules.json) · [전수 커버리지 리포트](mnf-corpus-coverage-2026-12-24.json) · [아키텍처·KIS 맹점 감사](../../docs/17_CLOSED_LOOP_ARCHITECTURE_AND_GAP_AUDIT.md)

---

# Investment OS MNF 직장인 스윙매매 마스터 통합 아키텍처 명세 (v1.0.0 + 6도메인 통합)

> 본 문서는 **판단·검토 지원 아키텍처 명세**이며 종목 추천, 전략 수익성 검증, 브로커 연동, 실거래 주문 권한을 포함하지 않는다(`outputs_are_orders = false`). 모든 `REVIEW_` 계열 출력은 사람의 검토 상태다.

---

## Section 1. 통합 커버리지 & 3단 근거 계층

### 1.1 이중 출처 커버리지 감사 (Dual-Source Audit)

| 출처 계층 | 대상 / 정독 수치 | 산출 구조물 | 미열람 / 보완 상태 | 비고 |
| --- | --- | --- | --- | --- |
| **Aside v1.0.0 정본 (`mnf-spec-v1/`)** | 전체 `6,744 / 6,744`편 (`100.0%`, `full_text_reviewed`) | 직접 게이트 인용 `59`편, `3`경로(`new_risk` 7 / `existing_position` 5 / `add_risk` 2) `14`게이트(`G00~G06`, `H01~H05`, `A01~A02`), `8`패턴(`P01~P08`), `16`상태, `profile_required` `15`개 | 미열람 `0`편 (`full0`~`full7` 각 `740/740` = `5,920`편 + 별도 연재 `824`편, 직장인 스윙 연재 `340/340`편) | 검증: v0.1 기존 시험 `12`건, 판정 벡터 `57/57` 통과, 수량 경계 조합 `12,400`건 확인(수익성·외부 연동 제외) |
| **agy 6도메인 심층 추출 (D3~D8)** | 핵심/기존 `3,949`편(`814` + `3,135`) + Phase 1 대상 `2,795`편 중 `2,038`편 직접 청크 정독 (합계 `6,744`편 모수 일치) | 고유 규칙 `228`개(`MR` 35 + `FV` 31 + `TECH` 47 + `SCR` 57 + `RVR` 30 + `PSY` 28), 가드레일 `113`개, 미확정 파라미터 `115`개, 충돌·긴장 항목 `69`건 | Phase 1 인라인 프롬프트 상한으로 `757`편이 청크 절단되었으나, Aside v1.0.0의 `6,744 / 6,744` 전문 정독으로 **모수 누락 없이 보완 완료** | 본 통합 시점 D3~D8 6개 도메인 요약본 전원 수신 및 대사 완료 |

> **정직성 경계**: 정독 완료(`6,744/6,744`)와 게이트 근거 채택(`59`편 직접 인용)은 서로 다른 상태다. 또한 `mnf-spec-v1`의 게이트 통과 검증(`57/57` 벡터, `12,400` 수량 조합)은 **규칙 디스패치 검증**일 뿐 백테스트·브로커 연동·수익성 검증이 아니다. Aside v1.0.0과 agy 6도메인의 역할은 상호 보완적이다: **Aside는 간결한 실행 계약 백본(3경로·14게이트·8패턴·16상태·정수 수량식)**을 제공하고, **agy 6도메인은 도메인별 228개 세부 규칙·113개 가드레일·115개 미확정 파라미터 원장**을 공급한다.

### 1.2 3단 근거 계층 (직접 근거 / 구현 해석 / 미확정 파라미터)

| 계층 | 정의 및 출처 표기 | 포함 항목 예시 | 변경·운용 통제 |
| --- | --- | --- | --- |
| **1계층: 직접 근거 (MNF Source Direct)** | 원문 ID(12자리 `source_id`)로 직접 추적 가능한 MNF 교육 원칙 및 관측 프레임 | Top-Down(`시장 → 업종·테마 → 종목`), MTF 역할 분리(주봉 배경·일봉 구조·하위봉 실행), 일봉 우선 vs 실시간 보호 양립, 8패턴(`P01~P08`) 확인 중심, 물타기 금지, 사실/판단/행동/결과 분리 복기(M/N/F), `224305010985`, `224421055353`, `224421061952`, `224421064472` 등 | 정책 변경 시 `docs/02_INVESTMENT_PLAYBOOK.md` 정본 개정 절차 선행 |
| **2계층: 구현 해석 (Implementation Proposal)** | 원문 취지를 결정론적 소프트웨어 계약으로 형식화한 설계 제안(블로그 원문 공식 사양 아님) | `G00~G06` / `H01~H05` / `A01~A02` ID 체계, 3값 논리(`true`/`false`/`null`), `false` 우선 후 `null` 평가, `16`개 검토 상태 열거형, 원 단위 안전 정수(`safe integer`) 수량 계약, `observed_at <= known_at <= as_of`, `signal_bar_close_same_bar_fill = false`, `Executable Scenario IR` 4타깃 컴파일, 6도메인 세부 에러 코드(`STAGE_GATE_BLOCKED`, `READ_ONLY_INTRADAY`, `LOCKOUT` 등) | 코드·테스트·스키마 버저닝으로 관리, 임의 변경 금지(`change_one_parameter_set`) |
| **3계층: 미확정 파라미터 (Profile-Required / Unresolved)** | 원문이 보편 수치를 고정하지 않거나 프로필·표본 검증이 필요한 임계값 | Aside `profile_required` `15`개 + agy 6도메인 미확정 파라미터 `115`개 (`1R` 금액/비율, 장세 폭/확산 임계, 유동성 하한, `P01~P08` 패턴 임계값, 최소 손익비 `min_rr`, 시간 손절 일수, 쿨다운 기간, 비용/슬리피지 모델, 최소 표본 크기 `N` 등) | **`defaults_do_not_set_numeric_thresholds = true`**: 결측 시 해당 조건을 `null`로 처리(임의 기본값 추론 금지), `profile_missing` 시 신규 위험 비활성화 |

---

## Section 2. 통합 End-to-End 파이프라인 및 상태 머신

### 2.1 전체 운영 흐름

`시장 허가(G00~G01) → 후보 압축(G02) → 셋업 확인(G03~G04) → 주문 전 계획(G05) → 수량 한도(G06) → 사람의 검토(REVIEW_NEW_RISK) → 체결 기록(초기 1R 동결) → 보유/청산(H01~H05, 신규 차단과 독립) → 추가 진입(A01 통과 후 A02→G00~G06 위임) → 복기(M/N/F · 이중 맹검) → 독립 검증(DEFINED→HISTORICAL_REVIEW→OUT_OF_SAMPLE→PAPER→HUMAN_APPROVAL)`

핵심 운영 불변식:
1. **비보상(Non-Compensatory) 게이트**: 앞 단계 통과가 뒤 단계 자동 승인을 의미하지 않으며, 높은 후보 점수가 유동성·무효화·일정 결격을 상쇄하지 않는다.
2. **신규·보유 경로 완전 분리**: `has_position=false & action=OPEN`만 `new_risk`로 진입하고, `has_position=true`는 항상 `existing_position`(`H01~H05`)을 독립 평가한다. `ADD`는 `existing_position == KEEP_REVIEW`일 때만 `A01 → A02`를 허용한다.
3. **결측·지연(`UNKNOWN`) 정책**: `fresh=false` 또는 필수 입력 `null`/누락 시 신규·추가 노출은 금지한다. 단, **기존 포지션은 `UNKNOWN`을 이유로 보호주문을 자동 취소하지 않고** `MANUAL_RISK_REVIEW`로 보호 계획을 유지한다.
4. **3값 우선순위 규칙**: 단일 `require_all` 게이트 내에서는 확정 실패(`false`)가 미확인(`null`/누락)보다 우선한다. 경로 전체에서는 가장 먼저 종결된(first-terminal) 게이트 결과와 근거를 기록한다.

### 2.2 3경로 14게이트 통합 요약

| 경로 | 게이트 | 핵심 판정 / 입력 | 실패 / 미확인 / 통과 상태 | 주요 6도메인 합류 |
| --- | --- | --- | --- | --- |
| **`new_risk`** (`has_position=false`, `OPEN`) | **G00** 중단 조건 우선 | `stop_new_risk` (`trigger`) | `true→BLOCK_NEW`, `null→UNKNOWN`, `false→계속` | `MR-09/12/13`, `SCR-04/35/36`, `RVR-05/06/09/10`, `PSY-16~20` |
| `new_risk` | **G01** 신규 위험 허가 | `market_ok`, `strategy_ok`, `schedule_ok` | `false→BLOCK_NEW`, `null→UNKNOWN` | `MR-01~08/14/17/26/31/35`, `SCR-02/03/08/10/23`, `RVR-04/08`, `PSY-01/05` |
| `new_risk` | **G02** 후보 결격 검사 | `sector_ok`, `liquidity_ok`, `invalidation_clear` | `false→EXCLUDE`, `null→UNKNOWN` | `FV-01~04/07/09/12~14/18/22/27`, `TECH-01~04/27`, `SCR-17/18/20/21` |
| `new_risk` | **G03** 일봉 우선 | `daily_structure_ok` | `false→WATCH`, `null→UNKNOWN` | `TECH-05~09/13/15/32`, `SCR-31`, `PSY-10` |
| `new_risk` | **G04** 패턴 확인 (`P01~P08`) | `pattern_id`, `enabled`, 선택 패턴 `required[]` | `disabled→WATCH`, `false→WAIT`, `null→UNKNOWN` | `TECH-10~22/26`, `SCR-26`, `MR-10/11/28` |
| `new_risk` | **G05** 계획과 취소 조건 | `entry_in_range`, `cancel_clear`, `exit_defined`, `gap_plan_defined` | `false→REPLAN`, `null→UNKNOWN` | `TECH-23~25/33~37`, `SCR-24/25/27/30/32/43`, `RVR-01/03`, `PSY-03/06/08/09` |
| `new_risk` | **G06** 수량 상한 계산 | `risk_budget`, `entry`, `invalidation`, `estimated_cost`, `modeled_slippage`, `exposure_cap_qty`, `liquidity_cap_qty` | `missing→UNKNOWN`, `invalid→INVALID_RISK`, `zero→NO_SIZE`, `>0→REVIEW_NEW_RISK` | `TECH-41`, `SCR-28/29/54`, `RVR-02`, `PSY-11/19` |
| **`existing_position`** (`has_position=true`, 독립) | **H01** 종료 우선 | `hard_exit_triggered` (`trigger`) | `true→EXIT_REVIEW`, `null→MANUAL_RISK_REVIEW` | `TECH-38`, `SCR-38/42/44`, `RVR-12/18`, `PSY-13` |
| `existing_position` | **H02** 무효화 트리거 | `thesis_invalidated` (`trigger`) | `true→EXIT_REVIEW`, `null→MANUAL_RISK_REVIEW` | `FV-26/30`, `TECH-17/20/21/25`, `SCR-38/41`, `RVR-13/14` |
| `existing_position` | **H03** 위험 경계 | `risk_escalated` (`trigger`) | `true→REDUCE_REVIEW`, `null→MANUAL_RISK_REVIEW` | `MR-06/07`, `SCR-37/43`, `RVR-03/12`, `PSY-12` |
| `existing_position` | **H04** 사전 계획 수익 회수 | `profit_action_triggered` (`trigger`) | `true→TAKE_PROFIT_REVIEW`, `null→MANUAL_RISK_REVIEW` | `TECH-39`, `RVR-16/17`, `PSY-15` |
| `existing_position` | **H05** 유지 근거 | `thesis_intact`, `residual_risk_acceptable` | `true→KEEP_REVIEW`, `false→HOLD_REVIEW_REQUIRED`, `null→UNKNOWN` | `SCR-37/39`, `RVR-14/17` |
| **`add_risk`** (`has_position=true`, `ADD`, `KEEP_REVIEW` 선행) | **A01** 기존 근거 + 새 증거 | `thesis_intact`, `new_confirming_evidence`, `combined_risk_acceptable`, `protection_not_weakened` | `false→NO_ADD`, `null→UNKNOWN` | `FV-25`, `TECH-34/41`, `SCR-40`, `RVR-15`, `PSY-14` |
| `add_risk` | **A02** 신규 경로 위임 | `route = new_risk` (기존 노출 차감값만 G06 전달) | 위임 결과 상태 반환 | `SCR-28/40`, `RVR-02/15` |

### 2.3 패턴 사전 (`P01~P08`)

> 아래 8패턴은 **확인 중심 사전**이며 독립 수익성 순위가 아니다. 출발 구현은 **`P01`만 `default_enabled = true`**이며, `P02~P08`은 개별 검증(`OUT_OF_SAMPLE → PAPER → HUMAN_APPROVAL`) 후 활성화한다. 미설정 임계값은 모두 `null`로 처리한다.

| ID | 패턴명 | 필수 조건 (`required`) | 무효화 정의 | 기본 활성 | 원문 ID |
| --- | --- | --- | --- | :---: | --- |
| **P01** | 20일선 눌림 후 재상승 | `prior_uptrend`, `pullback_orderly`, `near_ma20`, `support_confirmed`, `rebound_confirmed` | 20일선 부근 핵심 지지가 정한 기준으로 깨지고 회복 실패 | `true` | `224303883486` |
| **P02** | 박스 돌파 후 재안착 | `box_defined`, `upside_breakout`, `retest_hold`, `rebound_confirmed` | 박스 안 복귀와 상단 회복 실패 | `false` | `224303890885` |
| **P03** | 거래량 감소 눌림 후 재확산 | `prior_uptrend`, `pullback_orderly`, `contracted_volume`, `support_confirmed`, `renewed_activity`, `rebound_confirmed` | 거래 증가가 가격 회복에 실패하거나 핵심 지지 훼손 | `false` | `224303900439` |
| **P04** | 전고점 앞 압축 돌파 | `resistance_defined`, `compression`, `higher_or_stable_lows`, `upside_breakout`, `follow_through` | 압축 하단 이탈 또는 돌파 후 재이탈 | `false` | `224303906289` |
| **P05** | 실적 이후 첫 조정 | `event_verified`, `prior_positive_response`, `first_orderly_pullback`, `support_confirmed`, `renewed_activity` | 발표 영향 소멸·업종 약화 또는 정해 둔 가격 구조 훼손 | `false` | `224303912428`, `224306434863` |
| **P06** | 업종 순환 속 후발 강세 | `leader_persists`, `broadening_sector`, `own_relative_strength`, `entry_not_extended` | 선두·업종 동행 소멸 또는 개별 종목 상대강도·구조 훼손 | `false` | `224303917489` |
| **P07** | 하락 추세 종료 후 첫 전환 | `downtrend_stalled`, `higher_low`, `breakout_or_reclaim`, `renewed_activity` | 전환을 만든 저점 이탈 또는 회복 실패 | `false` | `224303922866` |
| **P08** | 장기 박스권 이탈 후 안착 | `long_box_defined`, `upside_breakout`, `renewed_activity`, `retest_hold` | 박스 상단을 반납하고 회복 실패 | `false` | `224303925819` |

### 2.4 통합 상태 머신 다이어그램 (`16`개 상태 완전 포함)

```mermaid
stateDiagram-v2
    [*] --> ROUTE_SELECT
    state "Route Select (has_position / action)" as ROUTE_SELECT

    ROUTE_SELECT --> G00: "has_position=false, action=OPEN"
    ROUTE_SELECT --> H01: "has_position=true (Independent)"

    state "New Risk Route (G00 to G06)" as NEW_ROUTE {
        G00 --> BLOCK_NEW: "stop_new_risk=true"
        G00 --> UNKNOWN: "stop_new_risk=null"
        G00 --> G01: "stop_new_risk=false"

        G01 --> BLOCK_NEW: "any required=false"
        G01 --> UNKNOWN: "any required=null"
        G01 --> G02: "all true"

        G02 --> EXCLUDE: "any required=false"
        G02 --> UNKNOWN: "any required=null"
        G02 --> G03: "all true"

        G03 --> WATCH: "daily_structure_ok=false"
        G03 --> UNKNOWN: "daily_structure_ok=null"
        G03 --> G04: "daily_structure_ok=true"

        G04 --> WATCH: "pattern disabled"
        G04 --> WAIT: "pattern required=false"
        G04 --> UNKNOWN: "pattern required=null"
        G04 --> G05: "pattern all true"

        G05 --> REPLAN: "any required=false"
        G05 --> UNKNOWN: "any required=null"
        G05 --> G06: "all true"

        G06 --> UNKNOWN: "inputs missing or fresh=false"
        G06 --> INVALID_RISK: "entry<=invalidation or invalid integer"
        G06 --> NO_SIZE: "cap qty == 0"
        G06 --> REVIEW_NEW_RISK: "cap qty > 0"
    }

    state "Existing Position Route (H01 to H05)" as HOLD_ROUTE {
        H01 --> EXIT_REVIEW: "hard_exit_triggered=true"
        H01 --> MANUAL_RISK_REVIEW: "hard_exit_triggered=null"
        H01 --> H02: "hard_exit_triggered=false"

        H02 --> EXIT_REVIEW: "thesis_invalidated=true"
        H02 --> MANUAL_RISK_REVIEW: "thesis_invalidated=null"
        H02 --> H03: "thesis_invalidated=false"

        H03 --> REDUCE_REVIEW: "risk_escalated=true"
        H03 --> MANUAL_RISK_REVIEW: "risk_escalated=null"
        H03 --> H04: "risk_escalated=false"

        H04 --> TAKE_PROFIT_REVIEW: "profit_action_triggered=true"
        H04 --> MANUAL_RISK_REVIEW: "profit_action_triggered=null"
        H04 --> H05: "profit_action_triggered=false"

        H05 --> KEEP_REVIEW: "thesis_intact and residual_risk_acceptable"
        H05 --> HOLD_REVIEW_REQUIRED: "any required=false"
        H05 --> UNKNOWN: "any required=null"
    }

    state "Add Risk Route (A01 to A02)" as ADD_ROUTE {
        A01 --> NO_ADD: "any required=false"
        A01 --> UNKNOWN: "any required=null"
        A01 --> A02: "all true (4 checks)"
    }

    KEEP_REVIEW --> A01: "action=ADD only"
    A02 --> G00: "delegate new_risk (net remaining caps)"
```

### 2.5 일간·주간 직장인 운영 리듬 (Aside §2.1 + D6 `swing_core_routine`)

- **주간 준비**: 지수·상승 폭·업종 강도 지속성, 주요 이벤트·출장·휴장, 관리 가능 후보 수 상한 선언(`SCR-02/03/05`). 관찰/압축/실전 버킷 분류 및 탈락 사유 보존.
- **장전**: 해외·거시 변화는 배경 1줄 요약(`MR-02`, 매수 신호 직접 변환 금지). 국내 시장 → 업종 → 보유분 → 신규 후보 순으로 진입 범위·무효화·금지 행동 기록(`PSY-01/03`).
- **장중**: 사전 정의 확인 시각에만 점검(`READ_ONLY_INTRADAY` 원칙으로 장중 규칙·계획 무단 변경 차단, `SCR-55`). 시장 전제 변경 → 보유 위험(`H01~H05`) → 신규 후보 트리거/취소 순. 직장 일정 미충족 시 `G01 → BLOCK_NEW`.
- **장후**: 확정 종가로 근거 유지/약화/무효화 및 익일 계획 판정. 종가 확정 뒤 생성한 판단을 동일 종가 체결로 기록 금지(`signal_bar_close_same_bar_fill = false`). 결과 가림 과정 점수 선채점(`process_score_locked`, `SCR-47`) 후 손익·위반 분류.

---

# 3. 시장 국면 · 거시경제 · 업종/자금흐름 분석 (Market Regime & Top-Down)

> 구현 범위 원칙: 본 명세서는 원문 규칙(사실), 엔지니어링 구현 해석(`is_implementation_interpretation: true`), 미확정 파라미터(`unfixed_parameters` — 임의 수치 기본값 금지)를 엄격히 분리한다. 또한 `chunk_000/001/002/044` 입력 절단과 `book6.md` 무ID 출처 제약을 명시하고, 검증되지 않은 수치는 절대 하드코딩하지 않는다.

## 3.1 핵심 아키텍처: 2축 상태 모델 및 Dual Top-Down 파이프라인

시장은 예측 대상이 아니라 **분류(Classification) 및 조건부 대응(Response)** 대상이다. 두 개의 독립된 시간축 스택이 결합되어 최종 포지션 허용 범위와 노출 상한을 결정한다.

```text
[Stack A: Macro / Asset-Cycle Stack (Weekly / Monthly)]  -- 상위 환경(배경 필터, 단독 진입 금지)
  1) 경기 방향·변화율 (GDP 구성·고용/임금·제조업 주문→재고→생산·실질 소비)
  2) 물가 구성·지속성 (CPI/PPI, 헤드라인/근원/서비스, 공급정상화 vs 수요붕괴)
  3) 금리·채권 (단기 정책 vs 장기 성장/물가/공급, 곡선, 실질금리, 신용스프레드)
  4) 달러·환율·대외 전이 (미국 금리/달러, 원달러 급격성, 중국, 반도체 비중, 외국인 수급)
  5) 유동성·정책 태도 (유동성 랠리 vs 실적 랠리, 재정정책 5축, 중앙은행 톤/조건문)
  6) 크로스애셋 교차 확인 (채권·주식·에너지/산업금속·금·부동산 시차·현금)
  -> Output: MacroAssetCycleState {
       cycle_phase: EXPANSION | LATE_OVERHEAT | SLOWDOWN | RECESSION | EARLY_RECOVERY | UNKNOWN,
       inflation_regime: RISING | DISINFLATION_SUPPLY | DISINFLATION_DEMAND_COLLAPSE | REACCELERATION | UNKNOWN,
       rally_driver: LIQUIDITY_DRIVEN | EARNINGS_DRIVEN | DUAL_TAILWIND | DUAL_HEADWIND | UNKNOWN,
       macro_fear_axis: GROWTH_FEAR | INFLATION_TIGHTENING_FEAR | CREDIT_STRESS | MIXED | UNKNOWN,
       favored_sector_style_scope: list[str],
       max_horizon_hint: str
     }

[Stack B: Tactical Market-Structure Stack (Pre-open / Intraday / Post-close)]  -- 실행 승인 게이트
  1) Index Layer        : KOSPI/KOSDAQ 방향·상대강도·전개 리듬
  2) Liquidity Layer    : 거래대금 규모·시간대 분포(시초 vs 오후)·체류성·회전율
  3) Breadth/Sector     : 상승종목 폭, ex_semi_breadth(반도체 제외 폭), 업종 확산·다일간 지속성
  4) Leader Layer       : 대표 주도주 리더십, 종가 고가권 유지율, 익일 연속성, 돌파/눌림 성공률
  5) Stock/Chart Layer  : 선행 1~4 통과 후에만 패턴·타이밍 평가 (Chart-Last)
  -> Output: TacticalMarketRegimeState {
       taxonomy_8: RegimeEnum8,
       parent_bucket: BULL | SIDEWAYS | BEAR | TRANSITION,
       bull_stage: EARLY_DISBELIEF | MID_TREND | LATE_OVERHEAT | NONE,
       reversal_gate: NONE | DAY1_BOUNCE_OBSERVATION | DAY2_CONFIRM | DAY3_APPROVED,
       breakout_lockout: bool,
       open_30m_observe_only: bool,
       allowed_strategies: list[StrategyEnum],
       exposure_tier: NORMAL | HALF_50PCT | PROBE_ONLY | CASH_HOLD,
       unmet_gate_ids: list[str]
     }
```

### 2축 정렬 규칙 (Implementation Interpretation · `MR-01`)
- `MacroAssetCycleState`는 유리한 업종·스타일 범위와 최대 노출·보유 기간 상한을 제공하며, **단독 매수/매도 트리거로 사용 금지**한다.
- `TacticalMarketRegimeState`는 당일 신규 진입, 분할 매수, 돌파 추격, 오버나잇 보유 허용 여부를 **최종 차단/승인**한다.
- 충돌 시 우선순위:
  - 상위 우호 + 하위 조정(`COUNTER_TREND_PULLBACK`): 조정의 질·주도 구조 생존 확인 전 공격 보류, 코어 투매 금지.
  - 상위 불리 + 하위 단기 강세(`COUNTER_TREND_BOUNCE`): 제한적 기회는 허용 가능하나 구조적 추세 전환으로 단정 금지, 짧은 보유·축소 비중 적용.
  - 어느 한 축이 `UNKNOWN`/결측: `ALIGNED_BULL` 승격 금지(`CONFLICT_UNKNOWN`).

## 3.2 장세 상태 8분류 택소노미 및 전략-강도 매핑 (`MR-04` ~ `MR-10`, `MR-17`, `MR-31`)

지수 등락률 단독 판정은 금지한다. 아래 6대 구조 벡터로 8분류를 결정한다:
`RegimeQualityVector = (index_rhythm, breadth_index_alignment, leading_sector_persistence, leader_close_retention_and_diffusion, trading_value_distribution_and_persistence, breakout_pullback_success_rate)`

| `taxonomy_8` | `parent_bucket` | 핵심 판별 조건(정성 구조) | 허용 전략 | 금지/제한 행동 | 비중·빈도 스케일 |
|---|---|---|---|---|---|
| `STRONG_DIFFUSION_BULL` | `BULL` | 지수·폭 동행, 주도 업종·대표주 선명, 후발 확산, 거래대금 시초~오후 반복 유입, 돌파 성공·눌림 지지 전환, 종가 고가권 유지 | 돌파, 눌림목, 추세 추종, 분할 매수, 조건부 오버나잇 | 시초/장대양봉 추격(특히 `LATE_OVERHEAT` 시) | 정상 비중·필터 통과 정상 빈도 |
| `WEAK_BULL` | `BULL` | 상승 방향이나 확산·거래대금 체류성·종가 유지력 일부 미흡 | 대표 주도주 눌림·짧은 스윙 | 무차별 후발주 매수·과대 비중 | 축소(`HALF_50PCT` 이하) |
| `INDEX_CONCENTRATED_ILLUSION` | `TRANSITION` | 지수는 상승/보합이나 대형주/반도체 편중, `ex_semi_breadth` 약세, 중소형주 돌파 실패 반복 | 대표주 제한적 대응 또는 관망 | 후발주/중소형 돌파 진입 전면 차단 | 탐색(`PROBE_ONLY`) 또는 `HALF_50PCT` |
| `SIDEWAYS_CHOP` | `SIDEWAYS` | 박스권 상·하단 평균 회귀 반복, 업종 순환 산만, 주도주 부재, 돌파 실패 반복 | 박스 하단 반등 관찰, 짧은 회전, 사전 고정 빠른 익절 | 박스 상단 돌파 추격, 중간 구간 매매, 긴 스윙 보유 | 선별 축소·짧은 목표 |
| `WEAK_CORRECTION_BEAR` | `BEAR` | 지수 약세, 거래대금 위축, 반등 단명, 종가 유지력 저하 | 관망 우선, 제한적 소규모 반등 당일 대응 | 선진입, 물타기, 손절 지연, 오버나잇 | `CASH_HOLD` 기본 / 탐색 소량 |
| `CAPITULATION_BEAR` | `BEAR` | 투매성 거래대금 집중, 신용·강제청산 연쇄, 전방위 확산 하락 | `CASH_HOLD` (진입 0) | 저가매수 단정, 만회 매매, 비중 확대 | `CASH_HOLD` 최대 |
| `OPEN_POP_CLOSE_FADE` | `TRANSITION` | 시초 거래대금 편중 후 오후 급감, 시초가=고점·종가 약세 반복(호재에도 밀림) | 첫 30분 관찰 후 확인된 짧은 회전 또는 관망 | 시초 갭상승·뉴스 추격, 오버나잇 | 일일 1~2회 캡(명시 원문), 탐색 이하 |
| `CHAOTIC_NO_LEADER` | `TRANSITION` | 주도 업종 2일 연속 교체, 변동성 확대·방향 부재, 뉴스 과민 반응 | 관망(`STRATEGIC_WAIT`) | 돌파 추격, 방향 베팅, 정상 비중 | `CASH_HOLD` / `PROBE_ONLY` |

> 원문 명시 정량 규칙(초기 후보 — `quant_backtest` 재검증 대상):
> - 돌파 실패 `>= 2`회 누적 -> `breakout_lockout = true` (돌파 추격 전면 중단; 2거래일 연속 돌파 성공 재확인 시 해제 검토). [`224302664874`, `224302671061`, `224302686033`]
> - 전주 `OPEN_POP_CLOSE_FADE` 반복 실패 -> 익주 초반 `open_30m_observe_only = true`, 일일 거래 횟수 `1~2`회 캡. [`224302664874`, `224302671061`]
> - 주도 업종 `2일 연속` 교체 -> `CHAOTIC_NO_LEADER` 강등. [`224302668091`, `224302671061`]
> - 애매한 장세 -> 비중 `50%` (`HALF_50PCT`) 축소. [`224302671061`, `224302693688`]
> - 손실-회복 비대칭 수식: `R_recover = L / (1 - L)` (원문 예시: 10% 손실->11.1%, 20% 손실->25%). [`224301393166`]

## 3.3 상태 전이 게이트 & 핵심 파이프라인 (Python/JSON 구현 계약)

### A. 하루 강세(사건) vs 추세 전환(구조) FSM (`MR-11`)
```text
BEAR/SIDEWAYS
  --[1일 급반등/장대양봉/최악뉴스 반등]--> DAY1_BOUNCE_OBSERVATION
    * 규칙: 레짐 승격·정상 비중·보유 연장·손절 완화 금지. (의심 속 탐색 비중 소량 선점만 별도 승인 하 검토)
    * Fail(익일 갭하락/음봉 이탈, 첫 눌림 붕괴, 거래대금 급감, 확산 부재) --> 즉시 BEAR/SIDEWAYS 복귀
  --[Day 2+: 저점 유지 + 첫 눌림 지지 전환 + 거래대금 체류 + 종가 강세]--> DAY2_CONFIRM
  --[Day 3+: 5대 구조 조건 다일간 반복 + 대표주 생존 + 업종 확산 + 익일 연결]--> DAY3_APPROVED (BULL 후보 승격)
```
*(최소 연속 확인 거래일 정확한 N은 `unfixed_parameters.trend_confirmation_min_days`로 분리)*

### B. 뉴스·정책 촉매 4단계 가격 판정 파이프라인 (`MR-19`, `MR-28`)
```json
{
  "catalyst_event": {
    "source_weight_standalone": 0,
    "status": "CATALYST_CANDIDATE | MATERIAL_APPROVED | MATERIAL_REJECTED",
    "four_questions": {
      "absolute_level": "str",
      "surprise_vs_consensus": "BEAT | INLINE | MISS | UNKNOWN",
      "market_focus_axis": "GROWTH_FEAR | INFLATION_TIGHTENING_FEAR | CREDIT_STRESS | LIQUIDITY | EARNINGS",
      "expectation_shift": "REINFORCE | WEAKEN | REVERSE | UNKNOWN"
    },
    "context": {
      "priced_in_level": "LOW | PARTIAL | HIGH | UNKNOWN",
      "price_position": "BASE_PULLBACK | MID | OVERHEATED_TOP",
      "scope": "MACRO_BROAD | SECTOR | SINGLE_STOCK",
      "fiscal_5_checks": ["transmission_channel", "direct_beneficiary_vs_theme", "delta_vs_expectation", "credibility_and_funding", "time_horizon_split"]
    },
    "price_verdict_4gates": {
      "leader_trading_value_inflow": "bool",
      "sector_follower_diffusion": "bool",
      "intraday_to_close_retention": "bool",
      "next_day_continuity": "bool"
    }
  }
}
```
- **전제**: 장중 실행 화면에서는 비승인 뉴스·커뮤니티 피드를 차단하고 장전/장후/주간 오프라인 채널에서 `catalyst_event`를 적재한다.
- **실패 상태**: 4게이트 중 1개라도 `false` 또는 `UNKNOWN`이면 `MATERIAL_REJECTED`(재료 소멸/단기 자극) 처리.

### C. 거시·한국 대외 전이·크로스애셋·실적 현실 검증 (`MR-20` ~ `MR-27`, `MR-32`)
1. **비선형 해석 금지선**: `GDP/고용/금리/물가/환율` → 수익률 고정 부호 매핑 금지. 반드시 변화율·구성 질·서프라이즈·원인 분해 포함.
2. **제조업 사슬**: `NewOrders(선행) -> Inventories(완충) -> Production(확인)`. 재고 절대치 단독 판정 금지.
3. **물가 분해**: `CPI`(가계) vs `PPI`(생산비용, 전가 시차 가변), 헤드라인 vs 근원/서비스. 디스인플레이션은 `DISINFLATION_SUPPLY` vs `DISINFLATION_DEMAND_COLLAPSE` 2분기 필수.
4. **금리/채권**: `short_rate`(가까운 정책) vs `long_rate`(성장·물가·재정/공급·위험), `real_rate = nominal_rate - inflation_rate`, 수익률곡선(단독 침체 시점 확정 금지). 주가 압박은 `earnings_revision` + `multiple_compression` 이중 압박 여부로 분해.
5. **신용 증폭 스트레스 체인**: `spreads/funding_cost -> weak_sector_crack -> credit_crunch -> collateral/forced_liquidation -> sentiment/liquidity_freeze -> policy_response`.
6. **한국 3계층 모니터 + 반도체 분리(`MR-26`)**:
   - Tier 1 (시장 방향 핵심): `US_long_yield`, `DXY`, `USDKRW`(수준보다 급격성·배경·외국인 수급 결합), `semiconductor_cycle`, `foreign_net_flow`
   - Tier 2 (업종 사이클): `China(mfg/property/commodities/consumption)`, `global_orders`, `KR_export_items`
   - Tier 3 (국내 민감): `BOK`, `real_estate`, `domestic_demand`, `KR_policy`
   - 필수 분리 필드: `index_kospi`, `ex_semi_breadth`(반도체 제외 상승/하락 폭).
7. **크로스애셋**: 주식·채권·에너지(인플레 기대/비용)·산업금속(실물 수요 vs 공급 충격)·금(실질금리·달러·단순 공포 vs 통화/제도 신뢰 훼손)·부동산(금리→신용→심리→실물 시차)·달러·현금 상대강도 동시 비교.
8. **실적 시즌 현실 검증(`MR-32`)**: `consolidated_statements` 우선(별도 괴리 시 내부거래·지배구조 플래그), `OCF` vs `OperatingProfit`, `AR/Inventory growth` vs `Revenue growth`, 부채 만기·용도, 주석 점검. **좋은 회사(재무 질)**와 **좋은 주식(기대/가격 선반영)** 별도 스코어링.

### D. 전략적 관망 vs 공포 회피 & 4분해 복기 (`MR-18`, `MR-34`)
- 관망/현금 유지 시 `unmet_gate_ids[]` 필수:
  - `len(unmet_gate_ids) > 0` 또는 CIO 상태 저하 오버라이드 → `STRATEGIC_WAIT`
  - `len(unmet_gate_ids) == 0`인데 미진입 → `AVOIDANCE_FLAG` (복기 교정 대상)
- 손익 귀인 4분해(손실·수익 동일 적용):
  - `TradeOutcome ∈ {Skill_RuleViolation, Strategy_RegimeMismatch, Operational_IntensityMismatch, Environment_Drag, Regime_Tailwind_Win}`
- 언어 규율: LLM 출력에서 단정 어휘 차단 → `'가능성' + 다음 확인 조건 + If-Then` 형식 강제.

### E. 케이던스 통합 (`MR-33`, `MR-35`)
- **일중 5단계**: 장전 5~10분 → 시초 30분 관찰 → 장중 3회 점검(시각 미확정) → 종가 확인 → 익일 연결 포인트 정리.
- **장후 3분 5항목 로그**: `[지수 흐름, 거래대금 특징, 주도 업종, 대표 주도주, 체감 vs 실제 대조 + 1줄 표준 분류 문장]`.
- **주말 10분 복기**: `[주간 성격, 성공 전략, 반복 실패 전략, 전환점, 5대 핵심 질문, 다음 주 If-Then 조건부 대응계획(우선·주의·금지·관망·비중·무효화)]`.
- **월간 점검**: 물가·고용·제조업·소비·한국 수출·금리·환율·외국인·크로스애셋·스타일·포지션 통합 복기.
- **직장인 제약(`book6`)**: 알림=시나리오 재확인 트리거(주문 명령 아님), 지정가 우선, 비계획 장중 진입 분리, 장세별 목표·종목 수·현금 비중 조정.

## 3.4 4계층 권한 배분표 (Authority Layer Allocation)

| 계층 | 책임 범위 | 금지 사항 |
|---|---|---|
| `rule_engine` | Top-Down 5단계 선행 게이트, 8분류 enum/2축 정렬 상태 산출, D1→D2→D3+ 상태 잠금, 2회 돌파 실패 잠금, 초반 30분·1~2회 캡, 2일 주도업종 교체 강등, 4요소 원자적 주문 체크, 일일 손실/연속 손절/물타기 차단, `ex_semi_breadth` 계산, 뉴스 4게이트·실행 피드 차단, `unmet_gate_ids` 로깅 | 거시 원인 해석, 정책 신뢰도 평가, 단정적 예측 생성 |
| `quant_backtest` | 6대 구조 벡터·종가 유지율·거래대금 체류성·확산 폭·회전율 지표 실증, `unfixed_parameters` 보정, `Strategy-Regime Fit Matrix` 기대값 검증, 전략 부진 시 장세 불일치 vs 로직 결함 분리, 연결재무·OCF·운전자본 괴리 스크리닝, 이상 직관 가설 백테스트 | 임의 수치 기본값의 무검증 라이브 투입 |
| `llm_judgment` | 거시 7단계 해석, 재정 5축·GDP/고용/소비·물가/금리/신용/크로스애셋 원인 분해, 상승장 말기 과열·스타일 로테이션 맥락화, 뉴스 4질문 서프라이즈 구조화, '가능성/If-Then' 조건부 브리핑, 4분해 복기 초안 | 매매 신호 직접 발송, 단정 어휘('확정/무조건') 출력, 하드 서킷브레이커 우회 |
| `cio_override` | 차주 조건부 대응 계획 최종 승인, 현금 비중·총 노출 정책 확정, 비표준 환경/피로·상태 저하 시 `CLOSE_ONLY` 및 한도 하향, 직장인 운영표 주기적 경량화(1회 1개 개선), 4계층 권한 경계 감사 | 원문 규율을 어기는 물타기·손실 한도 해제·만회 진입 승인 |

## 3.5 한계 및 원문 누락 경고
- `chunk_000`(17/28편), `chunk_001`(18/30편), `chunk_002`(17/28편), `chunk_044`(8/21편) 원문이 절단되어 미열람 잔여 글의 수치·규칙은 미반영 상태다.
- `full6.md` 묶음 번호(`1–350`)는 `shard 6` 인덱스(`12-1`, `24-6` 등 누락)와 미세 오프셋이 있으므로 장/제목 기준으로 매핑했다.
- `book6.md`는 12자리 article ID가 부재하므로 `MR-35`에 `source_ids: []`로 격리 표기했다.
- `chunk_002`의 명시 수치(2회/2일/50%/1~2회/30분) 외 모든 정량 임계치는 반드시 `unfixed_parameters`에서 백테스트·CIO 승인으로 확정한다.

---

# 4. 기업 · 재무 · 산업 · 공시/뉴스 · 밸류에이션 (Fundamentals & Event Verification)

> **코퍼스 커버리지 및 정직성 고지**
> - 본 명세는 컨텍스트 내 **가시 원문**(`full1.md`, `full3.md`, `business.md`, `full2.notes.md`, shard 1~3 기사 인덱스 767건 제목, Phase 1 추출본 `chunk_003`·`chunk_004`·`chunk_005`)만을 근거로 통합 작성했다.
> - Phase 1 추출본 중 `chunk_005`의 `formulas_and_metrics` 이후 영역은 입력에서 절단(`truncated`)되었으므로, 해당 구간의 세부 추출 항목은 추정 복원하지 않고 **가시 원문 + shard 3 인덱스 검증분**으로만 기술한다.
> - `source_ids`에는 가시 텍스트/JSON/인덱스에 실제로 존재하는 **12자리 숫자 ID**만 기입한다. 원문 요약 파일(`full1`, `full3`, `business`, `full2.notes`)에서 세부 구현 계약을 구조화한 부분은 `is_implementation_interpretation: true` 또는 `category_tags` 출처 메모로 분리 표기한다.
> - 원문이 제시하지 않은 정량 임계값은 **임의 기본값(default magic number)을 절대 삽입하지 않으며**, 모두 `unfixed_parameters` 및 `None` 주입 계약으로 분리한다.

---

## 4.1 아키텍처 원칙 및 4계층 권한 배분

본 도메인은 **스윙 차트 진입·손절 엔진과 엄격히 분리된 상위 검증 축(Background Thesis & Hard Risk Filter)**이다.
- **역할 분리 원칙**: 기업·산업·재무·밸류에이션은 ① 위험/부실 종목 사전 차단, ② 유니버스 압축과 보유 이유(thesis) 생성, ③ 이벤트 실질성과 기대 괴리 검증, ④ 재평가·철수 조건 정의를 담당한다. 실제 진입 타이밍·손절 집행은 가격·거래량·지지/저항 계층이 맡는다. 장기 내재가치는 단기 지지 붕괴 시 손절 지연 구실로 사용할 수 없다.
- **사실 vs 해석 분리**: 계산 구조·항등식·게이트 상태 전이는 결정론적 코드가 수행하고, 가정·주석 문맥·기대 괴리·시나리오 논리는 LLM과 quant 검증으로 보완하며, 예외 승인과 자본 재배치는 CIO가 최종 통제한다.

| 권한 계층 (`authority_layer`) | 담당 범위 (결정권) | 대표 규칙 ID |
|---|---|---|
| `rule_engine` | 비적정 감사의견/자본잠식 Hard Gate, 연결재무제표 강제, BS 4대 위험군 사전 필터, 손익 하향 분해, OCF 흑자 전환 체크, 리스부채 합산, CFO·CFI·CFF 부호 분류, 기업 유형별 밸류에이션 도구 라우팅, 안전마진 추가매수 5요건 게이트, 이벤트 6단계 파이프라인 상태 강제, 장전/장중/장후 스케줄 락 | FV-01, FV-02, FV-03, FV-04, FV-07, FV-09, FV-12, FV-14, FV-22, FV-25, FV-27, FV-30, FV-31 |
| `quant_backtest` | 매출채권·재고 비정상 괴리율 보정, 업종 상대·시계열 수익성(GPM/OPM/ROE) 정규화, DCF 3시나리오·민감도 매트릭스 산출 및 터미널 밸류 비중 검증, 미확정 임계값(`unfixed_parameters`) 워크포워드/분포 캘리브레이션 | FV-11, FV-15, FV-23 |
| `llm_judgment` | 감사 강조사항/주석(우발채무·소송·약정·담보·특수관계자), 저질 자산/회계정책 비교가능성, 3표 문맥 연결, 매출 P/Q·반복성·수익인식 해석, 거시→산업→기업 전이, 산업 생애주기·밸류체인·병목·가격결정력·수급·기술/플랫폼 수익화, 가치함정 판별, 공시 원문 유형별 실질성, 실적 가이던스/컨콜·정보 충돌 해소 | FV-05, FV-06, FV-08, FV-10, FV-16, FV-17, FV-18, FV-19, FV-20, FV-21, FV-24, FV-28, FV-29 |
| `cio_override` | 결손금/자본잠식·적자 기업의 예외 편입(성장 투자형/턴어라운드/단기 테마 대장주 리스크 격리), 목표가 도달 후 보유 vs 매도 및 포트폴리오 자본 재배치(리밸런싱), 핵심 전제(thesis) 훼손 최종 선언 및 예외 해제 | FV-13, FV-26 (및 FV-01/FV-02/FV-04/FV-07 예외 승인) |

---

## 4.2 통합 파이프라인 흐름

```mermaid
flowchart TD
    IN["입력: 정기/감사보고서 · 공시 원문 · 실적/컨센서스 · 뉴스 · 시장가격"] --> G0["Gate 0: 신뢰성·생존 Hard Gate (FV-01~04)<br/>감사의견 / 자본잠식 / 연결 우선 / BS 4대 위험군"]
    G0 -->|비적정·완전자본잠식| REJ["REJECT / UNI_EXCLUDED"]
    G0 -->|결측| UNK["UNKNOWN_HOLD (Fail-Closed)"]
    G0 -->|통과/경고| G1["Gate 1: 3표 교차 · 주석 · 이익/자산/부채 질 (FV-05~15)<br/>Stock vs Flow / OCF 전환 / P·Q / YoY / 적자 분류 / CFO·CFI·CFF"]
    G1 -->|현금고갈 연명 적자 / 유동성 불일치| HOLD["RESTRICT / CIO_REVIEW"]
    G1 -->|통과| G2["Gate 2: 거시→산업→밸류체인→기업 구조 (FV-16~20)<br/>금리·환율 전이 / 생애주기 / 병목·가격결정력 / 수급·증설 / 기술 수익화"]
    G2 --> G3["Gate 3: 밸류에이션 · 가치함정 · 안전마진 (FV-21~26)<br/>질 vs 가격 분리 / 유형별 도구 / 3시나리오 DCF / 가치함정 / MoS"]
    IN --> G4["Gate 4: 이벤트 6단계 검증 (FV-27~29)<br/>위계 분류 → 원문/체급 → 기대 괴리 → 지속성 → 충돌 해소"]
    G3 --> G5["Gate 5: 가격 반응 교차 · 시나리오 분리 (FV-30~31)<br/>재료 수명 / 종가·거래대금·익일 연속성 / 최선·기본·실패"]
    G4 --> G5
    G5 --> OUT["출력: FundamentalVerdict JSON<br/>(swings Background Thesis + Risk Flags + Next Checkpoints)"]
```

---

## 4.3 구현용 데이터 계약 스키마 (`is_implementation_interpretation: true`)

```python
from dataclasses import dataclass, field
from typing import Literal, Optional

GateStatus = Literal["PASS", "WARN", "REJECT", "RESTRICT", "UNKNOWN_HOLD"]
Horizon = Literal["intraday", "few_days", "quarterly", "cycle_shift"]
CompanyArchetype = Literal["mature", "growth", "turnaround", "cyclical_mfg", "asset_heavy", "financial", "bio_pipeline", "platform"]
EventType = Literal["news", "disclosure", "earnings", "mixed"]
ReactionType = Literal["gap_up_follow", "gap_up_fade", "gap_down_rebound", "flat_priced_in", "blowoff_exhaustion", "pending_reaction"]
ActionVerdict = Literal["BUY_ELIGIBLE", "WATCH", "AVOID", "RE_EVALUATE", "THESIS_BROKEN_EXIT"]

@dataclass
class UnfixedParams:
    # 임의 기본값 금지: 반드시 quant_backtest 캘리브레이션 또는 CIO 설정에서 주입
    ar_inventory_growth_divergence_threshold: Optional[float] = None
    ocf_to_operating_profit_conversion_floor: Optional[float] = None
    short_term_liquidity_cash_buffer_ratio: Optional[float] = None
    sector_adjusted_leverage_and_icr_cutoffs: Optional[dict] = None
    related_party_and_customer_concentration_limit: Optional[float] = None
    low_quality_asset_share_limit: Optional[float] = None
    contingent_liability_materiality_threshold: Optional[float] = None
    fundamental_trend_lookback_and_turnaround_quarters: Optional[int] = None
    deficit_cash_runway_months_floor: Optional[float] = None
    dcf_terminal_value_share_and_g_cap: Optional[dict] = None
    valuation_margin_of_safety_band: Optional[dict] = None
    valuation_expectation_gap_metric: Optional[str] = None
    contract_disclosure_materiality_ratio: Optional[float] = None
    dilution_and_lockup_overhang_absorption_threshold: Optional[float] = None
    post_event_gap_retention_and_volume_decay_cutoff: Optional[dict] = None
    theme_diffusion_and_leader_rank_criteria: Optional[dict] = None
    peer_multiple_band_lookback_and_outlier_rule: Optional[dict] = None
    pre_event_runup_priced_in_window: Optional[int] = None

@dataclass
class AuditAndCapitalGate:
    audit_opinion: Optional[Literal["unqualified", "qualified", "adverse", "disclaimer"]]
    has_going_concern_or_risk_emphasis: Optional[bool]
    is_consolidated: bool
    consol_separate_gap_checked: bool
    capital_impairment_state: Optional[Literal["none", "partial", "full"]]
    retained_earnings_trend: Optional[str]
    repeated_equity_issuance: Optional[bool]
    bs_prefilter_risk_groups: list[str] = field(default_factory=list)  # liquidity, debt_buffer, asset_quality, capital_erosion
    status: GateStatus = "UNKNOWN_HOLD"

@dataclass
class FinancialQualityProfile:
    three_statement_verified: bool
    free_available_cash: Optional[float]  # 현금성 + 무제한 단기금융상품 - 담보/사용제한
    ar_growth_minus_rev_growth: Optional[float]
    inv_growth_minus_rev_growth: Optional[float]
    non_recurring_items_stripped: bool
    normalized_op_income: Optional[float]
    op_to_net_gap_causes: list[str] = field(default_factory=list)  # finance, other, tax
    ocf: Optional[float]
    capex: Optional[float]
    fcf: Optional[float]
    lease_inclusive_debt: Optional[float]
    cashflow_sign_pattern: Optional[tuple[int, int, int]]  # (sign(CFO), sign(CFI), sign(CFF))
    deficit_class: Optional[Literal["none", "A_planned_growth_rd", "B_structural_burn"]]
    comparability_warning: bool = False  # 회계정책 변경 / YoY 미적용 / 저기저
    flags: list[str] = field(default_factory=list)

@dataclass
class ValuationRangeCard:
    archetype: CompanyArchetype
    primary_tools: list[str]
    secondary_tools: list[str]
    thesis_assumptions_3_to_5: list[dict]  # {"driver", "value", "counter_evidence"}
    fair_value_bear: Optional[float]
    fair_value_base: Optional[float]
    fair_value_bull: Optional[float]
    terminal_value_share: Optional[float]
    dcf_primary_allowed: bool
    sensitivity_grid: dict
    buy_price_with_mos: Optional[float]  # 적정가 != 매수가
    value_trap_checks: dict  # discount_reason, structure_alive, financial_buffer, catalyst, price_overshoot
    company_quality_axis: Optional[str]  # stock_attractiveness와 반드시 분리
    stock_attractiveness_axis: Optional[str]
    valuation_vs_multiple_gap_note: Optional[str]

@dataclass
class EventVerificationCard:
    event_type: EventType
    source_tier: Literal["official_filing", "earnings_release", "conf_call", "official_news", "media_rumor"]
    novelty: Literal["new", "previewed", "existing", "repackaged"]
    certainty: Literal["confirmed", "conditional_mou", "rumor"]
    direct_entity_path_to_listed: Optional[str]
    size_vs_company_scale: Optional[float]
    recognition_timing: Optional[str]
    consensus_gap: Optional[str]
    pre_event_runup_note: Optional[str]
    impact_channel: list[str]  # direct, indirect, sentiment, flow
    lifespan: Horizon
    reaction_type: ReactionType = "pending_reaction"
    conflict_resolution_note: Optional[str] = None
    scenarios: dict = field(default_factory=dict)  # best / base / failure -> entry, wait, exit, watch
    pipeline_stage_completed: int = 0  # 1..6 (6 미만 시 BUY_ELIGIBLE 금지)
```

---

## 4.4 핵심 모듈별 상세 수식 · 게이트 · 판정 규칙

### Module 1. 재무 신뢰성 · 연결 범위 · 자산/부채 질 (FV-01 ~ FV-07)
- **자본잠식 판별식** (원문 확정):
  - `partial_impairment := total_equity < capital_stock` (단, `total_equity > 0`)
  - `full_impairment := total_equity <= 0`
  - **Fail State**: 비적정 감사의견(`qualified/adverse/disclaimer`) 또는 `full_impairment` → 즉시 `REJECT`. `partial_impairment` → 원칙 `REJECT`, 예외는 `cio_override` + 다분기 개선 증빙 필수.
- **연결 범위 공식**: `Consolidated = Parent + Subsidiaries - Intercompany_Transactions` (`Associates`는 지분법 반영, 합산 금지). `is_consolidated == False`인 종속회사 보유 기업 입력 시 `SCOPE_MISMATCH_BLOCK`.
- **실제 가용자금**: `free_available_cash = cash_and_equivalents + unrestricted_short_term_fin_assets - pledged_or_restricted_deposits`.
- **부채 분리 규칙**:
  - `operating_liabilities = accounts_payable` (단, 매입채무 급증 + 현금 감소 동반 시 연체 위험 플래그로 전환)
  - `fixed_obligation_debt = short_term_borrowings + current_portion_lt_debt + bonds + lease_liabilities + long_term_borrowings`
  - 1년 내 만기 집중도 vs `free_available_cash + OCF` 상환 여력, 차입 용도(생산적 CapEx vs 적자 연명), 회사채 차환 금리 민감도를 결합 평가.
- **BS 4대 위험군 사전 필터**: ① 유동성 압박, ② 과다 부채+얇은 자본 완충력, ③ 저질 자산(회수 지연 채권·체화 재고·영업권·자산화 개발비·기타유동자산) 편중, ④ 장기 자본 훼손(결손금·자본잠식·반복 증자). 복합 포착 시 손익 분석 전 조기 격리.
- **주석 파싱 의무 항목**: 감사 강조사항/핵심감사사항/계속기업 언급, 만기·담보·재무약정(covenant), 소송·지급보증·우발채무, 특수관계자 매출·매입·대여금, 예금 사용제한, 매출인식 기준(인도/진행률/반품/검수)·계약자산/부채, 고객 집중도, 개발비 자산화/손상, 자사주 소각 여부, OCI(환율·시가) 변동성.

### Module 2. 3표 교차 · 손익 하향 분해 · 현금전환 · 생애주기 (FV-08 ~ FV-15)
- **표준 판독 순서**: `사업개요 → 손익계산서 → 재무상태표 → 현금흐름표 → 자본변동표 → 주석` (부실 의심 기업은 재무상태표·현금흐름표 선행).
- **항등식 및 자본 축적식**: `Equity = Assets - Liabilities`; `ΔEquity = NetIncome(이익잉여금) + PaidInCapital - Dividends - TreasuryStock ± OCI`.
- **손익 하향 분해**: `Revenue → COGS → GrossProfit(GPM=GP/Rev) → SG&A(투자 vs 비효율) → OperatingProfit(OPM=OP/Rev) → NonOperating(금융·기타·일회성) → Tax → NetIncome(NPM=NI/Rev)`. 처분·평가이익, 세금환입, 보조금, 충당금 환입, 환율효과는 `normalized_op`에서 분리.
- **매출·운전자본 검증**:
  - 매출 성장 분해: `P(단가 결정력)` vs `Q(판매량)` / `반복 매출` vs `일회성 수주` / `계절성 → YoY 기본(QoQ 단독 차단)`.
  - 괴리 방향: `ΔAR% - ΔRev%`, `ΔInv% - ΔRev%` 확대 + `ΔCash < 0` + `ΔGPM/OPM < 0` → `WC_DIVERGENCE_WARN` (임계값은 `ar_inventory_growth_divergence_threshold` 주입).
- **현금전환 검증**: EBITDA는 CAPEX·운전자본·이자·세금 미반영이므로 '남는 현금' 등치 금지. `FCF` 수준 및 `OCF` 대비 장부 이익 미전환 시 원인(채권/재고/CAPEX/차입상환) 분해 후 `BLACK_INK_LIQUIDITY_WARN`. 감가상각비는 비현금 비용이므로 현금흐름표와 분리해 회계상 이익 과소평가 여부 확인.
- **적자 성격 분기**:
  - `A_planned_growth_rd`: 매출·고객기반·시장지위·총이익률 동반 개선 + 충분한 현금 버퍼(`deficit_cash_runway_months_floor` 이상).
  - `B_structural_burn`: 매출 감소·마진 붕괴·현금 고갈·증자/차입 연명 → `DEFICIT_BURNDOWN_REJECT`.
- **현금흐름 부호 생애주기(CFO, CFI, CFF)**: 원문 패턴에 따른 분류(예: `(-, -, +)` 초기 성장 투자 vs `(-, +, +)` 쇠퇴/자산매각·차입 연명 경보 vs `(+, -, -)` 성숙 현금창출/환원·부채상환 등 — 세부 전이 경계는 LLM 문맥과 결합해 오탐 방지).
- **고정비·영업레버리지 비대칭**: 매출 증가 구간 이익 급증과 동일한 구조가 매출 감소 구간에서 손실 급증으로 작동함을 리스크 태그에 기록.

### Module 3. 거시 · 산업 구조 · 밸류체인 · 수급 · 기술 (FV-16 ~ FV-20)
- **전이 순서**: `거시(금리·환율·물가·경기) → 산업(수요·비용·할인율·생애주기·경쟁) → 밸류체인(병목·이익 귀속) → 기업(경쟁우위·통화 노출·가격전가력) → 재무 실증`.
- **생애주기별 평가축 매트릭스**:

| 생애주기 | 핵심 확인 지표 | 주요 리스크 |
|---|---|---|
| 도입기 | 실제 반복 사용, 표준 선점, 상용화·현금화 경로 | 서사 과대평가, 수익화 실패 |
| 성장기 | 점유율의 질, 마진 개선, 재투자 수익률 | 공급 과잉, 가격 경쟁, 멀티플 압축 |
| 성숙기 | 운영 효율, 가격 질서, FCF, 배당·소각 자본배분 | 수요 정체, 자본 효율 저하 |
| 쇠퇴기 | 잔존 수요, 공급 퇴출·구조조정, 현금 회수력 | 가치함정, 만성 할인 |

- **수요·공급·가격 분해**:
  - 수요: `신규` / `반복` / `교체` / `정책(발표 → 예산확정 → 발주 → 매출인식 시차 분리)`.
  - 공급: `현재 캐파` + `증설 계획` + `가동 시점` + `재고` + `퇴출`. (개별 합리적 증설 = 산업 합산 과잉 공급 함정)
  - 가격 상승 원인: `수요 확대` vs `공급 차질(일시)` vs `경쟁 완화`.
  - 핵심 연쇄 지표: `출하량 → ASP → 재고 → 가동률 → 수주잔고 → CAPEX`를 단독이 아닌 맥락 연쇄로 판독.
- **기술·플랫폼 검증**: 기술 가능성 ≠ 상용화 ≠ 현금화. 기존 진입장벽 붕괴 및 이익 중심 이동 여부 점검. 회원 수만으로 프리미엄 불인정.

### Module 4. 밸류에이션 · 가치함정 · 안전마진 · 보유/매도 (FV-21 ~ FV-26)
- **분석 순서**: `한 문장 사업 정의(무엇을/누구에게/어떻게 버는가) → 거시(할인율/유동성) → 산업(성장·경쟁·사이클) → 기업 경쟁력(마진·현금·재투자 효과) → 재무(3~5년 추세·반복성·부채) → 도구 선택 & 밸류에이션(3시나리오·민감도) → 안전마진 & 행동(매수 가능/관찰/회피)`.
- **기업 유형별 평가도구 매트릭스**:

| 유형 (`CompanyArchetype`) | 중심 도구 | 보조 도구 / 필수 점검 |
|---|---|---|
| `mature` (성숙) | PER (역사/업종 밴드), FCF Yield | 배당수익률(배당 삭감 경고 체크 + FCF 배당 커버리지), 유지 CAPEX, 금리 민감도 |
| `growth` (성장) | PSR(현재 기대), 선행/정상화 PER(중기 수익화), 민감도 DCF(장기) | 성장 지속기간·수익화·재투자 수익률·기대 대비 둔화 여부(시간축 분리) |
| `turnaround` (턴어라운드) | 정상화 이익 범위 | 일회성 제거, 과거 중간 정상구간+현재 산업 연결, 버틸 현금·만기·이자, 선반영 체크 |
| `cyclical_mfg` (제조/사이클) | EV/EBITDA, CAPEX/FCF | 이익 정점 저PER 경계, 가동률·재고·증설 사이클 위치 |
| `asset_heavy` (자산주) | PBR, 자산 실현가치 | 자산 질·유동성, ROE/FCF 생산성, 주주환원 경로 |
| `financial` (금융) | PBR + ROE(지속성) | 은행(예대마진/대손), 보험(준비금/운용), 증권(거래/IB/운용), 금리·경기 민감도 |
| `bio_pipeline` (바이오) | 확률가중 시나리오 | 임상 단계별 확률, 기술수출 vs 상업화, 자금 여력(DCF 단독 금지) |
| `platform` (플랫폼) | 수익화 기반 멀티플/시나리오 DCF | 락인·전환비용·규제 리스크·매출화 전환 검증 |

- **DCF 가드레일**: 단일 `fair_value` 금지. 3~5개 핵심 가정+반증 근거 → `bear/base/bull` + 민감도 표(`할인율 × 영구성장률 / 말기 멀티플`). 성숙기 성장률·말기 마진·ROE·CAPEX·Exit Multiple 정상화 강제. DCF vs 멀티플 괴리 시 평균 금지(가정 차이 조사).
- **안전마진 & 추가매수 5요건**: `매수가 = f(적정가 범위, 안전마진 밴드[불확실성·기업 질·이해도])`. 하락 시 추가매수는 `thesis_intact AND not_value_erosion AND mos_expanded AND solvency_intact AND precondition_met` 모두 True일 때만 허용.
- **목표가 도달 & 청산**: 목표가 도달 = `RE_EVALUATE` (실질 개선 vs 멀티플 확장 분해). 핵심 가정 붕괴 = `THESIS_BROKEN_EXIT` (가격 회복 대기 금지).

### Module 5. 뉴스 · 공시 · 실적 6단계 검증 및 가격 반응 결합 (FV-27 ~ FV-31)
- **정보 위계**: `정기/감사/수시/주요사항/지분 공시 & 실적표 > 컨퍼런스콜 > 공식 발표 기반 뉴스 > 비공식 기사/요약/루머/테마 키워드`.
- **6단계 파이프라인**: `1.사실/출처/원문 확인 → 2.유형·신규성·재료성·수명 분류 → 3.시장 기대(컨센서스·비공식 눈높이·선반영) 대비 비교 → 4.지속성·반복성·실적연결 평가 → 5.가격 반응(종가·거래대금·익일 연속성) 검증 → 6.최선/기본/실패 시나리오 및 실행/대기/포기 분리`.
- **공시 유형별 필수 파싱 매트릭스**:
  - 계약/수주: 회사 매출/시총 대비 비중, 계약 기간·인식 시점(총액 ≠ 분기 이익), 상대방 신뢰·집중 위험, 확정 vs MOU/추진.
  - 유상증자·CB/BW: 발행 목적(성장/시설/재무개선 vs 돌려막기), 발행가/전환가, 리픽싱·오버행·희석 규모, 참여자 신뢰도.
  - 지분·내부자·자사주·블록딜: 보유자 목적·반복성, 최대주주 변경 시 통제권/인수자/프리미엄, 자사주 취득 목적·소각 여부·집행률, 보호예수 해제·블록딜 유통물량 대비 흡수력.
  - 대규모 투자·신규사업·구조조정·손상·배당: 수요 기반·회수기간·가동률, 매출화 거리, 비현금 회계비용 vs 현금 유출, 잔존 사업 질, 배당 삭감 사유(방어/재투자/위기).
  - 분할·합병·양수도·철수·소송/리콜: 가치 귀속·주주 공정성·시너지·재무 부담, 직간접 비용·평판·장기 훼손.
- **정보 충돌 해소표**:
  - `뉴스↑ / 공시↓`: 제목 과장·재포장 의심 → 원문 사실로 강등.
  - `공시↑ / 실적↓`: 시계열 분리 → 미래 수주 규모·반영 시점 vs 현재 부진 비교.
  - `실적↑ / 가이던스↓`: 피크아웃·선반영·역성장 우려 vs 회사 상시 보수성 판별.
  - `업황↑ / 기업↓`: 동종 경쟁사 대비 점유율·비용 구조·제품 경쟁력 열위 점검.
- **가격 반응 유형표 (시초가 단독 단정 금지, 종가·윗꼬리·거래대금·익일 연속성 기준)**:
  - `gap_up_follow`: 강한 서프라이즈·후속 매수·대장화 → 재평가 후보.
  - `gap_up_fade`: 차익실현·기대 과열·지속성 부족·매물대 부담 → 건강한 눌림 vs 붕괴(지지·거래량·익일 연속성·가이던스) 구분.
  - `gap_down_rebound`: 악재 해소·최악 통과·예상보다 덜 나쁨·숏커버 → 신규 매수 동의 vs 기술 반등(거래대금·종가·익일 연속성) 구분.
  - `flat_priced_in`: 선반영·의미 작은 변화·혼재/다른 재료 → 무반응 존중.
  - `blowoff_exhaustion`: 대형 호재+거래대금 폭발 후 시초 고점·긴 윗꼬리·약한 종가·익일 거래대금 급감 → 소멸 판정.
- **비대칭 시간축 운영(직장인 제약)**: `pre_open`(거시/업종/1줄 시나리오) → `intraday`(1차 고속 분류+알림 대조, 추격 금지) → `post_close`(원문·주석·종가 확정+복기) → `weekly`(고정 체크 항목 순회·가치 범위 갱신).

---

## 4.5 알려진 한계 및 잔여 공백
1. 원문 전체에서 구체적 정량 임계값(예: 채권/재고 괴리율, cash buffer, 부채비율, 안전마진 폭, 터미널 비중 상한, 거래대금 소멸 비율)이 확정되지 않았다 → `unfixed_parameters` 18종을 `quant_backtest` 검증 및 `cio_override` 정책 설정으로 캘리브레이션해야 한다.
2. Phase 1 추출본 `chunk_005` 이후가 입력 컨텍스트에서 절단되어, cat=39/40의 세부 추출 JSON(만약 존재했다면)에 포함됐을 추가 규칙 세분화 여부는 별도 병합 검증 단계에서 교차 대조해야 한다.
3. KRX/DART 원문 파싱 엔진, 컨센서스/비공식 눈높이 데이터 공급자, 회계정책 소급 조정기, 실시간 공시 경보 지연(SLA) 등 인프라 의존 계약은 본 방법론 스펙 범위 밖(03 인프라 스펙 관할)이다.

---

# 5. 차트 · 수급 · MTF · 33매매기법 · 호가/체결 전이 (Technicals & Microstructure)

> **메타데이터**: `domain_id = "technicals_execution"` | `section_number = 5` | **연구·검토·시뮬레이션 전용 정본 명세 (브로커 연결 및 모의/실주문 자동 실행 경로 없음)**
>
> 본 명세서의 모든 규칙 출력(`CONFIRMED`, `ENTRY_READY_RESEARCH_ONLY`, `TIER1_READY`, `APPROVED` 등)은 **연구·계획 검증 상태**이며 주문 승인이 아니다(CIO 승인 경계 준수). `[구현 해석]` 표시는 원문의 정성·구조 원칙을 Python/JSON 인터페이스로 정규화한 엔지니어링 해석(`is_implementation_interpretation: true`)이다. 임의 수치 기본값은 코드에 하드코딩하지 않으며, 모든 미확정 임계치는 `unfixed_parameters`를 통해 `None/UNFIXED` 설정값으로 주입한다.

---

## 5.0 자료 범위, 출처 정합성 및 자료 결측(Coverage Gaps)

원문 제공 범위·재시도 이력·절삭 결측을 엄격히 구분한다. 누락 영역은 절대 추정·창작하지 않는다.

| 구분 | 제공 자료 / 열람 상태 | ID 매핑 상태 | 비고 |
| --- | --- | --- | --- |
| 멀티 타임프레임(MTF) | `61.md` (`c=61`, 24건 전수 정독 완료; 초기 HTTP 429 2건 `224330784139`·`224330771883` 직렬 재시도 HTTP 200 회복) | 12자리 ID 24건 완전 매핑 | 핵심 설계 원칙 + 체크리스트 12항 + 충돌 테스트 5항 |
| 직장인 스윙 MTF·이식 보완 | `add61.md`, `timeframes.md` | 별도 12자리 ID 미기재 | 출처 태그(`add61.md`, `timeframes.md`) 관리 |
| 단타·급등주·호가·체결·손절·익절·기대값·중단·비중·상태 | `full4.md` (1–450편) ↔ Shard 4 (`cat=42`, 450건) | 12자리 ID 매핑 가능 | 스윙 레이어와 분리되는 초단기 실행 층위 |
| 박스·패턴·호가/체결 심화·진입/손절/익절 설계 | `full7.md` (1–140편) ↔ Shard 7 (`cat=60/63/64`, 138건) | 12자리 ID 매핑 가능(140편 목차 제외) | `141–180편` 종합(Permission Engine 등)은 `source_ids: []`, `full7:161-180` |
| 차트 문해력·OHLC·거래량·추세·S/R·이평·지표·패턴 | `full2.notes.md` (286–290, 376–515/740) | 별도 12자리 ID 미기재 | `source_ids: []`, `full2:381-515` 태그 관리 |
| `chunk_019` | 52편 중 앞 33편 (`224361077766` 섹션 4 이후 절단) | 12자리 ID 부분 매핑 | 스캘핑 매뉴얼·손절/익절·복기(`cat=41`) + DCF/밸류에이션(도메인 4 분리) |
| `chunk_020` | 55편 중 39편 (`224309636982` 중간 이후 절단) | 12자리 ID 부분 매핑 | 4단계 위계, Tradability, 체결 방향성, 동적 비중, 쿨다운, 감정 관측 |
| `chunk_021` | 55편 중 39편 (`224313402990` 중간 이후 절단) | 12자리 ID 부분 매핑 | 종가 질·오버나잇 분리, 갭 8대 검증, 재료 vs 시장 반응, 캔들 4문맥, 시간대 |
| `chunk_022` | 55편 중 45편 (`224315346161` 일부 절단) | 12자리 ID 부분 매핑 | 거래대금·상대량, 거래량 3단 리듬, 돌파 vs 반등, HH/HL·LH/LL, 박스권, 체감 강세 |
| `chunk_023` | 55편 중 45편 (`224315964011` 직후 절단) | 12자리 ID 부분 매핑 | 시초 지속성, 지수·선물 신호, RS, 주 무대, 업종 vs 테마 4단계, 순환매 |
| `chunk_024` | 55편 중 47편 (`224317914430` 중간 이후 절단) | 12자리 ID 부분 매핑 | 대장주 4조건, 체결 공백/얇은 호가, 3군 감시목록, 5m→3m→1m MTF, PDH/PDL, 5/20/60MA |
| `chunk_025` | 55편 중 50편 (`224320292134` 도중 절단) | 12자리 ID 부분 매핑 | 돌파 3중 검증·S/R Flip, 가짜 돌파 4경보, 눌림 5게이트, 가격/시간 조정, 선진입/확인진입 |
| `chunk_026` | **부분 수신**: 규칙 5(`224343087487`) 직후 `<truncated 708443 bytes>` 절삭 | 12자리 ID 부분 매핑 | 박스 탈출 실패 역방향 전이, 장전 5축·3군 압축 (6단 게이트는 `core_takeaways` + `224344822024` 요약만) |
| **결측 1: 33매매기법** | **원문 미제공** | 없음 | 본 배치에 해당 1차 자료 없음. 별도 공급 시 증분 패치 필요 |
| **결측 2: KRX 투자자별 수급** | **원문 미제공** | 없음 | 외국인/기관/개인/프로그램 순매수 로직 없음. 본 섹션은 가격·거래량·거래대금·매물대·호가/체결 압력만 포함 |
| **결측 3: Shard 3(`cat=41`) 본문** | 제목 인덱스 42건만 존재(부분 추출만 `chunk_019` 수록) | 미독 다수 | 미독 항목 세부 규칙 추론 금지 |
| **결측 4: PART 2 꼬리 절삭** | 병합 입력 PART 2 하단 `<truncated 15318 bytes>` 절삭 | 미확인 | PART 2 `spec_markdown` 5.9절 이후 및 원본 `unfixed_parameters` 배열 미수신 (본문 명시 항목만 복원) |

- **도메인 경계 분리**: `chunk_019`에 혼재된 밸류에이션·DCF·터미널 밸류(`224407008775`)는 섹션 4(펀더멘털/밸류에이션) 소관으로 분리하고, 본 섹션 5는 시장 가격·수급·구조·체결·호가 반응 검증 인터페이스만 다룬다.
- **수치 예시 하드코딩 금지**: 원문에 예시로 등장하는 수치(스캘핑 15m/5m/1m, 데이 D/60m/5m, 스윙 W/D/60m, 5/20/60MA, 시초 1/3/5분·30분~1시간, 갭 10%, 손절 후 3분, 수익 후 10분, 관심종목 3~6개, 윗꼬리 5%)는 모두 보편 상수가 아니며 `unfixed_parameters`로 외부화한다.

---

## 5.1 통합 아키텍처 및 비보상 7단계 파이프라인 `[구현 해석]`

단일 지표나 점수 합산 대신, 상위 단계 FAIL 시 하위 신호로 우회할 수 없는 **비보상(Non-compensatory) 7단계 파이프라인**으로 동작한다.

```text
[L0. Operator, Window & Account Permission Gate (TECH-42, 43, 46)]
   장전/장중 컨디션(NORMAL/REDUCED/OBSERVE_ONLY) · 직장인 대응 불가 창(UNAVAILABLE_WORKER) 차단
   다축 일손실/연속손절/횟수 OR 중단장치 · 장중 규칙/한도 변경 전면 잠금 · 시장 허가(Permission Engine)
        │
        ▼
[L1. Market Backdrop & Tradability Gate (TECH-01~04, 28, 33)]
   4단계 순차 위계(배경->강도->자리->체결·호가) · 체감 강세·주 무대·선물 3요소 · 거래대금/호가두께/변동성 충돌 배제
   장전 5축 -> 4대 후보군 -> 3군(관찰군 / 2군 조건부 / 1군 실행) 동적 승격·강등
        │
        ▼
[L2. MTF Role Hierarchy & Style Isolation (TECH-05~07, 32)]
   higher_tf(방향·위치·큰 S/R·생애주기) -> middle_tf(구조·눌림 질·박스) -> lower_tf(실행·타이밍·조기 실패)
   스캘핑/데이/스윙/장기 호흡 격리 · INTRADAY_ONLY vs SWING_OVERNIGHT 원장 분리
        │
        ▼
[L3. Chart Structure, Reference Coordinates & Catalyst/Leader (TECH-08~27)]
   판독 순서 + 캔들 4중 문맥 · HH/HL vs LH/LL · PDH/PDL·Open·5/20/60MA · 반응대/공백 · 보조지표 최소화
   시초/갭 8대 검증 · 재료<시장반응(두 번째 반응) · 대장주 4조건/후발주 5조건 · 테마 4단계 · 순환매
   박스(단일 모드/중앙 금지/FALSE_BREAK_REVERSAL) · 돌파 5요건(S/R Flip)/가짜돌파 4경보 · 건강한 눌림 5게이트/분배 경고
        │
        ▼
[L4. Microstructure Triangulation (TECH-29~31)]  ※ 단타/초단기 실행 레이어 전용 (스윙 무단 이식 금지)
   호가(대기·유동성·허수/벽 소화 시간열) ⊗ 체결(속도 질·연속성·전진 효율) ⊗ 차트(구조 위치)
        │
        ▼
[L5. Pre-Trade Design, 6-Gate & Sizing (TECH-34~37, 41, 46)]
   Setup/Trigger 분리 · 확인 기본/선진입 제한(probe) · 5대 진입 유형 · 늦은 추격 차단 · 6단 최종 게이트
   단일 문장 계획(근거/불변 손절가/상위 목표/충동 점검) · 슬리피지 반영 1R · Qty_final = min(Qty_risk, Qty_liq)
        │
        ▼
[L6. Position Lifecycle, Isolation & Post-Close Review (TECH-38~40, 44~45, 47)]
   대칭형 3차원 청산(Price OR Flow OR Time) · 배경 손절 · 타임프레임 불변 · 분할/전량·트레일링
   CLOSED 동결 · 강제 쿨다운/1문장 사유 · EV 표본 분리 · 보류 정상화 · 정상/위반 이중 분류 · 6범주/6원인 · 1일 1건 수정
```

### 5.1.1 MNF 직장인 스윙 상태머신 (`TECH-47`, `[구현 해석]`)

```text
[PRE_OPEN] 5축 점검 + 컨디션 3단계 ─(불량 / RISK_OFF / UNAVAILABLE_WORKER)─► [LOCKOUT / OBSERVE_ONLY]
     │
     ▼
[NO_TRADE] ─(거래대금·구조적 변동성·지속 관심 통과)─► [WATCH_OBSERVE] ─(결함/소음/공백/LH-LL/박스중앙)─► [EXCLUDED]
                                                           │ (명시 승격 조건 부착)
                                                           ▼
                                                  [TIER2_CONDITIONAL]
                                                           │ (4단계 위계 + MTF 정렬 + S/R Flip 또는 건강한 눌림 완성)
                                                           ▼
                                                     [TIER1_READY]
                                                           │ (가용 시간대 + 6단 최종 게이트 + 쿨다운 해제)
                                                           ├─(1군 대장주·짧은손절·우호장세)─► [PROBE_ENTRY]
                                                           └─(기본 경로)────────────────────► [CONFIRMED_HOLD]
                                                                                                    │
                                            (확인 신호 발생 시만 추가 매수; 물타기 차단) ───────────┴──► [SCALE_OUT_TRAIL]
                                                                                                            │
                              (Price_Invalidation OR Orderflow_Decay OR Time_Stop OR 대장주붕괴 OR 마감컷오프)
                                                                                                            ▼
                                                                                                    [EXIT_COOLDOWN]
                                                                                        (1문장 사유·일일한도 확인 전 잠금)
```

---

## 5.2 Python / JSON 통합 데이터 스키마 및 상태 열거형 `[구현 해석]`

```python
from dataclasses import dataclass
from typing import Literal, Optional

Style = Literal["SCALP", "DAY", "SWING", "LONG_TERM"]
TimeframeTag = Literal["INTRADAY_ONLY", "SWING_OVERNIGHT"]  # 진입 후 불변(immutable)
TimeframeRole = Literal["higher_tf", "middle_tf", "lower_tf"]
MTFAlignment = Literal["ALIGNED", "NON_ALIGNED_FORMING", "ADJUSTMENT_CHECK", "CANDIDATE_LOWER_ONLY", "SHORT_TERM_BOUNCE_ONLY", "RESISTANCE_CAP_HOLD", "REASSESS_REQUIRED", "HIGHER_BROKEN"]
RegimeMode = Literal["ATTACK", "SELECTIVE", "DEFENSIVE"]
MarketRegime = Literal["STRONG_TREND", "WEAK_DOWN", "AMBIGUOUS", "CHOP_NON_TRENDING", "NEWS_SPIKE"]
MainStage = Literal["KOSPI_INDEX", "KOSDAQ_THEME", "INDIVIDUAL_STOCK", "RISK_OFF"]
ThemeStage = Literal["INITIAL_DIFFUSION", "OVERHEATED_DIFFUSION", "FATIGUE_ACCUMULATION", "DECAY"]
LeaderRole = Literal["LEADER", "FOLLOWER_SYNC", "LAGGARD_LATE", "NONE"]
StructureLabel = Literal["UPTREND_HH_HL", "DOWNTREND_LH_LL", "BOX_RESTING", "BOX_NOISY", "TRANSITION_OBSERVE", "UNKNOWN"]
WatchTier = Literal["TIER1_READY", "TIER2_CONDITIONAL", "OBSERVE_ONLY", "EXCLUDED"]
SessionBucket = Literal["PRE_OPEN", "OPEN_1M", "OPEN_3M", "OPEN_5M", "OPEN_CONFIRM", "MORNING_PRIME", "LUNCH_LULL", "AFTERNOON_REEVAL", "CLOSING_VOLATILE", "POST_CLOSE", "UNAVAILABLE_WORKER"]
SetupType = Literal["BREAKOUT", "PULLBACK", "REBREAKOUT", "SUPPORT_CONFIRM", "FAILED_REVERSAL", "BOX_INTERNAL", "BOX_EXTERNAL", "FALSE_BREAK_REVERSAL", "OPEN_BREAKOUT", "SECOND_REACTION_CATALYST", "BOUNCE_CONSERVATIVE"]
EntryMode = Literal["CONFIRM_ENTRY", "PROBE_ENTRY", "SKIP"]
PositionTier = Literal["GRADE_A", "GRADE_B_REDUCED", "PROBE_TEST", "BLOCKED"]
OrderbookState = Literal["BID_SUPPORTED", "ASK_ABSORBED", "ASK_CANCELED_UNVERIFIED", "THIN_GAP_RISK", "ASK_HEAVY_REFILL", "BID_RETREATING", "UNVERIFIED"]
TapeQuality = Literal["DIRECTIONAL_SUSTAINED", "NOISY_WHIPSAW", "ABSORBED_STALL", "DECELERATING_AT_HIGH", "SELL_EXHAUSTION_RECOVER", "DEAD_INTEREST", "LOW_SESSION_BASE"]
BreakoutLifecycle = Literal["COMPRESSION", "TESTING", "CANDIDATE_LOWER_ONLY", "CONFIRMED_HELD", "PULLBACK_FLIP_OK", "FAKEOUT_FAILED"]
PullbackHealth = Literal["HEALTHY", "DEEPENING_WARNING", "BROKEN_REASSESS"]
ExitMode = Literal["FULL_EXIT", "PARTIAL_SCALE"]
ExitReason = Literal["STRUCT_STOP", "TIME_STOP", "FLOW_WEAK_STOP", "REGIME_SHIFT_STOP", "THESIS_INVALIDATION", "TP_RESISTANCE_ZONE", "TP_FLOW_DECEL", "TP_REBREAKOUT_FAIL", "PROFIT_GIVEBACK_CAP", "SESSION_END_FLAT"]
LossType = Literal["NORMAL_LOSS", "VIOLATION_LOSS"]
RootCause6 = Literal["TECHNICAL", "REGIME", "EXECUTION", "PSYCHOLOGY", "SIZING", "STATE"]
OperatorState = Literal["NORMAL", "REDUCED", "OBSERVE_ONLY", "LOCKOUT"]
TradeVerdict = Literal["NO_TRADE_HOLD", "WATCH_CANDIDATE", "ENTRY_READY_RESEARCH_ONLY", "EXIT_SIGNAL", "REASSESS_REQUIRED"]

@dataclass(frozen=True)
class MTFConfig:
    style: Style
    higher_tf: str   # 예시(비고정): SCALP=15m, DAY=D, SWING=W
    middle_tf: str   # 예시(비고정): SCALP=5m,  DAY=60m(또는 5m), SWING=D
    lower_tf: str    # 예시(비고정): SCALP=1m,  DAY=5m(3m/1m 보조), SWING=60m
    auxiliary_tfs: tuple[str, ...] = ()  # 고유 역할 검증 없는 추가 금지

@dataclass(frozen=True)
class ImmutableTradeContract:
    trade_id: str
    symbol: str
    mtf: MTFConfig
    strategy_tag: TimeframeTag           # 진입 후 변경 불가(Style Drift 차단)
    separate_ledger_id: str              # 당일 원장 vs 오버나잇 원장 분리
    overnight_allowed: bool              # INTRADAY_ONLY이면 반드시 False
    setup_type: SetupType
    box_mode: Optional[Literal["INTERNAL_MEAN_REVERSION", "EXTERNAL_BREAKOUT"]]
    entry_mode: EntryMode
    position_tier: PositionTier
    thesis_one_liner: str                # 필수: 한 문장 근거(공란 시 REJECT)
    official_reason: str                 # 공식 차트/수급/미시 근거
    actual_motive: str                   # 실제 동기(복기 시 편향 분리용)
    reference_level_name: str            # OPEN, PDH, PDL, BOX_TOP, PULLBACK_LOW, MA5, MA20
    entry_ref_price: float
    stop_price: float                    # invalidation_price (사후 하향 수정 금지)
    stop_structure_ref: str              # 예: "60m 직전 눌림 저점", "박스 하단"
    stop_timeframe: TimeframeRole        # 진입 논리와 동일 TF 유지
    slippage_est: float                  # 호가 두께·공백 기반 보수 추정치
    target_zones: tuple[tuple[float, float], ...]  # 상위 TF 저항 반응대 [(low, high), ...]
    exit_mode: ExitMode
    time_stop_deadline_ts: Optional[str] # unfixed_parameters에서 주입
    regime_snapshot_id: str              # 귀인 복기용 장세 컨텍스트 필수 FK
    evidence_grade: str                  # 계획 원본 해시·증거 등급 보존(full7:161-180)

@dataclass
class ExecutionMicroState:
    trading_value_krw: float
    relative_volume: float               # 동일 시간대 버킷 평균 대비
    price_progression_pct: float
    vol_price_efficiency: float          # Net_Price_Advance / Executed_Volume
    tape_continuity_ok: bool             # 체결 공백 없음
    buy_tape_active: bool
    bid_depth_ok: bool                   # 손절 탈출 가능 잔량 존재
    ask_wall_absorbed: bool
    ask_wall_refill_detected: bool
    upper_wick_repeat: bool
    below_bid_support_ok: bool
    orderbook_spread_ok: bool

@dataclass
class PostTradeReviewRecord:
    trade_id: str
    loss_type: Optional[LossType]        # 손익보다 원칙 준수 먼저 채점
    root_cause_6: tuple[RootCause6, ...]
    price_trace_6: dict[str, str]        # location, turnover, tape_dir, book_react, session, sector
    mtf_role_consistent: bool
    tri_point_log: dict[str, str]        # chart, orderbook, tape
    planned_vs_actual_exit: dict[str, float]
    planned_1r_vs_actual_r: dict[str, float]
```

---

## 5.3 정량 수식, 판별식 및 불변식(Invariants)

> 수식 구조만 정본화하며 모든 수치 임계치(`min_rr_ratio`, `r_up/r_dn/r_re`, `L_ratio/L_abs/N_loss` 등)는 `unfixed_parameters`에서 주입한다. 코드 하드코딩 금지.

1. **4단계 순차 정보 평가 위계 (`TECH-01`)**
   - `Pass_All = Gate1_MarketBackdrop AND Gate2_StockStrength AND Gate3_ChartStructure AND Gate4_ExecutionMicro`
   - 보상 상쇄 금지: `Gate_k == FALSE` → 즉시 `GATE_REJECTED_HIERARCHY`.
2. **매매 가능성 (`TECH-02`)**
   - `Tradable(sym, t) = Structural_Clarity AND Favorable_RR AND Execution_Quality AND Market_Alignment`
3. **거래대금·상대 거래량·효율 (`TECH-03, TECH-10`)**
   - `Trading_Value = Price * Executed_Volume` (저가주 주식 수 착시 제거)
   - `Rel_Vol = Interval_Volume / Baseline_Volume(sym, time_of_day_bucket)` (점심장 정상 둔화 보정)
   - `Vol_Price_Efficiency = Net_Price_Advance / Executed_Volume`
4. **거래량 3단 리듬 (`TECH-18`)**
   - `Valid_Rhythm = (V_impulse >= r_up * V_base AND Price_Advance) AND (V_pullback <= r_dn * V_impulse AND Hold_Ref_Level AND Decelerating_Drop) AND (V_rebreak >= r_re * V_pullback AND Buy_Tape_Resume AND Minor_High_Reclaim)`
5. **체결 방향성 및 물량 소모/분배 경보 (`TECH-10, TECH-20, TECH-31`)**
   - `Directional_Orderflow = Active_Continuous_Buy_Tape AND Price_Progression AND Ask_Wall_Absorption`
   - `Volume_Churn_Alert = High_RelVol AND Active_Tape AND (Price_Stall OR Repeated_Upper_Wick OR Ask_Wall_Refill OR Hold_Fail)`
6. **선물 선행 전환 3요소 (`TECH-28`)**
   - `Futures_Risk_Off = (Futures_Velocity_Shock AND Futures_Key_Level_Break) AND Spot_Index_Sync AND Leader_Stocks_Weaken`
7. **슬리피지 반영 1R 및 현실적 손익비 (`TECH-37, TECH-41, TECH-46`)** `[구현 해석 + full7:161-180]`
   - `R_struct = |P_entry - P_stop|`
   - `R_exec = R_struct + Slippage_est(orderbook_depth, gap_flag, planned_qty)`
   - 불변식: `stop_price` 미정 또는 `R_exec <= 0` → `REJECT`.
   - `Reward_1 = |Target_zone_1_bound - P_entry|` (상위 저항 직전 하단 기준 보수 산정 권장 `[구현 해석]`)
   - `RR_1 = Reward_1 / R_exec`; `RR_1 < cfg.min_rr_ratio` → `NO_TRADE_HOLD`.
8. **손절폭·유동성 역산 비중 (`TECH-41`)**
   - `Qty_risk = floor(RiskBudget_won(tier, operator_state, regime) / R_exec)`
   - `Qty_liq = max_exitable_qty(orderbook_bid_depth, cfg.exit_depth_fraction)`
   - `Qty_final = min(Qty_risk, Qty_liq)` (불변식: 확신도로 상향 금지, 손실 중 물타기 추가 금지).
9. **3차원 대칭 청산 (`TECH-38`)**
   - `Exit_Trigger = Price_Invalidation OR Orderflow_Decay OR Time_Stop OR Regime_Shift_Stop`
10. **반복 기대값 및 가짜 승률 감사 (`TECH-44`)**
    - `E = p * W_avg - (1 - p) * L_avg` (`R` 단위 병행 산출 권장 `[구현 해석]`)
    - 전략 × 장세 × 종목역할 × 시간대 × 진입방식별 표본 분리 산출.
    - 감사 지표: `hold_ratio = avg_hold_loss / avg_hold_win`(비정상 장기화 → 손실 회피 경보), `stop_slip_gap = actual_stop_loss - planned_1R`(반복 초과 → 지연/유동성 경보).
11. **다축 OR 중단장치 및 장중 완화 금지 (`TECH-42`)**
    - `LOCKOUT = (daily_loss_ratio >= L_ratio) OR (daily_loss_abs >= L_abs) OR (daily_loss_count >= N_loss) OR (consecutive_losses >= N_consec) OR (daily_trade_count >= N_trades) OR (abnormal_rule_violation >= 1 and cfg.halt_on_violation) OR (early_stop_signal == True) OR (giveback_from_peak >= cfg.giveback_cap)`
    - 불변식: 장중 `new_limit <= old_limit` (완화·룰 수정 API 차단).

---

## 5.4 차트 구조 · MTF 정렬/충돌 · 기준 좌표 · 지표 원칙

### 5.4.1 판독 순서, 캔들 4중 문맥 및 구조 명명 (`TECH-08, TECH-09, TECH-11, TECH-13`)
- **강제 판독 순서**: `시장 -> 업종 -> 종목 큰 위치 -> 현재 패턴/구조 -> 거래량 -> 진입·손절·목표`.
- **캔들 4중 문맥**: 단일 봉 이름 암기 매매 금지. `OHLC(시가·고저·종가·몸통·꼬리)` + `기준선 대비 위치` + `직전 봉 대비 크기 추이` + `거래대금 동반` + `후속 봉 유지·돌파·저점 방어` 모두 충족 시만 해석.
- **추세 명명**: 사선 추세선 터치 기계 매매 금지. `UPTREND_HH_HL`, `DOWNTREND_LH_LL`, `BOX_RANGE`로 명시. 하락 후 첫 전환은 **(1) LL 갱신 정지 → (2) 되밀림 새 저점 유지 → (3) 회복 거래 확대 + 이전 고점 종가 돌파** 3단계 필수.
- **지지·저항 반응대(Zone)**: 단일 선이 아닌 과거 매물·집단 기억 축적 반응대로 정의. 반복 시험 지지는 소진 위험 표기, 공백 구간은 완충/손절 기준 부재 위험 플래그 부여.
- **기본 차트 최소화 & `5/20/60MA`**: 차트 요소는 **캔들·거래량·기준선·이평선**으로 최소화. `5MA`=속도, `20MA`=중심, `60MA`=큰 구조라는 정리는 **참고 정렬선**으로만 운용하되 기간 의미 고정 공식화를 금지(`full2:456-460` vs `chunk_024` 긴장 해소). 정배열(`5>20>60`) 눌림 선별·역배열 반등 회피, 파생 지표(RSI/MACD 등) 단독 진입·손절 유예·중복 합산 금지.

### 5.4.2 MTF 역할 분담 및 스윙 이식 매핑 (`TECH-05~07`)

| 계층 | 원문 (데이/단기 예시, 비고정) | MNF 스윙 이식 매핑 `[구현 해석, 미확정]` | 고유 역할 |
| --- | --- | --- | --- |
| `higher_tf` (L1) | 일봉(위치·전고/박스·매물대·PDH/PDL) | 주봉/월봉·일봉 큰 위치/저항/PDH·PDL | 방향·자격·과열/저항 직전 필터 |
| `middle_tf` (L2) | 5분봉(추세·박스·기준가) | 일봉(또는 상위 분봉) 구조 | 추세·박스·눌림 질·핵심 지지 판별 |
| 리듬 보조 (L3) | 3분봉(눌림 질·돌파 유지) | 단기 분봉/일봉 종가 안착 | 조정 정리·돌파 유지 확인 |
| `lower_tf` (L4) | 1분봉·호가·체결 | 시초·종가 제한 관측 창의 체결/호가 | 실행·정밀 손절·조기 실패 감지 |

### 5.4.3 MTF 정렬·충돌 전이 규칙 (`TECH-06, TECH-07`)
- `higher == UP & middle == HEALTHY & lower == TRIGGER` → `ALIGNED` (정상 평가).
- `higher == UP & middle == FORMING/PULLBACK_UNSETTLED` → `NON_ALIGNED_FORMING` (`WAIT` 또는 제한적 시험).
- `higher == UP & lower == DOWN & middle_key_support == INTACT` → `ADJUSTMENT_CHECK` (상위 반전 확정 금지).
- `higher == BOX & lower == BREAKOUT_ABOVE_TOP & middle_confirm == FALSE` → `CANDIDATE_LOWER_ONLY` (확정 돌파 금지; 상단 위 안착 + 중간 구조 변화 대기).
- `higher == DOWN & lower == BOUNCE & middle_resistance_reclaim == FALSE` → `SHORT_TERM_BOUNCE_ONLY` (상위 전환 분류 금지).
- `higher == UP_AT_RESISTANCE & lower == SPIKE` → `RESISTANCE_CAP_HOLD` (추격 보류; 돌파 후 R→S 전환 대기).
- `pullback_depth ↑ AND pullback_duration ↑ AND middle_key_support == BROKEN AND bounce_quality ↓` → `REASSESS_REQUIRED` (단순 눌림 취소).
- **단기 vs 미세 추세**: 단기 추세로 방향/보유 결정, 미세 추세는 타이밍에만 사용(단기 상승 중 미세 하락 진행 시 재상승 전환 대기).

### 5.4.4 기준 좌표 (`PDH/PDL`, `Open`) (`TECH-12, TECH-23`)
- **`PDH / PDL`**: `Open > PDH` 시 `PDH`를 지지 전환 확인선으로, `Open < PDL` 시 `PDL`을 저항 회복 확인선으로 동적 매핑. 이탈 미회복=손절/실패.
- **`Open` (시초가)**: 밤사이 기대·경계의 합의 가격. 위 유지+첫 눌림 지지=기대 우위, 이탈 후 저항 전환=기대 실망(진입 취소·손절·재진입 금지).

---

## 5.5 시장 환경 · 수급 · 대장주 · 테마 4단계 · 순환매 (`TECH-26~28`)

1. **지수 vs 체감 강세 & 주 무대 분리**: 대표 지수 등락 대신 `상승 종목 수`, `거래대금 상위 유지율`, `업종 동반 확산`, `돌파 성공률`을 우선 점검. `KOSPI_INDEX` / `KOSDAQ_THEME` / `INDIVIDUAL_STOCK` / `RISK_OFF` 주 무대 분류.
2. **선물 3요소 & 역행 강세주 5조건**: 선물 흔들림 단독 청산 금지(`Futures_Risk_Off` 3요소 동시 충족 시 신규 돌파 보류·손절 민감도 상향). 지수 약세 역행 강세주는 **(1) 강한 개별 재료, (2) 업종 독립성, (3) 거래대금 상위 수급, (4) 장기 박스/전고 돌파 구조, (5) 시장 관심** + 가까운 손절 + 축소 비중 시에만 제한 허용.
3. **재료 해석 < 시장 반응('두 번째 반응')**: LLM은 재료 유형(실적 기대 대비 차이·공시 실질/희석성·정책 확산성·테마 속도) 분류만 수행. 승인은 **거래대금 급증·저항 돌파 유지·후속 체결·업종 동반성**으로만 결정. 첫 반응 시초 추격 금지, 눌림 시 거래량 감소·지지 방어 후 재유입('두 번째 반응')에서 진입.
4. **업종 vs 테마 중첩 & 주도 섹터 3요소**: 구조·실적 기반 `업종` + 기대·속도 기반 `테마` 중첩 최우선. 주도 섹터 = `(거래대금 상위권 동일 업종 집중) AND (질서 있는 동반 상승 수) AND (명확한 대장주)`.
5. **급등 생애주기 & 동적 대장주 4조건 & 후발주 5조건**: `[뉴스/관심 -> 거래대금 유입 -> 대장주 형성 -> 초기 분출 -> 첫 눌림 검증 -> 재돌파/재확산]`. 대장주 = (1) 거래대금 최우선, (2) 선도 최초 돌파, (3) 눌림 시 거래 감소·지지 방어, (4) 후발주 견인력. 후발주는 **(대장주 생존·거래대금·직접 사업 연관·가까운 손절·짧은 대응)** 5조건 충족 시만 허용, 대장주 이탈 시 잠금.
6. **테마 4단계 전이**:
   - `INITIAL_DIFFUSION`: 대장주 첫 눌림·지지 전환·재돌파 선별.
   - `OVERHEATED_DIFFUSION`: 후발주 무더기 급등/약연관 동반 → 후발주 추격 제한, 대장주 짧은 목표.
   - `FATIGUE_ACCUMULATION`: 대장주 고점 실패·고거래량 정체/윗꼬리·후발주 지속 단축·반응 둔화 → 비중 축소, 대장주 한정.
   - `DECAY`: 거래대금 감소·대장주 지지 이탈·동반성 소멸 → 관심 제외(신규 재료+거래대금 재유입+대장주 돌파+동반성 재형성 시만 초기 복귀).
7. **순환매 전이**: `(Old_Leader_High_Failure AND Old_Laggard_Weakness) AND (New_Sector_Turnover_Surge AND New_Leader_Breakout_Hold AND New_Sector_CoMovement)`. 저유동성 산발 급등(가짜 순환매)·마감 인접 순환매 추격 금지.

---

## 5.6 패턴별 진입 · 돌파 · 눌림 · 박스 · 시초/갭 명세

### 5.6.1 시초 / 갭 8대 검증 & 시초 돌파 5대 실패 (`TECH-23~25`)
- **시초가 관찰 우선**: 장 초반 확인 창 동안 즉시 추격 금지. `(1) 시초가·지지 방어, (2) 얕은 눌림 후 매수 재유입, (3) 거래대금 유지, (4) 대장주·동업종 확산` 충족 시만 공격 허용.
- **갭(`Open - Prev_Close`) 8대 검증**: `원인 명확성`, `갭 크기·선반영`, `전일 캔들·종가 위치`, `지수 배경`, `업종 동반성`, `시초가 지지/회복`, `거래대금·체결 지속`, `손절 거리 기반 손익비`. 대형 갭상승=비중 축소·추격 금지, 갭하락=저점 형성·시초가 회복·거래대금 확인 전 저가 매수 금지.
- **시초 첫 고점 돌파 5대 실패**: ①무거래 돌파 ②거래량 폭발 대비 전진 실패/긴 윗꼬리 ③돌파 직후 재이탈 ④시초가 붕괴 ⑤후발주 늦은 돌파.

### 5.6.2 돌파 / 가짜 돌파 상태 전이 (`TECH-16, TECH-17`)
```text
COMPRESSION (하단 HL 상승 + 상단 저항 약화 + 반복 테스트 + 거래 정리)
   └─► TESTING (상단 접촉 + 체결/호가 충돌 관찰)
         ├─ [하위만 돌파 / 미안착] ─► CANDIDATE_LOWER_ONLY
         ├─ [상대거래량·거래대금 + 체결 가속 + 위호가 실제 소화 + 종가/기준 위 안착] ─► CONFIRMED_HELD
         │      ├─ [첫 눌림: 거래 감소 + 돌파선 R->S 방어 + 재가속] ─► PULLBACK_FLIP_OK
         │      └─ [돌파가 아래 복귀 + 회복 실패 + 체결 급감/매도벽 재보충] ─► FAKEOUT_FAILED
         └─ [윗꼬리 반복 + 종가 밀림 + 대량거래 전진 정체] ─► FAKEOUT_FAILED
FAKEOUT_FAILED ─► [즉시 재진입 금지 LOCK] ─► (새 압축·저점 유지·거래대금 재유입 시) COMPRESSION
```
- **가짜 돌파 4대 조기 경보**: ①저항 부근 거래량 동반 윗꼬리 반복 ②돌파 직후 체결 급감 ③매도벽 소화 실패·동일/상위 호가 재보충 ④고거래량 발생 후 돌파가 위 유지 실패.

### 5.6.3 건강한 눌림 5게이트 vs 위험 눌림·분배 & 패턴별 기준선 (`TECH-18~20`)
- **건강한 눌림 5게이트**: (1) 거래량 감소, (2) 조정 깊이/기간 비악화·음봉 축소·하락 속도 둔화, (3) 돌파가/시초가/핵심 기준선 유지, (4) 직전 눌림 저점 방어, (5) 재상승 시 매수 체결 회복·작은 저항 돌파.
- **위험 눌림/분배·말기 복합 경고**: (a) 하락 거래량 실림, (b) 저거래량 약한 반등·LH, (c) 지지 이탈 후 저항 전환·5/20MA 저항 반전, (d) 대량 체결에도 가격 정체(흡수)·반복 윗꼬리, (e) 고점 갱신 폭 축소+저점 하락, (f) 대장주 둔화 속 후발주만 급등·타 테마 자금 이동.

| 패턴 유형 | 적정 조정 형태 | 핵심 기준선 | 진입 트리거 |
| --- | --- | --- | --- |
| 대장주형 | 얕은 가격 조정 | `5MA` / 직전 고점 부근 | 거래 감소 후 재체결 가속 |
| 박스 돌파형 | 상단 되돌림 | `BOX_TOP` (`S/R Flip`) | 상단 지지 확인·재상승 |
| 시초 강세형 | 첫 짧은 눌림 | `OPEN` / 첫 눌림 저점 | 저점 방어·체결 재점화 |
| 추세형 | 일반 가격 조정 | `20MA` / 추세 저점 | 하락 속도 둔화·작은 저항 회복 |
| 시간 조정형 | 고점 좁은 박스 | `5/20MA` 수렴 + `BOX_TOP` | 저거래량 압축 후 상단 재돌파 |

### 5.6.4 박스권 · 반등 vs 돌파 · 전형 패턴 · 5대 진입 유형 & 6단 최종 게이트 (`TECH-14, 15, 21, 22, 35, 36`)
- **돌파 vs 반등 & `LH/LL` 금지**: 하락 후 반등 거래량은 돌파 대비 낮은 기대값·보수 목표·빠른 청산. `LH/LL` 하락 추세 중 매수·역매매·물타기 전면 금지.
- **박스권 단일 모드 & `FALSE_BREAK_REVERSAL`**: `BOX_RESTING`(압축 대기) vs `BOX_NOISY`(배제). **`MID_ZONE` 진입 금지**. `INTERNAL_MEAN_REVERSION` vs `EXTERNAL_BREAKOUT` 사전 단일 선택(보유 중 전환 금지). 탈출 후 다중 봉·거래량·체결 복귀 확인 시 기존 추종 손절 후 반대 방향 `FALSE_BREAK_REVERSAL` 별도 셋업 전환.
- **추세↔박스 전환 초기**: `TRANSITION_OBSERVE` 저비중 관찰 후 유지 확인 시만 본 진입.
- **전형 패턴**: 이중바닥/천정(목선 유지+2차 시험 질), 삼각수렴(방향 중립·말단 돌파 유지), 깃발형(강한 선행 추세+얕고 조용한 눌림), 라운딩 바닥(하락 둔화·점진 수요 회복). 상위 생애주기 문맥과 충돌 시 생애주기 우선.
- **5대 진입 유형 & 늦은 추격 차단**: `BREAKOUT`, `PULLBACK`, `REBREAKOUT`, `SUPPORT_CONFIRM`, `FAILED_REVERSAL` 각자 고유 확인 요건 적용. `dist > late_chase_max_distance` 또는 `RR_1 < min_rr_ratio`는 지연 추격으로 차단.
- **6단 최종 실행 게이트 (`TECH-36`, `chunk_026:core_takeaways` 부분 절단 요약)**: ①자리(저항 직전·박스 중앙·추격 배제) ②구조적 손절·손익비·비중 연동 ③체결 ④호가(매도벽 소화+출구 유동성) ⑤장세·시간대 배경 ⑥'왜 지금인가' 최종 질문.

---

## 5.7 호가 / 체결 미시구조 3화면 삼각 통합 매트릭스 (`TECH-03, TECH-29~31`)

> **이식 경계**: 초단위 잔량 변동 대응·호가창 트리거는 단타 실행 레이어 전용. 스윙에는 '힘(체결/거래) 투입 대비 가격 반응 효율' 관점과 출구 유동성 개념만 제한 이식한다. 단일 스냅샷 벽 판정 및 체결강도·단발 큰 체결 단독 신호는 금지한다.

| 차트 위치 | 호가 변화(시간열) | 체결·가격 결과 | 판정 상태 | 허용 행동 |
| --- | --- | --- | --- | --- |
| 돌파선/전고점 | 위호가 반복 소화·매수호가 상향·돌파 후 아래호가 받침 | 연속 매수 체결↑ + 기준 위 전진·유지 | `GENUINE_BREAKOUT` / `MICRO_VALID_EXPANSION` | 확인 진입 후보 / 잔여 보유 유지 |
| 돌파선/전고점 | 매도벽 지속 보충·재등장 | 대량 체결에도 가격 정체·반복 윗꼬리 | `ABSORBED_TRAP` / `MICRO_CHURN_DISTRIBUTION` | 추격 차단, 가짜 돌파 경보, 분할 익절/청산 강화 |
| 돌파선/전고점 | 가격 접근 전 매도벽 소멸(취소 의심) | 후속 체결 없이 얇은 공백 점프 | `UNVERIFIED_GAP_JUMP` | 추격 보류, 후속 거래대금·안착 대기 |
| 지지선/눌림 저점 | 매도 받아내며 아래호가 방어/보충 | 매도 둔화 → 매수 체결 재개·반등 | `VALID_SUPPORT_TURN` | 눌림/지지 확인 후보 |
| 지지선/눌림 저점 | 위호가 얇아짐, 지지 유지 | 체결 속도↓ (건강한 숨고르기) | `MICRO_HEALTHY_PAUSE` | 붕괴 오판 금지, 재체결·작은 저항 회복 대기 |
| 지지선/기준선 이탈 | 아래호가 빠른 후퇴·붕괴·위호가 적체 | 매도 체결 가속 + 하방 공백 급락 / 낮은 고점 | `BREAKDOWN_CASCADE` / `MICRO_BREAKDOWN_STOP` | 신규 금지 / 즉시 손절(지연·물타기·TF 상향 금지) |
| 저유동성 / 공백 구간 | 호가 얇음, 다호가 점프 | 체결 공백(단절) | `MICRO_ILLIQUID_DEFECT` | 유니버스 원천 배제 / 비중 축소 |
| 박스 중앙 / 공중 부양 | 호가 양호해 보임 | 체결 활발하나 구조 기준 없음 | `NOISE_NO_EDGE` | `NO_TRADE_HOLD` |
| 3화면 중 1개 이상 상충 | 혼조 | 혼조 | `TRIANGLE_MISMATCH_WAIT` | 기본 보류(해소 조건 기록) |

---

## 5.8 스타일 격리 · 장전 5축/3군 · 시간대 운용 · 청산/비중/중단/복기

### 5.8.1 스타일 격리 & 당일/오버나잇 원장 분리 (`TECH-32`)
- `SCALP`(즉시 무효화·빠른 회수), `DAY`(가격+당일 시간 손절), `SWING`(일/주봉 훼손+1차 회수 후 추세 관리), `LONG_TERM`(보유 전제 훼손 `THESIS_INVALIDATION` 손절 + 저비중).
- `INTRADAY_ONLY` 포지션은 장 마감 전 강제 청산. `SWING_OVERNIGHT`는 별도 전략 태그·야간 갭 허용 비중·익일 시초 손절·별도 원장 등록 시에만 허용.

### 5.8.2 장전 5축 & 3군 동적 관심종목 (`TECH-33`)
- **장전 5축**: (1) 해외시장 연동 업종, (2) 국내 뉴스 실체, (3) 지수 선물 괴리, (4) 환율/금리 속도, (5) 주목 테마.
- **4대 후보군 → 3군 압축**: 뉴스·갭·전일강세·업종대장 → `TIER1_READY`(즉시 실행), `TIER2_CONDITIONAL`(명시 승격 조건부), `OBSERVE_ONLY`(시장 확인용, 매매 금지). 폐쇄 목록 금지(수급 변화 시 동적 승격·강등, 시나리오 부재 종목 즉시 제거).

### 5.8.3 시간대별 강도 차등 & 오후 재개 3게이트 (`TECH-34`)

| 시간 구간 | 핵심 점검 / 규칙 | 허용 강도 |
| --- | --- | --- |
| `PRE_OPEN` | 5축 점검 + 3군 압축 + 금지 조건 + 컨디션 3단계 | 계획 확정(임의 확정 금지) |
| `OPEN_1M/3M/5M` (`OPEN_CONFIRM`) | 1m 과열 필터·3~5m 지속성, 시초가 기준선 고정, 갭 8대 검증 | 추격 금지, 관찰 우선 |
| `MORNING_PRIME` | 4단계 위계 + MTF 정렬 + 돌파/눌림/S/R Flip/체결 3중 검증 | 정상(레짐·등급 연동) |
| `LUNCH_LULL` | 장중 정상 거래 둔화 감안(약세 오판 방지) | 기본 휴식(대장주 얕은 눌림 소액 테스트만) |
| `AFTERNOON_REEVAL` | 오전 강세 기억 초기화; 지지 유지+체결 재활성+고점 재돌파+업종 유지 | 재시세 종목 한정(약한 반등·LH=소멸) |
| `CLOSING_VOLATILE` | 기존 포지션 정리 우선, 얇은 호가 급변동 차단 | 신규 엄격 제한 |
| 종가 질 선별 | 고점 부근 마감 + 시가 위 유지 + 거래대금 지속 + 테마 대장주 | 익일 스윙 후보 편입 게이트 |
| `POST_CLOSE` | 정상/위반 이중 분류, 6범주+6원인 역추적, 장세 태그 저장 | 동일 실수 2회+ 시 1일 1건 수정 |
| `UNAVAILABLE_WORKER` | 직장인 업무·회의 등 실시간 대응 불가 구간 | 신규 진입 전면 금지 |

- **오전 손실 후 오후 재개 3게이트**: (1) 오전 손실이 `NORMAL_LOSS`인가, (2) 시장·대장주가 회복하는가, (3) 운용자가 복구 욕구 없이 중립인가 → 전부 TRUE일 때만 축소 비중 재개.
- **오전 수익 후**: 방어 전환 + `PROFIT_GIVEBACK_CAP`(수익 후 자동 비중 확대 금지).

### 5.8.4 진입·청산·비중·중단·복기 실행 규칙 (`TECH-37~46`)
- **사전 단일 문장 계획**: `왜 지금인가` + `어디서 틀렸는가(불변 stop_price/stop_structure_ref/stop_timeframe)` + `어디서 줄이는가(target_zones/잔여 기준)` + `충동 여부`.
- **손절 우선순위**: (1) `STRUCT_STOP`(진입 근거 대칭 기준선 이탈+회복 실패) → (2) `REGIME_SHIFT_STOP`(시장/대장주 붕괴) → (3) `FLOW_WEAK_STOP`(체결 약화·매도벽 재보충·아래호가 공백) → (4) `TIME_STOP`(기대 반응 부재). 손절선 사후 하향·타임프레임 상향 금지.
- **익절**: `FULL_EXIT`(스캘핑/짧은 박스/약한 장/후발/얇은 호가) vs `PARTIAL_SCALE`(강한 대장주/돌파 확장/단계적 저항: 1차 확정 + 잔여 상향 트레일링 `돌파가/직전 눌림저점/20MA`). **핵심 손절 붕괴 시 분할 잔여 유지 금지.**
- **종료·재진입 분리 & 쿨다운**: 청산 시 `trade_id` → `CLOSED` 동결, 1문장 손실 사유 기록 + `cooldown` + 신규 구조 체크리스트 전원 재통과 후 신규 `trade_id`로만 재진입.
- **비중**: `GRADE_A`(정상)/`GRADE_B_REDUCED`(축소)/`PROBE_TEST`(소량 시험→확인 개선 시만 추가)/`BLOCKED`. 고변동성·시초·첫 진입·약한 장·점심/마감·손실 후 축소.
- **복기 & 점진 수정**: 보류(`NO_TRADE`) 정상 출력화. 손익보다 원칙 준수 우선 채점(`NORMAL_LOSS`/`VIOLATION_LOSS`), 6범주(`TECHNICAL/REGIME/EXECUTION/PSYCHOLOGY/SIZING/STATE`) × 가격 6원인(`location/turnover/tape_dir/book_react/session/sector`) 역추적 + 당일 장세 태그 필수 FK. **동일 실수 2회+ 반복 시에만 장후 1일 1건 점진 수정.**

---

## 5.9 4계층 권한 배분 (Authority Matrix)

| 계층 | 담당 역할 | 대상 규칙 / 결정 | 금지 사항 |
| --- | --- | --- | --- |
| **`rule_engine`** | 결정론적 Hard Gate, 상태 전이, 스키마·수식·중단장치·원장 잠금 | 4단계 위계/Tradability/유동성/변동성(`TECH-01~04`), MTF(`TECH-05~07`), 구조/거래량/PDH·PDL/이평(`TECH-09,10,12,13`), 박스/돌파/눌림/분배(`TECH-14~18,20,22`), 시초/갭/대장주/레짐(`TECH-23~25,27,28`), 호가/체결/3화면(`TECH-29~31`), 스타일/시간대/5진입/6게이트/계획/3차원청산/분리/비중/중단(`TECH-32,34~42`), Permission/1R/스윙 상태머신(`TECH-46,47`) | 미확정 수치 임의 하드코딩 금지; 브로커 주문 자동 실행 금지 |
| **`quant_backtest`** | 표본 통계·기대값·파라미터 보정·패턴 기준선 검증·귀인 분석 | 가격/시간 조정 기준선(`TECH-19`), 전략×장세×시간대 EV/보유시간/슬리피지 감사(`TECH-44`), 손실 이중 분류·6범주/6원인 귀인(`TECH-45`), `unfixed_parameters` 전 항목 OOS/워크포워드/미래 봉 가림 교정 | 단일 대박·기준 위반 수익·가짜 승률로 비중 확대 승인 금지 |
| **`llm_judgment`** | 정성 맥락 통합·재료 분류·문장 근거·복기 편향 분리 | 차트 판독 순서/OHLC 4문맥(`TECH-08`), 반응대/생애주기/전형 패턴(`TECH-11,21`), 재료 유형 분류(`TECH-26`), 장전 5축/3군 초안(`TECH-33`), 보류 사유 및 공식 근거 vs 실제 동기 분리 보조(`TECH-45`) | `rule_engine` Hard Gate 실패를 서사로 우회/상쇄 금지; 뉴스만으로 진입 승인 금지 |
| **`cio_override`** | 운용자 상태 선언, 모니터링 창 선언, 최종 연구 승인·정책 개정 | 장전/장중 컨디션 등급 및 직장인 대응 불가 차단(`TECH-43`), 공격/선별/방어 승인, 정본(`docs/02`) 개정 | 장중 한도 상향·규칙 완화·물타기·타임프레임 상향 금지; 연구 승인을 실주문 승인으로 혼동 금지 |

---

## 5.10 검증 스위트 (Verification Test Cases)

미래 수익성 보장이 아닌 **규칙·판단·상태전이 일관성 검증** 테스트다.

1. **4단계 순차 위계 & 비보상:** 시장 배경(Gate1) FAIL 상태에서 체결·호가(Gate4) 강세 및 보조 점수 총합이 높아도 `NO_TRADE_HOLD`.
2. **Tradability 분리:** 거래량 급증 종목이라도 얇은 호가 또는 저항 직전이면 `NON_TRADABLE_NOISE`.
3. **MTF 역할 필수 & 프레임 최소화:** `higher_tf/middle_tf/lower_tf` 공란 시 `INVALID_MTF_CONFIG`; 고유 역할 없는 보조 프레임 추가 거부.
4. **MTF 정렬/충돌 5종:** (a) 상위 상승·하위 하락+중간 지지 유지→`ADJUSTMENT_CHECK`, (b) 박스 내부 하위 돌파→`CANDIDATE_LOWER_ONLY`, (c) 저항 직전 하위 급등→`RESISTANCE_CAP_HOLD`, (d) 하락 중 하위 반등→`SHORT_TERM_BOUNCE_ONLY`, (e) 눌림 심화+중간 붕괴+반등 질 저하→`REASSESS_REQUIRED`.
5. **단일 캔들·사선·보조지표 차단:** 4중 문맥 미충족 캔들, 사선 터치, RSI/MACD 단독 진입 또는 손절 유예 시도 거부.
6. **PDH/PDL·시초가 전환:** `Open > PDH`일 때 PDH 지지 전환 대기, 시초가 이탈 후 저항 전환 시 재진입 잠금.
7. **갭 8대 검증:** 대형 갭상승 시 추격 차단+비중 축소; 갭하락 중 저점 미형성·시초가 미회복 저가 매수 차단.
8. **박스권 단일 모드·중앙·역방향 전이:** `MID_ZONE` 및 `BOX_NOISY` 차단; `INTERNAL_MEAN_REVERSION` 보유 중 `EXTERNAL_BREAKOUT` 전환 거부; 다중 봉 탈출 실패 확인 시에만 `FALSE_BREAK_REVERSAL` 전이(단일 봉 거부).
9. **가짜 돌파 & 거래량 소모(Churn):** 대량 체결+가격 정체+반복 윗꼬리+매도벽 재보충→`ABSORBED_TRAP`/`FAKE_BREAKOUT_ALERT`; `FAKEOUT_FAILED` 직후 동일 경계 즉시 재진입 잠금.
10. **건강한 눌림 vs LH/LL 금지:** 선행 거래량 없는 조정 또는 `LH/LL` 진행 중 매수·물타기 거부.
11. **지수 착시·선물 3요소·후발주 차단:** 체감 약세 시 공격 모드 승격 차단; 선물 단독 흔들림 과민 청산 방지 및 3요소 동시 이탈 시 돌파 차단; 대장주 붕괴 시 후발주 잠금.
12. **호가 허수·유동성·3화면 상충:** 단일 스냅샷 벽 기반 진입 차단; `THIN_BOOK` 슬리피지 반영 후 `Qty_final` 축소/거부; 차트·호가·체결 불일치→`TRIANGLE_MISMATCH_WAIT`.
13. **사전 계획·RR·6단 게이트:** `thesis_one_liner`, `stop_price`, `stop_structure_ref`, `stop_timeframe`, `target_zones` 누락 또는 `RR_1 < min_rr_ratio` 시 `REJECT`.
14. **Style Drift & 비계획 오버나잇 차단:** 보유 중 `strategy_timeframe_tag` 상향, `stop_price` 하향, `INTRADAY_ONLY` 포지션의 마감 미청산 오버나잇 전환 거부.
15. **물타기·재진입 분리·쿨다운:** 손실 중 평단 인하 추가 차단; `CLOSED` 직후 쿨다운·1문장 사유·신규 근거 누락 재진입 차단.
16. **다축 중단장치 & 장중 규칙 잠금:** OR 조건 중 1건 도달 시 `LOCKOUT`; 장중 한도 상향·파라미터 수정 API 호출 거부.
17. **직장인 대응 불가 창 & 컨디션:** `UNAVAILABLE_WORKER` 또는 `OBSERVE_ONLY` 상태에서 신규 진입 요청 거부.
18. **복기 무결성·이중 분류·1일 1건 수정:** `loss_type`, `root_cause_6`, `price_trace_6`, `regime_snapshot_id`, 공식 vs 실제 동기, MTF 일관성, 3점 기록 누락 시 전략 수정 입력 거부; 동일 실수 1회만 발생한 규칙 개정 반려.
19. **실체결 1R 및 계획 원본 감사:** 슬리피지 미반영 R 산출 또는 계획 원본 해시 불일치 시 평가 반려.
20. **브로커 경계:** 어떤 상태 출력(`ENTRY_READY_RESEARCH_ONLY` 등)도 외부 주문 호출을 발생시키지 않음을 정적/통합 검증.

---

## 5.11 반례 · KRX 실데이터 경계 · 후속 보강 로드맵

- **반례 요약:** 정렬된 MTF·유효 돌파·우호적 호가도 미래 수익을 보장하지 않는다(확률적 기대값 게임). 급변 뉴스·호가 공백·거시 충격 시 계획 손절가를 초과하는 갭 슬리피지가 발생할 수 있다.
- **KRX 미시구조 실데이터 경계 `[구현 해석]`:** KRX 10호가 스냅샷·체결 틱·동시호가(단일가)·VI(변동성완화장치)·상/하한가·가격제한폭·Tick Size(호가단위) 경계 조건은 본 원문 배치에 상세 명세되지 않아 인프라 정본(`docs/03`) 및 데이터 어댑터 명세와 별도 정합 검증이 필요하다.
- **미확정 파라미터:** 총 24개 항목(`unfixed_parameters` 참조)을 `quant_backtest` OOS/워크포워드 교정 전까지 코드에서 `None/UNFIXED`로 유지한다.
- **결측 원문 보강 로드맵:** (a) `33매매기법` 1차 원문, (b) KRX 투자자별·프로그램 `수급` 1차 원문, (c) Shard 3(`cat=41`, 스캘핑 42건) 미독분, (d) `chunk_026` 절삭(`708,443 bytes`) 및 6단 게이트 개별 12자리 ID, (e) 본 병합 입력 PART 2 하단 절삭(`15,318 bytes`)의 `unfixed_parameters` 원문, (f) `full7:141-180`·`full2.notes` 정확한 12자리 ID 매핑.

---

# 6. 직장인 스윙 6교시 코어 · 하루/주간 루틴 · 후보 압축 (Core Swing Pipeline)

> **정본·해석·결측 경계 고지 (Fact / Completeness Boundary)**
> - 본 명세서는 PART 1(6개 12자리 원문 ID: `224421074364` 스윙 실전운용 통합 안내서, `224421058604` 2교시, `224421061952` 3교시, `224421064472` 4교시, `224421066679` 5교시, `224421071521` 6교시)과 PART 2(1차 요약 메모 `book0~book5`, `book7`, `full0_notes`, `full5`, 완독 인덱스 shard 0·5, Phase 1 `chunk_009~012`, 총 103개 고유 추가 ID -> 합계 **109개 고유 12자리 ID**)를 모순 없이 단일 챕터로 병합한 정본 기술 명세다.
> - **원문 및 입력 절단(Truncation) 결측**:
>   - PART 1: `1교시` 단독 원문, `2교시` §9 이후(`<truncated 250664 bytes>`).
>   - PART 2 원문: `chunk_009`(52편 중 42편 관측), `chunk_010`(27편 중 16편, `224327953339` 후반), `chunk_011`(27편 중 17편, `224328757191` 후반), `chunk_012`(일부 가시, `<truncated 339123 bytes>`).
>   - 병합 입력 PART 2 JSON 말미: `unfixed_parameters` 8번째 항목 도중 `<truncated 4306 bytes>`.
>   - 결측 구간은 추정·창작하지 않으며 모든 미확정 임계값·예시는 `unfixed_parameters`로 격리한다.
> - **표기 규약**: `[원문]` = 1차 출처 직접 근거(`is_implementation_interpretation: false`) / `[구현 해석]` = Python·JSON 엔지니어링 계약(`true`) / `[미확정]` = 임의 기본값 하드코딩 금지. `book*`/`full*` 메모 전용 규칙은 `source_ids: []` 및 `category_tags` 출처 태그로 식별한다.
> - **안전 경계**: 본 파이프라인은 조사·검증·계획·복기 반자동 보조 체계다. 연구용 `reviewed`/`approved` 및 CIO 기록은 **주문 승인이 아니며**, 브로커 연결 및 실/모의 주문 실행 경로는 존재하지 않는다.

---

## 6.1 핵심 설계 공리 & 폐루프 FSM 아키텍처

핵심 공리 6종 `[원문: 224421074364, 224417629514, 224417705764, 224326934289, 224417832463]`:
1. **시간 제약이 전략의 전제다**: "잠깐 볼 수 있는 시간"과 "차분히 판단 가능한 시간"을 분리한다. 보수적 판단 시간 밖의 전략은 영구 제외한다.
2. **허가 우선 · 경계 분리 · 예측 축소**: 기법을 늘리는 것이 아니라 감당 불가한 기회·종목·행동을 먼저 제외한다. 앞 단계 고평가가 다음 단계를 자동 허가하지 않는다.
3. **위험 수치화 · 증거 갱신**: 평가손익·감정이 아니라 `Decimal` 기반 무효화·1R·현재 위험·이벤트 갭 손실로 판단한다.
4. **Top-Down 강제 순서**: `Market → Sector/Theme → Symbol → Core Hypothesis → Price Structure → Execution`.
5. **결과와 과정의 분리**: 수익=좋은 매매 등치를 금지하고 전 거래를 `WIN/LOSS × PASS/FAIL` 4분면으로 분리한다.
6. **단일 폐루프 · 반자동 경계**: 전일 단일 수정(`daily_single_fix`)과 전일 강세 섹터 계승 검증으로 익일 장전과 닫힌다. 자동화는 규칙·온오프 기준·포워드 검증 완료 전 투입 금지다.

```mermaid
flowchart TD
    S0["S0_INIT_SCHEDULE: 시간표·상황모드(4종)·루틴깊이(5/15/30분)·전일 single_fix"] -->|"MIN_5 이상 & FATIGUED 아님"| S1["S1_MARKET_REGIME (1교시): 6축·6장세·A~D·4실행모드·3시나리오"]
    S1 -->|"주간 시장 허가표 (D등급 아님)"| S2["S2_SECTOR_FILTER_TIER (2교시): 계승4기준·뉴스3분류·강제제외5·재무REJECT·2계층Tier·7축R:R"]
    S2 -->|"EXEC_POOL 최우선 후보"| S3["S3_ENTRY_DESIGN_GATE (3교시): 4곱셈+3/5문항·무효화·4구간·3층손절·lot수량·3분할·30초점검"]
    S3 -->|"스윙 진입 계획서 + stop_mode 불변"| S4["S4_INTRADAY_HOLD_GUARD (4교시): 최소점검·텔레메트리·스로틀·현재/갭위험·5층점검·보호상향"]
    S4 -->|"보유운영표 / 무효화·목표·이벤트 도달"| S5["S5_EXIT_CLOSE_HYGIENE (5교시): 6이유코드·잔여단일역할·갭허용수량·5순위·미체결0·재진입락"]
    S5 -->|"전량 종료 선언문 + 원형 로그"| S6["S6_POST_CLOSE_AUDIT_AND_FIX (6교시): 시장선행→결과가림3단계→30점→오류5원인→단일수정3요소"]
    S6 -.->|"주말"| S6W["S6W_WEEKLY_REVIEW: 4축복기·한페이지운영표·패턴사전·5문·단일변수·20거래일검증"]
    S6 -->|"prev_single_fix + carry_over_sectors"| S0
    S6W -->|"버전 승격/원복·매뉴얼·시스템카드"| S0
    SD["S_STAND_DOWN (당일 공격 종료): 컨디션붕괴·방향부재·연속손실·연속위반"]
    HT["S_HALT (실전 중단): 생존위반 7종 >= 1 또는 30점 <= 17 (CIO 재승인 잠금)"]
    S0 & S1 & S2 & S3 & S4 & S5 & S6 -->|"4대 휴장 트리거"| SD
    S1 & S2 & S3 & S4 & S5 & S6 -->|"생존위반 1건 이상 (총점 무관)"| HT
```

| 노드 | 교시 | 핵심 산출물 | `fail-closed` 통과 조건 / 폴백 | 주요 규칙 |
|---|---|---|---|---|
| `S0_INIT` | 공통 | `DailyStateHeader` | 상황 모드(`AVAILABLE|NO_INTRADAY|FATIGUED|DAY_OFF`) + `MIN_5` 완수 / `SCHEDULE_STRATEGY_MISMATCH`·`S_STAND_DOWN` | `SCR-01~06` |
| `S1_REGIME` | 1교시 | `주간 시장 허가표` | `regime`·`market_grade`·`exec_mode`·신규/보유 분리·3시나리오 확정 / `PERMISSION_INCOMPLETE`·`S_STAND_DOWN` | `SCR-07~11` |
| `S2_SECTOR` | 2교시 | `스윙 후보 압축표` | 계승 4기준·뉴스 지속성·강제 제외 5·재무 `CLEAR`·2계층 Tier 상한·7축 R:R / `FINANCIAL_RED_FLAG`·`LAGGARD_AS_EXECUTION`·`TIER_CAP_EXCEEDED` | `SCR-12~22` |
| `S3_ENTRY` | 3교시 | `스윙 진입 계획서` | 4곱셈=1·5문항 ALL YES·무효화 선행·`stop_mode` 고정·3중 수량 상한·4분면/3시나리오·30초 6점검 / `ENTRY_GATE_BLOCKED`·`SCENARIO_INCOMPLETE` | `SCR-23~32` |
| `S4_HOLD` | 4교시 | `스윙 보유 운영표` | 점검 순서 고정·실시간 텔레메트리·스로틀/휴장 미발동·최초/현재/갭 위험·보호 단조 상향·시간 연장≤1 / `CIRCUIT_BREAKER_LOCKED`·`STOP_EXECUTION_DELAYED` | `SCR-33~41` |
| `S5_EXIT` | 5교시 | `스윙 청산 계획서` | 6이유 코드≥1·잔여 단일 역할(`OBSERVE` 금지)·갭 허용수량·5순위·미체결/신용=0·당일 재진입 락 / `EVENT_EXPOSURE_BREACH`·`OPEN_ORDERS_REMAIN` | `SCR-42~45` |
| `S6_AUDIT` | 6교시 | `종합 복기서` | 시장 선행 검증→결과 마스킹 3단계→30점 잠금→2×2→기회 대비 비율→단일 수정 3요소 / `POST_CLOSE_ORDER_VIOLATION`·`MULTI_FIX_OVERLOAD`·`S_HALT` | `SCR-46~50` |
| `S6W_WEEK` | 6교시 | `한 페이지 운영표`·`버전` | 주말 4축 복기·패턴 사전·수정 금지 기간·5문·단일 변수·20일 지표·9모듈 카드 / `PREMATURE_RULE_CHURN`·`PRODUCTION_LOCKED` | `SCR-51~53` |

---

## 6.2 4계층 권한 배분 & 전면/후면 2단 구조

| 계층 | 담당 책임 (모든 교시 통합) | 금지 사항 (`fail-closed`) |
|---|---|---|
| `rule_engine` | Top-Down 강제, D등급 차단, 신규/보유·노출/위험 분리, 강제 제외 5·재무 `REJECT_GATE`, 2계층 Tier 상한, 4곱셈+5문항 게이트, 무효화 선행, `Decimal` lot 3중 수량, 프레임 위계(주>일>분), 시간창 잠금, 스로틀·2단 회로차단기(`STAND_DOWN`/`HALT`), 보호가격 단조 비감소, 추가 6항목, 시간 연장≤1, 6이유·잔여 단일 역할·갭 허용수량·5순위·미체결 0·당일 재진입 락, 결과 마스킹·결측=`확인 불가`(0점)·30점 합산·단일 변수 diff, 이중 창 잠금(`READ_ONLY_INTRADAY`), append-only 해시 | 미확정 임계값 하드코딩, `cio_override` 없는 `STAND_DOWN`/`HALT` 해제, 브로커 자동 주문 실행 |
| `quant_backtest` | 6축 등급 경계·위험 계수·기본 위험%·쿨다운/시각창·저거래대금/연속성 컷오프·재무 비율 임계치·유동성/슬리피지·손절폭/최소 R:R·분할 비율·목표 R 앵커·시간 손절·갭 꼬리 분포·추적 방식 보정, 일/주/월 패턴 사전 통계, 20거래일 KPI·단일 변수 포워드 검증·수정 금지 기간 관리 | 단일 거래/단기 손익으로 규칙 조기 변경, 실행 위반 무시한 순수 백테스트 수익률 과신 |
| `llm_judgment` | 시장 6축 요약·3시나리오 초안, 섹터 계승 4기준·뉴스 지속성 3분류·테마 강도/거래대금 분리·업종 6축/대장 6기준·역할 4분류/원인 5분류, 실적 기대 괴리 5단계, 5확인 신호 문맥 판독(주관 표현 제거), 보유 5층 변화 요약·선언문 초안, 목표 접근 정성 판독, 장후 3계층 시장 선행 검증, 3단계 복기(사실/판단/행동/결과·4분면·감정 시계열·원인 5분류)·기회 대비 진입 비율/감쇠·반사실 스트레스 질문 | `rule_engine` 게이트 우회 승인, 미관측 원문/누락 데이터 추정, 사후 진입유형 미화 |
| `cio_override` | 보수적 가용 시간표·4상황 모드·루틴 깊이(5/15/30분) 선언, 전면/후면 UI 압축, 주간 장세·A~D·4운영 강도·개인 상태 계수 확정, 최우선 후보·역할 이견(`독립재료` vs `대체주`) 해소, 4분면 시나리오 승인, 이벤트 잔여 통과 서명, 장후 `daily_single_fix` 1개 승인, 주간 한 페이지 운영표 확정, 승급/제한/재훈련/중단 판정·버전 승격/원복·비상 휴장 예외 서명 | 무효화 누락 진입 강행, 복수 `daily_single_fix` 등록, 근거 없는 `STAND_DOWN`/`HALT` 무시 |

> **전면/후면 2단 UI 원칙 `[SCR-06, SCR-53]`**: `전면(Front-office)` = 시장 방향·대장·거래대금·전일 `daily_single_fix`·핵심 3~5문장·1줄 시나리오·금지행동·한 장 시스템 카드·30초 6항목 점검. `후면(Back-office)` = 속보·주변주·6묶음 원장·정밀 워크시트·30점(6×5) 평가·9모듈 매뉴얼.

---

## 6.3 교시별 상세 기술 명세 (`S0` ~ `S6W`)

### 6.3.1 [S0] 시간표 선행 제약 · 상황 모드 · 환경 고정 (`SCR-02~06`)
- **4상황 모드**: `AVAILABLE`(정규) | `NO_INTRADAY`(장중 불가 -> 단순 규칙·유지 가능 수량만) | `FATIGUED`(신규 중단·관찰/기록만) | `DAY_OFF`(즉흥 매매 금지·후보 정비/준비).
- **루틴 깊이 3단 (하한 `MIN_5` 생략 금지)**: `MIN_5`(시장 강도·테마/대장·소수 종목·무효화·금지행동 1·주의문장 1) / `STD_15`(+관찰·진입·손절·수정문장) / `EXT_30`(+전일 계승·1/2순위 시나리오·시간대·재진입·제한·주간 복기 연결). `MIN_5` 미완 또는 수면 붕괴 시 `S_STAND_DOWN`.

### 6.3.2 [S1 / 1교시] 시장 허가 및 운영 강도 (`SCR-07~11`)
- **입력**: 시장 6축(지수 구조, 상승/하락 확산, 거래대금·수급, 주도 업종, 대장주 방어력, 변동성·이벤트) + 글로벌 변수·환율·선물 + 개인 상태 + 기존 보유 위험.
- **3단 단방향 매핑**:
  - `regime`: `STRONG_RISK_ON | LIMITED_RISK_ON | SECTOR_ROTATION | INDIVIDUAL_STOCK | WAIT_AND_SEE | RISK_OFF`
  - `market_grade`: `A | B | C | D` (강제 하향 반영; `market_risk_factor ∈ [0, 1]`, 예시 B=0.7 `[미확정]`)
  - `exec_mode`: `AGGRESSIVE | SELECTIVE | DEFENSIVE | STAND_DOWN` (`D -> STAND_DOWN` 불변)
- **필수 분리**: `new_entry_permission != existing_hold_permission`, `account_exposure_cap != total_planned_risk_cap`.
- **저거래대금 방어 모드**: 돌파 실패 반복·거래대금 부족 감지 시 `DEFENSIVE` 전환(대장 외 배제·첫 돌파 금지·재유입 없는 눌림/재돌파 금지·진입 축소·손절 타이트화·점심 이후 금지).
- **출력**: `주간 시장 허가표`(허용/금지 업종, 허용 셋업, 노출·위험 한도, 강세/기본/약세 3시나리오, 전환 조건, 한 문장 행동 규칙).

### 6.3.3 [S2 / 2교시] 섹터 계승 · 재료 · 강제 제외 · 재무 필터 · 후보 압축 (`SCR-12~22`)
- **전일 강세 섹터 계승 4기준**: (1) 재료 지속성, (2) 시장 관심 전환 수준 거래대금, (3) 대장주 종가 강세 마감, (4) 후속 종목 동반·종가 유지.
- **뉴스 지속성 3분류**: `OPENING_ONLY` | `INTRADAY_ONLY` | `CONTINUITY_CANDIDATE` (직/간접 업종 선매핑 + 거래대금 가능성 분리). 테마는 **1·2순위 압축 + `DROP_THEME` 명시**.
- **업종 6축 / 대장주 6기준**: 업종(재료 지속성·거래대금·대장주·확산·조정의 질·시간 지속), 대장(재료 대표성·거래대금 집중·가격 선도·방어력·확산력·복원력). *하루 등락률만으로 교체 확정 금지*.
- **직교 역할/원인 분류**:
  - `candidate_role`: `LEADER | SECONDARY | LAGGARD | ALTERNATIVE` + `is_independent_catalyst: bool`
  - `move_origin_class`: `LEADER | LEADER_LINKED | LAGGARD_REACTION | SHORT_TERM_DISTORTION | OTHER` (`SHORT_TERM_DISTORTION` 및 대장 미확인 `LAGGARD_REACTION`은 `EXEC_POOL` 차단).
- **강제 제외 5항목 (점수 선행, `rule_engine`)**: `BANNED_SECTOR` · `ILLIQUID` · `UNCLEAR_OR_WIDE_STOP` · `NO_ROOM_OR_EVENT_RISK` · `WEAK_LAGGARD`.
- **재무·현금흐름 질 사전 제외 (`REJECT_GATE`, `[구현 해석: SCR-18]`)**: 동종 피어 3~5년 비율(마진·ROE·ROA·회전율), 부채/이자보상/만기, OCF vs 영업이익 괴리, 투자/재무 현금흐름 질, 주석 위험(매출인식·우발채무·특수관계자·충당금/손상·개발비 자산화).
- **실적 반응 3변수**: `Price_Reaction = f(Reported - Consensus, Guidance_and_Industry_Tone_Delta, Pre_Positioning_Unwind)` + 5단계 재평가.
- **5문 순서 게이트 & 2계층 정규화 풀 `[구현 해석: SCR-21]`**: `시장 문 → 업종 문 → 역할 문 → 구조 문 → 기회 문` (앞 문 탈락 시 부활 불가). 원문 훈련 상한(허용 업종≤3, 업종별 3~5, 전체 압축≤5, 최우선 1~2 vs PART 2 실행 핵심 2~3/3~4 vs 3~5)은 `unfixed_parameters` 관리. 풀: `EXEC_POOL` (`EXEC_TIER_1`, `EXEC_TIER_2`) < `WATCH_POOL` (`WATCH_CORE`, `WATCH_RESERVE`), `EXCLUDED`.
- **종목 7축 비교 & 사전 R:R**: 시장·업종 적합성, 재료 지속성, 거래대금·유동성, 추세(방향), 가격 위치(자리), 거래량(참여 강도), 위험 대비 기회. `per_share_risk = candidate_entry - invalidation (>0)`, `rr_ratio_1 = (first_target - candidate_entry) / per_share_risk`.

### 6.3.4 [S3 / 3교시] 진입 설계 · 위험 수량화 · 프레임/시간창 (`SCR-23~32`)
- **설계 순서 고정**: `매매 논리 → 무효화 조건 → 무효화 가격 → 진입 구간 → 주당 위험 → 수량 → 분할 주문`.
- **게이트**: `entry_allowed = gate_market * gate_sector_stock * gate_price_action * gate_personal_state` + 5문항/3질문 한 문장 설명 ALL `YES`.
- **4가격 구간**: `WAIT` · `WATCH` · `ENTRY` · `FORBIDDEN`(이탈 시 `PLAN_EXPIRED`, 추격 목표 상향 금지, 미체결≠손실).
- **5확인 신호**: 지지 확인 · 재안착 · 단기 전환 · 거래량 회복 · 업종 동조. `signal_valid = signal_fired AND in_entry_zone AND rr_ratio_1 >= min_rr_ratio` `[미확정]`.
- **3층 손절 (사전 확정·불변)**: 가격(`HARD_PRICE_STOP`/`INTRADAY_IMMEDIATE` | `EOD_STRUCTURE_STOP`/`CLOSE_CONFIRM`) · 시간 · 상황.
- **위험 예산 & `Decimal` lot 3중 상한**: `base_planned_risk = account_equity * base_risk_rate_pct`, `adjusted_risk_budget = base_planned_risk * market_risk_factor * personal_state_factor`, `final_max_qty = min(qty_by_risk, qty_by_exposure, qty_by_liquidity)`, `assert sum((p_i - exec_stop + est_unit_cost) * q_i) <= adjusted_risk_budget`.
- **3분할 진입**: `1차 탐색` / `2차 확인` / `3차 완성` (각 분할 독립 허가·취소, 하락 물타기 금지).
- **1줄 파이프라인 · 4분면 · 3주문 시나리오**: `scenario -> watch_point -> entry_trigger -> invalidation_stop`; `BULL_CONFIRM | PULLBACK_NORMAL | INVALIDATION_KILL | FORBIDDEN_ACTION`; `STRONG_OPEN | BASE_FLOW | WEAK_OPEN`.
- **주문 직전 30초 6항목 점검 + 필수 재작성 누락 8항목** (무효화·손절방식·허용위험·최대수량/총위험·분할조건·취소조건·추격금지가격·약세시나리오).
- **시간 프레임 위계 & 세션 차등**: `주봉(배경) > 일봉(결정) > 분봉(보조)`. 시초 과열·점심 금지·오후 재집중·종가 연속성 창 (시각 경계 `[미확정]`).
- **3교시 루브릭(16점=8×2)**: 15~16 독립 / 12~14 제한 실전 / 8~11 추가 훈련 / ≤7 신규 보류.

### 6.3.5 [S4 / 4교시] 장중 운영 · 2단 회로차단기 · 보유 위험 재설계 (`SCR-33~41`)
- **장중 점검 순서 고정**: `(1) 시장 전제 이탈 → (2) 보유 경계 → (3) 후보 접근`. 스마트폰은 확인·사전 계획 조치 한정. 모든 진입·청산·놓침·억제 이벤트는 실시간 텔레메트리(`REALTIME | MEMORY_DELAY | UNVERIFIED_BACKFILL`)로 기록.
- **4분기점 자동 스로틀**: 첫/연속 손실 · 기회 놓침(4칸 로그) · 목표/연속 수익 · 피로 누적 (`unfixed_parameters` 수치 참조).
- **2단 회로차단기**:
  - `STAND_DOWN`(당일 신규 공격 종료): `CONDITION_COLLAPSE | NO_MARKET_DIRECTION | REPEAT_LOSS | CONSECUTIVE_RULE_VIOLATION` (`[구현 해석: SCR-35]`).
  - `HALT`(실전 중단): 생존 위반 7종 합집합 ≥ 1 또는 과정 점수 ≤ 17.
- **위험·진행 R 재계산(장 마감 1일 1회)**: `initial_planned_risk`, `current_price_risk`, `current_total_risk`(+갭/비용/이벤트), `progress_r`, `residual_price_risk_r`. *`current_price_risk <= 0`이어도 "무위험" 금지 -> "가격위험 감소 (갭·슬리피지 위험 별도)"*.
- **보유 5층 점검 & 3상태**: 시장→업종→종목 구조→수급·거래량→시간·이벤트 -> `HOLD` | `CAUTION`(`PARTIAL_REDUCE`, 추가 차단·축소 조건·확인 시점 필수) | `EXIT`(`FULL_EXIT`).
- **보호가격 비대칭 상향**: 하향 절대 금지. 상향은 (1) 새 높은 저점 확정, (2) 1차 목표 통과·축소 후 재설정, (3) 상위 악화(축소 병행)만 허용. 본전≠시장 지지.
- **확인 추가 6항목 재계산**: 기본 `allow_add = False`. 가중 평균가·새 보호가 가격위험·실현손익 포함 최악 시나리오·업종+계좌 총위험·목표까지 남은 R:R·갭 스킵 가능성.
- **시장×상대강도 6칸 매트릭스 & 시간 정지**: 강화/유지/경계/악화 × 강함/약함. 반응 기한 연장은 **새 근거 발생 시 단 1회 상한**.
- **4교시 루브릭(16점=8×2)**: 15~16 독립 / 12~14 제한 실전 / 8~11 추가 훈련 / ≤7 축소 재훈련.

### 6.3.6 [S5 / 5교시] 청산 실행 · 이벤트 갭 · 종료 위생 (`SCR-42~45`)
- **6대 청산 이유 코드 (매도당 ≥1 필수)**: `INITIAL_INVALIDATION | TARGET_HIT | TREND_WEAKENING | MARKET_SECTOR_SHIFT | TIME_EXPIRED | EVENT_GAP_RISK`.
- **잔여 단일 역할 불변식**: 부분 청산 잔여 > 0이면 `{TARGET_RESIDUAL, TREND_RESIDUAL, EVENT_RESIDUAL}` 중 정확히 1개 + 보호가격·다음 목표·종료 조건 재작성. **`OBSERVE_RESIDUAL` 금지**.
- **이벤트·갭 허용수량**: `event_est_loss = (ref_price - assumed_gap_fill) * qty`, `event_allowed_qty = floor(event_risk_cap / (ref_price - assumed_gap_fill))`. 기 실현수익 가산 금지.
- **전량 청산 5단계 우선순위**: `1. 무효화·보호 이탈` > `2. 시장·업종·종목 동시 훼손` > `3. 통제 불가 이벤트 한도 초과` > `4. 시간 만료·상대강도 소멸` > `5. 목표 도달·과열` (`논리 종료 > 외부 위험 > 목표 확정`).
- **주문 방식 매트릭스**: 목표 정상=지정가 분할(처리 시간 지정) / 빠른 보호 이탈=시장성 지정가·즉시 체결 / 갭·호가 공백=시초 유동성 확인 후 단계 실행 / 과열=수량·가격 분산 / 저유동성=수량 축소·시간 분산.
- **오차 및 종료 위생**: `exit_slippage = actual_fill - plan_ref_price`, `exec_error_amt = exit_slippage * filled_qty`. 잔고=0 + 미체결/조건/예약/신용=0 검증 + 종료 선언문. **최소 당일 재진입 금지** + 5요건(냉각·상위 허가·새 구조·새 손절·새 위험 예산).
- **5교시 루브릭(16점=8×2)**: 15~16 독립 / 12~14 제한 실전 / 8~11 추가 훈련 / ≤7 예약 청산만 허용.

### 6.3.7 [S6 / S6W / 6교시] 결과 가림 복기 · 단일 수정 폐루프 · 20거래일 검증 (`SCR-46~53`)
- **장후 1단계(손익 열람 선행)**: 시장(`ATTACK_FAVORABLE|SELECTIVE_FAVORABLE|DEFENSIVE`) → 실제 거래대금·확산·지속성 기반 핵심 테마·대장 → 보유 종목 동조성 검증.
- **결과 가림 복기 FSM**: `MASKED_LOCKED` → `SCENE_REPLAY`(사실 수치·`entry_type_immutable`·`exit_adherence_flag`·미매매 3분류) → `DIFF_SCORING`(계획 준수/합리적 적응/실행 편차/규칙 위반 + 30점 잠금 + 감정 시계열) → `PNL_REVEALED`(2×2 `WIN_PASS|LOSS_PASS|WIN_FAIL|LOSS_FAIL`). 6묶음 결측=`확인 불가`(0점).
- **30점 과정 평가 (6모듈×5이진항목)**: `27~30` 독립 운용(위반 0·기록 완결) / `23~26` 제한 운용(수량 50~70%) / `18~22` 또는 동일 위반≥2 재훈련 / `≤17` 또는 **생존 위반 7종 합집합 ≥1** -> **`HALT`(실전 중단)**.
- **기회 대비 진입 비율 & 순차 감쇠**: `Opportunity_Adjusted_Entry_Ratio = actual_entries / structural_opportunities_in_regime` (`NO_MARKET_DIRECTION|STAND_DOWN`에서 0회는 정상 준수). `Entry_Quality_Decay`(1차→2차→3차+ 질 저하 기울기).
- **오류 진단 · 반사실 · 단일 수정 3요소 폐루프**: 심각도(`관찰/개선/위반/생존`), 원인(`분석/규칙/실행/상태/환경`, '멘탈 문제' 종결 금지), 우선순위=`심각도×빈도×영향×통제` `[가중치 미확정]`, 스트레스 테스트형 반사실. 장후 마감 시 최우선 오류 1개만 `{fix_action, caution_sentence, binary_check(Y/N)}`으로 익일 장전 최상단 이관.
- **일·주·월 패턴 사전 & 포워드 검증**: 일일(사실3·과정2·감정1·수정1) → 주간(반복 오류 3개·`Single_Fix_Adherence_Rate`) → 월간(붕괴 유형 변화·잔존 과제 1개). 중도 수정 금지 기간 + 기간 단위 평가.
- **규칙 생명주기**: 추출 5문(`빈도·영향·통제·명확성·검증`) 통과 -> `조건+허용+금지+무효화+기록`. 4상태(`KEEP|MODIFY|RETIRE|EXPERIMENT`), **1회 단일 변수 변경**, 20거래일 검증(1~5 기록 완결 / 6~10 준수 / 11~15 실행 안정 / 16~20 판정).
- **9모듈 개인 매뉴얼 & 한 장 시스템 카드**: 운용 범위·시장 허가·후보 압축·진입·위험·보유·청산·중단·복기/버전. 카드 장전 `위→아래`, 장후 `아래→위`. 미기입 항목 실전 불허(`PRODUCTION_LOCKED`).

---

## 6.4 직장인 비동기 이중 창 · 하루 루틴 · 요일별 주간 리듬

> KRX 구체 시각·분 단위 소요 예산은 `[미확정: office_worker_routine_timestamps, intraday_time_window_gates_krx]`.

| 주기 (`horizon`) | 창 모드 `[구현 해석]` | 핵심 수행 내용 | 필수 산출물 |
|---|---|---|---|
| 주말·주초 (`weekly`) | `ASYNC_PLAN_WINDOW` | 1교시 허가표(6축·A~D·4모드·계수·3시나리오), 주말 4축 복기(지수·업종·수급·뉴스), 한 페이지 운영표 | `주간 시장 허가표`·`한 페이지 운영표` |
| 매일 장전 (`pre_open`) | `ASYNC_PLAN_WINDOW` | `S0` 상황모드·`MIN_5/15/30`·전일 `daily_single_fix` → `S1` 강도 → `S2` 섹터 계승·압축 → 보유 위험 우선 | `DailyStateHeader`·`스윙 후보 압축표` |
| 주문 전 (`pre_open`) | `ASYNC_PLAN_WINDOW` | `S3` 4곱셈+5문항·무효화·4구간·3층손절·lot수량·4분면/3시나리오·30초 6점검 | `스윙 진입 계획서` |
| 장중 (`intraday`) | `AUTO_EXEC_MONITOR_WINDOW` (규칙 수정 API 잠금) | `S4/S5` 시장→보유→후보 순서 점검, 사전 승인 조건 도달/취소/보호 이탈 실행, 스로틀, 텔레메트리 저장 | `IntradayTelemetryEvent`·`스윙 청산 계획서` |
| 매일 장후 (`post_close`) | `ASYNC_PLAN_WINDOW` | `S6` 시장 선행 검증 → 5층 보유 점검·현재/갭 위험·선언문 → 결과 가림 3단계 감사·오차 → 단일 수정 3요소 | `스윙 보유 운영표`·`PostCloseTradeAudit` |

**평일 리듬 `[원문: SCR-05]`**: 월(주간 방향·첫 진입 절제) → 화(후보 압축·보유 질 재평가) → 수(시장/업종·누적 피로 점검·비중/현금 보정) → 목(계획적 수익 보호·차주 후보 준비) → 금(주말 공백 감안 보유/현금 정리) → 주말(4축 복기·한 페이지 운영표·회복).

---

## 6.5 Python/JSON 정본 데이터 모델 & 핵심 수식 `[구현 해석]`

```python
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR
from enum import Enum
from typing import Optional

class ScheduleMode(str, Enum):
    AVAILABLE = "AVAILABLE"; NO_INTRADAY = "NO_INTRADAY"; FATIGUED = "FATIGUED"; DAY_OFF = "DAY_OFF"
class RoutineDepth(str, Enum): MIN_5 = "MIN_5"; STD_15 = "STD_15"; EXT_30 = "EXT_30"
class MarketGrade(str, Enum): A = "A"; B = "B"; C = "C"; D = "D"
class ExecMode(str, Enum):
    AGGRESSIVE = "AGGRESSIVE"; SELECTIVE = "SELECTIVE"; DEFENSIVE = "DEFENSIVE"; STAND_DOWN = "STAND_DOWN"
class Regime(str, Enum):
    STRONG_RISK_ON = "STRONG_RISK_ON"; LIMITED_RISK_ON = "LIMITED_RISK_ON"
    SECTOR_ROTATION = "SECTOR_ROTATION"; INDIVIDUAL_STOCK = "INDIVIDUAL_STOCK"
    WAIT_AND_SEE = "WAIT_AND_SEE"; RISK_OFF = "RISK_OFF"
class Pool(str, Enum): EXEC_POOL = "EXEC_POOL"; WATCH_POOL = "WATCH_POOL"; EXCLUDED_POOL = "EXCLUDED_POOL"
class Tier(str, Enum):
    EXEC_TIER_1 = "EXEC_TIER_1"; EXEC_TIER_2 = "EXEC_TIER_2"
    WATCH_CORE = "WATCH_CORE"; WATCH_RESERVE = "WATCH_RESERVE"; EXCLUDED = "EXCLUDED"
class CandidateRole(str, Enum):
    LEADER = "LEADER"; SECONDARY = "SECONDARY"; LAGGARD = "LAGGARD"; ALTERNATIVE = "ALTERNATIVE"
class MoveOrigin(str, Enum):
    LEADER = "LEADER"; LEADER_LINKED = "LEADER_LINKED"; LAGGARD_REACTION = "LAGGARD_REACTION"
    SHORT_TERM_DISTORTION = "SHORT_TERM_DISTORTION"; OTHER = "OTHER"
class StopMode(str, Enum):
    HARD_PRICE_STOP = "HARD_PRICE_STOP"; EOD_STRUCTURE_STOP = "EOD_STRUCTURE_STOP"
class HoldingState(str, Enum): HOLD = "HOLD"; CAUTION = "CAUTION"; EXIT = "EXIT"
class ExitReason(str, Enum):
    INITIAL_INVALIDATION = "INITIAL_INVALIDATION"; TARGET_HIT = "TARGET_HIT"
    TREND_WEAKENING = "TREND_WEAKENING"; MARKET_SECTOR_SHIFT = "MARKET_SECTOR_SHIFT"
    TIME_EXPIRED = "TIME_EXPIRED"; EVENT_GAP_RISK = "EVENT_GAP_RISK"
class ResidualRole(str, Enum):
    TARGET_RESIDUAL = "TARGET_RESIDUAL"; TREND_RESIDUAL = "TREND_RESIDUAL"; EVENT_RESIDUAL = "EVENT_RESIDUAL"
class RuleState(str, Enum): KEEP = "KEEP"; MODIFY = "MODIFY"; RETIRE = "RETIRE"; EXPERIMENT = "EXPERIMENT"
class StandDownReason(str, Enum):
    CONDITION_COLLAPSE = "CONDITION_COLLAPSE"; NO_MARKET_DIRECTION = "NO_MARKET_DIRECTION"
    REPEAT_LOSS = "REPEAT_LOSS"; CONSECUTIVE_RULE_VIOLATION = "CONSECUTIVE_RULE_VIOLATION"

@dataclass(frozen=True)
class Tranche:
    name: str; price: Decimal; qty: int; trigger_condition: str; cancel_condition: str

@dataclass(frozen=True)
class LotRiskSummary:
    total_qty: int; total_cost: Decimal; avg_entry_exact: Decimal
    initial_risk_exact: Decimal; avg_entry_display: Decimal

def calc_exact_lot_risk(tranches: list[Tranche], exec_stop: Decimal, est_unit_cost: Decimal = Decimal("0")) -> LotRiskSummary:
    total_qty = sum(t.qty for t in tranches)
    total_cost = sum(t.price * t.qty for t in tranches)
    initial_risk_exact = sum((t.price - exec_stop + est_unit_cost) * t.qty for t in tranches)
    avg_exact = total_cost / Decimal(total_qty)
    return LotRiskSummary(total_qty, total_cost, avg_exact, initial_risk_exact, avg_exact.quantize(Decimal("1")))

def calc_max_qty(risk_budget: Decimal, per_share_risk: Decimal, exposure_cap_qty: int, liquidity_cap_qty: int) -> int:
    if per_share_risk <= 0 or risk_budget <= 0:
        return 0
    qty_by_risk = int((risk_budget / per_share_risk).to_integral_value(rounding=ROUND_FLOOR))
    return max(0, min(qty_by_risk, exposure_cap_qty, liquidity_cap_qty))

def calc_event_allowed_qty(event_risk_cap: Decimal, ref_price: Decimal, assumed_gap_fill: Decimal) -> int:
    unit_gap_loss = ref_price - assumed_gap_fill
    if unit_gap_loss <= 0:
        return 0
    return max(0, int((event_risk_cap / unit_gap_loss).to_integral_value(rounding=ROUND_FLOOR)))
```

핵심 페이로드 계약 (JSON):
```json
{
  "DailyStateHeader": {
    "date_kst": "YYYY-MM-DD",
    "schedule_mode": "AVAILABLE | NO_INTRADAY | FATIGUED | DAY_OFF",
    "routine_depth": "MIN_5 | STD_15 | EXT_30",
    "regime": "STRONG_RISK_ON | LIMITED_RISK_ON | SECTOR_ROTATION | INDIVIDUAL_STOCK | WAIT_AND_SEE | RISK_OFF",
    "market_grade": "A | B | C | D",
    "exec_mode": "AGGRESSIVE | SELECTIVE | DEFENSIVE | STAND_DOWN",
    "regime_delta": "MAINTAIN | IMPROVE | DETERIORATE",
    "low_turnover_flag": "bool",
    "stand_down_reason": "null | CONDITION_COLLAPSE | NO_MARKET_DIRECTION | REPEAT_LOSS | CONSECUTIVE_RULE_VIOLATION",
    "prev_day_single_fix": { "fix_action": "str", "caution_sentence": "str", "binary_check_question": "str(Y/N)" },
    "forbidden_actions_today": ["str"]
  },
  "CandidateRecord": {
    "symbol": "str",
    "pool": "EXEC_POOL | WATCH_POOL | EXCLUDED_POOL",
    "tier": "EXEC_TIER_1 | EXEC_TIER_2 | WATCH_CORE | WATCH_RESERVE | EXCLUDED",
    "candidate_role": "LEADER | SECONDARY | LAGGARD | ALTERNATIVE",
    "is_independent_catalyst": "bool",
    "move_origin_class": "LEADER | LEADER_LINKED | LAGGARD_REACTION | SHORT_TERM_DISTORTION | OTHER",
    "financial_gate_status": "CLEAR | WARNING | REJECT | UNCHECKED",
    "catalyst_lifespan": "OPENING_ONLY | INTRADAY_ONLY | CONTINUITY_CANDIDATE",
    "turnover_feasibility": "HIGH | MEDIUM | LOW",
    "key_prices": { "open_ref": "Decimal|null", "prev_high_or_breakout": "Decimal|null", "pullback_support": "Decimal|null", "invalidation_price": "Decimal", "no_chase_price": "Decimal" },
    "stop_mode": "HARD_PRICE_STOP | EOD_STRUCTURE_STOP",
    "scenario_line": "scenario -> watch_point -> entry_trigger -> invalidation_stop",
    "scenario_quadrant": { "bull_confirm": "str", "pullback_normal": "str", "invalidation_kill": "str", "forbidden_action": "str" },
    "entry_type_immutable": "breakout | pullback | rebreakout | reversal",
    "target_revisions": [{ "ts_kst": "ISO8601", "old_target": "Decimal", "new_target": "Decimal", "reason": "str" }]
  },
  "IntradayTelemetryEvent": {
    "timestamp_kst": "ISO8601", "event_type": "ENTRY | EXIT | MISS | URGE_BLOCKED | STAND_DOWN",
    "symbol": "str", "scene_or_reason": "str", "thought_or_emotion": "str", "action": "str",
    "miss_fields": { "miss_reason": "str|null", "next_condition": "str|null" },
    "log_integrity": "REALTIME | MEMORY_DELAY | UNVERIFIED_BACKFILL"
  },
  "PostCloseTradeAudit": {
    "trade_id": "str", "process_score_locked": "bool", "process_score_30": "int(0..30)",
    "survival_violation_count": "int", "planned_stop_price": "Decimal", "actual_exit_price": "Decimal",
    "exit_slippage_amt": "Decimal", "exit_latency_unit": "number",
    "entry_type_immutable": "breakout | pullback | rebreakout | reversal",
    "exit_adherence_flag": "plan_match | ad_hoc_edit | frame_change",
    "outcome_quadrant": "WIN_PASS | WIN_FAIL | LOSS_PASS | LOSS_FAIL",
    "violation_root_cause": "null | technical | emotional | operational",
    "untraded_classification": "null | INTENTIONAL_PASS | MISSED_VALID | UNSEEN",
    "emotion_trace": { "emotion": "str", "trigger_scene": "str", "recovery_cue": "str", "first_control_failure_stage": "str" }
  }
}
```

추가 상태 전이 가드 및 복기 KPI 수식:
- `update_stop(old, new)`: `if new < old: raise SurvivalViolation("G-STR-02")`
- `reveal_review_pnl(rec)`: `if not rec.process_score_locked: raise BlindedReviewViolation("G-STA-03")`
- `close_trade(t)`: `assert t.residual_qty == 0 and t.open_orders == 0 and t.cond_orders == 0 and t.credit_balance == 0`
- `validate_partial_exit(e)`: `assert len(e.reason_codes) >= 1 and (e.residual_qty == 0 or e.residual_role in ResidualRole)`
- `Opportunity_Adjusted_Entry_Ratio = actual_entries / structural_opportunities_in_regime` (`STAND_DOWN` 시 0=정상)
- `Ad_Hoc_Deviation_Rate = count(ad_hoc_edit | frame_change) / total_trades`
- `Single_Fix_Adherence_Rate = count(binary_check == YES) / total_trading_days`

---

## 6.6 A종목 통합 검산 레퍼런스 벡터 (Unit Test Fixture)

원문 가상 사례(`224421061952`, `224421064472`, `224421066679`, `224421071521`, `224421074364`) 대조:

| 항목 | 원문 표기값 | `Decimal` 정확값(비용 전) | 차이 원인 |
|---|---|---|---|
| 계좌 / 기본 위험 / 계수 / 조정 한도 | 50,000,000 / 250,000(0.5%) / 0.7 / 175,000 | 동일 | 예시 파라미터(미확정) |
| 3분할 진입 (무효화 49,200) | 50,800×25 + 51,400×30 + 52,000×24 = 79주 | 매수원가 4,060,000원 | — |
| 평균 진입가 | 약 51,392원 (표시) | 51,392.40506...원 | 반올림 표시 |
| 최초 계획위험 (1R) | 173,200원 (정확) / 173,168원 (3교시 §12-3) | **173,200원** | `0.40506×79 = 32원` |
| 1차 청산 D+2 (25주 @ 55,800) | 110,200원 | proceeds 1,395,000원 | 원문은 51,392 기준 |
| 2차 청산 D+6 (24주 @ 58,100) | 160,992원 | proceeds 1,394,400원 | 원문은 51,392 기준 |
| 최종 청산 D+8 (30주 @ 56,450) | 151,740원 (보호 56,600 대비 오차 -4,500원) | proceeds 1,693,500원 | 오차 -4,500원 동일 |
| 총 실현손익 / R | 422,932원 / 약 2.44R | **422,900원** (`4,482,900 - 4,060,000`) / **2.4417R** | **32원 기준 혼용 해소** |
| D+7 전체 보호손익 추정 | 427,432원 | **427,400원** (`4,487,400 - 4,060,000`) | 동일 32원 |
| 추격 반례 (53,000원, 1차 목표 55,800) | R:R ≈ 0.7 | `2,800 / 3,800 ≈ 0.7368` | 추격 금지 차단 |
| 과정 점수 / 판정 | 28/30 (보유 4, 기록 4) | 독립 운용 구간 + 수정 후보 2건(D+4 갭 금액, D+8 주문 대안) | 수익과 무관 평가 |

---

## 6.7 대표 반례 · 한계 · 후속 보정 우선순위

- **대표 반례**: 지수 상승 ≠ 공격장(확산 없으면 `SELECTIVE` 이하) / 0회 진입 ≠ 위축 오류(`STAND_DOWN` 준수) / `LOSS_PASS` ≠ 전략 실패 / `WIN_FAIL` ≠ 좋은 매매 / 거래량 감소 ≠ 무조건 건강한 조정 / 연속 손실 휴장 ≠ 영구 중단.
- **절단 자료 재주입 필요**: PART 1 `1교시` 단독 원문·`2교시` §9+, PART 2 `chunk_009~012` 누락 구간, PART 2 JSON `unfixed_parameters` 말미(`<truncated 4306 bytes>`) 재주입 전까지 관련 정량 임계치·채점표를 창작하지 않는다.
- **예시 수치 하드코딩 금지**: `0.5%`, `0.7`, `2R/3R`, `30/30/40%`, `10건`, `20거래일`, `09:00~09:10`, `11:30~13:00`, `-2.3%/-2.5%`, `3회`, `3/5/10/15분`은 모두 교육·스타일별 예시이며 `quant_backtest` 및 포워드 테스트 검증 후 `cio_override` 승인을 거쳐 버전 승격한다.
- **체결 불확실성 한계**: 손절선·보호가격은 체결 가격을 보장하지 않으며, 갭/호가 공백/하한가/거래정지 위험은 `event_allowed_qty` 수량 축소와 계좌 위험률로만 통제한다. 본 문서는 투자 추천이나 수익 보장이 아닌 반복 가능한 운영 설계다.

---

# 7. 리스크 사이징 · 동적 보유 · 청산 5우선순위 · 전략 검증 · 이중가림 복기 (`risk_validation_review`)

> **상태 표기 원칙**: 본 명세는 `원문 확정 규칙(source_fact)`, `구현 해석(is_implementation_interpretation: true)`, `미확정 파라미터(unfixed_parameters)` 3계층을 엄격히 분리한다. 원문에 등장하는 수치(`1%`, `2회/3회`, `50%`, `3·5·8%`, `MDD -5%/-8%`, `20회 표본`, `첫 10분` 등)는 **예시(`educational_example`)**이며 코드 기본값으로 하드코딩하지 않는다.

---

## 1. 입력 범위 · 절단 고지 · 원문 공백

수신된 1차 정리/요약(`27.md`, `add27.md`, `28.md`, `add28a.md`, `add28b.md`, `46.md`, `add46.md`) 및 Phase 1 추출(`chunk_012`~`chunk_014`, `chunk_032`~`chunk_035`)만을 근거로 통합했다.

| 청크 | 헤더 편수 | 열람 편수 | 누락·절단 규모 | 마지막 관측 ID |
|---|---:|---:|---|---|
| `chunk_012` | 28 | 17 | 11편 (`<truncated 117645 bytes>`) | `224329294846` |
| `chunk_013` | 23 | 14 | 9편 (`<truncated 126157 bytes>`) | `224368442096` |
| `chunk_014` | 33 | 16 | 17편 (`<truncated 124839 bytes>`) | `224375749506` |
| `chunk_032` | 27 | 19 | 8편 (`<truncated 112157 bytes>`) | `224418136841` |
| `chunk_033` | 8 | 5 | 3편 (`<truncated 103904 bytes>`) | `224426948874` |
| `chunk_034` | 10 | 7 | 3편 (`<truncated 113295 bytes>`) | `224440922450` |
| `chunk_035` | 12 | 8 | 4편 (`<truncated 122520 bytes>`) + 현재 입력 `chunk_035` 규칙 13 이후 `<truncated 159700 bytes>` | `224472285092` |

- **명시적 원문 공백**: `청산 5우선순위`의 정확한 공식 순열과 `이중가림 복기`라는 용어·마스킹 명세는 가시 입력에 등장하지 않았다(절단 구간 유실 추정). 해당 두 절은 가시 원문을 합성한 **`[IMPLEMENTATION_INTERPRETATION]`** 초안으로 분리 기술하며, 원문 복원 후 반드시 대조 검증해야 한다.
- **위험의 정의 확장 (`add27.md`, 12자리 ID 미매칭 요약)**: 위험은 확정 손실 금액이 아니라 예상 이탈 가능성과 통제력 상실 정도다. 6층위(`price`, `market`, `behavior`, `operational`, `emotion`, `cognitive`)로 분리 기록하며, 단일 거래 승률이 아닌 손익 크기 관계·연속 손실 시 잔여 위험 예산·복구 가능성을 핵심 축으로 삼는다.

---

## 2. 4계층 권한 배분 매트릭스

| 계층 | 담당 책임 | 금지 경계 |
|---|---|---|
| `rule_engine` | 사전 진입 완결성 게이트(`PASS`/`HOLD`/`ABORT`), 손절폭 역산 사이징, 비용·R:R 재계산, 장세×등급 비중 상한, 5중/4축 서킷브레이커(신규 진입만 차단·보호 청산 허용), 쿨다운·호황기 동결, Kill-Switch 전환, 단일 전략-시간축 잠금, 추가매수 4요건, 단방향 트레일링 스톱, 청산 우선순위 중재(초안), `as_of`/결측=`unknown` 검증, Fail-Closed 저장 검사, 2×2 결과×과정 분리 적재, 위반 수익 태깅, 비예측 UI 문구 강제 | 예외 자동 추정·면제, 수익 기반 위반 삭제, 결측/오류를 `PASS`로 처리, 장중 임계치 완화, 보호 청산 차단 |
| `quant_backtest` | 가설 사전 잠금 검증, IS/OOS·워크포워드 분리, 다중 검정 기록 및 미진입 신호 포함 평가, 기준선·비용·슬리피지·갭 체결 민감도 산출, 순기대값·MDD·MFE/MAE·극단치 의존도·표본 불확실성 보고, 3분류 판정(`supported`/`refuted`/`inconclusive`), 일관성 선행 게이트, 단일 요소 버전 전후 비교, 3기준 프루닝 검증, 시장 구조 변화 지표 감시 | 탐색-확인 혼합, 최선 안 단독 보고(선택 편향), 승률 단독 판정, 동일 구간 과최적화, 합성 경로 수익률의 일반화 |
| `llm_judgment` | 맥락 해석 보조(하위 관찰 문항 분해 기반 보유 논리 유효성·재료 지속성·돌파 질), 실패 다축 분류(`미사용/위반`, `위반/오판`, `감정/구조`, `M/N/F/실행/관리`), 이중가림 Stage A/B 복기(구현 해석 초안), 일·주·월 복기 요약 및 익일 행동 수정 문장(`Core_Fix_1`/`Watchout_Pattern_1`/`Routine_Patch_1`) 제안 | 추상어(`좋은 자리`) 승인, Stage B 결과 확인 후 Stage A 등급 소급 수정, 단기 손실 직후 문항 대량 수정, 한도·서킷브레이커 우회 승인 |
| `cio_override` | 최악 구간 사전 계약(버팀/축소/중단/금지 행동·최소 표본) 확정, 미확정 파라미터 승인 및 버전 잠금, 자동화 4단계 승격 승인, 전략 온/오프·중단/재개·수정·비중 5대 비위임 책임 보유, 사전 정의 조건 기반 예외 요청의 명시적 승인/거부 및 별도 감사 로그 서명, 일일 운영 판단 로그·장후 직접 리뷰 수행 | 고통 구간 중 계약 위반(손절 유예·즉흥 필터 완화·복수매매), 사유 없는 예외 승인, "시스템이 했다" 책임 외주화, 추가 검증 전 호황기 비중 증액 |

---

## 3. 최소 데이터 계약 (Python / JSON Schema)

```python
from typing import Literal, Optional, List
from dataclasses import dataclass

DataQuality = Literal["observed", "missing", "invalid"]
HorizonClass = Literal["intraday", "swing", "position"]
RegimeTier = Literal["ATTACK", "SELECTIVE", "DEFENSIVE", "REST"]
SetupGrade = Literal["A", "B", "WATCH"]
TimeGrade = Literal["A", "B", "C"]
GateAction = Literal["PASS", "HOLD", "ABORT"]
ProcessQuality = Literal["GOOD", "NORMAL", "BAD"]
OutcomeClass = Literal["PROFIT", "LOSS", "BREAKEVEN"]
HaltedState = Literal[
    "NORMAL", "CAUTION", "COOLDOWN", "NO_NEW_ENTRY",
    "LOCKOUT", "DAY_END", "PROFIT_PROTECTION", "EMERGENCY_KILL_SWITCH"
]
Verdict = Literal["supported", "refuted", "inconclusive"]
RiskLayer = Literal["price", "market", "behavior", "operational", "emotion", "cognitive"]
ErrorAxis = Literal["M", "N", "F", "execution", "management"]

@dataclass(frozen=True)
class Observation:
    source_id: str
    instrument_or_group: str
    as_of: str                     # ISO-8601, look-ahead 차단 기준 시각
    window_start: str
    window_end: str
    session: str
    field: str
    value: Optional[float]         # data_quality != "observed"이면 None 유지
    unit: str                      # "%p", "x", "KRW", "shares" 등 명시
    numerator: Optional[float]
    denominator: Optional[float]
    inclusion_rule: str            # 보합 제외 여부, 유효 분모 규칙 등
    data_quality: DataQuality
    derived_from: List[str]
    rule_version: str

@dataclass(frozen=True)
class EntryGateSnapshot:           # 결과 확정 전 불변 저장(immutable)
    snapshot_id: str
    as_of: str
    strategy_id: str
    strategy_version: str
    horizon_class: HorizonClass
    regime_tier: RegimeTier
    setup_grade: SetupGrade
    time_grade: TimeGrade
    ticker: str
    market_sector_stock_aligned: bool
    move_reason_1line: str
    counter_evidence: str
    entry_price_planned: float
    stop_price_initial: float
    invalidation_structure: str    # 시가 이탈/전저 훼손/박스 복귀/핵심 지지 붕괴 등
    partial_tp_plan: str           # 1차 목표·비율 + 잔여 물량 종료 기준
    risk_budget_krw: float
    cost_slippage_buffer_per_share: float
    computed_qty: int
    rr_post_confirm: float
    emotion_signals: List[str]     # 추상 감정명 대신 행동 징후
    gate_action: GateAction
    missing_or_failed_fields: List[str]
    hindsight_safe: bool           # True 필수
    checklist_persisted: bool      # False면 Fail-Closed (RVR-10)

@dataclass
class PositionRiskState:
    position_id: str
    strategy_id: str               # 불변(스타일 드리프트 차단)
    horizon_class: HorizonClass    # 불변
    entry_snapshot_id: str
    qty_remaining: int
    stop_active: float             # 단방향 상향만 허용
    trailing_method: Literal["fixed_pct", "atr", "ma", "swing_low"]
    trailing_effective_at: str     # 계산 다음 관측점 시각
    pivot_occurred_at: Optional[str]
    pivot_confirmed_at: Optional[str]
    invalidation_triggered_at: Optional[str]
    actual_exit_at: Optional[str]
    stop_execution_lag_sec: Optional[float]
    ref_exit_price: Optional[float]
    actual_exit_price: Optional[float]
    days_held_no_reaction: int
    thesis_valid: Optional[bool]   # unknown/None 허용

@dataclass(frozen=True)
class ViolationRecord:
    violation_id: str
    occurred_at: str
    session_phase: Literal["pre_open", "open", "morning", "afternoon", "post_close"]
    ticker: Optional[str]
    violation_type: str            # 손절미준수|추격|비중초과|체크생략|복수매매|미계획추가|라벨변질|스톱하향
    classification: Literal["unused", "violation"]   # 미사용 vs 인지 후 위반
    behavior_scene: str
    emotion_state: str
    pnl_at_time: Optional[float]   # 수익이어도 기록/제재 면제 금지
    is_repeat: bool
    penalty_applied: str

@dataclass(frozen=True)
class ExceptionRequest:            # 구현 해석: 일반 위반 테이블과 물리 분리
    request_id: str
    requested_at: str
    predefined_condition_id: str   # 사전 정의 조건 필수
    reason: str                    # 공백 시 즉시 거부
    approver_role: Literal["cio_override"]
    approved: bool
    linked_rule_id: str

@dataclass(frozen=True)
class TradeReviewRecord:           # 이중가림 2단계 스키마(구현 해석 포함)
    trade_id: str
    entry_snapshot_id: str
    stage_a_blind_locked: bool     # True 후 수정 불가
    stage_a_masked_fields: List[str]
    process_quality: ProcessQuality
    stage_a_notes: str
    # --- Stage B 공개 이후 기록 ---
    stage_b_revealed_at: Optional[str]
    outcome_class: Optional[OutcomeClass]
    net_pnl_krw: Optional[float]
    mfe: Optional[float]
    mae: Optional[float]
    outcome_process_aligned: Optional[bool]
    is_violation_profit: Optional[bool]
    failure_vs_error: Optional[Literal["violation", "misjudgment", "normal_loss", "none"]]
    emotion_vs_structure: Optional[Literal["emotion", "structure", "both", "none"]]
    error_axes: List[ErrorAxis]
    risk_layers: List[RiskLayer]
    core_fix_1: Optional[str]      # 행동 가능 1문장

@dataclass(frozen=True)
class DailyOperatingLog:           # 자동화 도덕적 거리 상쇄 (RVR-24)
    trade_date: str
    system_on_reason: str
    sizing_kept_reason: str
    halt_or_continue_reason: str
    no_edit_reason: str
    accepted_loss_rationale: str
    next_day_core_fix_1: str
    next_day_watchout_pattern_1: str
    next_day_routine_patch_1: str
```

---

## 4. 리스크 사이징 및 사전 진입 파이프라인

```text
[Step 0] Persistence & PIT Check
  - data_quality != "observed" -> return UNKNOWN (신규 진입 보류)
  - checklist_persisted == False -> return INCOMPLETE_SYSTEM_ERROR (Fail-Closed, RVR-10)
  - account_state in {COOLDOWN, NO_NEW_ENTRY, LOCKOUT, DAY_END, EMERGENCY_KILL_SWITCH}
      -> return ABORT("NEW_ENTRY_HALTED")  # 단, 보호 청산 경로는 우회 유지

[Step 1] Pre-Open / Funnel Readiness (RVR-30, RVR-04)
  - 장전 준비 미이행 -> WATCH_ONLY / 강도 하향
  - 계획 밖 종목 / 애매한 셋업 -> 기본값 WATCH(비진입)
  - 종목군 분리: 대형주 스윙 vs 중소형 테마주(후반부 추격 차단)

[Step 2] Ordered Gate (환경 -> 대상 -> 구조 -> 실행 -> 관리 -> 감정, RVR-01)
  G_entry = Market_Alignment
        AND Move_Reason_Explained_1Line
        AND Counter_Evidence_Recorded
        AND Setup_Structure_Valid
        AND Invalidation_Struct_And_Price_Defined
        AND Partial_TP_And_Remainder_Stop_Defined
        AND Emotion_Behavior_Signals_Clear
  - 필수 1개라도 False/None -> ABORT
  - 필수 True, 보조 일부 미흡 -> HOLD(재확인) 또는 B급 축소

[Step 3] Liquidity / Volatility / Time-Grade Gate (RVR-03)
  - 거래대금 < min_liquidity_trading_value -> EXCLUDE
  - time_grade == "C" -> ABORT (단타/스캘핑 금지, 스윙 예약주문 조건 확인)
  - 호가 공백/과다 변동성/갭 위험 초과 -> EXCLUDE 또는 risk_budget 추가 축소

[Step 4] Stop-Distance Inverse Sizing & Post-Confirm R:R (RVR-02, RVR-04)
  stop_dist = entry_price - stop_price_initial   # 매수 기준
  if stop_dist <= 0 or cost_buffer is None or risk_budget <= 0:
      return ABORT("INVALID_SIZING_INPUT")
  base_qty = floor(risk_budget / (stop_dist + cost_buffer))
  scaled_qty = floor(min(
      base_qty * regime_mult(regime_tier) * grade_mult(setup_grade) * loss_decay_mult,
      max_position_value_krw / entry_price,
      gap_stress_cap_qty
  ))
  if scaled_qty < min_order_lot:
      return ABORT("MIN_LOT_EXCEEDS_RISK_BUDGET")
  if rr_post_confirm < min_rr_threshold:
      return ABORT("RR_BELOW_MIN")
```

- **무효화·반례**: 확신도 변수는 수식에 포함 금지. 확인 대기 중 가격이 올라 `entry_price`가 높아지면 `stop_dist`, `scaled_qty`, `rr_post_confirm`을 진입 직전 반드시 재계산한다.
- **UI 불변 규칙 (`RVR-29`)**: 체크리스트 전 항목 `PASS` 시 "수익/안전 보장" 문구 금지, "사전 위치 확인·준수 상태"로만 표기한다.

---

## 5. 서킷브레이커 · 호황기 동결 · Kill-Switch 상태 머신

```python
Halt_Trigger = (
    (daily_realized_plus_open_loss >= min(daily_loss_pct_cap * equity, daily_loss_amt_cap))
    or (consecutive_losses >= L_th_halt)
    or (weighted_rule_violations >= V_th_halt)   # 수익 거래 위반도 동일 합산
    or (condition_degraded is True)
    or (market_unsuitable is True)
    or (daily_trade_count >= max_daily_trades)
)
Emergency_Trigger = (
    liquidity_vacuum or trading_halt or extreme_gap or corr_breakdown or system_fault
)
```

| 현재 상태 | 전이 조건 | 허용 행동 | 해제 조건 |
|---|---|---|---|
| `NORMAL` | 정상 장세·위반 없음·한도 여유 | A/B급 한도 내 신규 진입, 보유 관리 | — |
| `CAUTION` | `consecutive_losses >= L_th_caution` 또는 경미 경고 | 다음 진입 비중 감쇠(`loss_decay_mult`), 추가 축소/관찰 | 사전 정의 회복 조건 + 장후 확인 |
| `COOLDOWN` | 손절 직후 / 충동 트리거 / 동일 종목 실패 / 경미 위반 | 신규 진입 시간 잠금, 동일 종목 재진입 차단, 보호 청산만 허용 | `cooldown_duration` 경과 + 새 구조/손절 근거 재심사 |
| `NO_NEW_ENTRY` | 오전 손실 임계 초과 / `SELECTIVE` 미충족 / `REST` 장세 | 신규 진입 중단(또는 A급·계획 종목·축소 제한), 보호 청산 허용 | 익일 장전 재진단 / 조건 복구 |
| `LOCKOUT` / `DAY_END` | `Halt_Trigger == True` 또는 규칙 위반 손실 | 신규 진입 전면 거부, 후보군 확장 금지, 보호 청산만 허용 | 장후 복기 완료 + 익일 장전 리셋 |
| `PROFIT_PROTECTION` | 연승 / 목표 수익 도달 / 호황 과신 신호 | 비중 확대 동결, 비패턴·고난도·예외 차단, 추가 진입 제한 | 추가 검증 기간·표본 통과 + CIO 승인 |
| `EMERGENCY_KILL_SWITCH` | `Emergency_Trigger == True` | 신규 주문 전건 동결, 자동 물타기/만회 차단, 수동 점검 전환 | 장애/비정상 시장 해소 + CIO 수동 재개 서명 |

- **최악 구간 사전 계약 (`RVR-08`)**: 실전 투입 전 연속 손절·무수익 횡보·월 MDD별 버팀/축소/중단 경계와 금지 행동(수정·새 패턴 추가·손절 유예·최소 표본 전 폐기 금지)을 문서로 잠근다.
- **절대 불변식**: 어떠한 `LOCKOUT`/`DAY_END`/`INCOMPLETE_SYSTEM_ERROR` 상태에서도 기존 포지션의 **보호·손절·청산 주문은 차단하지 않는다** (`224524477385`).

---

## 6. 동적 보유 · 추가매수/물타기 차단 · 트레일링 스톱 · 청산 5우선순위

### 6.1 보유 유지 vs 방치 판정 (`RVR-13`, `RVR-14`)
- `strategy_id` 및 `horizon_class` 불변 잠금: 손실 회피 목적 `intraday -> swing -> position` 전환 금지.
- 스윙 보유 장후 점검 5항목: 초기 진입 논리 1문장 유지, 시장-업종-종목 정렬, 일봉 지지·고점 갱신·추세선, 거래대금 정상성, 재료 지속성.
- 무효화 경계 내부의 정상 변동은 `정상 버티기`, 경계 이탈·논리 소멸·`days_held_no_reaction >= swing_time_stop_days`는 `무효화 방치` 금지 대상(즉시 정리·축소).

### 6.2 추가매수 vs 물타기 (`RVR-15`)
```python
Add_On_Eligibility = (
    price in planned_add_zone
    and industry_company_thesis == "VALID"
    and long_term_support == "INTACT"
    and projected_total_portfolio_risk <= max_tolerable_risk
)
```
하나라도 False면 즉시 거부. 실적·모멘텀 약화, 밸류에이션 과도 확대, 평균단가 인하 목적은 전면 차단.

### 6.3 분할 익절 & 단방향 트레일링 스톱 (`RVR-16`, `RVR-17`)
- 1차 수익 확보 트랜치 + 추세 추종 잔여 트랜치 분리. 잔여 트랜치는 반드시 활성 `stop_active` 보유(`qty_remaining > 0 => stop_active is not None`).
- 트레일링 갱신(매수): `stop_next = max(stop_prev, candidate_stop(method))` (하향 이동 시 규칙 위반 로깅 후 `stop_prev` 유지).
- 관측 시각 엄격 분리: `t` 시점 확정 계산값은 `t+1` 관측점부터 유효. 피벗 `pivot_occurred_at`과 `pivot_confirmed_at` 분리 저장. 갭 체결 시 `actual_exit_price`와 `ref_exit_price` 분리.

### 6.4 청산 5우선순위 중재 스펙 (`RVR-18`) — `[IMPLEMENTATION_INTERPRETATION]`
> **경고**: 가시 입력(`chunk_035` 이후 159,700B 절단)에 원문의 정확한 `청산 5우선순위` 순열이 없다. 아래 P0~P4는 가시 원문의 청산 규칙을 합성한 결정론적 구현 초안이며, 원문 복원 후 CIO 대조가 필요하다.

| 우선순위 | 계층 | 트리거 | 참조 규칙 | 선점(Preemption) 동작 |
|---:|---|---|---|---|
| **P0** | 비상 / 계좌 안전 | 블랙 스완 Kill-Switch, 거래정지·호가공백·시스템 이상 | `RVR-09` | 모든 하위 신호·유지 판정 무시, 비상 동결·수동 점검 전환 |
| **P1** | 구조 + 가격 하드 손절 | 진입 전 고정 무효화 가격/구조 이탈(박스 복귀·지지 붕괴·재돌파 실패) | `RVR-12` | 추가 해석 금지 즉시 청산, `Stop_Execution_Lag` 기록 |
| **P2** | 논리 / 시간축 붕괴 | 보유 논리 훼손, 당일 가설 소멸(오버나잇 금지), 스타일 드리프트 방지 | `RVR-13`, `RVR-14` | P3/P4 대기 없이 즉시 종료·축소 |
| **P3** | 시간 손절 | `days_held_no_reaction >= swing_time_stop_days` (무반응) | `RVR-14` | 목표 도달 대기 중단, 자본 회수 청산 |
| **P4** | 수익 보호 / 익절 | 단방향 트레일링 스톱 도달, 1차 분할 익절, 잔여 추세 종료 | `RVR-16`, `RVR-17` | 정상 실행 및 잔여 물량 `stop_active` 재확인 |

동일 봉 모호성(예: 봉 내 P1과 P4 동시 터치 가능) 시 보수적 규칙(P1 우선 손절 체결 가정)을 적용한다.

---

## 7. 전략 검증 · 과적합 방지 · 자동화 승격 (`RVR-19`~`RVR-24`)

1. **사전 잠금 & 시점 정합성**: 가설·진입/청산/제외 규칙·구간·우선 지표·실패 기준을 검증 전 버전 잠금. `as_of` 미래정보 0건, 결측/분모 0=`unknown`(통과 처리 금지).
2. **탐색 vs 확인 분리**: IS(규칙 설계) / OOS(미사용 확인) / Walk-Forward 순차 분리. 다중 검정(시도한 모든 후보 안)·미진입 신호·제외 사유 전체를 로그에 남긴다. 탐색 구간 최적 조합은 새 가설이지 확증이 아니다.
3. **평가 지표 세트 (기준선 대비 순성과)**: 수수료·세금·스프레드·슬리피지·체결 지연·갭 반영 후 `순기대값`, `평균수익/평균손실`, `손익비`, `MDD`, `연속 손실`, `회복 기간`, `MFE/MAE`, `수익 분포`, `극단 소수 거래 비중`, `표본 수/불확실성`, `무거래/시장 벤치마크 대비 초과성과`.
4. **3분류 판정**: `supported` / `refuted` / `inconclusive` (표본 부족·장세 편중 시 `inconclusive` 필수).
5. **일관성 선행 + 단일 변경**: 초기 도입 시 수익률보다 기준 적용 일관성 선행. 한 번에 한 요소만 수정(`version_id` diff) 후 동일 조건·신규 OOS 비교.
6. **잔인한 단순화 3기준 프루닝**: (1) 없으면 패턴 본체가 무너지는가, (2) 진입 전 객관 확인 가능한가, (3) 위반 감소용인가 불안 완화 장식인가 — 미충족 필터 삭제.
7. **시장 구조 변화 감시**: 정상 손실 리듬 vs 미세 어긋남(손절 빈도 급증·지속성 실종·수익 길이 단축) 분리 감시.
8. **자동화 4단계 승격**: `수기 검증 -> 포워드 테스트 -> 소액 실전 -> 반자동 신뢰 검증` 순서 미충족 시 자동화·증액 차단. `DailyOperatingLog` 의무 기록.

---

## 8. 이중가림 복기 · 결과×과정 분리 · 일/주/월 폐루프 (`RVR-25`~`RVR-28`)

### 8.1 이중가림 2단계 복기 파이프라인 (`RVR-25`) — `[IMPLEMENTATION_INTERPRETATION]`
> **경고**: `이중가림 복기`라는 정확한 명칭과 마스킹 규칙은 입력 절단으로 가시 원문에 없다. 아래 Stage A→B는 `28.md` `hindsight_safe`, 불변 사전 스냅샷(`224373655747`, `224373685858`), 결과 독립 평가(`224328896133`, `224365351054`, `224280141563`) 위에 구성한 구현 해석이다.

1. **Stage A (Blinded Process Grading)**: `outcome_class`, `net_pnl_krw`, `mfe`, `mae`, 진입 이후 가격 경로, (선택) 전략 버전 라벨을 마스킹한다. 오직 `EntryGateSnapshot` + 실행/스톱 준수 로그(`Stop_Execution_Lag`, 위반 여부, 시간축 준수)만으로 `process_quality`를 확정 후 `stage_a_blind_locked = True`로 잠근다(소급 수정 금지).
2. **Stage B (Unblinded Attribution)**: 결과·MFE/MAE·시장 경로를 공개한다. `Outcome × Process` 2×2 교차 매핑과 다축 오류 원인(`M/N/F/실행/관리`)을 태깅하되 Stage A 등급은 불변 유지한다.

### 8.2 결과×과정 2×2 매트릭스 & 다축 오류 처방
|  | `PROFIT` | `LOSS` |
|---|---|---|
| **준수 (`GOOD`)** | 반복 가능한 성공 (자산 데이터) | 정상 비용 (전략 분포 내 유지) |
| **위반 (`BAD`)** | **위반 수익 (최위험군·성공 제외·제재 유지)** | 실행 오류 손실 (구조적 제재·제동 강화) |

- **처방 라우팅 (`RVR-27`)**: `미사용`→루틴/UI 배치·압축 | `위반·감정`→대기/상한 축소/중단 강화 | `오판·구조`→문항 세분화/정량 보정 | `M/N/F/실행/관리` 계층 분리 기록.
- **일·주·월 폐루프 (`RVR-28`)**: 일일(사실·위반·익일 이관 `Core_Fix_1`/`Watchout_Pattern_1`/`Routine_Patch_1`, `Loop_Integrity` 점검) → 주간(장세/시간대/전략별 반복 오류·강약 조합) → 월간(전략 유지/강화/보류/삭제·문항 사용률 감사·리스크 변화). 연패 직후 즉흥 개정 금지.

---

## 9. 핵심 검증 테스트 시나리오 (수락 기준)

| ID | 입력 / 상황 | 기대 결과 | 근거 |
|---|---|---|---|
| T1 | 손절/종료 기준 누락 신규 진입 | `ABORT`, 누락 기준 반환 | `224280147854`, `224280131423` |
| T2 | 계획 있으나 비중 상한 초과 | 진입 거부, 위반 로그 | `224280117983`, `224280136198` |
| T3 | 일일 손실 한도 도달 후 신규 진입 | `DAY_END` 신규 진입 거부, **보호 청산은 허용** | `224280147854`, `224280124421`, `224524477385` |
| T4 | 손실 직후 동일 종목 재진입 | `COOLDOWN`, 새 구조 근거 없으면 차단 | `224280136198`, `224280120147` |
| T5 | 수익/연승 후 비중 상향 시도 | `PROFIT_PROTECTION` 자동 승인 거부 | `224280136198`, `224418104886` |
| T6 | 계획 밖 종목 뉴스 추격 | `UNPLANNED_TICKER_BLOCKED`, 위반 후보 | `224280141563`, `224280117983` |
| T7 | 애매한 셋업 선택 | 기본 선택지 `WATCH`(비진입) 노출 | `224280120147`, `224280147854` |
| T8 | 계획 없는 진입이 수익 종료 | `is_violation_profit=True`, 제재·위반 보존 | `224280124421`, `224280138689` |
| T9 | 계획대로 손절 후 손실 | `GOOD` 과정과 `LOSS` 별도 표시 | `224280131423`, `224280121881` |
| T10 | '멘탈이 안 좋았다'만 기록 | `VAGUE_ERROR_LABEL_REJECTED`, 장면·행동·감정·수정 1문장 요구 | `224280141563`, `224280138689` |
| T11 | 동일 위반 복수 일지 반복 | `is_repeat=True`, 구조 제한(상한 축소·대기) 제안 | `224280124421`, `224280126799` |
| T12 | 장후 복기 완료 후 익일 시작 | `Core_Fix_1` 익일 장전 체크 자동 연결 | `224280141563`, `224280121881` |
| T13 | 체크리스트 전 항목 완료 | 수익 보장 문구 없이 위치·준수 상태만 표기 | `224280131423` |
| T14 | 사유 없이 한도 초과 예외 요청 | `EXCEPTION_REJECTED`, 위반/예외 분리 로깅 | `224280124421` |
| T15 | 체크리스트 저장/네트워크 오류 | `INCOMPLETE_SYSTEM_ERROR`, Fail-Closed | `27.md`(구현 제안) |
| T16 | `t` 시점 종가로 계산한 트레일링 스톱 | `t` 체결 소급 금지, `t+1`부터 유효, 하향 이동 거부 | `224525261891` |
| T17 | 갭 하락 시 스톱 기준가 하회 시초 | 기준가 체결 보장 금지, 실체결가 괴리 기록 | `224525261891`, `224418130281` |
| T18 | 확인 대기 중 진입가 상승으로 RR 미달 | `RR_BELOW_MIN` 차단 | `224525357689` |
| T19 | P1 구조손절 + P4 익절 동일 봉 모호성 | 구현 초안상 P1 우선 선점, `Stop_Execution_Lag` 기록 | `RVR-18`(구현 해석) |
| T20 | 이중가림 Stage B 수익 공개 후 Stage A 수정 시도 | `STAGE_A_IMMUTABILITY_VIOLATION` 차단 | `RVR-25`(구현 해석) |
| T21 | 데이터 결측 / 분모 0 입력 | `unknown` 반환, 정상/통과 위장 금지 | `28.md`, `224525103429` |
| T22 | 최악 구간 진행 중 필터 완화 시도 | `CONTRACT_BREACH_FLAGGED`, 실행 차단·기록만 허용 | `224418038690` |

---

## 10. 하드코딩 금지 주의
모든 임계 수치·비중 계수·대기 시간·표본 크기·청산 5우선순위 원문 순열·이중가림 마스킹 필드 목록은 아래 `unfixed_parameters`에서 관리한다. 미확정 상태에서 임의 기본값을 주입해 실전/모의 검증을 자동 통과시키지 않는다.

---

# 8. 트레이딩 심리 · 인지편향 방어 · 뇌동매매 차단 · 4대 경보 (Guardrails & Behavioral Risk)

> **문서 성격**: Investment OS MNF 방법론 도메인 기술 명세 (`domain_id="psychology_guardrails"`).
> **정본·권한 고지**: 본 명세는 연구·설계 정본이며 브로커 연결 및 주문 실행 경로를 포함하지 않는다. `reviewed`/연구용 승인 및 에이전트 검토는 주문 승인이 아니다.
> **표기 규약**: 원문 출처 규칙·개념은 `12자리 source_id`로 추적한다. 4대 경보 매핑·상태 기계·Python/JSON 인터페이스로의 구조화는 구현 해석(`is_implementation_interpretation: true`)으로 분리한다. 미확정 수치는 임의 기본값 없이 `unfixed_parameters`로 격리한다.

---

## 0. 입력 출처 완전성 및 절단(Truncation) 제약 고지

- **완독/매칭 확인 범위**:
  - `full2.notes.md`: 주제 메모 및 `shard 2` 377편 기사 인덱스(12자리 ID 정확 매칭).
  - `chunk_014`: 33편 중 16편(`224369454627` ~ `224375749506`, 43장 일부 절단).
  - `chunk_015`: 53편 중 41편(`224283671573` ~ `224313188939` 중간까지).
  - `chunk_036`: 15편 중 9편(`224477341086` ~ `224419859036` 앞부분).
  - `chunk_037`: 18편 중 11편(`224378037904` ~ `224379493158` 말미).
  - `chunk_038`: 25편 중 13편(`224382107489` ~ `224382248603` 중간까지).
- **미수신(절단) 범위 — 추정·날조 전면 금지**:
  - `chunk_014` 후반 17편, `chunk_015` 후반 12편, `chunk_036` 후반 6편, `chunk_037` 후반 7편, `chunk_038` 후반 12편.
  - `chunk_039` 이후 전체(`<truncated 171989 bytes>`).
- 미수신 구간에서 다뤄질 수 있는 추가 심리/경보 규칙·수치는 `unfixed_parameters` 내 `truncated_primary_sources_unverified_tail`로 격리한다.

---

## 1. 핵심 설계 철학 및 4계층 권한 배분

### 1.1 핵심 철학 (원문 근거)
1. **의지력/억제 폐기 → 구조·마찰·대체 행동**: "추격하지 말자" 같은 부정형 금지 다짐은 공백 불안을 유발해 장중 무력화된다(`224291346090`, `224382120424`). 모든 규칙은 **관찰 가능한 사실(SCA: Situation-Condition-Action)** + **행동 분기** + **즉각 대체 행동** + **물리적 실행 마찰**로 구현한다(`224375722979`, `224382139733`, `224382152427`).
2. **감정 제거가 아닌 상태-행동 분리**: 감정은 억압 대상이 아니라 조기 탐지할 **상태 경보 변수**다(`224290253458`, `224382161765`). 행동 결정권은 감정이 아닌 사전 규칙에만 귀속시킨다.
3. **결과와 과정의 완전 분리**: `P&L` 결과(`수익`/`손실`)와 `Rule Compliance`(`준수`/`부분 위반`/`명확한 위반`)를 독립 2축으로 분리해 운 좋은 위반의 부정 강화와 정상 손실의 오판을 차단한다(`224291681104`, `224291730224`, `224382205809`, `224477365618`).
4. **손실-회복 비대칭성과 생존 우선**: `R_req = L / (1 - L) > L`(`224419859036`). 최대 수익 추구보다 치명적 손실과 뇌동매매 차단이 계좌·판단 리듬 생존의 선행 조건이다.
5. **직장인 스윙(MNF) 제약 정합**: 장중 실시간 호가·체결 추적이 제한되므로 **장전 선결정 → 제한된 장중 확인 → 장후 복기** 구조, 일봉/종가 구조 점검, 갭 하락 감당 비중, 동시 보유 종목 수 제한을 중심축으로 삼는다(`224370612361`, `224477441602`).

### 1.2 4계층 권한 배분 매트릭스

| 권한 계층 | 담당 역할 | 핵심 규칙 (local_id) | 변경/우회 가능 여부 |
| :--- | :--- | :--- | :--- |
| **`rule_engine`** | 결정론적 하드 게이트, 상태 머신, 쿨다운/Lockout, 하드캡, 불변 스냅샷, 물리 마찰(청산 무마찰 예외), Add-On 적격식, Rule Drift 차단 | `PSY-01`~`07`, `PSY-09`~`21` | **장중 예외·완화 원천 불가**. 해제는 명시적 복구 조건 충족 또는 정기 개정 후에만 가능 |
| **`quant_backtest`** | 반복 손실 장면 클러스터링, 정상 실행 매매 표본 충분성 판정, 기대값(승률×손익비) 검증, 1변수 동결 실험, 파라미터 보정 | `PSY-26` (+ `unfixed_parameters` 보정) | 충분한 표본·Out-of-Sample 미통과 시 `'검증 중'` 격리 |
| **`llm_judgment`** | 사실 vs 해석/서사 분리, 추상어 탐지, 반대 가설·반증 질문 생성, 시장 심리·회의 소멸 태깅, 0/1/2 행동 채점, 8대 구조 분해·다중 Why 복기 | `PSY-08`, `PSY-22`~`25` | 단독 진입 허가 불가; `rule_engine` 게이트의 입력 검증·경보 보조 역할만 수행 |
| **`cio_override`** | 매매헌법 6대 질서·1페이지 요약본 최종 승인, 1개 행동 1주 교정 선정, 문항 개정 매트릭스 승인, 월간 전략 유지/수정/축소/중단, 미확정 파라미터 승인 | `PSY-27`, `PSY-28` | **당일 `LOCKOUT`/`COLLAPSE_DAY_EXIT` 번복 금지**, **연패 직후 즉흥 개정 금지**, 검증 없는 헌법 예외 금지 |

---

## 2. 4대 경보(Four Alarm Classes) 아키텍처 매핑 (`is_implementation_interpretation: true`)

Investment OS의 4대 경보 스키마(`market`, `structure`, `account`, `state`)로 원문 심리·행동·인지편향 리스크를 매핑한다.

| `alarm_class` | 감시 대상 | 핵심 경보 식별자 | 기본 방어 동작 |
| :--- | :--- | :--- | :--- |
| **`market`** (시장 경보) | 군집 전염·FOMO, 회의 소멸(필연 언어), 유동성 축소·기대 붕괴, 희망→공포 전환, 공개 알파 소모 | `MARKET_HERDING_FOMO_OVERHEAT`, `MARKET_SKEPTICISM_COLLAPSE`, `MARKET_LIQUIDITY_SENTIMENT_FLIP`, `MARKET_PUBLIC_ALPHA_EXHAUSTION` | 신규 추격 보류, 반대 시나리오 의무화, 시장 경보 등급 상향 |
| **`structure`** (구조 경보) | 시간 프레임 혼선·시간 도피, Rule Drift(손절 유예), 추상어/Compliance Theater, 순환논리·사후 서사, 물타기·매입가 기준점, 6층위 파이프라인 우회 | `STRUCT_TIMEFRAME_DRIFT`, `STRUCT_RULE_DRIFT_STOP_DELAY`, `STRUCT_ABSTRACT_COMPLIANCE_THEATER`, `STRUCT_CIRCULAR_HINDSIGHT_PATTERN_OVERFIT`, `STRUCT_UNPLANNED_ADDON_ANCHORING`, `STRUCT_PIPELINE_BYPASS_NO_STOP` | 진입 `ABORT`/`HOLD`, 변경 차단 + `Rule Drift Log` 강제 기록, 추가매수 거부 |
| **`account`** (계좌 경보) | 손실-회복 비대칭성 초과·비중 과다, 일/주간 손실 한도 및 연속 손실, 거래/종목/보유 하드캡, 대수익 후 하우스 머니 과신 | `ACCOUNT_ASYMMETRIC_LOSS_OVERSIZING`, `ACCOUNT_LOSS_LIMIT_KILLSWITCH`, `ACCOUNT_HARDCAP_OVERTRADING`, `ACCOUNT_POST_WIN_HOUSE_MONEY` | 비중 축소, `CAUTION` / `PROFIT_PROTECTION` / `LOCKOUT` 상태 전이 |
| **`state`** (상태 경보) | 조급함·스캐닝 중독, 복수매매 폭주, 손실 후 위축, 불안 조기익절, 피로·비교·인정/무료함 동기, 결과 편향·충동 개정, 장후 반추·야간 과잉 결심, 억제 역설 | `STATE_IMPATIENCE_SCAN_ADDICTION`, `STATE_REVENGE_TRADING_SPIRAL`, `STATE_POST_LOSS_HESITATION_WHIPSAW`, `STATE_ANXIETY_EARLY_EXIT`, `STATE_FATIGUE_COMPARISON_MOTIVE_DRIFT`, `STATE_OUTCOME_BIAS_IMPULSE_REWRITE`, `STATE_POST_CLOSE_RUMINATION_OVERLOAD`, `STATE_SUPPRESSION_PARADOX_NO_REPLACEMENT` | 주문 멈춤·4대 질문·대체 행동 교체, 냉각 `COOLDOWN`, 5단계 붕괴일 종료 |

---

## 3. 리스크·심리 상태 기계 (Behavioral State Machine)

> 구현 해석(`is_implementation_interpretation: true`): `chunk_014`, `chunk_036`, `chunk_037`, `chunk_038`의 연패/수익/위반/붕괴일 전이 규칙을 단일 결정론적 상태 기계로 통합. 임계치(`N1`, `N2`, `loss_limit`, `cooldown`)는 모두 `config`에서 주입(하드코딩 금지).

```text
NORMAL
  ├─ [연속 손실 == N1]                                → CAUTION (다음 진입 비중 축소, 예시 50%)
  ├─ [연속 손실 == N2 OR 일/주 손실 한도 도달
  │   OR 계획 외 위반 진입 발생]                      → LOCKOUT (신규 진입 전면 차단; 청산만 허용)
  ├─ [목표 수익 달성 OR 큰/연속 수익 직후]            → PROFIT_PROTECTION (냉각 + 비중 상한 고정/축소 + 신규 종목 금지)
  │     └─ [수익 후 규칙 위반 >= 1 OR 거래 질 급락]   → LOCKOUT (당일 종료)
  ├─ [1회 손절/손실 직후]                             → COOLDOWN (체결창 종료 + 1줄 사유 + 대체 행동; 3+1 통과 전 잠금)
  └─ [붕괴일 과정 신호 복수 누적]                     → COLLAPSE_DAY_EXIT (5단계 종료; CIO 당일 번복 불가)
                                                          └─ [익일 세션] → NEXT_DAY_DEGRADED (관찰 구간·종목군 축소·손실 시 즉시 휴식)
```

### 상태 전이 불변식(Invariants)
- **청산 무마찰 예외**: `CAUTION`, `COOLDOWN`, `LOCKOUT`, `PROFIT_PROTECTION`, `COLLAPSE_DAY_EXIT`, `NEXT_DAY_DEGRADED` 어떤 상태에서도 **사전 계획된 손절·리스크 축소·강제 청산 주문은 항상 허용되며 지연 마찰을 걸지 않는다**(`PSY-11`, `PSY-17`).
- **복귀 게이트**: `LOCKOUT` → `NORMAL` 직접 복귀 금지. 장후 복기 완료 + 규정 냉각 경과 + 익일 장전 5단계 자기점검 정상 통과 시에만 해제.

---

## 4. 전 주기 게이트 및 실행 프로토콜

### 4.1 장전 (Pre-Open)
1. **5단계 자기점검 (`PSY-01`)**: 감정 상태, 매매 목적, 취약 위험 행동, 거래 강도 조정, 핵심 경고 문구 + 일상 변수(수면부족·피로·스트레스) + 실제 동기 분리(시장 근거 vs 복구/인정/비교/무료함 회피).
2. **관찰군·체크리스트 초기화 (`PSY-02`)**: 3상태(핵심 후보/장중 유지/제외) × 4역할(진입후보/장세확인/대장확인/단순감시). 체크리스트는 고정형 핵심 + 가변형 보조 2층 저부하 구조로 압축.
3. **야간 이월 차단 확인 (`PSY-21`)**: 전일 장후 차단 문장 확인 및 야간 임의 수정안 반영 여부 검증.

### 4.2 진입 (Pre-Entry) — 기본값 `HOLD`
1. **6층위 순서 고정 파이프라인 (`PSY-04`)**:
   ```text
   (1) Market_Regime
     → (2) Sector_Persistence
     → (3) Stock_Leadership_Liquidity
     → (4) Chart_Structure_MultiTF
     → (5) Catalyst_Durability = (단발 vs 다일 지속 성격) AND (뉴스 후 거래대금 유지) AND (차트 수용 구조·손절 기준)
     → (6) Execution_Feasibility (손절가, 비중 역산, R:R)
     → Action_Branch ∈ {PASS, HOLD, ABORT, REDUCE, COOLDOWN}
   ```
   앞 단계 실패 시 하위 단계 진행 불가.
2. **Entry_Gate_5 + 5초 질문 (`PSY-04`)**: `(장세 AND 종목 AND 자리·손절 1문장 AND 실행 신호/거래대금 지속성 AND 매매자 상태 적합성) AND NOT(금지 조건)`.
3. **행동 징후 → 강제 제재 연동 (`PSY-05`)** + **추격 차단 멈춤 & 4대 질문 (`PSY-06`)**: 0~3초 물리 정지 / 3~6초 조건 확인 / 6~10초 자기 상태 확인(시간 값은 단타 예시; 스윙 보정 필요). 미통과 시 대체 대기 행동(관찰 목록 이동/첫 눌림 대기/시나리오 메모) 실행.
4. **반대 논리 점검표 (`PSY-08`)**: 1차 무효화 조건, 강점 대비 약점, 무시 중인 반대 신호, 반대 포지션 논리 1개, 진입 보류 사유 필수 입력.
5. **손절가 필수 & 역산 비중 공식 (`PSY-09`)**:
   - `risk_limit_per_trade_pct >= position_weight_pct * stop_distance_pct`
   - 등급 캡: `A급 = 정상 비중`, `B급 <= 정상 비중의 50%`, `관찰급 = 0%`.
   - `손실-회복 비대칭성`: `R_req = L / (1 - L)`.
6. **사전 불변 스냅샷 (`PSY-03`)**: 타임스탬프·시간 프레임·사실/해석/반대해석/확인조건·1문장 이유·손절가·무효화 조건을 불변 저장(결과 발생 후 수정 불가).
7. **물리 마찰 적용 (`PSY-11`)** 및 **하드캡 체크 (`PSY-19`)**.

### 4.3 보유 (In-Position)
1. **3층 감시 (`PSY-12`)**:
   - `Layer1 (시장 구조)`: 진입 이유 1문장 설명 가능 여부, 거래대금 유지, 핵심 지지/추세선 유지, 상위 저항 변화.
   - `Layer2 (기준 유지)`: 진입 전 대비 손절·익절 조건 불변성, 예외 문구 추가 여부.
   - `Layer3 (상태 변화)`: 수익 감소 불안, 손실 인정 회피, 과도한 기대, 억울함.
   - 점검 트리거: 진입 직후, 첫 흔들림, 일정 수익 도달, 손절선 근접.
2. **기준 이동(Rule Drift) 방어 (`PSY-12`, `PSY-13`)**:
   - 모호/유예 언어(`조금만 더`, `상황 봐서`, `한 번만 더 확인`, `종가 확인 후` 사후 변형) 탐지 시 `STRUCT_RULE_DRIFT_STOP_DELAY` 발동.
   - 예외 수정 제안은 반드시 `"이 종목을 미보유 상태여도 동일하게 수정할 것인가?"` 검증을 통과해야 하며, 원 계획 문장과 변경 행동·사유를 1:1 병렬 로그(`RuleDriftEvent`)로 기록한다.
   - **시간축 정합 원칙**: 전략별 손절 판정(장중 가격 스톱 vs 일봉 종가 무효화 스톱 + 재난적 갭 보호선)은 진입 전 1:1 고정한다.
3. **물타기 차단 `Add_On_Eligibility` (`PSY-14`)**:
   ```text
   Add_On_Eligibility =
       (price in planned_zone)
       AND (industry_company_thesis == VALID)
       AND (long_term_support == INTACT)
       AND (total_portfolio_risk <= max_tolerable_risk)
   ```
   1개라도 거짓이면 즉시 금지.
4. **감정적 조기 익절 차단 (`PSY-15`)**: 손익창 주시 대신 구조 지표 중심으로 평가; 사전 설계 부분청산/기준청산과 불일치하는 불안 기반 청산을 위반으로 차단·로깅.
5. **시간 도피 차단 (`PSY-10`)**: 단기 스윙 손실을 장기 투자로 재라벨링하는 행위를 차단한다.

### 4.4 청산 직후 · 붕괴일 (Exit / Post-Trade / Collapse Day)
1. **손실 직후 3단계 + `3+1` 재진입 게이트 (`PSY-16`)**:
   - `ReEntry_Allowed = (structural_separation_and_diff>=1) AND (loss_reason_1line_done) AND (cooldown_elapsed) AND (reduced_size_and_not_revenge)`.
   - 복수매매 6단계 전이 체인(`[1.손실]→[2.분노/수치]→[3.목적 왜곡]→[4.탐색/클릭 가속]→[5.예외 허용]→[6.저품질 재진입]`)에서 4~6단계가 아닌 **2~3단계**에서 물리 차단한다.
2. **수익 직후 3단 분기 (`PSY-18`)**: `유지` / `축소` / `중단` + 수익 후 위반 1회 즉시 당일 종료.
3. **붕괴일 5단계 종료 (`PSY-20`)**:
   - 과정 경보: 진입 속도 급증, 계획 외 종목 전환, 손실 후 즉시 탐색, 예외 합리화 증가, 손익/감정 기반 매매, 멈춤=패배 인식.
   - 절차: `(1) 신규 중단 → (2) 보유 포지션 기준 정리 → (3) 화면 닫기/최소화 → (4) 원인 1줄 기록 → (5) 당일 종료 선언`.
   - 기록 양식: `{첫 붕괴 장면, 연쇄 행동, 중단 실패 이유, 반복 감정, 이월 금지 요소, 즉시 수정 구조}`.
   - 차기 거래일: `NEXT_DAY_DEGRADED` 자동 진입.

### 4.5 장후 · 야간 (Post-Close)
1. **장후 4단계 복구 루틴 (`PSY-21`)**: 감정 명명 → 핵심 장면 1개 구조 기록 → 이월 차단 문장 → 차트/일지/검색 종료. **야간 전략 전면 수정 금지**.
2. **결과-준수 분리 매트릭스 (`PSY-22`)**: `(수익|손실) × (준수|부분 위반|명확한 위반)`.
   - 행동 점수화 6항목(진입/손절/보유 기준 유지/손실 후 중지/수익 후 해이 통제/장후 복기) × `{0: 명확한 위반, 1: 부분 준수/흔들림, 2: 준수 완료}`.
   - `수익 × 위반` = 경고 사례(부정 강화 방지, 전략 통계 제외, 위반 제재 동일 적용).
3. **8대 구조 분해 & Violation Tracker (`PSY-23`)**:
   - `{장세, 종목, 진입, 손절, 익절, 비중, 감정, 시간대}` + `{진입 전, 보유 중, 청산 후}`.
   - `ViolationTrackerTuple = {date, violation_type, phase, ticker, pnl_state, psych_state, sanction_applied}`.
   - 4요소 재발 방지 기록: `{장면, 감정, 행동, 개입문장}` + 다중 Why 드릴다운 + `내일 바꿀 행동 1개`.
4. **비거래(No-Trade) 성과 인정 (`PSY-19`)**.

### 4.6 주간 · 월간 진화 루프 (Weekly / Monthly)
1. **3층 리뷰 주기 분리 (`PSY-26`, `PSY-27`, `PSY-28`)**: 일일(실행 질+내일 행동 1개) / 주간(반복 장면 클러스터링·빈도×손상도·횟수 점검) / 월간(정상 실행 매매 전략별 KPI 벡터 → 유지·강화/수정/축소/일시 중단).
2. **문항 개정 매트릭스 (`PSY-27`)**: 자주 틀림 → 추상어 분해·구체화 / 자주 무시 → 위치 이동·압축·삭제·강제 행동 결합 / 미사용 → 루틴·UI 배치 개선 / 위반 → 제재·비중 축소.
3. **1변수 동결 실험 & 1개 행동 1주 교정 (`PSY-26`, `PSY-27`)**: 연패 직후 개정 금지, 표본 부족 시 `'검증 중'` 격리, 교정 우선순위 `f(손상도, 빈도, 타 붕괴 연쇄 유발성)`, 최소 문턱(3분/1줄, 10초 멈춤) 적용.
4. **월간 KPI & 성장 5지표 (`PSY-28`)**: 전략 KPI(`{매매횟수, 승률, 평균수익, 평균손실, 손익비, 최대손실, 연속손실, 규칙준수율, 장세적합성, 감정개입빈도}`) + 행동 성장 지표(`정확성, 안정성, 일관성, 회복력, 자기통제력`).

---

## 5. 인지편향·심리 붕괴 방어 매핑 요약표

| 편향 / 함정 | 주요 탐지 신호 | 기계적 방어 / 연동 규칙 | 대표 ID |
| :--- | :--- | :--- | :--- |
| 조급함 / FOMO / 스캐닝 중독 | '지금 아니면 놓친다', 클릭·종목 전환 가속, 미완성 돌파 추격 | `PSY-06` 멈춤·4대 질문·대체 대기, `PSY-02` 관심군 분리 | `224291192290`, `224379463399`, `224379480360` |
| 희망 / 본전 심리 / 물타기 | '조금만 더/본전만', 하락 중 평균단가 조절 추가매수 | `PSY-13` 무재해석 실행, `PSY-14` Add-On 4조건 | `224291891553`, `224300628855`, `224370613247` |
| 복수매매 (분노·수치심) | 손실 직후 탐색 가속·만회 목적 동일 종목/타 종목 재진입 | `PSY-16` 3+1 재진입 게이트, `PSY-17` Kill-Switch | `224301337713`, `224379473289`, `224382213488` |
| 손실 후 위축 (회피/급발진) | 정상 셋업 과도 확인 마비 → 자책 후 지연 추격 | `PSY-16` 구조 차이 1개+축소 비중 조건부 재진입 | `224288030593`, `224379486218` |
| 과신 / 수익 후 방심 | '감이 왔다/벌었으니 괜찮다', 확인 생략·비중 확대 | `PSY-18` Profit_Protection 3단 분기, `PSY-09` 비중 캡 | `224292920802`, `224379483029`, `224382219781` |
| 불안 / 조기 익절 | 손익창 주시, '불안해서 반만', 정상 눌림 전량 매도 | `PSY-15` 사전 설계 부분청산 분리, 구조 중심 보유 | `224291284187`, `224379470010` |
| 확증편향 / 회의 소멸 | 호재만 수집, 반대 신호 잡음 처리, '무조건/필연' 언어 | `PSY-08` 반대 논리 점검표, `PSY-25` 시장 경보 | `224291220916`, `224300616332`, `224379489966` |
| 사후 서사 / 순환논리 / 패턴 과잉 | '강해서 오른다', 결과 후 꿰맞추기, 미완성 형상 단정 | `PSY-03` 불변 사전 스냅샷, `PSY-24` 4칸 병렬 분리 | `224283700607`, `224283702431`, `224290324570` |
| 결과 편향 / 최근성 / 자기귀인 | 수익 위반 미화, 1~2회 손실 후 전략 폐기/체크리스트 수정 | `PSY-22` 분리 매트릭스, `PSY-26` 표본 검증, `PSY-27` 개정 동결 | `224291681104`, `224301340103`, `224373695592` |
| 시간 프레임 혼선 / 시간 도피 | 단기 손실→장기 투자 전환, 타인 속도 비교 이탈 | `PSY-10` 프레임 고정, `PSY-01` 비교 동기 점검 | `224286821973`, `224291443543`, `224382197648` |
| 형식화(Compliance Theater) / 억제 역설 | 추상어 정당화, 행동 안 바뀌는 체크, '하지 말자' 다짐 | `PSY-07` SCA 3요소, `PSY-06`/`PSY-16` 대체 행동 | `224375417947`, `224375722979`, `224382120424` |
| 일상 결함 / 비교·인정·무료함 | 수면부족·피로, SNS 비교, '증명/지루함' 진입 | `PSY-01` 장전 점검, `PSY-19` 하드캡/No-Trade | `224290657215`, `224290660922`, `224293026232` |
| 장후 반추 / 야간 결심 / 완벽 과부하 | 밤샘 검색·전면 전략 수정, 다수 습관 동시 교정 포기 | `PSY-21` 야간 수정 금지, `PSY-27` 1개 행동 1주 교정 | `224382107489`, `224382170226` |

---

## 6. Python / JSON 구현 인터페이스 스펙 (`is_implementation_interpretation: true`)

> 아래 인터페이스는 임의 수치 기본값을 절대 하드코딩하지 않고 `GuardrailConfig`로 외부 주입한다.

```python
from dataclasses import dataclass
from enum import Enum
from typing import Literal, Optional

class AlarmClass(str, Enum):
    MARKET = "market"
    STRUCTURE = "structure"
    ACCOUNT = "account"
    STATE = "state"

class BehavioralState(str, Enum):
    NORMAL = "normal"
    CAUTION = "caution"
    PROFIT_PROTECTION = "profit_protection"
    COOLDOWN = "cooldown"
    LOCKOUT = "lockout"
    COLLAPSE_DAY_EXIT = "collapse_day_exit"
    NEXT_DAY_DEGRADED = "next_day_degraded"

class ActionBranch(str, Enum):
    PASS = "PASS"
    HOLD = "HOLD"
    ABORT = "ABORT"
    REDUCE = "REDUCE"
    COOLDOWN = "COOLDOWN"

@dataclass(frozen=True)
class GuardrailConfig:
    # 모든 수치는 unfixed_parameters 해소 및 CIO 승인 후 외부 YAML/JSON에서 주입
    risk_limit_per_trade_pct: Optional[float]
    daily_loss_limit_pct: Optional[float]
    consecutive_loss_caution_count: Optional[int]   # N1
    consecutive_loss_lockout_count: Optional[int]   # N2
    max_daily_trades: Optional[int]
    max_watchlist_size: Optional[int]
    post_loss_cooldown_spec: Optional[str]          # 스윙 세션 단위 vs 분 단위
    opening_no_chase_window_min: Optional[int]

@dataclass(frozen=True)
class PreEntrySnapshot:
    timestamp_kst: str
    ticker: str
    strategy_id: str
    timeframe_tag: Literal["swing_daily", "multi_day", "other"]
    stop_mode: Literal["price_hard_stop", "daily_close_invalidation_plus_disaster_stop"]
    stop_price: float
    entry_reason_1line: str
    observable_facts: list[str]
    interpretation: str
    counter_thesis_1line: str
    invalidation_condition: str
    confirm_condition: str
    motive_market_vs_impulse: Literal["market_basis", "revenge", "fomo", "recognition", "boredom", "fatigue"]
    behavior_signals_triggered: list[str]
    pipeline_6_gates_pass: tuple[bool, bool, bool, bool, bool, bool]
    entry_gate_5_pass: bool
    pause_4q_pass: bool
    proposed_weight_pct: float
    stop_distance_pct: float
    immutable: bool = True

@dataclass(frozen=True)
class RuleDriftEvent:
    timestamp_kst: str
    ticker: str
    original_rule_text: str
    proposed_rule_text: str
    reason_text: str
    same_if_flat_test_passed: bool
    drift_flagged: bool

@dataclass(frozen=True)
class ViolationTuple:
    date: str
    violation_type: Literal[
        "stop_miss", "chase_entry", "oversize",
        "pre_open_skip", "revenge_trade", "unplanned_addon",
        "early_emotional_exit", "timeframe_drift", "rule_drift"
    ]
    phase: Literal["pre_open", "open", "am", "pm", "post_close"]
    ticker: str
    pnl_state: Literal["win", "loss", "flat", "unentered"]
    psych_state: Literal["impatience", "overheat", "hesitation", "revenge", "avoidance"]
    sanction_applied: str

@dataclass(frozen=True)
class TradeComplianceRecord:
    trade_id: str
    pnl_outcome: Literal["win", "loss", "flat"]
    compliance: Literal["compliant", "partial_violation", "clear_violation"]
    behavior_scores_0_2: dict[str, Literal[0, 1, 2]]  # 6항목 독립 채점
    axis_8_tags: dict[str, str]
    post_4_fields: dict[Literal["scene", "emotion", "action", "intervention"], str]
    next_day_one_fix: str
    # 수익 × 위반은 경고 사례로 자동 태깅, 전략 성과 모수에서 제외
    is_lucky_violation_warning: bool

def evaluate_pre_entry_gate(
    state: BehavioralState,
    snap: PreEntrySnapshot,
    cfg: GuardrailConfig,
    is_risk_reducing_exit: bool,
) -> tuple[ActionBranch, list[AlarmClass], list[str]]:
    # 청산/리스크 축소 주문은 항상 무마찰 즉시 집행 예외 (PSY-11, PSY-17)
    if is_risk_reducing_exit:
        return ActionBranch.PASS, [], ["risk_reducing_exit_bypass"]

    alarms, reasons = [], []
    if state in {BehavioralState.LOCKOUT, BehavioralState.COLLAPSE_DAY_EXIT, BehavioralState.COOLDOWN}:
        return ActionBranch.ABORT, [AlarmClass.ACCOUNT, AlarmClass.STATE], [f"blocked_by_state:{state.value}"]
    if cfg.risk_limit_per_trade_pct is None:
        return ActionBranch.HOLD, [AlarmClass.ACCOUNT], ["unfixed_param:risk_limit_per_trade_pct"]
    if not snap.entry_reason_1line or not snap.counter_thesis_1line or not snap.invalidation_condition:
        alarms.append(AlarmClass.STRUCTURE); reasons.append("incomplete_immutable_snapshot")
    if snap.motive_market_vs_impulse != "market_basis" or snap.behavior_signals_triggered:
        alarms.append(AlarmClass.STATE); reasons.append("impulse_or_behavioral_signal")
    if not all(snap.pipeline_6_gates_pass) or not snap.entry_gate_5_pass:
        alarms.append(AlarmClass.STRUCTURE); reasons.append("pipeline_or_entry_gate_5_failed")
    if not snap.pause_4q_pass:
        alarms.append(AlarmClass.STATE); reasons.append("pause_4q_failed")
    if snap.proposed_weight_pct * snap.stop_distance_pct > cfg.risk_limit_per_trade_pct:
        alarms.append(AlarmClass.ACCOUNT); reasons.append("exceeds_risk_limit_per_trade_pct")
    if alarms:
        return ActionBranch.HOLD, list(dict.fromkeys(alarms)), reasons
    if state in {BehavioralState.CAUTION, BehavioralState.PROFIT_PROTECTION, BehavioralState.NEXT_DAY_DEGRADED}:
        return ActionBranch.REDUCE, [AlarmClass.ACCOUNT], [f"reduced_sizing_state:{state.value}"]
    return ActionBranch.PASS, [], ["all_gates_passed"]
```

---

## 7. 실패 상태 · 한계 · 검증 주의사항

1. **미확정 파라미터 주입 누락(Fail-Closed)**: `GuardrailConfig`의 필수 임계치가 `None`일 때 진입 게이트는 기본 `HOLD`로 닫힌다(임의 추정값 자동 대입 금지).
2. **단타 예시의 스윙 무단 이식 금지**: `10초`, `1/3/5/10/15/20분`, `시초 5/10/30분`, `하루 3/10회`는 원문 교육 예시다. MNF 스윙 적용 시 세션·일봉 단위로 재보정해야 한다.
3. **종가 기준 스톱 vs 장중 갭/폭락**: 종가 판정 스윙 전략도 장중 재난적 갭 하락 및 계좌 한도 초과에 대한 하드 보호선(`disaster_stop` / `daily_loss_limit_pct`) 설계 여부를 CIO가 별도 확정해야 한다.
4. **LLM 판정 의존 리스크**: `PSY-08`, `PSY-22`~`25`는 `llm_judgment` 계층으로 단독 진입 허가·면제 권한을 가지지 못하며, 최종 게이트는 결정론적 `rule_engine`이 집행한다.
5. **절단 미수신 영역 검증**: `chunk_014~015`, `chunk_036~038` 후반 및 `chunk_039` 이후 전체 원문을 후속 통합 시 재검증해야 한다.

---

## Section 9. 6도메인 × 4계층 권한 배분, `Executable Scenario IR` 매핑 및 캘리브레이션 원장

### 9.1 6개 도메인 전원 × 4계층 의사결정 권한 배분표

4계층 권한 정의:
- **`rule_engine` (RE)**: 결정론적 게이트·수식·하드 가드레일·결측 차단·상태 전이 강제(사람·LLM 감정적 우회 차단).
- **`quant_backtest` (QB)**: 표본 분리(OOS)·기대값/분포·장세-전략 적합성·절제(Ablation)·단일 변수 검증.
- **`llm_judgment` (LLM)**: 뉴스/공시/주석 본문 파싱, 산업/밸류체인/거시 경로 추론, M/N/F 구조화 복기, 반대 가설 점검(수치 임계값 임의 생성 금지, 누락 시 `UNKNOWN`/`MISSING`).
- **`cio_override` (CIO)**: 일정·생존 계약·위험 예산·전략 승격/중단·예외 분리 승인(단, 하드 `LOCKOUT`/안전핀 무효화는 원칙 차단).

| 도메인 (정식 키 / 문서) | 총 규칙 (`R`) | 가드레일 (`G`) | 미확정 파라미터 (`U`) | 충돌 (`C`) | `rule_engine` (RE) | `quant_backtest` (QB) | `llm_judgment` (LLM) | `cio_override` (CIO) | 핵심 대표 코드 범위 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| **`market_regime`** (D3) | 35 | 13 | 11 | 8 | 15 (42.9%) | 6 (17.1%) | 11 (31.4%) | 3 (8.6%) | `MR-01`~`MR-35` (2축 모델, 8장세, 폭/확산, 돌파 2실패 잠금, 대외 전이) |
| **`fundamentals_valuation`** (D4) | 31 | 12 | 18 | 9 | 13 (41.9%) | 3 (9.7%) | 13 (41.9%) | 2 (6.5%) | `FV-01`~`FV-31` (감사의견/연결 우선, 3표/현금흐름, 유형별 멀티플, 공시 원문) |
| **`technicals_execution`** (D5) | 47 | 28 | 24 | 17 | 38 (80.9%) | 3 (6.4%) | 5 (10.6%) | 1 (2.1%) | `TECH-01`~`TECH-47` (MTF 3역할, 박스/돌파/눌림, 갭/호가/체결, 6단 진입, 3차원 청산) |
| **`swing_core_routine`** (D6) | 57 | 24 | 30 | 14 | 37 (64.9%) | 2 (3.5%) | 11 (19.3%) | 7 (12.3%) | `SCR-01`~`SCR-57` (6교시 FSM, 직장인 비동기 이중 창, 강제제외, 3중 한도, 이중 맹검 복기) |
| **`risk_validation_review`** (D7) | 30 | 14 | 15 | 10 | 20 (66.7%) | 4 (13.3%) | 3 (10.0%) | 3 (10.0%) | `RVR-01`~`RVR-30` (역산 사이징, 서킷브레이커, 래칫, 5우선순위 청산, OOS/단순화) |
| **`psychology_guardrails`** (D8) | 28 | 22 | 17 | 11 | 20 (71.4%) | 1 (3.6%) | 5 (17.9%) | 2 (7.1%) | `PSY-01`~`PSY-28` (장전 점검, 추격 차단, 마찰 비대칭, `LOCKOUT`, 헌법 6대 질서) |
| **합계 (6개 도메인 전원)** | **228** | **113** | **115** | **69** | **143 (62.7%)** | **19 (8.3%)** | **48 (21.1%)** | **18 (7.9%)** | Aside `G00~G06`/`H01~H05`/`A01~A02`는 **기계적 집행=RE**, **상위 입력=4계층 분업** |

> **권한 설계 핵심 시사점**: 전체 228개 규칙 중 **`62.7%`(143건)가 `rule_engine`의 결정론적 차단/전이**, **`21.1%`(48건)가 `llm_judgment`의 비정형 맥락 해석**, **`8.3%`(19건)가 `quant_backtest`의 표본/분포 검증**, **`7.9%`(18건)가 `cio_override`의 거버넌스·계약 승인**으로 배분된다. 실행 기술(`technicals_execution` 80.9% RE)과 심리 가드레일(`psychology_guardrails` 71.4% RE)은 강제 기계화가 핵심이고, 기업·거시 해석(`fundamentals_valuation` 41.9% LLM, `market_regime` 31.4% LLM)은 구조화된 결측 방어(`UNKNOWN`/`MISSING`) 하의 LLM 보조가 핵심이다.

---

### 9.2 `docs/17` `Executable Scenario IR` 4대 컴파일 타깃 1:1 통합 매핑표

`docs/17`의 단일 실행 중간표현(`Executable Scenario IR`: 가설·셋업·트리거·무효·위험·만료, `One IR -> 4 Targets`)에 Aside v1.0.0(`G00~G06`, `H01~H05`, `A01~A02`, `P01~P08`) 및 6도메인 규칙을 매핑해 6개 분절 포맷(`MNF Draft JSON`, `Qlib/LEAN YAML`, `strategy_engine.py`, `mnf_observer.py`, `kis_contract.py`, `mnf_review.py`)의 수동 번역을 제거한다.

| IR 컴파일 타깃 (`docs/17`) | 컴파일 대상 산출물 | Aside v1.0.0 게이트 / 패턴 매핑 | 6도메인 핵심 규칙 바인딩 | 필수 불변식 / Parity 조건 |
| --- | --- | --- | --- | --- |
| **1. `Quant Compiler`** (Stage 2) | `Qlib` 피처·`LGBMRanker`/`Ridge`·`LEAN` 백테스트·시작일 롤링 민감도·Ablation | **`G01` (`strategy_ok`)**, **`G03` (`daily_structure_ok`)**, **`G04` (`P01~P08` 술어 & 임계값 검증)**, `research.stages` (`DEFINED → HISTORICAL_REVIEW → OUT_OF_SAMPLE`) | `MR-06/15/16/30/31/32`, `FV-11/15/23`, `TECH-19/44`, `SCR-51/52`, `RVR-20~23`, `PSY-26` | `as_of_universe`(상장폐지·정지 포함), `observed_at <= known_at <= as_of`, `signal_bar_close_same_bar_fill = false`, 비용·세금·슬리피지 반영, 단일 변수 변경 |
| **2. `Live Detector`** (Stage 1→3 전단) | KRX 전종목 스캔·MTF 3역할·셋업/트리거 실시간 판독 (`KIS WS` 47필드 확장 시 동일 피처 재사용) | **`G01` (`market_ok`)**, **`G02` (`sector_ok`, `liquidity_ok`, `invalidation_clear`)**, **`G03`**, **`G04` (`P01~P08`, 기본 `P01` 활성)**, **`H02`~`H05` 신호 감지** | `MR-01~05/08~14/26/28`, `FV-01~04/07/09/12/14/18/22/27/30/31`, `TECH-01~35`, `SCR-11~26/31/32` | 백테스트와 **동일 코드·피처 정의(Parity 100%)**, `fresh=false` 전파 시 신규·추가 차단, 미설정 임계값 `null` 유지(추론 금지), `order_authorized = false` 유지 |
| **3. `Execution State Machine`** (Stage 3) | `approval_ledger` HMAC 예산·`kis_contract`·조건부 이행·대사·단조 트레일링·부분 체결/청산 | **`G00` (`stop_new_risk`)**, **`G01` (`schedule_ok`)**, **`G05` (`entry_in_range`, `cancel_clear`, `exit_defined`, `gap_plan_defined`)**, **`G06` (정수 수량 상한)**, **`H01`~`H05` (독립 보호 우선)**, **`A01`~`A02` (추가 진입 위임)**, **`16`상태 전이** | `TECH-36~42/46/47`, `SCR-04/27~30/33~45/54~57`, `RVR-01~18/30`, `PSY-01~21` | `3대 생존 안전핀`(1R/노출+Kill-Switch, POST 1회/대사 우선, 자격증명 격리·CIO 승인), 원 단위 `safe integer`, `new_stop >= old_stop`, 다중 계획 예산 사전 예약/해제, `UNKNOWN` 시 보호주문 취소 금지 |
| **4. `Attribution & Evolution`** (Stage 4→5) | 조항별 결과 귀속·`M/N/F` 복기·`Lessons Learned`·Hermes→`agy` 개발 백로그(자가 코드 수정 금지) | **`record_contract` (공통 키·`evidence`·`source_ids`)**, **`research.stages` (`PAPER → HUMAN_APPROVAL`)**, 초기 고정 `1R` 정규화 및 4분류(정상손실/실행오류/전략-장세 부적합/규칙 공백) | `MR-33~35`, `FV-13/26/28/29`, `TECH-43/45`, `SCR-46~53`, `RVR-11/24~29`, `PSY-22~25/27/28` | `process_score_locked=true` 선채점 후 손익 공개(이중 맹검), 승률/수익률과 준수율 분리, 초기 `1R` 부재 시 사후 가정 금지, `READ_ONLY_INTRADAY` 변경 격리 |

---

### 9.3 Aside `profile_required` 15개 & 6도메인 미확정 파라미터(`115`개) 캘리브레이션 원장

> **`defaults_do_not_set_numeric_thresholds = true`**: 아래 항목들은 정책·프로필이 채워지기 전까지 어떤 임의 기본값도 코드에 하드코딩하지 않는다. 결측 시 관련 게이트 조건은 `null`(`UNKNOWN`/`WATCH`)로 판정하며, `profile_missing` 상태에서는 신규 위험이 비활성화된다.

#### A. Aside `profile_required` 15개 정본 항목

| # | `profile_required` 키 | 의존 게이트 / 모듈 | 대응 6도메인 미확정 파라미터 대표 키 (`U` 클러스터) | 확정 권한 & 캘리브레이션 방법 |
| ---: | --- | --- | --- | --- |
| 1 | `enabled_patterns` | `G04` (`P01~P08`) | `missing_33_methods_and_krx_flow_specs` | 출발값 `["P01"]`, 나머지는 `OUT_OF_SAMPLE → PAPER → HUMAN_APPROVAL` 후 `cio_override` 승격 |
| 2 | `market_regime_policy` | `G01` (`market_ok`) | `regime_classification_breadth_and_diffusion_thresholds`, `trend_confirmation_min_days_and_pullback_tolerance_pct`, `closing_strength_and_next_day_retention_ratio`, `market_6axis_regime_grade_thresholds`, `regime_tier_and_condition_degradation_cutoffs` | `quant_backtest` 분포 점검 + CIO 국면 정의 확정 |
| 3 | `max_data_age_by_timeframe` | 전 경로 `fresh` 계약 | `intraday_3_check_timestamps_kst`, `session_window_boundaries` | `rule_engine` 기술 SLA (봉 마감·지연 허용 초/분) 확정 |
| 4 | `trading_calendar` | `record_contract`, `G01`, `H*` | `office_worker_routine_timestamps`, `intraday_time_window_gates_krx` | KRX 공식 세션·휴장·단축 거래 캘린더 고정 |
| 5 | `pattern_thresholds` | `G04` (`P01~P08` 술어) | `pullback_depth_and_duration_max`, `sr_reaction_zone_width_and_touch_cap`, `volume_surge_dryup_and_3step_ratios`, `ma_lookback_and_disparity_band`, `reclaim_and_fakeout_grace_window`, `sideways_box_window_and_strategy_fit_sample_cutoffs` | `Quant Compiler` OOS 탐색/검증(탐색 구간 오염 금지), 미설정 시 `null` |
| 6 | `session_and_schedule` | `G01` (`schedule_ok`) | `routine_duration_and_watchlist_caps`, `office_worker_routine_timestamps`, `opening_no_chase_window_minutes`, `watchlist_tier_cap`, `candidate_7axis_rubric_and_top_cap` | `cio_override` 직장인 실제 일정 기반 보수적 선언(`SCR-02`) |
| 7 | `risk_budget` | `G06` (`1R` 예산) | `default_risk_per_trade_pct`, `per_trade_risk_limit_pct_and_amount`, `position_tier_weights_and_1R_pct`, `risk_limit_per_trade_pct`, `market_risk_factor_by_grade`, `personal_state_factor_scale` | `cio_override` 원화 안전 정수 예산 확정(예시값 `160,000원`은 문서 예시일 뿐 확정값 아님) |
| 8 | `account_exposure_limit` | `G06` (`exposure_cap_qty`), `A01` | `max_exposure_positions_and_sector_cap`, `max_concurrent_holdings_and_gap_risk_cap`, `position_scaling_factors_and_caps`, `event_gap_assumption_and_risk_cap` | `cio_override` + 장기 보유분 합산 기준 명시 |
| 9 | `sector_exposure_limit` | `G06`, `A01` | `max_exposure_positions_and_sector_cap`, `theme_diffusion_and_leader_rank_criteria` | `cio_override` (동시 하락 상관군 합산 기준 포함) |
| 10 | `liquidity_policy` | `G02`, `G06` (`liquidity_cap_qty`) | `liquidity_persistence_and_turnover_exhaustion_cutoffs`, `leader_and_turnover_floor_thresholds`, `orderbook_liquidity_floor_and_slippage`, `min_liquidity_and_slippage_budget`, `min_liquidity_trading_value_and_kill_switch_cutoffs`, `turnover_persistence_and_liquidity_threshold` | `quant_backtest` 호가 깊이/회전율 분포 + 슬리피지 한도 기준 확정 |
| 11 | `price_and_tick_policy` | `G05`, `G06` (`positive_tick_rounded`) | `entry_zone_width_and_stop_buffer`, `late_chase_max_distance`, `max_stop_distance_and_min_rr_ratio`, `min_rr_ratio`, `gap_size_thresholds`, `upper_wick_and_churn_ratio` | KRX 가격대별 호가 단위 테이블 정본 반영 + 추격 허용 거리 확정 |
| 12 | `stop_mode` | `G05`, `H01~H02` | `stop_loss_pct_and_latency_limit`, `time_stop_limit_by_setup`, `time_stop_horizon_days`, `swing_time_stop_days`, `trailing_stop_method_and_params`, `swing_horizon_and_disaster_stop_spec`, `partial_tp_ratios_and_giveback_cap`, `tranche_entry_and_exit_split_ratios`, `target_r_anchor_multiples`, `min_hold_window_and_take_profit_split_ratio` | `INTRADAY` 또는 `CLOSE_CONFIRMED` 선택(`actual_protective_stop_separate = true` 고정) |
| 13 | `portfolio_pause_policy` | `G00` (`stop_new_risk`) | `daily_loss_limit_stop_cap_and_exit_targets`, `account_loss_limits_and_streak_halt`, `daily_and_period_loss_limits_and_cutoff_pct`, `daily_and_weekly_loss_limit_pct`, `consecutive_loss_and_rule_violation_halt_counts`, `consecutive_loss_and_same_ticker_limits`, `post_loss_cooldown_and_standdown_thresholds`, `cooldown_duration`, `cooldown_durations_and_blackout_windows`, `swing_cooldown_and_pause_durations`, `fomo_miss_cooldown_minutes`, `post_profit_throttle_thresholds`, `post_win_profit_protection_thresholds`, `reentry_cooldown_window`, `max_daily_and_weekly_trade_counts`, `futures_shock_and_breadth_thresholds`, `overheat_fx_speed_and_macro_stress_thresholds` | `cio_override` 최악 구간 사전 계약(`RVR-08`) + `rule_engine` 번복 불가 `LOCKOUT` |
| 14 | `fee_tax_and_slippage_model` | `G06` (`estimated_cost`, `modeled_slippage`), `Quant Compiler` | `stop_distance_cost_buffer_and_min_rr`, `min_liquidity_and_slippage_budget`, `orderbook_liquidity_floor_and_slippage` | KRX 현행 수수료·세금 + 보수 반올림, 이중 계상 금지 검증 |
| 15 | `validation_accept_reject_criteria` | `research.stages`, `G01` (`strategy_ok`) | `min_expectancy_sample_size`, `rule_change_min_sample_size`, `validation_sample_size_oos_split_and_freeze_duration`, `min_validation_sample_and_verification_window`, `checklist_counts_scoring_thresholds_and_time_grades`, `behavior_score_cutoff_and_weights`, `checklist_scoring_and_audit_lookback`, `double_blind_review_masking_schema_and_batch_size`, `error_priority_formula_weights`, `exit_5priority_canonical_ordering_and_tiebreak`, `role_taxonomy_final_policy` | `quant_backtest` + `cio_override` 사전 동결(결과 확인 후 사후 조정 금지) |

#### B. 보조 맥락(D4 `fundamentals_valuation`) 미확정 파라미터 클러스터 (`18`개 U 요약)
- 재무 건전성·질적 경계: `ar_inventory_growth_divergence_threshold`, `ocf_to_operating_profit_conversion_floor`, `short_term_liquidity_cash_buffer_ratio`, `sector_adjusted_leverage_and_icr_cutoffs`, `related_party_and_customer_concentration_limit`, `low_quality_asset_share_limit`, `contingent_liability_materiality_threshold`, `fundamental_trend_lookback_and_turnaround_quarters`, `deficit_cash_runway_months_floor`, `financial_red_flag_thresholds`(D6).
- 밸류에이션·이벤트 반응: `dcf_terminal_value_share_and_g_cap`, `valuation_margin_of_safety_band`, `valuation_expectation_gap_metric`, `contract_disclosure_materiality_ratio`, `dilution_and_lockup_overhang_absorption_threshold`, `post_event_gap_retention_and_volume_decay_cutoff`, `peer_multiple_band_lookback_and_outlier_rule`, `pre_event_runup_priced_in_window`, `earnings_reality_ocf_and_valuation_gap_cutoffs`(D3), `news_persistence_and_theme_score_thresholds`(D6).
- **적용 원칙**: 위 D4 파라미터는 자동 매수 허가가 아니라 **`G02` 결격 제외 및 후보 우선순위 보조**에만 사용한다(장기 가치가 매력적이어도 일봉 스윙 종료 기준 변경 금지).

#### C. 과거 Phase 1 인라인 절단 메모리 항목 해소 상태
- D3 `truncated_source_chunks_pending_review`, D5 `chunk026_6gate_and_part2_tail_sources`, D6 `truncated_primary_chunks_gap`, D7 `truncated_payload_missing_chunks_and_articles`, D8 `truncated_primary_sources_unverified_tail` (Phase 1 인라인 프롬프트 상한 `757`편)은 **Aside v1.0.0의 `6,744 / 6,744` 전문 정독(`full_text_reviewed`, 미열람 `0`편)으로 원문 커버리지 보완이 완료**되었다. 다만 개별 도메인 세부 문턱값의 수치 캘리브레이션은 별도 표본 검증 과제로 유지한다.

---

## Section 10. 코드 AST 갭 대조, 공백·맹점 합류점 매트릭스 및 `/grill-me` 인터뷰 안건

### 10.1 AST(`research/` 13개 모듈) vs 통합 MNF v1.0.0 + 6도메인 명세 정밀 갭 대조표

> **검증 범위 고지**: 아래 비교는 제공된 `research/` 13개 모듈의 AST 함수·클래스 시그니처와 Aside `MNF_rules.json`·6도메인 요약본의 대조다. 본 프롬프트에 모듈 내부 구현 본문은 미포함이므로, 시그니처로 확인 불가한 세부 분기 로직은 **“본문 대조 필요”**로 구분한다.

| 모듈 (`research/`) | 현재 AST 확인 시그니처 | Aside v1.0.0 / 6도메인 대응 영역 | 확인된 갭 (Missing / Drift) | 권장 조치 (IR 통합 방향) |
| --- | --- | --- | --- | --- |
| `mnf.py` | `add_commands`, `run`, `main` | CLI 진입점 (`brief`, `day`, `options`, `decision` 등) | 3경로(`new_risk`/`existing_position`/`add_risk`) 라우트 선택 및 `profile_id`·`rule_version`·`as_of` 공통 계약 노출 여부 본문 대조 필요 | `eval-route`, `validate-ir`, `compile-ir` 서브커맨드 통합 검토 |
| `mnf_decisions.py` | `exceptions`, `requests`, `compare`, `validate` | `G05`/`G06` 사람 검토, `RVR-11` 예외 분리 로깅, `SCR-55` 장중 변경 차단 | `REVIEW_*` vs `UNKNOWN` vs `MANUAL_RISK_REVIEW` 16상태 분기, `process_score_locked` 이중 맹검 잠금 및 예외 사유 불변 기록 확인 필요 | 예외 요청을 일반 위반 후보로 분리 저장(`RVR-11`)하고 `order_authorized=false` 하드 가드 유지 |
| `mnf_operations.py` | `freeze`, `record`, `day_view`, `options`, `briefing`, `week` | `S0~S6W` 루틴, 주간/장전/장중/장후 비동기 창, `SCR-04/34/46/47/54` | 원형 타임스탬프(`observed_at <= known_at <= as_of`), `UNVERIFIED_BACKFILL` 태깅, `READ_ONLY_INTRADAY` 쓰기 거부 및 `lot_exact_cost` 해시 검증 부재 가능성 | append-only 사건 원장(`판단/주문시도/체결/재평가/청산/복기`) 분리 및 `plan_sha256` 동결 강화 |
| `mnf_prep.py` | `market_survey`, `screen_symbols`, `build_plan_draft`, `draft_plan_from_spec`, `save_prep_artifact` | Stage 1 `Scenario Draft`, `G01~G05`, `P01~P08` 초안 생성 | `Executable Scenario IR` 단일 스키마 부재(`MNF Draft JSON` 별도 분절), `G00`·`gap_plan_defined`·`FV-01~04` 강제 제외 바인딩 및 `tier_cap` 누락 가능성 | `draft_plan_from_spec`를 `Executable Scenario IR` 생성기로 승격, `P01` 외 패턴 `default_enabled=false` 강제 |
| `mnf_review.py` | `error_severity`, `analyze_week` | 복기·M/N/F·결과×과정 2×2(`SCR-48`, `RVR-26/27`, `PSY-22/23`) | `1R` 정규화 시 초기 `1R` 부재 사례 사후 가정 금지 규칙, 4분류(정상손실/실행오류/전략-장세 부적합/규칙 공백), `Post_Fix1_Carried_To_Next_Pre` 검증 확인 필요 | `Attribution & Evolution` 타깃으로 확장, 조항별 결과 귀속 + `HALT` 자동 승격 판정 통합 |
| `mnf_rules.py` | `positive_int`, `nonnegative_decimal`, `price`, `plan_risk`, `size_long_plan`, `check_protection_ratchet`, `portfolio_risk_summary`, `classify_exit_priority` | Aside `G00~G06`, `H01~H05`, `A01~A02`, `16`상태, `G06` 수량 계약 | **핵심 드리프트 지점**: ① `nonnegative_decimal` vs Aside의 **safe integer**(`estimated_cost`, `modeled_slippage`, `risk_budget`) 및 보수적 올림 정합 ② `G00` 최우선 중단 게이트, `G04` 8패턴 `pattern_require_all`, `A01~A02` 추가 진입 위임 게이트, `16`상태/3값(`true/false/null`) 디스패처 시그니처 미확인 ③ **다중 신규 계획 예산 사전 예약·해제** 함수 부재 ④ `classify_exit_priority`와 `H01~H05` 5우선순위 및 `MANUAL_RISK_REVIEW` 1:1 정합 대조 필요 | Aside v1.0.0 `MNF_rules.json` 57개 판정 벡터 + 12,400개 수량 경계 검사를 `pytest` 회귀 세트로 이식해 정본화 |
| `mnf_screen.py` | `validate_daily_csv`, `parse_min_turnover`, `market_metrics`, `candidate_metrics` | `G01`(시장 폭·거래대금), `G02`(유동성·상대강도), `MR-04/16`, `TECH-03` | `fresh=false` 및 `max_data_age_by_timeframe` 시효 검증, `as_of` 미래 정보 차단(`observed_at <= known_at <= as_of`), 상장폐지·거래정지 포함 PIT 유니버스 및 `FV-01~04` 재무 결격 축 부재 | PIT 유니버스 검증과 거래대금 체류성·회전율 필터를 `Live Detector`·`Quant Compiler` 공통 피처로 통합 |
| `mnf_structure.py` | `analyze_daily_structure` | `G03`(일봉 우선), `G04`(`P01~P08`), `TECH-05~22` | 단일 일봉 분석 함수만 존재 — **주봉 배경/하위봉(60분 등) 3역할 MTF 필수 바인딩(`TECH-05/06`)** 및 `P02~P08` 개별 술어 함수, `future_pivot` 차단 확인 필요 | MTF 3역할 컨텍스트와 `P01~P08` 술어 모듈을 `Executable Scenario IR` 공통 라이브러리로 확장 |
| `mnf_workflow.py` | `_View[rows_at, latest, human]`, `replay`, `main` | 시점 재생(`observed_at <= known_at <= as_of`), `HISTORICAL_REVIEW` | `signal_bar_close_same_bar_fill = false` 물리 차단, `fresh=false` 전파 및 16상태·`57`벡터 리플레이 어댑터 정합성 본문 대조 필요 | `replay`를 `L1~L8` Parity 자가검증 및 Aside 57벡터 실행 하네스로 확대 |
| `approval_ledger.py` | `init_ledger`, `create_draft`, `validate_draft`, `sign_approval`, `revoke_approval`, `engage_kill_switch`, `release_kill_switch`, `verify_chain`, `authorize_execution_intent` | `docs/17` 3대 생존 안전핀 ①·③, `G00` Kill-Switch, HMAC 해시 체인 | **핵심 미연결 갭**: ① `approval_ledger`의 `engage_kill_switch` ↔ `G00 stop_new_risk` 자동 연동 미확인 ② `Strategy-Scoped Mandate`(`0.25R` 탐색 등 예산 단위 위임) 스키마 부재 ③ 다중 신규 계획 **예산 사전 예약·해제(Reservation)** 트랜잭션 부재 | `approval_ledger`를 `Execution State Machine`의 유일한 실행 권한 게이트로 고정하고 예약/해제 원자 연산 추가 |
| `kis_contract.py` | `OfflineLockError`, `ContractViolationError`, `PaginationStalledError`, `ReconciliationRequiredError`, `ReconciliationRegressionError`, `KISContractExecutor`, `build_*_request` | `docs/17` 3대 생존 안전핀 ②, `Execution State Machine`, `SCR-44` | 현재 오프라인 락 구조(`OfflineLockError`)로 실거래 차단 상태(정본 03 준수). 향후 통합 전 **미체결 잔존 시 `trade_closed` 차단(`SCR-44`), 부분 체결 시 실제 수량/잔여 예약 분리, 재시작 복구, 멱등 중복 주문 방지, 호가 틱 반올림(`price_and_tick_policy`)** 및 대사 회귀 검증 필요 | 브로커 연동은 별도 CIO 승인 전 금지 유지. 오프라인 모의 하네스에서 부분 체결·페이지네이션 정체·대사 실패 시나리오 검증 강화 |
| `strategy_engine.py` | `evaluate_trend_regime`, `rank_relative_strength`, `evaluate_mean_reversion`, `compute_volatility_target_weight`, `compute_trailing_stop`, `evaluate_pyramid_add`, `resolve_portfolio_allocation` | `Quant Compiler`, `P01~P08`, `A01`, `H03/H04`, `TECH-41` | **정본 드리프트 고위험**: ① `compute_volatility_target_weight`와 Aside `G06` 손절폭 역산 정수 수량식 간 이원화 ② `evaluate_pyramid_add`가 `A01` 4요건(`thesis_intact`, `new_confirming_evidence`, `combined_risk_acceptable`, `protection_not_weakened`) + `A02` 위임을 모두 강제하는지 미확인 ③ `compute_trailing_stop`의 단방향 래칫(`new_stop >= old_stop`) 및 `evaluate_mean_reversion`의 하락장 물타기 차단 정합 대조 필요 | 별도 엔진 로직을 `Executable Scenario IR` 컴파일러 출력으로 일원화해 백테스트↔실전 Parity 100% 보장 |
| `telemetry.py` | `compute_operational_kpis` | `RVR-21/22/24`, `SCR-48/49`, `Attribution & Evolution` | 1R 기대값, 최대 낙폭, 연속 손실, 수익 집중도, 체결 불일치, 채택률(기회 대비 진입), **과정 준수율 vs 승률 분리 KPI** 및 직장인 반복 가능성 지표 완비 여부 확인 필요 | 6도메인 복기·검증 KPI(승률/수익률과 준수율 분리, 실행 지연, 갭 슬리피지 편차) 표준 대시보드 스키마로 확장 |

---

### 10.2 `docs/17` 6대 본체 공백 & AlgoLab 8대 KIS 맹점 합류점 매트릭스

> **자료 경계 명시**: 본 프롬프트에는 `docs/17`의 `§0 ~ §1.1` 컴팩트 개요만 포함되었고, **“docs/17 6대 본체 공백”의 원문 제목 6건과 “AlgoLab 8대 KIS 맹점” 원문 목록 8건은 본 입력에 미포함**이다. 따라서 임의의 원문 문장을 날조하지 않고, 본 입력에서 **직접 확인된** ① `docs/17` §0~§1.1 병목·안전핀·제약, ② Aside v1.0.0 `verification.excluded`·§8 구현 우선순위, ③ `research/` 13개 모듈 AST 클래스/예외(`OfflineLockError`, `PaginationStalledError`, `ReconciliationRequiredError`, `ReconciliationRegressionError` 등), ④ 6도메인 핵심 가드레일을 기준으로 합류점을 구조화한다. *(원문 6건·8건 대조표 확정 시 아래 슬롯 ID에 1:1 매핑 갱신 필수)*

| 구분 | 확인된 공백 / 맹점 합류 축 (입력 근거 기반) | Aside v1.0.0 교차점 | 6도메인 보강 규칙 | 현행 AST 대응 / 잔여 과제 |
| --- | --- | --- | --- | --- |
| **본체 공백 축 1** | **6개 포맷 분절** (`MNF Draft JSON` · `Qlib/LEAN YAML` · `strategy_engine.py` · `mnf_observer.py` · `kis_contract.py` · `mnf_review.py`) | `MNF_rules.json`은 계약 명세일 뿐 백테스트/실행 코드 미통합 | `SCR-54`(해시 무결성), `TECH-46`(원본 훼손 반려) | `Executable Scenario IR` 단일 컴파일러 신설(`One IR -> 4 Targets`) |
| **본체 공백 축 2** | **외부 데이터 신선도·시점 역전 검증 미포함** (`verification.excluded`: 외부 데이터 신선도 계산) | `observed_at <= known_at <= as_of`, `fresh=false` 계약 | `RVR-19`, `SCR-34`, `MR-01` | `mnf_screen.py`·`mnf_workflow.py` 시효/세션 캘린더 검증기 구현 |
| **본체 공백 축 3** | **패턴·정책 임계값 미확정** (`profile_required` 15개, `verification.excluded`: 임계값 자동 산정) | `defaults_do_not_set_numeric_thresholds = true` | 6도메인 미확정 파라미터 `115`개 | CIO `/grill-me` 동결 + `OUT_OF_SAMPLE` 캘리브레이션 전 `P02~P08` 비활성 유지 |
| **본체 공백 축 4** | **다중 신규 계획 계좌 예산 사전 예약·해제 미구현** (Aside §8.3) | 단일 전략 한도 통과 ≠ 계좌 중복 예약 방지 | `SCR-28/29`, `RVR-02`, `PSY-19` | `approval_ledger.py` + `mnf_rules.py` 원자적 예약/해제 원장 신설 |
| **본체 공백 축 5** | **과잉 보수주의 vs `0.25R` 탐색·위임 정책 미정렬** (`docs/17 §0.3`) | Aside는 `UNKNOWN`/`profile_missing` 전면 차단 | `PSY-28`(헌법 완화 금지), `RVR-08`(최악 구간 계약) | 정본 02·03 개정 여부와 **모호 조건 보수 vs 탐색(`0.25R`) 모드** 이중화 결정 |
| **본체 공백 축 6** | **수익성·독립 표본·Paper 검증 부재** (`verification.excluded`: 수익성 검증) | `DEFINED → HISTORICAL_REVIEW → OUT_OF_SAMPLE → PAPER → HUMAN_APPROVAL` | `RVR-20~24`, `TECH-44`, `SCR-51~53` | `Quant Compiler` + `telemetry.py` 통합, 단일 변수 변경·최소 표본 `N` 동결 |
| **KIS/실행 맹점 축 1** | **브로커 연동 미구현 / 오프라인 락** (`OfflineLockError`) | `outputs_are_orders = false`, 브로커 통합 제외 | `SCR-56`(미승인 자동 실행 탐지 시 즉시 중단) | CIO 별도 승인·정본 03 개정 전 `OfflineLockError` 해제 금지 |
| **KIS/실행 맹점 축 2** | **중복 주문·POST 1회 제한·멱등성** (`docs/17` 안전핀 ②) | Aside §8.3 중복 주문 방지 검증 필수 | `PSY-11`, `RVR-10` | `KISContractExecutor` 멱등 키 및 `approval_ledger` 단발 소비 검증 |
| **KIS/실행 맹점 축 3** | **체결/잔고 페이지네이션 정체** (`PaginationStalledError`) | Aside §8.3 주문 통합 선행 검증 | `SCR-44`(미체결 잔존 시 종료 차단) | 연속 페이지 커서 검증 + 정체 시 신규 주문 동결·수동 대사 |
| **KIS/실행 맹점 축 4** | **계좌 대사 미수행·회귀** (`ReconciliationRequiredError`, `ReconciliationRegressionError`) | 체결 vs 계획 편차 별도 기록, 초기 1R 불변 | `SCR-37/54`, `RVR-10` | 체결·잔고 대사 통과 전 `new_risk`/`add_risk` 자동 잠금 |
| **KIS/실행 맹점 축 5** | **부분 체결(Partial Fill) 및 미체결 잔량 예산 처리** (Aside §8.3 & 인수 시나리오 3) | 체결 60주 기준 보유/청산, 미체결 30주 예산 별도 예약 | `SCR-29/44` | `filled_qty`와 `open_order_reserved_budget` 상태 분리 |
| **KIS/실행 맹점 축 6** | **프로세스 재시작 복구(Restart Recovery) 및 보호주문 소실 위험** (Aside §8.3) | `UNKNOWN`으로 보호주문 자동 취소 금지 | `RVR-09/10`, `SCR-35` | 재시작 시 `approval_ledger`·잔고·미체결 대사 완료 전 `MANUAL_RISK_REVIEW` 유지 |
| **KIS/실행 맹점 축 7** | **KRX 호가 단위·상하한가·장중 갭/거래정지·세금/슬리피지 모델** | `price_and_tick_policy`, `fee_tax_and_slippage_model`, 갭 초과 손실 경고 | `TECH-03/24`, `SCR-43`, `RVR-03/12` | KRX 틱 테이블·거래정지 상태·보수 반올림 수수료/세금 계산기 내장 |
| **KIS/실행 맹점 축 8** | **실시간 보호주문 vs 일봉 종가형 손절(`stop_mode`) 혼선 및 KIS WS 레이트/지연** | `stop_mode: [INTRADAY, CLOSE_CONFIRMED]`, `actual_protective_stop_separate` | `TECH-29/30/38`, `SCR-27/38`, `PSY-13` | `CLOSE_CONFIRMED`라도 실시간 재난 보호선 분리 유지; WS 지연 시 `fresh=false` 전파 |

*(재확인: `docs/17` 본체 공백 6건 및 AlgoLab 8대 맹점의 정확한 원문 문서 번호·타이틀은 별도 로컬 대조 세션에서 `read_file`로 읽어 위 6+8 슬롯에 확정 바인딩해야 한다.)*

---

### 10.3 `/grill-me` 설계 인터뷰 핵심 안건 10건 (CIO 의사결정 필요)

아래 10건은 코드 구현·IR 스키마 동결 전에 CIO가 명시적으로 답해야 할 핵심 트레이드오프다.

1. **[자본·예산·탐색 모드] `1R` 고정 기준 및 `0.25R` 탐색 허용 여부**
   - 계좌 기준 1거래당 `risk_budget`(비율 vs 원화 정수), 일/주/월 손실 한도, 총노출/업종/동시하락 상한 수치는 얼마로 고정하는가?
   - `docs/17`의 `0.25R` 탐색적 소액 리스크 감수를 **정본 02 개정안**으로 공식 편입할 것인가, 아니면 Aside v1.0.0의 보수적 차단(`UNKNOWN → 신규 금지`)을 1차 버전에서 우선 유지할 것인가?

2. **[손절 모드] `stop_mode` 기본값 및 실시간 재난 보호선 분리**
   - 직장인 스윙 기본값을 `CLOSE_CONFIRMED`(종가 확정형)와 `INTRADAY`(장중 실시간) 중 무엇으로 두는가?
   - `CLOSE_CONFIRMED` 선택 시 갭·장중 급락 대비 **별도 `actual_protective_stop` 재난 보호선** 폭을 어떤 기준(예: `k × ATR` vs 고정 % vs `event_gap_assumption`)으로 허용할 것인가?

3. **[`UNKNOWN` 정책 충돌] 결측·불확실성 처리 경계**
   - 데이터 지연(`fresh=false`) 같은 **물리 결측**은 무조건 `BLOCK/UNKNOWN`으로 잠그되, **질적 맥락 불확실성**(예: 뉴스 기대 대비 차이 모호, `LLM` 판정 신뢰도 낮음)도 전면 차단할지, 축소 한도(`0.25R` 검토 옵션)로 격하할지 경계선을 어디에 긋는가?

4. **[패턴 활성화 로드맵] `P01` 단일 출발 vs `P02~P08` 순차 검증**
   - Aside 제안대로 `P01`(20일선 눌림 후 재상승) 하나만 `enabled=true`로 1차 IR·백테스트를 끝낼 것인가, 아니면 `P02`/`P03`까지 1차 배치 검증 범위에 포함할 것인가?
   - `near_ma20`, `pullback_orderly`, `contracted_volume`, `renewed_activity` 같은 정성 표현의 **1차 정량 술어 가설**을 누가(CIO vs `Quant Compiler` 탐색 후보) 제안하고 어떤 OOS 기준으로 확정할 것인가?

5. **[직장인 비동기 일정 계약] 확인 시각·시간창·`READ_ONLY_INTRADAY`**
   - KST 기준 고정 확인 창(예: 장전 / 장초 30분 회피 후 / 점심 또는 장마감 전 / 장후 확정 종가)과 일일 최소 루틴 소요 시간 상한(`SCR-02/04`)을 어떻게 설정하는가?
   - `SCR-55`의 `READ_ONLY_INTRADAY`(장중 규칙·계획 쓰기 거부, 다음 장후 큐 적재)를 물리 API 레벨로 강제할 것인가, 경고 후 CIO 사유 오버라이드를 허용할 것인가?

6. **[노출 합산 & 예약 원장] 다중 신규 계획 예약과 장기 보유분 합산**
   - 장기 보유 주식·현금·타 전략 포지션을 스윙 계좌의 `account_exposure_limit` 및 `sector_exposure_limit`에 **전액 합산**할 것인가?
   - 동시에 `REVIEW_NEW_RISK`가 3종목 뜰 경우 **예산 사전 예약(Reservation)** 우선순위 규칙(선착순 vs 상대강도/기대값 순 vs 수동 배분)과 예약 만료 TTL을 어떻게 정의하는가?

7. **[코드 정본화 전략] `mnf_rules.py` ↔ `strategy_engine.py` ↔ `Executable Scenario IR` 통합 방식**
   - `mnf_rules.py`의 `nonnegative_decimal`을 Aside 기준 **안전 정수(`safe integer` KRW, 보수적 반올림)**로 전환할 것인가?
   - `strategy_engine.py`의 `compute_volatility_target_weight`와 Aside `G06` 손절폭 역산 중 **단일 정본 사이징 엔진**으로 무엇을 채택하고, 나머지를 보조 상한(`min(..., vol_cap_qty)`)으로만 둘 것인가?

8. **[비용·세금·슬리피지 & 이벤트 갭] 보수 모델 파라미터**
   - KRX 증권거래세(연도별 변경 반영)·수수료·모의 슬리피지(`modeled_slippage`, 유동성/호가 스프레드 연동 여부) 산식을 어떤 단일 모듈에서 관리할 것인가?
   - 실적 발표·대형 공시·주말 오버나잇 보유 시 `event_gap_assumption` 허용 손실(및 초과 수량 축소 `SCR-43`) 기준을 어떻게 잡는가?

9. **[심리·거버넌스·복기] 쿨다운·`HALT` 번복 불가 범위 & 규칙 수정 동결 창**
   - `LOCKOUT`/`COLLAPSE_DAY_EXIT` 발동 시 **CIO 당일 번복 불가(다음 거래일 자동 해제)** 하드 락을 `approval_ledger` Kill-Switch에 결합할 것인가?
   - `SCR-51/52`의 **단일 변수 변경 원칙**, `process_score_locked` 이중 맹검 복기, 최소 표본 크기 `N` 및 변경 동결 기간(예: `20`거래일 검토)을 얼마로 채택할 것인가?

10. **[승격 게이트 & 원문 대조] `docs/17` 6대 공백 / AlgoLab 8대 맹점 확정 및 `PAPER` 승격 조건**
    - 미제공된 `docs/17` 6대 본체 공백 및 AlgoLab 8대 KIS 맹점 원문과 실제 `research/*.py` 본문을 다음 `agy` 세션에서 대조해 위 매트릭스를 확정할 것인가?
    - `HISTORICAL_REVIEW → OUT_OF_SAMPLE → PAPER → HUMAN_APPROVAL` 각 단계의 **정량 통과/중단 수치(`validation_accept_reject_criteria`)**와, `PAPER` 완료 전까지 `kis_contract.py`의 `OfflineLockError`를 유지할 것인지 명시적 확인이 필요하다.

---

## 부록 A. 이중 출처 커버리지 및 Source-ID 무결성 감사 요약

- **Aside v1.0.0 원문 정독 (`MNF_sources.jsonl`):** `6,744 / 6,744` (`100.0%`), 직접 게이트·패턴 인용 `59`편, `57/57` 판정 벡터 통과
- **agy 6도메인 규칙 / 가드레일 / 미확정 파라미터 / 상충 해소:** `228` / `113` / `115` / `69`건
- **agy Phase 1 인라인 청크 직접 열람 / 절단 보완:** `2038` / `757`편 (절단분은 Aside `6,744/6,744`에서 전문 정독 완료)
- **검증된 고유 원문 ID 인용 수:** `1566`개 (`MNF_sources.jsonl` `6,744`건 대조 완료, 무효/환각 제거 `0`건)
