# KIS 중심 Investment OS — 제품 수준 개발·인수 계획

## 목표

이전에 정리한 **MNF 스윙 운용 전 과정**을 기존 Hermes에서 재현 가능하게 만들고, 모든 요구를 `코드(KIS OpenAPI) ↔ MCP ↔ Hermes(Bot·Cron·Heartbeat) ↔ 사람`에 배정해 기능별로 인수한다. 계좌와 주문 연결은 별도 승인 범위다.

## 현재 맥락 / 가정

- 작업소 `/home/marce/investment-os`. `AGENTS.md`, `HANDOFF.md`, `docs/02_INVESTMENT_PLAYBOOK.md`, `docs/03_INFRASTRUCTURE_SPEC.md`의 범위·권한을 먼저 읽는다. 정본을 수정할 계획은 없다. `main`에 이전 staged/unstaged/untracked 변경이 섞여 있다. `git add -A`, stash, reset, 강제 checkout, 원격 push는 금지. 경로·hunk별 검토 후 새 브랜치와 명시적인 `git commit --only -- <paths>`를 사용한다. 기존 staged 파일은 보존한다. 작업 분리로 worktree를 쓸 경우 선행 로컬 파일을 먼저 검토·취합해야 하며, HEAD만 새 worktree에 만들면 현재 KIS 자산이 빠진다.
- `docs/09_KIS_LOCAL_SETUP.md`에 실제 검증 기록이 있다. 암호화한 KIS 키는 이미 등록됐고 현재가 실호출에 성공했다. 키 재등록 없음. `kis-market` 운영 allowlist는 `market_status`, `read_krx_quote` 두 개. KOSPI 과거 일봉은 50건 제한 대응 업데이트가 `/usr/local/lib/kis-investment-market/kis_quote_check.py`에 미반영. 로컬 수정본과 배포본의 SHA-256이 서로 다르다. 실제 일봉 저장·실데이터 백테스트·Telegram에서 새 MCP 호출은 아직 미검증.
- 실행용 공급자 사본은 `~/.local/share/investment-os/kis-research-apps-f098dc7/backtester`; 정본 커밋은 `f098dc73cd418042d74f3c09c8dc6b80ee50f6a0`이다. Rootless Docker + 고정 Lean 이미지로 합성 일봉 스모크와 Backtester MCP 11개·결과 JSON 7건을 격리 검증했다. Docker는 요청 시 시작한다. 합성 검증을 실제 수익률, 실전 체결 또는 실제 시장 데이터 검증으로 적지 않는다.
- 범위: 스윙 중심이지만 시장·자산군 일괄 제한 없음. 첫 인수 fixture만 `005930` + `KOSPI`, `2025-01-02`~`2025-03-31`로 고정. 이는 매매 추천·운영 전략 채택이 아니다. TradingView 비활성, Codex는 개발 전용, Gateway/운영 모델 유지. 유료 서비스·새 공개 서버·AWS·실계좌 조회·실주문·모의 주문은 현재 실행 범위 밖. 실거래는 `03` §7 및 D/E/F 승인 게이트를 따른다. 백테스트 내부의 모의 체결은 증권사 모의/실주문과 다르다.

## 아키텍처

**코드:** 기존 KIS 조회 서비스를 인증 경계로 유지한다. 코드가 OpenAPI의 REST(스냅샷·역사·대조)와 WebSocket(장중 구독)을 직접 사용하며, 동일 버전·관측에 대해 같은 신호·위험·상태를 계산한다. **Hermes:** Bot·Cron·세션 Heartbeat가 검증된 MCP만 호출해 증거·상태·리포트를 소비한다. **사람:** 가설·허가·위험·규칙·예외를 결정한다. 코드 계층의 Lean CLI는 시험·내부 실행기로 남기고, Hermes가 셸이나 REST에 직접 접근하는 예외를 만들지 않는다.

### MCP 우선 규칙과 기능 배치

1. **기존 MCP 재사용:** `kis-code`는 공식 API 계약 검색, `kis-strategy`는 프리셋·지표·YAML 검증, `kis-market`은 정해진 읽기 요청. 실제 데이터가 필요한 기능을 문서 검색으로 대체하지 않는다. 공식 기타 MCP는 필요한 작업에 한해 입력·출력·버전·권한·데이터 범위·부작용·비밀 노출을 확인하고 통과한 것만 채택한다. 운영에 범용 Trading MCP, 범용 `request`, 계좌·주문 도구를 노출하지 않는다.
2. **MCP로 안전하게 해결되지 않으면 코드에서 OpenAPI:** KIS 필요 기능에 한해 공식 REST/WS를 코드에 구현하고, Hermes에 필요한 결과만 기존 MCP 확장 또는 얇은 로컬 MCP로 제공한다. 새 MCP는 공급자 연결을 복제하지 않는다. 허용된 MCP가 실패하면 `unavailable`로 보고하고 Hermes가 curl·셸·브라우저·다른 브로커로 우회하지 않는다. 공시·뉴스·거래소 일정 등 KIS가 충족하지 않는 증거는 해당 원천의 승인된 MCP를 우선하고, 없으면 출처가 붙은 사람 제공 근거 또는 `정보 부족`으로 남긴다.
3. **Bot = 대화와 조회:** 기존 Telegram/Webapp에서 주문 없는 관찰·시장·시나리오·백테스트·복기 요청, 변경 이유와 반증 설명, 결정 필요한 항목만 제시. 문서 초안은 허용된 도구가 쓰는 버전 기록이며, 연구 확인이나 메시지 수신이 사용자 승인으로 승격되지 않는다. 별도 봇 프로세스나 UI 없음.
4. **Cron = 시간표가 있는 반복 업무:** 장전은 계획을 흔드는 일정·공시 확인, 장후는 확정 데이터와 보유 논리·다음 관찰, 주말은 사건·후보 압축 및 실행 과정 리뷰. 기존 Cron 에이전트가 MCP를 호출한다(`--no-agent`로 대체하지 않음). 거래소 캘린더·타임존·휴장/조기 폐장을 코드에서 적용한 뒤 보고한다. 장전은 놓쳤으면 보내지 않고, 장후/주말 복구는 새 주문/신호가 아닌 누락 보고서 재생성만 허용한다. 정기 데이터 장애 알림의 주인은 Cron 하나로 두고, Bot 요청은 상태 조회로만 처리한다.
5. **Heartbeat = 해당 대화의 임시 후속 확인:** 연구 작업 결과나 데이터 복구를 기다릴 때만 `get_research_run`·`get_monitor_health`를 MCP로 조회하고 변화 없으면 무응답. 명시적으로 종료하며 장중 감시·배치·리스크 판정·영구 장애 알림에는 쓰지 않는다. 로컬 `a428f5344f77` 소스에 `/heartbeat`와 `/loop`가 각각 정의돼 있다. 배포 전 실제 Gateway 채널의 `/heartbeat status`를 먼저 확인하고 세션 기능을 동작 시험한다. 해당 채널에서 지원되지 않으면 `/loop status`를 확인해 제한된 후속 점검을 같은 계약으로 지원하는지 별도 검증한다; 둘 다 불가하면 미지원으로 남긴다. `hermes cron status`의 ticker heartbeat와 KIS WebSocket PING/PONG은 이 기능과 다르다.
6. **WebSocket = 코드의 장중 경로:** 승인된 시장 데이터 TR만 직접 구독. PING/PONG·구독 ACK·세션 데이터 freshness를 각각 검증하고 연결 정상과 데이터 정상을 분리한다. 단일 수신기에서 구독 희망/확인 목록, 재시도 상한·백오프, 재구독 ACK 및 재접속 세대별 체크포인트를 유지한다. 중복·역순 이벤트에 안전한 공식 이벤트 키가 없으면 정확히 한 번의 틱 복원을 주장하지 않고 해당 구간을 결측으로 기록한다. REST가 채울 수 있는 봉/스냅샷만 공식 계약으로 대조; 복원 불가능한 순간 경로는 차단 상태 유지. 상태와 필요한 요약만 `kis-market`의 MCP로 전달하고 raw 스트림·연결 키는 넘기지 않는다.

### MNF 요구 추적 — 6교시 하나도 생략하지 않음

요청의 `Mnt`는 저장소의 `MNF` 스윙 운용 자료를 가리키는 것으로 해석했다. 근거: [6교시 정리](../../research/investor-methods/mnf-swing-system-assessment.md#16교시를-기존-작업-흐름에-넣는-방법), [직장 병행 운영](../../research/investor-methods/mnf-office-worker-swing.md), [실전 공백·반례](../../research/investor-methods/mnf-practice-research-gaps.md), 정본 [02](../../docs/02_INVESTMENT_PLAYBOOK.md)·[03](../../docs/03_INFRASTRUCTURE_SPEC.md). **완전 이행 = 모든 단계의 입력·판정·사람 결정·장애 처리·인수 증거에 구멍이 없음.** 수익성 입증이나 모호한 재량의 자동화·전체 시장의 동시 지원을 뜻하지 않는다. 출처의 교육용 수치 및 점수는 사용자 기본값이 아니다.

| ID / 원문 | 코드 → MCP → Hermes | 사람 결정 / 필수 인수 |
| --- | --- | --- |
| **MNF-01 시장 허가 [2]** | 확정 지수·시장 폭·거래대금·변동성 및 캘린더→ `get_market_context` → 장전 변경 브리핑·장후 판단 | 전략·시장·범위·만료별 신규 위험 허가와 기존 보유 정책을 각각 확정. 허가 하향 시 신규 진입 차단 ≠ 기존 포지션 일괄 청산. 휴장·상충·잠정 데이터는 정상으로 판정하지 않음. |
| **MNF-02 후보 압축 [3]** | 승인된 유동성·거래대금·상대강도·비교군·강제 제외→ `get_swing_candidates`; 공시/뉴스 원문·정정 이력은 별도 근거 → Bot/Cron이 제외 이유·차선·없음을 설명 | 우선 후보 또는 없음 선택. 점수로 강제 제외를 뒤집지 않음. 비교군 미정, 근거 빈칸, 공시 정정·중복·발표 시각 유실을 시험. 업무 중 상시 대응이 필요한 후보는 표시하고 기본 제외. |
| **MNF-03 진입·위험 [4]** | 계획의 신호·종가 확정, 다음 적격 관측, 최대가, 갭/미체결, 분할·기한·위험 예산/집중/노출/비용/수량 검증 → `evaluate_swing_plan` → Bot이 계획 버전과 무효·비진입 조건 표시 | 가설·가격 상한·기간·한도·동시 충돌 시 우선순위를 사람이 고정. 장중 돌파→종가 실패, 종가 확인→다음 시점 갭/상한 초과, 수량 오류, 만료, 동일 봉 충돌·미정값 각각 시험. 관찰 적격은 주문 아님. |
| **MNF-04 보유 재판정 [5]** | 해당 계획의 보유 논리, 보호·기간·잔존 위험·추가 노출·새 일정 관측 → `get_swing_state` → 장후 요약, 승인한 장중 예외는 코드가 기록한 이벤트만 읽음 | 유지/경계/종료/정보 부족, 추가·축소·새 보호 기준을 구분. 새 위험은 별도 승인; 근거 없는 손절 확대 차단. 변경 없으면 불필요한 확인 없음. 단절과 정상 조정을 같은 상태로 처리하지 않음. |
| **MNF-05 청산·잔량 [6]** | 위험 우선순위·무효화/목표/시간 조건·갭·수량 대조 → `get_swing_state`; 관측 가격과 실제 체결·보유량 구분 → Bot에 종료 근거·계획 편차 | 모호한 종료와 재진입을 별도 심사. 무주문 fixture: `1000 보유/500 제출/300 체결/200 취소 → 700 보유·활성잔량 0·전량 체결 아님`. 접수/미확정/중복·역순/재시작과 목표·보호 동시 충돌을 대조. 라이브 체결 확인은 별도 승인 전 보류. |
| **MNF-06 복기·개선 [7]** | 동일 시간/계획 버전 재생, 편차·비용·누락·개입 횟수·소요 시간 집계 → `get_swing_review` 및 검증된 Lean 결과 조회 → Bot·주말 Cron이 결과를 가린 판단과 결과를 드러낸 복기를 분리 | 무거래일·탈락 후보도 포함. 가설/판단/실행/운·장애를 분리하고 유지/폐기/한 변수 변경 실험을 사람이 선택. 기존 사전 기록과 테스트 입력은 덮어쓰지 않는다. |

`get_market_context` 등 신규 이름은 **예정 계약**이다. 첫 구현부터 별도 도구 여섯 개를 강제하지 않는다. 같은 저장소 상태를 합친 기존 read tool이 동등한 응답·스코프·테스트를 제공하면 그 인터페이스를 재사용하고 대응표에 확정 이름을 기록한다. `scenario_id`·`revision`·`permit_revision`·`effective_at`·`expires_at`·`decided_by`·`evidence_id`로 기존 `research/templates/{scenario,review}.md`와 단일 사건을 연결한다. 관측 계약은 `source/field/TR`, `exchange/session/trading_date`, `event_at/observed_at/available_at`, `price_basis/unit`, `finality`, `quality`, `data_revision`을 포함한다. `available_at > decision_at`은 빼고, 잠정·정정·누락은 별도 상태로 남긴다. `no_signal`, `not_due/closed`, `stale/gap/unavailable`, `blocked/expired` 구분은 Bot·Cron·Heartbeat 모두 동일하다. 시장·상품은 일괄 제한하지 않고 새 시장별 캘린더·비교군·가격 단위·조정·데이터 권한을 증명한 범위만 `지원`으로 표시한다.

## 근거와 기능 범위

근거의 역할: **공식 KIS XLSX·포털은 의도된 계약**, 고정 버전의 공식 예제·MCP와 `python-kis`·`mojito`는 **비교할 구현**, AlgoLab은 **의심 지점과 반례**, 승인된 실제 읽기와 회귀 테스트는 **우리 배포의 통과 증거**다. `research/algolab-case-review.md`는 기존에 본문 대비한 공개 50건과 별도 기술 글 10건의 기준 목록이다. 비공개 납품 코드·고객 계정·성과는 입수 대상이 아니다. 공개 구현은 전체 인터넷이 아니라 ◆ 공식 저장소 + ◆ 아래 비교 저장소 + ◆ 공개 사례 목록으로 재현 가능한 조사 범위를 정하고, 검색 중 추가한 저장소는 커밋·라이선스·직접 읽은 경로를 기록한다. 저장소 소개나 사례의 자기보고를 우리 환경 검증으로 치환하지 않는다.

### 공식 예제도 오류·누락 검증을 통과해야 채택

- [AlgoLab 검토 §공식 샘플 및 자료 57·73](../../research/algolab-case-review.md)을 회귀 테스트의 출발점으로 삼는다. 예: 고정 커밋 `f098dc73cd418042d74f3c09c8dc6b80ee50f6a0`의 Strategy Builder `core/data_fetcher.py` 국내 일봉 경로는 한 번만 조회하고 정렬 후 `tail(days)`를 적용한다. 요청 기간 전체를 받았다는 증거가 아니다. 별도로 [로컬 KOSPI 일봉 기록](../../docs/09_KIS_LOCAL_SETUP.md)은 한 번 조회했을 때 범위 부족이 발생했고 공식 XLSX의 호출당 한도를 바탕으로 회귀 테스트를 만든 사례다. 두 사례의 endpoint·한도를 서로 일반화하지 않는다. AlgoLab의 실전 주문 TR·손절/익절·백그라운드 루프 관련 지적은 버전별 미재현 항목으로 분리하고 별도 승인 없이 실제 계좌/주문을 호출하지 않는다.
- `docs/10_KIS_CAPABILITY_MATRIX.md`에 `공식 계약 버전·시트 / 예제 커밋·경로 / 시장·상품·실전/모의·세션 / 주장·불일치 / 최소 재현 / 수정·회귀 테스트 / 검증 상태·승인`을 기록한다. 새 REST/WS 작업마다 endpoint·TR ID·필수 필드·단위·정정·페이지 종료·실패 코드 및 ACK/재접속 계약 중 해당 항목을 검증한다. REST 첫 접수 응답, HTTP 200, WS 연결 성공, MCP 응답·발견만으로 완전성이나 권한을 인정하지 않는다.
- **채택 게이트:** 불일치는 먼저 fixture로 재현한다(예: 정상 응답이지만 요청 거래일 누락, 2페이지 경계 중복, 실전/모의 TR 혼용, WS 재접속 뒤 ACK 없이 데이터 정상 처리). 이어 승인 범위 안에서 최소 실제 읽기로 공식 계약과 대조한다. 재현되지 않은 제보는 `미재현`, 문서·응답 충돌은 `미해결/해당 기능 비활성`으로 두고 공식 확인 전 임의 TR·다른 계좌 환경·출처로 우회하지 않는다. 검증된 보완은 좁은 어댑터와 회귀 테스트에 넣고 예제나 MCP 버전이 바뀔 때 다시 실행한다. 불일치가 없는 별도 기능까지 일괄 차단하지 않는다.

| 기능군 | 근거 조사 대상 | 채택/범위 |
| --- | --- | --- |
| 시세·과거 데이터 | KIS `examples_llm`, 종목 마스터, XLSX / python-kis 시세·재연결 / mojito 시세 / korea-investment-stock 환경·시장 구분 | 현재가·KRX 일봉 먼저. 국내 ETF/ETN·해외 주식·지수·분봉·호가·WebSocket은 시장·세션·권한·TR·정렬·정정·상한 별로 하나씩 추가. 선물/옵션/채권/ELW도 지원 현황은 조사하되 실제 요구·권한 확인 전 동작 약속 금지. |
| 전략·스크리닝·백테스트 | KIS Strategy Builder/Backtester, AlgoLab 자연어 규칙표·KIS 5분 스크리닝·시작일/Pine↔Python 대조 | YAML 초안·검증·버전, Lean 프리셋·배치·비교·재현 보고서. 미래값 차단, 워밍업·시차·비용·결측 게이트. 최적화는 탐색으로만 취급. |
| 감시·알림·복기 | AlgoLab KIS 매매일지, 국내 5분 스크리닝, LS 뉴스 알림, SOXX 3세션 | `신호 없음`과 `데이터 장애` 분리, 거래일·세션·전략 버전, 중복 억제, 기록과 시나리오 분리. 처음엔 수동 요청에서 입증하고 필요성 확인 후 기존 Hermes Cron 활용. |
| 재현·집행·대사 | AlgoLab 타임머신·미체결 승계·미니선물·Webhook 두 사례와 KIS 공식 주문·체결·정정취소 샘플 | 우선 격리 fixture로 제출/접수/부분체결/취소/미확정, 재시작 및 중복 처리. 실제 주문 연결·승계·강제청산·계좌 대사는 별도 승인 전 보류. 업체 비공개 구현, 실전 키 제공, TLS 경로 변경·프록시 가로채기, 공개 터널은 채택하지 않음. |
| 운영·보안 | 기존 `ops/doctor.py`, `docs/05_LOCAL_OPS_AND_VPS.md`, `docs/08_INFRA_ACCEPTANCE.md` | 운영 가시성, 오류 진단, 로컬 복원, 단일 Gateway 유지. 확장마다 배포/되돌리기/복원 검증. 로컬이 병목으로 입증되기 전 이관하지 않음. |

공개 참조(계획 근거; 신규 기능의 통과 증거 아님): [KIS 공식 소스](https://github.com/koreainvestment/open-trading-api), [python-kis](https://github.com/Soju06/python-kis), [mojito](https://github.com/sharebook-kr/mojito), [korea-investment-stock](https://github.com/kenshin579/korea-investment-stock), [AlgoLab 공개 사례](https://algolab.co.kr/cases), [타임머신](https://algolab.co.kr/cases/kis-autotrade-bot-time-machine-past-day-test). 원문 링크와 사례별 번호는 기존 검토 문서를 재사용한다.

**우선 참고 구현 두 개:** `Soju06/python-kis`의 [`pykis/client/websocket.py`](https://github.com/Soju06/python-kis/blob/main/pykis/client/websocket.py)는 희망 구독과 등록된 구독의 분리, 재연결·재구독, PING/PONG 처리 패턴을 비교한다. `sharebook-kr/mojito`의 [`mojito/koreainvestment.py`](https://github.com/sharebook-kr/mojito/blob/main/mojito/koreainvestment.py)는 현재가·일봉·분봉·수정주가·국내/해외 분기와 종목 마스터의 읽기 예제를 비교한다. 구현 전에 참조 커밋을 고정하고 `요구 ID → 예제 함수 → 공식 TR/필드/제한 → 가져올 패턴과 반례 → 테스트`를 기록한다. 첫 검토에서 두 프로젝트는 **운영 의존성이 아니라 구현 참고**이며 키 저장·인증 설정·계좌/주문 코드 및 무제한 재시도는 가져오지 않는다. 최종 계약은 공식 XLSX/예제와 실제 읽기 시험으로 확정한다.

## 실행 작업 — A. 실제 KIS 일봉을 고립된 Lean과 Telegram으로 연결

각 번호는 한 작업 단위다. 구현 시 테스트가 먼저이며, 각 코드 변경은 **RED 명령과 예상 실패 → 최소 변경 → GREEN → 전체 회귀 → 해당 파일만 커밋** 순으로 수행한다. 공개 자료 분류는 A와 병행 가능하나 운영 설정은 A5 이후에만 바꾼다.

### A1. 기초 상태 확인 및 한 번의 관리자 반영 (실행 턴에만)

```bash
cd /home/marce/investment-os
systemctl is-active kis-investment-market.socket
/usr/bin/python3.12 -I -B /usr/local/lib/kis-investment-market/kis_market_service.py health
sha256sum /usr/local/lib/kis-investment-market/kis_quote_check.py ops/kis_quote_check.py "$HOME/.local/share/investment-os/kis-market-history-update-v2.py"
/usr/bin/python3.12 -m unittest discover -s tests -p test_kis_history_check.py -q
bash -n ops/kis_market_update_local.sh
```

기대: `active`, `market-read-only`, 테스트 5개 통과. 배포 구판 `1878b6e8fe2cae7fddded22a6fae231752537c1d03f2d7077ca44ef95907aba6`, 배포 후보와 보관 payload 둘 다 `f07b6692e687f6d8ec8f67be3d97ba204e3c4cb3fc9d965864626c7092ec3fd1`. 다른 해시이면 중단하고 후보·설치본을 재검토. 구판에서만 사용자가 WSL에서 `bash /home/marce/investment-os/ops/kis_market_update_local.sh`를 한 번 승인한다(Hermes가 sudo 비밀번호를 받거나 우회하지 않는다). 성공 표식 `KIS history update complete. Credentials unchanged.` 또는 이미 설치됐다는 표식. 적용 후 다시 해시·health·systemd 상태를 읽는다. **키 입력·키 파일 열기 없음.** 첫 live 시도는 업데이터 성공과 별개다. `cooldown`이면 서비스의 65초 창을 존중하고 1회만 다시 확인한다. 미반영인 경우 A2~A4는 로컬 fixture로 먼저 진행한다.

### A2. 직접 stdio 일봉 인수 (기존 코드 호출, 소스 변경 없음)

복사해서 WSL에서 실행한다. 운영 allowlist를 바꾸기 전에 같은 stdio 서버를 직접 호출한다. 반환된 이용권한이 있는 데이터는 로컬만 저장하고 stdout에는 결과 경로 및 건수만 보낸다.

```bash
cd /home/marce/investment-os
V="$HOME/.local/share/investment-os/kis-research-mcp-f098dc7/.venv/bin/python"
/usr/bin/unshare -Urn /usr/bin/env -i HOME="$HOME" PATH=/usr/bin:/bin LANG=C.UTF-8 \
  "$V" -I -B - "$PWD/ops/kis_market_mcp.py" <<'PY'
import asyncio, csv, json, os, stat, sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    cfg = StdioServerParameters(command=sys.executable, args=['-I','-B',sys.argv[1]], env={'HOME':os.environ['HOME']})
    async with stdio_client(cfg) as (read, write), ClientSession(read, write) as c:
        await c.initialize()
        r = await c.call_tool('save_krx_history_sample', {'symbol':'005930'})
        d = r.structuredContent or json.loads(r.content[0].text)
        assert not r.isError and d.get('status') == 'ok', d.get('error','history failed')
        assert not {'stock_csv','kospi_csv'} & d.keys()
        p = Path(d['dataset'])
        assert not p.is_symlink() and p.parent == Path.home()/'.local/share/investment-os/kis-history'
        assert stat.S_IMODE(p.stat().st_mode) == 0o700
        assert json.loads((p/'manifest.json').read_text()) == d
        cols = []
        for name in ('005930.csv','kospi.csv'):
            q = p/name
            assert q.is_file() and not q.is_symlink() and stat.S_IMODE(q.stat().st_mode) == 0o600
            with q.open() as fh:
                rows = list(csv.reader(fh))
            assert all(len(row)==6 for row in rows) and len(rows)==d['bars']
            dates=[row[0] for row in rows]
            assert sorted(set(dates))==dates and len(dates)>=40
            cols.append(dates)
        assert cols[0]==cols[1]
        print(json.dumps({'dataset':str(p),'bars':d['bars'],'first':cols[0][0],'last':cols[0][-1]}))

asyncio.run(asyncio.wait_for(main(), 60))
PY
```

기대: JSON에 비어 있지 않은 `dataset`, 40개 이상의 동일한 거래일, 2025-01 초~03 말 범위. 코드의 기간 커버리지와 두 시계열 날짜 일치를 완화하지 않는다. 잘못된 날짜·중복·빈 시계열이면 아직 일봉 MCP를 공개하지 않는다. 장애는 endpoint·TR·페이지·경계일처럼 필요한 메타데이터만 기록한다. 원시 응답, 키, 토큰, 브로커 계좌를 출력하지 않는다.

### A3. Lean 입력 확인 모듈 (파일 2개)

`tests/test_kis_lean_input.py`에 아래 파일을 작성한다. RED: `/usr/bin/python3.12 -m unittest discover -s tests -p test_kis_lean_input.py -q`에서 모듈 없음으로 실패. 실제 브로커 호출은 없다.

```python
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from ops.kis_lean_input import validated_dates


class InputTest(unittest.TestCase):
    def test_rejects_wrong_dates_even_with_same_count(self):
        with TemporaryDirectory() as tmp:
            paths = [Path(tmp) / name for name in ('stock.csv', 'index.csv')]
            for path, date in zip(paths, ('20250102', '20250103')):
                with path.open('w', newline='') as f:
                    csv.writer(f).writerow([date, '100', '105', '99', '102', '1000'])
            with self.assertRaisesRegex(ValueError, 'alignment'):
                validated_dates(*paths)
            paths[1].write_bytes(paths[0].read_bytes())
            self.assertEqual(validated_dates(*paths), ['20250102'])

    def test_rejects_nan_and_repeated_dates(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / 'daily.csv'
            for text in ('20250102,100,NaN,99,102,1000\n',
                         '20250102,100,105,99,102,1000\n'*2):
                p.write_text(text)
                with self.assertRaises(ValueError):
                    validated_dates(p, p)
```

`ops/kis_lean_input.py`:

```python
import csv
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import re

PRICE = re.compile(r'[0-9]{1,13}(?:\.[0-9]{1,6})?')
DAY = re.compile(r'[0-9]{8}')
VOLUME = re.compile(r'[0-9]{1,16}')


def _dates(path: Path) -> list[str]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 32768:
        raise ValueError('invalid daily file')
    dates = []
    with path.open(encoding='utf-8', newline='') as f:
        for day, open_, high, low, close, volume in csv.reader(f, strict=True):
            if not DAY.fullmatch(day) or datetime.strptime(day, '%Y%m%d').weekday() >= 5:
                raise ValueError('invalid trading date')
            if not all(PRICE.fullmatch(x) for x in (open_, high, low, close)) or not VOLUME.fullmatch(volume):
                raise ValueError('invalid numeric field')
            o, h, l, c = map(Decimal, (open_, high, low, close))
            if not 0 < l <= min(o, c) <= max(o, c) <= h:
                raise ValueError('invalid OHLC')
            if dates and day <= dates[-1]:
                raise ValueError('duplicate or unordered date')
            dates.append(day)
    if not dates:
        raise ValueError('empty daily file')
    return dates


def validated_dates(stock: Path, benchmark: Path) -> list[str]:
    days = _dates(stock)
    if days != _dates(benchmark):
        raise ValueError('stock/benchmark date alignment failed')
    return days
```

GREEN: 위 동일 명령에서 2 tests OK. 시장별 코드를 여기서 일반화하지 않는다. `git add -- ops/kis_lean_input.py tests/test_kis_lean_input.py && git commit --only -m 'Validate aligned local Lean daily series' -- ops/kis_lean_input.py tests/test_kis_lean_input.py`.

### A4. 실제 Lean 실행 CLI (코드/테스트 계약)

A3 다음 파일은 `ops/kis_lean_history.py`, `tests/test_kis_lean_history.py`, 기존 `ops/kis_lean_runtime.sh`뿐이다. 첫 프로덕트 컷은 기존 모듈들과 아래 계약으로 구현하며 맨 뒤 B의 추상 계층은 미리 빌드하지 않는다.

- RED: `tests/test_kis_lean_history.py`에 `test_rejects_wrong_source_and_path`, `test_rejects_missing_benchmark_runtime_stat`, `test_supports_zero_simulated_orders`, `test_never_passes_credentials_to_executor` 네 경우를 작성. `python3 -m unittest discover -s tests -p test_kis_lean_history.py -q`에서 처음 실패를 확인한다. `TemporaryDirectory`와 경계의 호출 기록 stub만 쓰며 vendor/브로커 결과를 성공으로 대체하지 않는다.
- `bash ops/kis_lean_runtime.sh history "$DATASET"` 액션을 `smoke` 옆에 추가한다. 인수가 정확히 하나인지 먼저 체크. 기존 `start`를 재사용하되 JSON stdout을 위해 `start >&2`; `check`에서 쓰는 전용 소켓과 동일한 `DOCKER_HOST` 사용. `env -i HOME="$scratch_home" PATH="$bin:/usr/sbin:/usr/bin:/bin" DOCKER_HOST="$socket" LANG=C.UTF-8`로 Backtester `.venv/bin/python -I -B`에 신규 파일과 **원래 사용자 HOME에서 계산한** 설치본, results root, history root, dataset 인자를 전달한다. 결과/데이터 경로를 clean HOME에서 추측하지 않는다. 프로그램은 단일 JSON 성공만 표준출력에 쓴다.
- `ops/kis_lean_history.py`는 A3의 `validated_dates`를 사용한다. MCP가 만든 `kis-history-*` 한 단계 디렉터리만 허용(지정된 root와 직접 parent 일치, 디렉터리·manifest·CSV symlink 거부, owner UID, 디렉터리 0700·파일 0600). `manifest.json`에서 `source == 'KIS live REST'`, `symbol == '005930'`, `from == '2025-01-02'`, `to == '2025-03-31'`, `stock_price_type == 'adjusted'`, 양의 `bars`, `fetched_at_utc`를 읽고 실제 파일 날짜·개수와 비교. A2의 검증된 경로임을 실행 기록에 명시하며 manifest만으로 암호학적 출처가 입증됐다고 주장하지 않는다. 원본 두 CSV의 SHA-256을 기록한다. path, raw CSV 및 키는 모델 출력으로 보내지 않는다.
- `ops/kis_lean_smoke.py`의 고정 이미지·소켓 검사, `tempfile.mkdtemp`, `LeanProjectManager.set_workspace`, 메타데이터 복사 패턴을 따른다. 패키지 import는 `kis_backtest.lean.executor`, `kis_backtest.lean.project_manager`, `kis_backtest.strategies`, `kis_backtest.codegen.generator`만 사용. `backend.main`, Trading MCP, KIS API provider는 import하지 않는다. 소스 모듈의 `LEAN_IMAGE`와 실제 로컬 Docker image를 검사하되 이미지 조회가 실패하면 pull하지 말고 중단. 기존 실행용 사본이 `--pull=never --network=none`, `live-mode=False`인지 재확인한다.
- Copy: stock → `<run>/data/equity/krx/daily/005930.csv`; index → `<run>/data/index/krx/daily/kospi.csv`. `StrategyRegistry.build('sma_crossover')`의 None은 오류. `CodeGenConfig(market='krx', initial_capital=10_000_000, commission_rate=0.00015, tax_rate=0.002, slippage=0.0)`는 **인수 테스트 가정**이며 초깃값·체결 방식·비용 실제 적합 검증이 아니다. `LeanCodeGenerator(definition, config=config).generate(symbols=['005930'], start_date=..., end_date=..., initial_capital=10_000_000)`를 사용. 첫 20개 이상 실제 바는 준비에 쓸 수 있도록 데이터에 포함하고, 전략 평가 시작/실제 워밍업 차이는 결과에 남긴다. 단순 smoke 승인으로 성과 검증을 하지 않는다.
- **실데이터 소비 증거**가 필요하다. 생성된 `def OnData(self, data):`가 한 번이고 `OnEndOfAlgorithm`이 없다는 것을 assert가 아닌 명시 검사 후, 아래 패턴을 생성 코드에 삽입·추가한다. 로컬 데이터를 전달받지 못한 엔진의 `exit 0`과 합성/페이퍼 체결을 성공으로 오인하지 않는다.

```python
marker = '    def OnData(self, data):\n'
if code.count(marker) != 1 or 'def OnEndOfAlgorithm' in code:
    raise ValueError('vendor generator hook changed')
code = code.replace(marker, marker + '''        if not self.IsWarmingUp:
            seen = getattr(self, '_research_seen', [set(), set()])
            for n, symbol in enumerate((self.symbols[0], self.kospi_symbol)):
                if symbol is not None and data.ContainsKey(symbol):
                    item = data[symbol]
                    if not item.IsFillForward:
                        seen[n].add(item.Time.ToString('yyyyMMdd') if hasattr(item.Time, 'ToString') else item.Time.strftime('%Y%m%d'))
            self._research_seen = seen
''', 1)
code += '''\n    def OnEndOfAlgorithm(self):
        seen = getattr(self, '_research_seen', [set(), set()])
        self.SetRuntimeStatistic('ResearchStockDays', ','.join(sorted(seen[0])))
        self.SetRuntimeStatistic('ResearchIndexDays', ','.join(sorted(seen[1])))
'''
compile(code, 'research_main.py', 'exec')
```

- `LeanExecutor.run(project, timeout=120)` 뒤 `Algorithm.json` (없으면 실패), `statistics`, runtime의 `ResearchStockDays/ResearchIndexDays`가 각각 양수이면서 `validated_dates` 내에 속하고 동일한 날짜 집합인지 검증한다. 초기/종료 거래일의 최소 허용 기준은 예제 창에서 실제 소비 날짜 20개 이상, 주식·지수 양쪽 동일. 0 simulated orders는 정상이며, 주문 건수는 `orders` 및 엔진 통계 대조. 시간대/소스/워밍업이 안 맞으면 제한 완화하지 말고 격리 로그로 조사한다. `summary.json`과 `report.md`를 `<run>`에 작성(입력 해시, 일봉 범위, 표본수, 평가 범위, fill/adjusted/비용 가정, 고정 이미지, 결과 경로, **실주문 0**). 수익률을 표기하는 경우 `기능 검증용, 투자 성과 아님`을 같이 표시한다.
- GREEN: `/usr/bin/python3.12 -m unittest discover -s tests -p test_kis_lean_history.py -q`와 `bash -n ops/kis_lean_runtime.sh`. 합성 실행은 `bash ops/kis_lean_runtime.sh smoke`(합성 종가 4개와 주문 0). 실제 실행은 A2 결과를 `DATASET`에 넣고 `bash ops/kis_lean_runtime.sh history "$DATASET"` → `status: ok`, `source: KIS live REST`인 JSON, 보고서 및 `Algorithm.json` 존재, 런타임 실데이터 표식·통계가 일치. 변경 파일만 커밋하고 아직 E2E가 아니면 그렇게 적는다.

### A5. MCP 경계 구현 및 Telegram 인수 (재로드 1회)

1. A2 통과 뒤에만 `~/.local/bin/hermes config set mcp_servers.kis-market.tools.include '["market_status","read_krx_quote","save_krx_history_sample"]'`. `~/.local/bin/hermes mcp test kis-market`은 stdio 연결과 3개 discovery, `~/.local/bin/hermes tools list --platform telegram`은 정확한 세 allowlist를 재확인한다. 일부 성공이어도 역사적 도구를 운영에 추가하지 않는다. 가지는 키나 `kis-trading`을 추가하지 않는다.
2. 격리된 공식 Backtester MCP의 허용된 도구가 A4의 로컬 데이터만 소비하며 캐시 미스에 인증/네트워크 fallback이 없음을 실제 확인하면 우선 재사용한다. 안 되면 `ops/kis_research_mcp.py`, `tests/test_kis_research_mcp.py`에 stdio 도구 `run_history_sample`과 `get_research_run`만 제공한다. 입력은 A2 결과의 `dataset_id`와 서버가 만든 `run_id`만 허용한다. A2의 사용자 경로는 호환이 필요하면 내부에 두고 Hermes에는 ID만 노출한다. 경로를 서버가 확정하고 A4 격리 CLI를 절대 경로·인자 배열로 내부 실행한다. 시나리오 스코프 검증, 경로 이탈·심링크·잘못된 ID 거부, 타임아웃 및 동시 실행 상한, 동일 요청 중복 억제, 캐시 누락시 네트워크·자격증명 접근 없음이 RED/GREEN 기준이다. `python3 -m unittest discover -s tests -p test_kis_research_mcp.py -q`에서 먼저 RED, 이후 GREEN. 결과는 ID·상태·검증 요약만 전달한다. 상주 Backtester나 공개 HTTP를 추가하지 않는다.
3. Telegram `/reload-mcp` 뒤 동일 세션에서 “KIS 삼성전자 샘플 일봉을 받아 Lean으로 재현 리포트 만들어줘”를 수행한다. **실제 일봉 MCP 이벤트 → 리서치 MCP 이벤트 → 로컬 `Algorithm.json`·결과 ID → Telegram 요약**을 대조한다. 셸/HTTP 직접 호출 또는 인증 fallback 발생 시 실패. `mcp test`와 도구 목록만으로 종료하지 않는다. Webapp도 기존 인증과 해당 도구 경로로 최소 한 번 검증한다.
4. 실패 시 새 리서치 MCP 비활성화, 일봉이 실패했다면 `~/.local/bin/hermes config set mcp_servers.kis-market.tools.include '["market_status","read_krx_quote"]'`로 복구하고 대상 세션 재로드. Gateway 재시작·키 재등록으로 우회하지 않는다. `docs/09_KIS_LOCAL_SETUP.md`, `docs/08_INFRA_ACCEPTANCE.md`, `HANDOFF.md`에 실제 통과한 단계와 실패를 기록하고, 정본 무변경과 전체 회귀 검사 뒤 해당 문서만 커밋한다.

## 실행 작업 — B. 기능군 제품화 큐와 종료 조건

실행 순서는 **A와 B1 검토 → C1–C2 무주문 전략 재생 → C3 장중 수집 및 필요한 B2–B5만 구현 → C4–C6 채널 검증 → B6 운영 인수**다. B 전체가 끝날 때까지 C를 미루지 않는다. 항목마다 기능 소유자·공식 작업 경로·공개 근거·테스트 데이터·재현 명령을 `docs/10_KIS_CAPABILITY_MATRIX.md`에 기록하고, 추가 코드가 필요한 항목은 상세 RED/GREEN 실행 계획을 먼저 작성한다. 전 범위 시장 지원·동시 실행·거래 UI를 한 커밋에 묶지 않는다.

1. **벤더/공개 구현 인벤토리:** `$HOME/.local/share/investment-os/kis-ai-extensions-0.1.0/open-trading-api`에서 `git ls-tree -r --name-only f098dc73cd418042d74f3c09c8dc6b80ee50f6a0 -- examples_llm examples_user backtester strategy_builder MCP`; XLSX 시트별 TR·환경·페이지·시세 시간·계좌 권한을 추출. AlgoLab 인덱스/사이트맵/기존 본문의 고유 행과 `python-kis`, `mojito`, `korea-investment-stock`의 검토 파일·커밋·라이선스를 대조한다. 결과: 공개 사례 고유 50건 또는 당일 공식 목록 변경 수를 근거와 함께 대사, 사례당 ‘채택/보류/제외/근거 없음’과 대응 테스트 ID 존재. 키움·MT5·암호화폐 사례는 패턴 참조이지 KIS 호환이라고 적지 않는다. 근거/검토하지 못한 리포는 분리한다.
2. **시장 데이터 확장:** `ops/kis_quote_check.py`, `ops/kis_market_service.py`, `ops/kis_market_mcp.py`에 한 공식 endpoint 계약씩 추가. 검증은 `tests/test_kis_history_check.py`, `tests/test_kis_market_service.py`, `tests/kis_market_socket_smoke.py`의 해당 기능군으로 한다. RED는 잘못된 종목/거래소, 과다 페이지, 중복, 제한, 오래된 세션 응답, 범위 불일치. GREEN은 비밀 없는 fixture, 운영 전 실제 승인된 읽기 한 건. 분봉 응답 시간과 거래일/타임존 분리, KRX/NXT 구분, 해외 심볼/거래소 형식 검증. 장중 읽기 전용 WebSocket은 C3의 **별도 필수 인수**다. 일봉 기반 기능의 선행 요건은 아니다.
3. **연구·백테스트:** `research/README.md`와 `ops/kis_lean_history.py`를 사용해 버전이 붙은 전략·비용·기준선·범위의 결과를 남긴다. 기준선/과적합 검토 이후에만 batch/최적화를 재사용한다. 검증은 `tests/test_kis_lean_history.py`에 미래 데이터, 불충분한 이력, 무매매·오류를 추가하고 동일 데이터/전략/버전에서 통계와 해시 재현을 보인다. 운영에서 임의 YAML·불특정 경로·무제한 조합을 받지 않는다.
4. **관찰·복기·중복 제한:** `research/README.md`에 시나리오 ID, 고정 시점·무효·만료 기준 및 복기 링크를 정의한다. 실제 시세 시각과 유추 시각을 구별. 결정론 평가가 필요하면 `research/swing_replay.py`의 적합한 부분부터 확장하고 `tests/test_swing_replay.py`에 재시작·동일 이벤트 중복·만료·결측을 RED/GREEN으로 넣는다. 동일 이벤트 두 번에 알림 한 번, 자료 없음은 정상 신호 아님, 휴장·지연·권한 부족을 구분해야 통과. 기존 Hermes Cron은 반복 부담 감소가 확인되고 사용자가 요청할 때만 사용한다.
5. **오프라인 집행 사례 검증:** `research/swing_replay.py`·`tests/test_swing_replay.py`의 fixture에서 모델/명령 쪽 계좌 접근이나 브로커 호출 없이 `부분체결 → 취소 → 남은 수량`, `타임아웃 → 결과 미확정 → 재조회 사실`, `재시작 → 중복 없음`을 테스트한다. 반례 fixture는 모의 실거래 어댑터나 성능 백테스트가 아니다. D/E 승인이 없다면 여기서 멈춘다. 승인되면 API/모의 계좌·위험 한도를 다시 확인하고, 독립 결정론 실행기·중단·대사에 대해 별도 설계를 작성한다. 레버리지, 세션 승계, 실주문 자동 승격, 다계좌 기본값 없음.
6. **운영 인수:** `docs/05_LOCAL_OPS_AND_VPS.md`, `docs/08_INFRA_ACCEPTANCE.md`, `HANDOFF.md`에 업데이트, 롤백, 중지, 데이터 위치, 복원, 자격증명 재등록과 공급자 장애 대응을 문서화한다. 기존 `python -m ops.doctor`와 새 통합 검사를 나란히 실행하고, 합성/실데이터/승인 보류 상태를 각각 기록한다. 소스와 실행용 Lean hardening의 설치 재현 방법은 별도 해시 포함 diff로 보존하고 운영 secrets는 복원 시험에 넣지 않는다. Windows 종료 후 PC 비가동은 장애 도메인으로 남는다. VPS는 사용자가 필요성을 지정할 때 별도 검증, 가격 확인과 승인.

## 실행 작업 — C. MNF 운용 및 Hermes 채널별 인수

A는 데이터 연결 증명이지 MNF 구현 완료가 아니다. B의 인벤토리를 시작하되, 무주문 MNF 리플레이(C1–C2)를 전체 시장 어댑터 확장보다 우선한다. 코드 단위마다 RED → GREEN → 경로별 커밋, 운영 변경마다 이전 설정/등록 상태를 읽어 복구 지점을 확보한다.

1. **C1 — 규칙과 기록 고정.** `research/swing_replay.py`, `research/synthetic-swing-v1.json`, `tests/test_swing_replay.py`를 재사용한다. 필요 레코드만 추가하고, 과거 원본 fixture와 `research/templates/{scenario,review}.md`의 기존 ID를 보존한다. `MNF-01`~`06`마다 테스트 이름·입력/기대 결과·원문·승인/적용 불가 표시를 `docs/10_KIS_CAPABILITY_MATRIX.md`에 연결한다. 단계별 `python3 -m unittest discover -s tests -p test_swing_replay.py -v`: 새 케이스 먼저 실패, 구현 후 6단계별 정상/차단 분기 모두 통과. 공통 부재·만료·미확정은 fail closed. 모호한 사용자 규칙은 `manual_required`로 남기고 사람이 결정을 입력할 수 있어야 통과하며 임의 수치로 채우지 않는다. 수정은 새 revision이고 승인 기록은 Hermes가 만들어내지 않는다.
2. **C2 — 한 건을 처음부터 끝까지 재생.** `tests/test_mnf_workflow.py`에서 `허가→후보(탈락 포함)→동결 계획→관측·보유→청산 관찰→복기`를 고정된 시간 순서로 실행한다. `python3 -m unittest discover -s tests -p test_mnf_workflow.py -v`: 정상 루프와 `무거래·결측·허가 하향·리스크 충돌·철회·재시작`이 통과하고, 미래 이벤트 제외와 원본 계획 불변을 확인. 이벤트 ID/시나리오 버전으로 각 단계의 MCP 응답 및 리포트를 역추적 가능해야 함. 이후 실제 데이터로 **읽기 전용 관찰 1건**을 달성하되 재량을 표본 한 건이나 SMA 프리셋으로 대체하지 않는다. 백테스트는 재현 가능한 가설만 기준선과 비교한다. 사용자 운용 성공 기준은 수익률보다 `예외 개입 수·놓친 확인·오경보·소요 시간·계획 이탈`을 먼저 기록한다.
3. **C3 — 직접 WebSocket과 복구.** `ops/kis_market_stream.py`는 기존 자격증명 서비스 경계 내부의 구독 루프만 추가한다. `tests/test_kis_market_stream.py`를 먼저 추가하고 `python3 -m unittest discover -s tests -p test_kis_market_stream.py -v`: 잘못된 TR/심볼, ACK 거절·중복, ping 성공/데이터 stale, 단절·재접속·옛 세대 이벤트, 부분 결측, 순서 역전, rate-limit·인증 만료, 휴장을 시험한다. 정규장 공개 시세 채널 1개에서 별도 승인된 읽기 시험: 최초 ACK → 데이터의 세션·시각 확인 → 통제된 재연결 → 재구독 확인 → REST 대조 가능 범위/미해결 결측 확인. `ops/kis_market_mcp.py`의 상태 읽기에서 마지막 정상 시간과 `closed/stale/gap/recovering`을 노출하고, 실제 장중 읽기 전에는 `unsupported/unverified`로 표시한다. 공개 호가/시장 체결과 사용자 계좌 체결 통보를 혼동하지 않는다.
4. **C4 — Bot.** 기존 DM/Webapp에서 C2 기록을 MCP로 읽고 `같은 입력 → 같은 판정`, 승인 없는 변경·처리·발송 및 직접 HTTP/셸 호출 없음, 요청 대상과 빈 결과 등을 실제 trace로 인수한다. 코드에서 계산할 값을 모델이 다시 계산하지 않는다. 즉시 대응이 필요한 전략은 장중 코드가 관측 상태를 저장하더라도 이 제품의 기본 지원 전략이 아니다. 실시간 푸시가 필요하다고 확인되면 기존 로컬 Hermes 이벤트 경로가 **승인된 이벤트 ID만 받고 Bot이 MCP로 상세를 조회**하는지 별도로 시험한다. 가능 여부를 확인하기 전 공개 웹훅을 추가하거나 Cron/Heartbeat를 실시간 알림 SLA로 표현하지 않는다.
5. **C5 — Cron.** `hermes cron create --help`와 기존 운영 도구 제한을 대조하고, 테스트 작업은 `--paused --deliver local --workdir /home/marce/investment-os`로 생성해 승인된 수동 실행만 한다. `hermes cron runs <job_id>`(실행 CLI의 `runs --help`로 인자 확인), 도구 trace, 결과 ID를 대조한다. 장전/장후/주말 각각 거래일·휴일·조기 폐장·중복·누락/재시작 fixture 통과 후 필요 시간표만 등록한다. `job_kind + market + session + trading_date (+ report_revision)`으로 보고서 중복을 제어하고, 전송 완료가 확인되지 않은 장애는 미확정으로 남긴다. `closed`와 `source_down`을 혼동하지 않는다. 같은 장애는 최초/복구 전이만 묶어서 보낸다. 의존 MCP가 없을 때 자동으로 다른 도구를 쓰지 않는다. 초기 장애/재시작 시험은 승인 전 사용자 채팅에 보내지 않는다.
6. **C6 — Heartbeat.** 실제 채널이 지원하는 명령으로 테스트 작업 하나를 짧게 추적해 `running → completed/failed`를 읽는 MCP 이벤트, 변화 없는 틱의 무전송, 활성 사용자 요청 우선, 정지 후 추가 호출 없음까지 확인한다. Bot 및 Cron의 메시지를 복제하지 않는다. 데스크톱 종료 시 가동이나 장애 감지가 보장되지 않는 점을 수용하고, 필요해졌을 때만 독립 호스트를 검토한다.

**출시 판정:** `docs/10_KIS_CAPABILITY_MATRIX.md`의 각 행은 `공식 계약 / fixture / live read / consumer trace(Bot·Cron·Heartbeat 해당분) / 사람 승인 또는 적용 불가와 이유`를 각각 기록한다. 전체 MCP 이름 발견과 실제 도구 호출을 분리하며, 주문·실계좌·재현 불가 구간은 통과로 세지 않는다. Bot·Cron·Heartbeat 각각 실제 허용 도구를 확인한다. 장중 무인 흐름은 제한된 MCP 외의 셸/HTTP·승인·계좌 도구가 없어야 한다. 현재 채널/버전이 필요한 제한을 강제하지 못하면 제한된 로컬 컨텍스트로 시험하고 그 채널의 무인 운영은 `차단`으로 둔다. 프롬프트의 ‘툴 사용 금지’만으로 격리 통과 처리하지 않는다.

## 테스트·배포 최종 점검

```bash
cd /home/marce/investment-os
H="$HOME/.local/bin/hermes"
HP="$HOME/.hermes/installs/58592f1ea2d664dc/environments/de1166a46e05470cabb8cd547533bc03/venv/bin/python"
"$HP" -m unittest discover -s tests -q
git diff --check
git diff --cached --check
git diff HEAD --exit-code -- docs/02_INVESTMENT_PLAYBOOK.md docs/03_INFRASTRUCTURE_SPEC.md
systemctl --user is-active hermes-gateway.service
"$H" mcp list
```

기대: 전체 테스트 통과(기존 43에 새 테스트 추가), diff 검증 0, Gateway `active`, `tradingview` disabled, `kis-market`에는 검증한 읽기만. 02/03의 기존 HEAD 대비 변경이 없음을 확인. 실패 시 기존 기능 회귀, 로컬 데이터 오염, MCP allowlist 변경 여부를 구분하고 권한을 넓혀 해결하지 않는다. 기능별 상태는 `공식 문서/샘플`, `fixture 통과`, `실제 API 통과`, `운영 채널 통과`, `승인 보류`로 구별한다.

## 리스크 / 트레이드오프 / 열린 결정

- KIS 데이터와 커뮤니티 코드의 사용 조건은 별개다. 커뮤니티 코드를 복사·설치하기 전에 라이선스·출처·의존성을 확인하고, 기본은 패턴 비교와 공식 기능 재사용이다. 실데이터·키는 커뮤니티 도구/Codex/Telegram/Git으로 보내지 않는다.
- 주문·잔고·체결 연결을 목업 성공으로 포장하지 않는다. 보류 항목에 구현 완료 체크를 하지 않는다. 지금 할 수 있는 기능은 데이터·연구·오프라인 상태 검증이다.
- 주식과 벤치마크의 달력·가격 조정, 결측·휴장·서머타임과 Lean `OnData` 시점이 다르다. 성과 연구 시 종가 확인 후 다음 적격 실행·비용·벤치마크·표본외 검증이 별도 필요하다. 이번 첫 샘플은 end-to-end 기능 검사다.
- KIS의 사용권·서비스 조건과 조회 한도/세션별 TR은 공식 문서로 확인한 범위만 구현한다. 거래 권한을 얻는 방법과 유료 연결은 별도 승인이다. 단일 VPS, 새 Frontend, 자체 웹훅, 전체 거래소 어댑터를 추가하기 전에 사용 범위와 운영 이익을 확인한다.
- A에서 사람에게 필요한 행위는 구 버전이면 **키를 다시 넣지 않는 관리자 업데이트 한 번**, 그리고 필요하면 **Telegram MCP 갱신 한 번**뿐이다. 서비스 계정의 신뢰 경계나 `sudo`를 우회하지 않는다.
