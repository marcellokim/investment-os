# Investment OS · 스윙 운용표

Antigravity CLI (`agy`)에서 거래일별 운용 계획을 고정하고, 다음 날의 예외·조건 관측·장후 복기를 같은 기록에 연결합니다. **장후 복기가 다음 거래일 준비의 입력이고, 주말 복기가 다음 주 금지 행동의 입력**입니다. 사용 가능한 시장 자료와 사람이 확인한 판단을 기록합니다. 주문·계좌와 관련한 권한은 [인프라 정본](../../docs/03_INFRASTRUCTURE_SPEC.md#7-후속-실거래-시나리오-계약-및-보안-별도-승인-전-구현연결-보류)을 따릅니다.

각 단계의 세부 절차는 [직장인 스윙 상세 운영 절차](../study/investor-methods/mnf-office-worker-operating-manual.md), 제안의 조건·금지·예외는 [시나리오 판단 규칙](../study/investor-methods/mnf-scenario-judgment-rules.md), 글별 출처와 읽은 범위는 [검수 원장](../study/investor-methods/mnf-article-review.md)에 둡니다. 상세 문서의 규칙은 검토 초안입니다.

검토 범위는 [직장인 스윙 독해](../study/investor-methods/mnf-office-worker-swing.md), [스윙 운용·실전 양식 83편](../study/investor-methods/mnf-swing-reading-index.md), [시스템매매 검토](../study/investor-methods/mnf-system-trading-assessment.md), [실전 입력과 자료 공백](../study/investor-methods/mnf-input-sources.md)입니다. 이번 작업에서 목차와 장전·장후·주간 체크리스트, 주말 설계, 장중·일간 루틴, 종목 품질과 직장인 스윙의 제약을 담은 공개 본문을 다시 대조했습니다. 본문을 확인한 범위와 미검토 범위는 [독해·반영 감사](../study/investor-methods/mnf-import-audit.md)에 남아 있습니다.

## 코드·AI·CIO의 판단 지점

| 시점 | 코드 | LLM 보조 | CIO |
| --- | --- | --- | --- |
| 다음 거래일 준비 | D1 자료 판본, D2 지표·위험, D3 허용 후보군·계획 고정, D4 승인된 기준의 순위 | 근거 문장과 판정값을 정해진 계획 필드로 정리. | C1 전략·위험 정책 채택. C2 코드로 정해지지 않은 국면·후보·기준 구간과 개별 계획을 결정. |
| 장전 | D1 장전 가용성과 예외 기록, D3 신규 보류·기존 보호 분리 | 정정의 변경 필드와 원문 위치를 대조. | C2 공시·이벤트의 중요도와 기존 가설·계획의 변경 여부 결정. |
| 장중 | D1 세션·시간·확정 상태, D2 고정 조건, D3 신규 차단·만료와 기존 보호 | 필요할 때 코드가 정한 상태와 다음 확인 항목을 보여줌. | C2 사전 규칙에 없는, 해당 계획의 행동을 바꾸는 예외 판단. 사전 보호는 별도로 진행. |
| 장후·주말 | D1 당시 근거, D2 시간·준수·결과 집계, D3 결과 가림과 다음 계획의 연결 | 기록의 해당 문장·필드를 찾아 계획과 함께 표시. | C2 손실·변경 원인의 재량 판단. C1 반복 판단의 규칙 편입과 다음 주 정책 변경 채택. |

계산값, 입력 상태, 정책 판정, 근거 정리와 CIO 결정은 계획 ID를 공유해도 별개입니다. 가격 상한 초과와 자료 미확인, 해석 유보, CIO 확인 대기에는 각각 다른 사유와 다음 확인을 남깁니다. CIO에게는 영향받는 계획, 확인한 근거와 코드 판정, 결정할 질문과 시한을 제시합니다. [운용 적용 기준](../study/investor-methods/mnf-decision-capability-review.md#운용-적용-기준)

결정 요청에서는 허가된 선택지의 적용 조건·위험·추가 확인을 같은 형식으로 비교합니다. 보통 2~4개를 먼저 보여주고 전체 대안과 제외 사유를 확인할 수 있게 합니다. 비교에 필요한 자료가 부족하면 확인된 대안과 결측을 함께 표시합니다. [CIO 선택지 비교](../study/investor-methods/mnf-decision-capability-review.md#cio-선택지-비교)

## 실제 순서와 제품 동작

| 시점 | AI 에이전트와 사용자가 보는 것 | 저장·판정 |
| --- | --- | --- |
| **장후 복기** | 오늘 시장과 오전 가설 → 보유 근거 재판단 → 손절·익절 재확인 → 내일 후보 압축 → 오늘 실수와 방지책. 정상 조정, 논리 훼손, 정보 부족을 구분합니다. | `post_close`. 보유별 판단 근거, 종가 기준 보호, 보고된 행동과 준수·적응·이탈·미확인을 기록합니다. `outcome`은 분리하고 결과는 과정 복기 후 엽니다. [장후 체크리스트](https://m.blog.naver.com/mnf_institute/224307043590) · [실전 일지·복기](https://m.blog.naver.com/mnf_institute/224388831453) |
| **다음 거래일 준비** | 시장 허가와 업종 정렬이 먼저입니다. 보유 이유·무효화, 유동성·구조·자리·수급·이벤트·관리 가능성이 확인된 후보, 관찰 대상, 제외 대상, 오늘의 금지 행동을 남깁니다. | `freeze`. 거래일과 기존 시나리오 해시를 연결합니다. 전 거래일의 계획과 장후 복기 ID를 함께 보존합니다. 활성 신규는 최대 하나입니다. 후보가 없으면 이유를 적습니다. 사전 A/B/C 대응, 가격 상한, 구조적 무효화, 비용·갭을 포함한 위험, 유효 시각은 계획별로 정합니다. [후보 압축표](https://m.blog.naver.com/mnf_institute/224368988876) · [계획서](https://m.blog.naver.com/mnf_institute/224372422244) · [계좌 위험 계산표](https://m.blog.naver.com/mnf_institute/224383727240) |
| **장전** | 해외 흐름 → 국내 시장 → 업종 → **보유 먼저** → 신규 후보 → 금지 행동. 사용자에게는 공시·정정, 일정, 갭, 데이터 지연처럼 행동을 바꿀 예외를 올립니다. | `pre_open`. 사용자 확인 여부와 확인한 후보를 구분합니다. 개장 뒤 입력한 기록은 장전 확인으로 인정하지 않습니다. 중요한 예외나 사전 지정된 인간 판단이 남으면 해당 신규 진입을 보류합니다. [장전 체크리스트](https://m.blog.naver.com/mnf_institute/224307039290) · [갭·이벤트 점검표](https://m.blog.naver.com/mnf_institute/224383727810) |
| **장중 최소 확인** | 고정된 가격·가설 조건의 변화와 기존 보유의 보호만 확인합니다. 장중 새 후보는 그날의 실행 후보로 승격시키지 않고 장후 목록으로 넘깁니다. | `intraday`. 시장 허가 하향은 신규 위험을 차단합니다. 기존 보유의 경계·축소·청산 조건은 계속 평가합니다. 장중 경계가 종가 손절로 바뀌지 않습니다. 거래 장소, 가격 종류, 가용 시각, 확정 여부와 유효 시간을 맞춰 판정합니다. [장중 루틴](https://m.blog.naver.com/mnf_institute/224352062719) · [하루 운영표](https://m.blog.naver.com/mnf_institute/224368264720) · [보유 체크리스트](https://m.blog.naver.com/mnf_institute/224372423340) |
| **주말** | 시장 환경 → 업종 선택 → 진입 품질 → 보유·청산 → 피로·업무·감정 → 다음 주 행동 교정. 직장인의 장중 확인 부담을 실제 소요 시간과 함께 봅니다. | `week`. 거래일별 복기 ID, 누락 일자, 반복 실수 코드와 확인된 운영 지표를 집계합니다. 교정은 한두 가지 행동으로 기록합니다. 다음 계획에서 채택한 항목만 출처가 있는 금지 행동으로 이어집니다. [주간 점검표](https://m.blog.naver.com/mnf_institute/224307053033) · [주말 루틴 설계](https://m.blog.naver.com/mnf_institute/224300538228) · [반복 실수 분류표](https://m.blog.naver.com/mnf_institute/224388832314) |

장전·장후 준비에 걸린 시간, 장중 개입 횟수와 판단 변경은 직접 확인된 값만 기록합니다. 계획을 따른 손실과 규칙을 어긴 이익을 따로 볼 수 있어야 합니다. 빠뜨린 점검, 응답하지 않은 날, 실제 무신호, 확인할 수 없는 날을 구분합니다. 주간 교정과 전략 변경을 같은 행위로 취급하지 않습니다. 시장 판독, 업종의 지속성, 개별 셋업, 위험 예산은 사람이 근거와 함께 고정하고, 검증할 전략 가설은 기존 [일괄 비교](README.md#합성-인수)에 둡니다. [공통 규칙 F01–F12](../study/investor-methods/mnf-rule-foundation.md) · [투자 정본](../../docs/02_INVESTMENT_PLAYBOOK.md#42-예외-기반-일상-흐름)

장중 관측의 목적을 시초 갭(`open_gap`), 계획된 진입 확인(`planned_entry`), 보유 구조(`holding_structure`), 오후 위험(`afternoon_risk`), 오버나이트 위험(`overnight_risk`)으로 기록합니다. 앞의 두 점검에서만 신규 진입 가격을 판정합니다. 어느 점검에서도 기존 보유의 사전 보호와 시장 하향을 놓치지 않습니다. 점검 시각은 거래일과 사전 계획을 따릅니다. 생활과 업무 제약에 맞춰 관찰 가능한 후보를 압축합니다. [하루 운영표](https://m.blog.naver.com/mnf_institute/224368264720) · [직장인 후보 품질](https://m.blog.naver.com/mnf_institute/224298370586) · [직장인 스윙의 제약](https://m.blog.naver.com/mnf_institute/224282524943)

## 로컬 에이전트 실행 계약

로컬 개발·연구 CLI(Antigravity CLI, `agy`)는 [Markdown 시나리오](../study/templates/scenario.md)를 기존 `freeze`로 먼저 등록합니다. 그 ID와 버전을 거래일의 보유·활성 후보·관찰 대상에 연결합니다. 예전 후보 화면은 [보존된 후보 초안](../study/investor-methods/mnf-rule-foundation.md#kis-데이터로-실행한-후보-압축-리허설)에서 다시 열고, 출처와 반증을 오늘 계획에 같이 기록합니다. 관찰하는 시나리오와 그날 쓸 신규 계획의 유효 기간은 따로 유지합니다.

거래일 운용 명령은 저장소 루트에서 `python3 -m runtime.core.mnf_cli`로 실행합니다. 별도 연구 파이썬이 필요한 전략 비교와 리허설은 `python -m lab.scenarios`에서 실행합니다. 기존 `python -m lab.scenarios mnf`도 같은 운용 명령을 호출합니다. 두 운용 진입점은 기본 `.local/scenarios`와 동일한 저장 형식을 사용합니다.

`./operate/agy-ops`는 WSL에서 읽기 전용 Antigravity CLI 운용 세션을 열고(`brief`, `day`, `options`, `week`, `survey`, `screen`, `size`, `draft`만 허용하며 `write_file`, `edit_file`, `record`, `freeze`, `week --review`는 차단), `./operate/invest`는 포워드 자료를 기본값으로 읽습니다. 다른 저장소를 지정할 때는 `./operate/invest --store <경로> <명령>`을 사용합니다. 단계 1 읽기 전용 준비 파이프라인(`survey` → `screen` → `size` → `draft`)과 `mnf-obs` MCP(`survey_krx_market`, `screen_krx_symbols`, `size_mnf_plan`, `draft_mnf_plan`)는 원장 쓰기나 주문 승인 없이(`order_authorized: false`) 시장·업종 조사, 후보 압축, 3중 위험 한도 수량 계산, 미승인 계획 초안(`draft_unapproved` / `zero_capacity`)을 생성합니다. `runtime/ops/observer.py`는 고정 계획에 보유·활성 진입 후보가 있으면 지수 외에 종목 시세도 수집해 `open_gap`·`entry_check`·`intraday`에서 보유 보호와 사전 승인 진입 조건을 평가하고 익일 장전에 전일 확정 지수 일봉을 `outcome`으로 연결합니다. 원격 Hermes는 같은 운용 함수를 제한된 Unix 소켓으로 조회합니다. 인증된 개인 DM의 명시적 `/invest_decide`는 해당 요청의 연구 답변으로 기록합니다. [원격 인수 절차](../../docs/05_LOCAL_OPS_AND_VPS.md#investment-os-원격-인수-절차)

```bash
python3 -B -m runtime.core.mnf_cli survey --through "$prev_day"
python3 -B -m runtime.core.mnf_cli screen --through "$prev_day" --min-turnover 10000000000 005930 005380
python3 -B -m runtime.core.mnf_cli size "$risk_spec_file"
python3 -B -m runtime.core.mnf_cli draft "$draft_spec_file"
python3 -B -m runtime.core.mnf_cli freeze "$plan_file"
python3 -B -m runtime.core.mnf_cli record "$day" pre_open "$pre_open_file"
python3 -B -m runtime.core.mnf_cli brief "$day"
python3 -B -m runtime.core.mnf_cli options "$day" "$request_id" --focus request_evidence defer_new_risk
python3 -B -m runtime.core.mnf_cli record "$day" decision "$cio_decision_file"
python3 -B -m runtime.core.mnf_cli record "$day" intraday "$observation_file"
python3 -B -m runtime.core.mnf_cli day "$day"
python3 -B -m runtime.core.mnf_cli record "$day" post_close "$review_file"
python3 -B -m runtime.core.mnf_cli record "$day" outcome "$outcome_file"
python3 -B -m runtime.core.mnf_cli day "$day" --reveal
python3 -B -m runtime.core.mnf_cli freeze "$next_plan_file"
python3 -B -m runtime.core.mnf_cli week "$monday" --review "$week_file"
```

### 장전 브리핑

로컬 에이전트는 계획을 고정하고 확인된 자료를 기존 `pre_open` 입력으로 기록합니다. `mnf brief`는 저장된 계획과 기준시각에 이용할 수 있었던 장전 기록을 조회합니다. 장이 열린 뒤 재현할 때는 `--at "$pre_open_cutoff"`에 개장 전 시각과 시간대 오프셋을 넘깁니다.

| 출력 | 에이전트가 보여줄 내용 |
| --- | --- |
| `changes` | 밤사이·국내 시장·업종 관측, 중요 예외, 장전 기록 ID, 출처·관측 시각·가용 시각·확정 상태. `missing`, `provisional`, `conflicting`은 확인된 변화와 구분합니다. |
| `holding_impact` | 보유별 기존 보호 조건과 그 종목 또는 시장에 해당하는 중요 예외. `no_material_exception_recorded`는 저장된 장전 입력에 해당 예외가 없었다는 뜻입니다. |
| `candidates_and_prohibitions` | 고정된 시장 허가, 후보 역할, 신규 진입 조건과 금지 사항, 이에 대한 장전 관측을 보여줍니다. |
| `next_checks` | 첫 확인 시각, CIO 확인 여부, 선행 조건 판정. `awaiting_open`은 개장 이후 조건 평가를 기다리는 상태입니다. `manual_required`, `pre_open_missing`, `information_missing`, `new_risk_blocked`는 보류 이유를 드러냅니다. |
| `decision_requests` · `decisions` | 선택이 필요한 신규·보유 검토 요청과 그에 대한 CIO의 연구 답변을 별도 출력합니다. 요청은 계획 ID와 근거·시한·전체 선택지·제외 사유에 연결됩니다. |

같은 `plan_id`로 장중 판정과 장후 복기를 조회합니다. 다음 거래일 계획에는 `prior_plan_id`와 `prior_post_close_id`가 남습니다. 기록의 고정된 근거와 에이전트의 해석은 따로 표시합니다. 브리핑 입력은 저장된 `pre_open` 관측이며, 원천 자료의 자동 수집과 중요도 판정은 후속 범위입니다.

### CIO 검토와 답변

1. `mnf brief` 또는 `mnf day`에서 `decision_requests`를 읽습니다. 이전에 들어온 중요 예외와 중요도 미확인(`material: null`)은 후속 메모에 빠져도 같은 계획에서 유지됩니다. 신규가 차단됐으면 가격이나 점수로 되살리지 않습니다. 보유 보호는 별도로 평가합니다.
2. `mnf options`의 `--focus`에 요청에 있는 선택지 ID를 최대 네 개 전달합니다. 출력을 `options`의 전체 목록과 `excluded_options`로 대조합니다. 유효하지 않은 ID를 넘기면 비교가 실패합니다. 비교 근거가 부족하면 전체 목록을 보여줍니다. 과거 화면 재현에는 같은 `--at`을 사용합니다.
3. CIO가 실제로 고른 답을 `mnf record … decision`으로 저장합니다. `request_id`, `option_id`, `decided_by`, `reason`, 선택 시각과 출처를 담은 확정 `evidence`가 필요합니다. 직접 입력한 대안은 `other`와 `reason`으로 기록할 수 있습니다. 근거가 바뀌어 요청 ID가 달라지면 새 요청으로 다시 검토합니다.

`decision`은 계획과 근거에 묶인 연구 판단 기록입니다. `confirm_candidate`를 골랐을 때 장전 연구 확인을 반영하려면 기존 `pre_open`의 사용자 확인 절차로 기록합니다. 보호 조건 변경은 새 시나리오 판본을 사용합니다. 과거 조회는 해당 기준시각에 볼 수 있던 답변만 표시합니다. [CLI 검증](../../tests/test_mnf_operations.py)

`brief`, `day`, `options`에 `--rehearsal <rehearsal_id>`를 넘기면, 동일한 고정 합성 계획과 조회 시각에 해당하는 SQLite 승인·대사 상태를 함께 볼 수 있습니다. 검사·복원 중 의도와 주문번호가 아직 대조되지 않으면 `unconfirmed_intents`로 표시됩니다. 연구 답변은 가짜 승인 원장에 쓰이지 않으며 조회 결과의 `order_authorized`는 `false`입니다. [합성 원장 재현](README.md#재량-복기와-가짜-브로커)

| 입력 | 주요 필드 |
| --- | --- |
| 공통 근거 `evidence` | `source`, `at`(관측 시각), `available_at`, `finality`(`final`, `provisional`, `missing`, `conflicting`). 실제 장중 신규 조건의 최신성에는 `fresh_until`을 함께 적습니다. 거래일, 거래 장소, 시각에는 시간대 오프셋을 붙입니다. |
| `freeze` | `mode`(`forward`, `retrospective`, `synthetic`), `session`(`date`, `venue`, `source`, `previous_close`, `open`, `close`), `prepared_by`, `evidence`, `market`(`context`, `permission`, `groups`, 선택 `grade`), `sectors`, `holdings`, `candidates`, `watchlist_limit`, `entry`, `prohibitions`. 활성 후보가 없으면 `entry: null`과 `no_entry_reason`을 적습니다. |
| 보유·후보·진입 | 보유는 종목, `scenario: {id, version}`, 가설(`thesis`)·무효화(`invalidation`)와 우선순위대로 나열한 `conditions`를 사용합니다. 각 조건은 `basis: open/last/close`, 비교 `op`, `price`, `action: watch/reduce/exit`, `reason`입니다. 후보는 종목(`symbol`)·그룹(`group`)·역할(`role: active/observe/excluded`)·이유(`reason`)·다음 확인(`next_check`)·장중 관리 필요(`requires_attention`), 활성 후보는 유동성·구조·자리·수급·이벤트 근거(`liquidity/structure/location/flow/event_risk`)도 기록합니다. 진입은 `branches: {expected, stronger, different}`, `confirmation`, `risk`, `first_check_at`, `expires_at`, `manual_required`를 사용합니다. 전일 종가 확인형은 확정 관측(`confirmed_close`)과 다음 세션의 가격 종류(`entry_price_basis`)를 추가합니다. |
| `pre_open` · `intraday` | 장전은 `overnight`, `domestic_market`, `sectors`, `holdings`, `candidates`, `prohibitions`의 짧은 관측을 입력합니다. 두 단계 모두 `evidence`, `exceptions`(`kind`, `scope` 시장 또는 종목, 중요도 `material: true/false/null`, `reason`), `user_checked`를 저장합니다. 장전 확인은 사용자 확인과 후보(`confirmed_symbol`, `confirmed_by`)로 기록합니다. 장중 `checks`는 종목별 `venue/basis/state/price`를 저장합니다. 장중 새 발견은 `discoveries`에 종목·이유·다음 확인을 입력합니다. |
| `post_close` · `outcome` | 장후는 `market_review`, `holding_review`, `protection_review`, `next_candidates`, `process_review`와 보유별 `held_decisions`를 입력합니다. `actions`는 종목·보고한 행동(`reported_action`)·근거(`reason`)·준수 판정(`adherence`)·실수 코드(`error_codes`)입니다. `metrics`는 `minutes`, `missed_checks`, `intraday_interventions`, `plan_deviations`이고, 미확인은 `null`입니다. 결과는 별도 `evidence`와 `summary`로 보관합니다. |
| `week` | 주간 달력의 출처(`calendar_source`)와 실제 개장일 목록(`trading_days`), `market`, `sectors`, `entry_quality`, `holding_and_exit`, `workload_and_emotions`, `changes` 및 `evidence`를 입력합니다. 채택을 기록할 다음 계획에는 `weekly_correction: {monday, review_id, accepted}`와 같은 내용의 `prohibitions`를 둡니다. |

구체적인 합성 입력과 예상 결과는 [운용 인수 테스트](../../tests/test_mnf_operations.py)에 있습니다. 장중 기록을 보며 진입 계획을 덮어쓰는 대신 새 거래일에 새 계획을 고정합니다. 전일 보유를 뺄 때는 `closed_holdings`에 확인한 출처와 이유를 입력합니다. 동일 시나리오의 보유 가설이나 보호 조건을 바꾸면 새 시나리오 버전을 참조합니다.

시간대와 거래일은 제공된 달력을 사용합니다. 독립 캘린더·공시·시세의 자동 수집, 반복 전달, 실제 포워드 운용은 별도 인수 항목입니다. `mnf day --at`는 입력 당시 가용했던 기록을 다시 보고, 포워드 기록은 저장 시각도 함께 적용합니다. 휴장일은 주간 입력의 거래일 목록에서 제외하며 미기록 거래일은 누락으로 보고합니다.
