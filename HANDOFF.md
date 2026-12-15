# Investment OS — Antigravity CLI (`agy`)에서 이어서 작업하기

Antigravity CLI (`agy`)는 WSL의 `/home/marce/investment-os`에서 개발·연구·검증에 사용한다. 목표 일상 운용은 Hermes가 시장 조사부터 복기·장애 후속 조치까지 주도한다. Telegram `/invest`는 선택 채널이다. [AGENTS.md](AGENTS.md)와 이 문서를 먼저 읽고, [02 투자 정본](docs/02_INVESTMENT_PLAYBOOK.md)과 [03 인프라 정본](docs/03_INFRASTRUCTURE_SPEC.md)을 따른다.

기본 작업 브랜치는 `main`이다. 시작할 때 `git status --short --branch`로 작업 상태를 확인한다. `CODEX_HANDOFF.md`는 2026-12-03 초기 채널 전환 기록이다.

## 현재 작업

- **MNF 단계 1 P0–P2 전수 구현 및 격차(G1–G15) 해소 · 2026-12-15 KST:** CIO 승인에 따라 [MNF 단계 1 정제·격차 설계](research/investor-methods/mnf-stage1-system-synthesis.md)의 P0→P1→P2 청사진 9개 항목을 표준 라이브러리 기반으로 전수 구현·검증했다(정책 기본값 `C → denied`·정본 `02`/`03`·`mnf-observer.service`의 `AF_UNIX` 경계 유지, 모든 임계치 설정 분리).
  - **P0 (안전·감시·Two-Pass·초안·`Decimal`):** `ops/mnf_observer.py`에 tracked 계획 정규장 10분 주기 감시(`afternoon_risk`/`overnight_risk`/`intraday_HHMM`), `open_krw` 결측 시 `last` 폴백 차단 + `open_missing` 경보, 익일 `pre_open` 보유 `basis:"close"` 종가 확정 대사(`outcome.confirmed_close_protection`·침해 경보), 4대 직교 경보(`[시장·구조·계좌·상태]`) 및 `stop_today` `[계좌경보]`를 구현했다. `research/mnf_prep.py`는 `entry: null` 현금/보유전용 초안, `denied`/`unknown`/`selective` 차단, `protect < confirmation.price <= cap < target` `Decimal` 불변식, `evening_provisional` 2단계 준비, `prep/{day}/*.json` 저장을 지원한다. `research/mnf_rules.py`는 Open R·그룹 집중·ADV 참여율·`structural_risk_multiplier`·`portfolio_risk_summary` 서킷브레이커·`check_protection_ratchet`·청산 5우선순위를 추가했고, `research/mnf_operations.py`는 `Decimal` 단일 비교·보유 다일 생애주기(`watch` 추가매수 차단, `time_stop_due`, 이월 시 보호 완화 자동 차단)를 적용했다.
  - **P1/P2 (115일·구조관측기·분리 `ingest`·이중가림 복기·게이트웨이):** `ops/kis_quote_check.py`·`ops/kis_market_service.py`에 115역일 창, 15:30 KST 이후 당일 `allow_today` 잠정봉, `acml_tr_pbmn`, `index_history`, KOSPI 캐시(중복 호출 1회 축소), `FHKST01010200` 호가(`asking_price`)를 구현했다(루트 소유 `/usr/local/lib/kis-investment-market/{kis_quote_check.py,kis_market_service.py}`는 소유자 `sudo` 동기화 대기). 신규 `research/mnf_structure.py`(Look-Ahead 없는 우측 2봉 피벗·5/20/60 SMA·거래량 비대칭·상단 소모·ATR 압축·마감 질·스윕 회복), `ops/mnf_ingest.py` + `ops/systemd/mnf-ingest.service`(KIS 마스터×KRX 업종/대장주 압축, OpenDART 정정 공시·ECB 스냅샷 → `pre_open` 연결, `ops/mnf_release.py` 포함), `research/mnf_review.py`(Severity-4 생존위반 최상단 분리·결과가림 2×2·`Z06` 종목/매입가 가림 위험표·기법×국면 R기대값·MDD+회복기간·조건부 금지 클러스터링·Freeze Window), `ops/mnf_gateway.py` `prep` 비블로킹 아티팩트 뷰, `research/mnf_decisions.py` 확장 선택지, `./operate/invest review|portfolio-risk`·`mnf-obs` MCP 3종(`analyze_mnf_week_review`, `check_portfolio_risk`, `inspect_krx_orderbook`)·`operate/agy-ops.settings.json`을 연결했다.
  - **검증:** MCP venv 전체 회귀 + 신규 `tests/test_mnf_stage1_refinements.py` 통과, Qlib 회귀 11개 통과, `agy plugin validate .agents/plugins/invos --strict` 통과, 개장 중 KIS 소켓 실조회(`survey` 코스피+코스닥 업종 분리 순위, `screen` 구조 지표·`order_authorized: false`) 확인.

- **MNF 방법론 심층 정제 및 단계 1 격차 분석 · 2026-12-11 KST:** 기존 215편과 신규 `aside` 공개 원문 5편(`실전매매운영메뉴얼` 2편, `리스크관리` 2편, `호가.체결` 1편; 누적 고유 **220편** = 본문 209 + 목차 11) 및 `d06e7e5` 코드를 대조해 [단계 1 방법론 정제 및 적용 설계](research/investor-methods/mnf-stage1-system-synthesis.md)를 작성하고 [검수 원장](research/investor-methods/mnf-article-review.md)에 반영했다. 핵심 도출: ① **4대 경보 체계(시장·구조·계좌·상태)** ② **원칙 위반의 장중 즉시 중단 vs 장후 구조적 제한 연결** ③ **스윙 적용 4대 체결·마감 신호(시초 3–5분 안착, 마감 질, 상단 소모/압축, 저점 스윕 회복)** ④ **검증된 코드 격차 G1–G15 및 P0–P2 청사진**(최상위 P0: 10:00~15:30 5.5시간 사각지대 해소, 익일 장전 보유 종가 보호 확정 및 Two-Pass 저녁 준비, `build_plan_draft` `entry: null`·허가 차단·`Decimal` 통일). 아울러 `.local/mnf-forward-pilot/forward` 최종 실측은 구버전 `observe.py` 기준 **5/9 관측(12-07 3/3, 12-08 0/3, 12-09 2/3·`post_close` 누락, `outcome` 0/3)**으로 확인됐다.

- **단계 1 (건별 승인 자율 집행) 설계 점검 및 구현 · 2026-12-09 KST:** 정본 `02`·`12`의 단계 1 의도(AI가 시장 조사 → 후보 압축 → 위험 기반 수량·계획 초안까지 자율 수행, CIO 건별 승인 후 장중 무개입 조건 평가·보호·대사) 대비 코드 격차를 점검하고 핵심 경로를 구현했다.
  - **MNF-F01/F02/F05 준비·초안 계층:** `research/mnf_rules.py`에 위험·집중·총노출 3중 한도 기반 `size_long_plan` 추가, `research/mnf_screen.py`에 기존 `mnf-daily-screen-research-v1` 해시 호환을 유지한 채 Stage-1 v2(`mnf-daily-screen-research-v2`) 20봉 평균 거래대금·일중 변동폭·고점 괴리·구간 위치·강제 제외(`forced_exclusions`) 추가, `research/mnf_prep.py`에 읽기 전용 KIS `market_survey`(코스피·코스닥·VKOSPI·업종 상대강도·확산 괴리 경고·장중/확정 정렬 계층 분리)·`screen_symbols`(강제 제외 점검 가능 여부 `forced_exclusions_status` 분리)·`build_plan_draft`/`draft_plan_from_spec`(`close` 기준 `confirmed_close`·`entry_price_basis`·보유 보호·시각·`allow_nan=False` 검증 포함)을 구현해 `./operate/invest survey|screen|size|draft` 및 `mnf-obs` MCP(`survey_krx_market`, `screen_krx_symbols`, `size_mnf_plan`, `draft_mnf_plan`)로 연결했다. 읽기 전용 래퍼 `operate/agy-ops.settings.json`에 `survey|screen|size|draft` 허용, `week` 단일 ISO 날짜 제한·`week --review` 및 `edit_file` 차단을 반영하고, `research/mnf.py`에 `allow_abbrev=False`를 적용했다.
  - **계획 기반 장중 자율 관찰 (`ops/mnf_observer.py`):** 기존 지수 전용 관측의 한계(`checks={}`·`holding_structure` 고정·`provisional` 고정)를 수정해, 고정 계획에 보유·활성 진입 후보가 있으면 KIS 종목 시세를 수집해 `open_gap`/`entry_check`/`intraday`에서 `held_protection`과 사전 승인 진입(`manual_required: false`)을 자동 판정하고, 종목별 시세 장애·거래정지·시장경고 시 보유 보호 알림 유지(`missing`/`halted`/`no_trade` 오해제·무확인 오표시 방지)와 신규 차단을 독립 처리하며, 5분 유효기간(`fresh_until`) 경과만으로 미해결 알림을 오해제하지 않고 벽시계 역행(WSL NTP)에도 안전하게 기록한다. 익일 장전에는 전일 확정 지수 일봉을 `outcome`으로 자동 연결한다.
  - **KIS 시세 파서·배포 전 격차 보완:** `ops/kis_quote_check.py`가 `inquire-price`의 시가·거래량·거래대금·호가단위·거래정지·시장경고/정리매매/관리종목 플래그와 VKOSPI(`0503`) 스냅샷을 하위 호환으로 파싱하도록 확장했다(루트 소유 `/usr/local/lib/kis-investment-market/kis_quote_check.py` 갱신은 소유자 `sudo` 검토 후 적용). `ops/mnf_release.py`·`research/scenarios/__main__.py`(표준 라이브러리 전용 `rehearse` 패키징)와 `ops/kis_market_install.sh`(`--operator-user`) 격차를 해소했다.
  - **검증:** 로컬 회귀 187개(MCP venv, Qlib 1건 건너뜀) + Qlib 전용 회귀 11개 + `mnf-obs` 실 stdio MCP(10종 도구, `draft_mnf_plan` 포함) + `agy plugin validate .agents/plugins/invos --strict` 통과. `2026-12-09 10:18~11:03 KST` 개장 중 읽기 전용 KIS 소켓으로 `survey`·`screen`·임시 저장소 계획 기반 장중 판정(`order_authorized: false`)과 CLI `draft` → `freeze` 왕복을 확인했고, 커밋된 `HEAD` 기반 `ops/mnf_release.py` 압축 해제본에서 표준 라이브러리 Python 3만으로 `research.mnf --help`·`research.scenarios rehearse --help` 실행을 검증했다.

- **로컬 개발 주축 전환 완료 · 2026-12-09 KST (Codex → Antigravity CLI):** 로컬 WSL 개발·연구·검증 주축을 `agy`로 이전했다. 프로젝트 전용 MCP 6종(`kis-code` 4개 도구 fail-closed 래퍼 `ops/kis_code_mcp.py`, `kis-strategy`, `kis-market`, `kis-research`, `mnf-obs`, `aside`)과 스킬 2종(`mnf-daily-ops`, `kis-research-toolkit`)을 저장소 내 격리 플러그인(`.agents/plugins/invos/`)으로 구성해 `agy plugin validate --strict` 경고 0건 및 실제 `agy` 세션 인식을 검증했다. 읽기 전용 운용 래퍼 `operate/agy-ops`(+ `operate/agy-ops.settings.json`)에서 합성 계획 조회(`16d83c620fea`, `order_authorized: false`)와 `write_file` 하드 거부를 검증한 뒤 기존 `operate/codex-ops`를 삭제했다. 전역 플러그인 `ponytail`(5.3.3)과 `caveman`(공식 `--only antigravity-cli`, 9 skills·1 rule)을 정식 설치했다. 확인 명령은 `agy plugin list`, `agy plugin validate .agents/plugins/invos --strict`, `systemctl is-active kis-investment-market.socket`, `systemctl --user list-timers 'mnf-forward-pilot-*'`다.

- **Hermes 운용 인수 및 모델 제공자 후속 검토:** 현재 `/invest`는 명령·버튼 중심의 기준선이다. 다음 인수 대상은 Hermes 자체 세션의 증거 조회·계획 초안·CIO 연구 검토·복기, 이어서 Cron·Heartbeat의 제한된 반복 작업과 복구다. CIO는 원격 Hermes의 모델 제공자를 Google AI Studio API 키(`GOOGLE_API_KEY`, `provider: gemini`) 또는 GCP Vertex AI(`provider: vertex`, ADC/Service Account JSON)로 전환하는 방안을 후속 검토 중이다(고정 리비전 `a428f5344f77` 지원 범위·비용 상한·자격증명 경계 검증 후 별도 승인). [공식 기능 활용과 인수](docs/12_INVESTMENT_OS_TARGET_C4.md#hermes-공식-기능-활용과-인수)

- **현재 상태 · 2026-12-09 10:20 KST:** WSL 시범 운용에서 예약 9회 중 5회(`12-07` 3/3, `12-08` 미기동 누락·소급 없음, `12-09` 장전·장중 2/3, 15:45 장후 대기)를 기록했다. 기존 Hermes Gateway는 중지·자동 시작 해제 상태다. [WSL 포워드 기록](docs/15_MNF_FORWARD_PILOT.md#2026-12-09-1020-kst-3일차-중간-확인)

- **Investment OS 스윙 운용 UX:** WSL `./operate/invest`, Telegram `/start`·`/invest`가 사용자 진입점이다. Telegram에서 보호·예외와 검토를 우선 표시하고 선택지·근거·연구 답변·복기를 연결한다. 장전·장후 요약과 장중 예외 알림은 SQLite에서 중복을 억제한다. 고정 Hermes의 주입 전송과 로컬 회귀 168개를 검증했다. 실제 휴대폰 인수, 자동 발송, 원격 활성화는 별도 범위다. [사용 사례와 인수](docs/05_LOCAL_OPS_AND_VPS.md#telegram-운용-화면과-인수) · [구현 커밋의 CI](https://github.com/marcellokim/investment-os/actions/runs/47625164325)

- **로컬 개발·원격 Hermes 배치:** 이전 `operate/codex-ops` 검증에 이어 `operate/agy-ops`에서 읽기 전용 합성 계획 조회와 쓰기 차단을 실제 `agy` 세션으로 확인했다. 원격 패키지에는 거래일 관찰 유닛, Unix 소켓, Hermes 조회·연구 답변과 SQLite 발송 대기열이 포함된다. 12월 6일 11:24:11 KST에 실제 Telegram 개인 DM의 합성 장전 브리핑 요청·응답 한 건을 대조했고, 테스트 세션을 종료했다. Lightsail 상시 운용, 실제 DM의 연구 답변·자동 발송, 계좌 조회, VPC와 실거래는 각각 인수·승인 대상이다. [원격 인수 절차](docs/05_LOCAL_OPS_AND_VPS.md#investment-os-원격-인수-절차) · [현재 C4](docs/11_INVESTMENT_OS_C4.md#구현-현황)

- **GitHub 연결:** WSL 사용자 PATH의 `gh`는 `marcellokim` 계정으로 인증돼 있다. 로컬 `origin`은 [비공개 `marcellokim/investment-os`](https://github.com/marcellokim/investment-os)다. 이 저장소의 `.git/config`에만 `gh` HTTPS 인증을 설정했다. `work/kis-mnf-mcp`의 작업은 `main`에 반영했다. 이후 완료한 변경은 `main`에 반영해 원격과 대조한다. GitHub PR 자동 머지는 개별 PR에서 선택할 수 있다. KIS 공식 XLSX 사본과 Windows 파일 메타데이터는 로컬에 둔다.

- **C4와 구현 기준:** 목표 컨텍스트·거래일 시퀀스·배포 뷰에 Hermes 운용, Antigravity CLI 개발·연구, 독립 실행 승인을 반영했다. 인수 순서는 WSL 여러 거래일, SQLite·가짜 브로커, 계좌 읽기·오프라인 KIS 계약, Lightsail 서울 4GB, AWS 서울 사설 VPC, 최대 5만 원 실거래다. [목표 C4](docs/12_INVESTMENT_OS_TARGET_C4.md) · [인프라 승인 게이트](docs/03_INFRASTRUCTURE_SPEC.md#8-단계별-납품-및-승인-게이트)

- **VPS 배포 전 작업표:** 시범 운용 마감, 대표 전체 사이클, 데이터·판정·Telegram 인수, KIS 계약, 패키지 설치·권한·복구와 승인 자료를 정리했다. 현재 배포 파일에서 합성 `rehearse` 진입점이 빠진 점과 시세 소켓을 `mnf-runtime`에 부여할 설치 경로를 확인할 항목으로 남겼다. [배포 전 작업표](docs/05_LOCAL_OPS_AND_VPS.md#vps-배포-전-작업표)

- **SQLite 리허설과 SDK:** 새 `research.scenarios rehearse`는 SQLite에 제출 의도와 대사를 기록하고, `--backup-store`로 별도 저장소에 복원한다. `mnf brief/day/options --rehearsal`은 같은 합성 계획의 상태를 시간 기준으로 조회한다. 기존 파일 리허설은 보존했다. 오프라인에서 `python-kis` 2.1.6의 주문·취소·체결 조회 계약 불일치를 확인했다. SDK 고정은 보류했다. [로컬 인수](docs/11_INVESTMENT_OS_C4.md#구현-현황) · [SDK 대조](docs/10_KIS_CAPABILITY_MATRIX.md#실운용-sdk-오프라인-요청-대조)

- **MNF 문서 검수:** [직장인 스윙 상세 운영 절차](research/investor-methods/mnf-office-worker-operating-manual.md), [시나리오 판단·제안 규칙](research/investor-methods/mnf-scenario-judgment-rules.md), [게시글별 검수 원장](research/investor-methods/mnf-article-review.md). 12월 3일까지 182편을 ID로 정리했고 본문 근거 172편 중 38편을 해당 작업에서 직접 대조했다. 적용 조건·금지·예외를 192개 규칙으로 연결했다. 원문의 C등급 제한 허용과 현 제품의 신규 차단은 별도 판단으로 기록했다. 전체 검수에는 게시글 전체 목록과 이용 권한이 확인된 본문 묶음 또는 접근 경로가 필요하다.

- **MNF 매매기법:** 12월 4일 공개 시리즈 1–33편을 개별 열람하고 기존 스윙 자료 7편을 교차 확인했다. 누적 고유 글 215편에 본문 근거 205편, 목차 10편이다. [기법 문서](research/investor-methods/mnf-trading-techniques.md)에 셋업·진입 확인·보호·무효화·반증과 규칙화 범위·AI 판단을 적었다. 차트분석·기술학교의 구조 판독과 직장인 스윙의 실제 대응 사례를 다음 검수 대상으로 둔다.

- **시장 기본 규칙과 AI 판단 문서:** [시장 기본 규칙](research/investor-methods/mnf-market-rules.md) 87개에 제도·계산·입력/기록 검사를 정리했다. [AI 판단 지침](research/investor-methods/mnf-ai-market-judgment.md)은 단순 판단 28개, 조건부 판단 31개, CIO 결정 2개를 다룬다. 먼저 사실과 적용 조건을 확인한 뒤 필요한 해석을 제시한다. 기존 MNF 검수 범위와 공식 거래소·공시 자료를 사용한 문서 작업이다.

- **판정의 기술 분류:** [MNF 판정 분류와 AI 기술 검증](research/investor-methods/mnf-decision-capability-review.md)에 코드 4개, AI 4개, CIO 2개로 분류한 근거를 적었다. 시나리오·시장·AI 기존 340개 행, 공통 규칙 12개, 매매기법 33편에 분류를 표시했다. [운용표](research/scenarios/mnf-workflow.md#코드aicio의-판단-지점)에 시간대별 역할을 연결했다. 로컬 회귀 149개 통과·Qlib 선택 검사 1개 건너뜀. 목표 모델의 한국 공시·MNF 자료 가림 평가와 주문 권한 검증은 남아 있다.

- **운용 판단 배분 결정:** [투자 정본 4.3](docs/02_INVESTMENT_PLAYBOOK.md#43-운용-판단-배분-결정)에 재현할 수 있는 판정은 코드, 검산이 쉬운 근거 추출·요약은 LLM, 규칙이 없는 재량 판단과 예외는 CIO로 명시했다. LLM은 [CIO 선택지 비교](research/investor-methods/mnf-decision-capability-review.md#cio-선택지-비교)에서 코드가 확인한 대응의 차이를 압축한다. 전체 대안과 제외 사유를 유지하고 운용 평가에서 누락·검토 시간을 확인한다.

- **운용 판단 감사·재구성:** [감사 보고서](docs/14_MNF_OPERATING_AUDIT.md). `mnf brief`·`mnf day`가 계획과 근거에 묶인 검토 요청을 제공한다. `mnf options`에서 전체 대안과 강조 목록을 대조하고 CIO가 선택한 응답은 `mnf record … decision`에 연구 기록으로 저장한다. 후속 메모가 미해결 예외를 해제하던 문제, 늦은 입력으로 과거 판정이 바뀌던 문제, 보호가 이하 신규 판정을 수정했다. 실제 거래일에서 선택지 누락·검토 소요 시간을 확인하는 인수가 다음 범위다.

- **제품 구조:** [거래일 운용](research/scenarios/mnf-workflow.md#로컬-에이전트-실행-계약)의 `./operate/invest`는 포워드 저장소를 기본으로 읽는다. Python 모듈 `research.mnf`와 기존 `research.scenarios mnf`는 같은 운용 명령으로 연결된다. 선택지와 장전 조회는 요약을 읽고 주간 복기와 다음 계획은 필요한 장후 기록만 읽는다. 전략 비교·Qlib·가짜 브로커는 [연구 CLI](research/scenarios/README.md)에 있다.

- **WSL 포워드 자료 경계:** CIO 승인 범위는 12월 7~9일 08:50·10:00·15:45 KST의 KIS 지수 조회와 로컬 기록이다. `systemctl --user list-timers 'mnf-forward-pilot-*'`와 `.local/mnf-forward-pilot/forward`를 대조한다. 이미 마감한 일봉 4거래일은 회고 검증으로 기록했다. [인수 절차와 완료 기준](docs/15_MNF_FORWARD_PILOT.md)

- **스윙 제품 흐름:** [원문 대조·운용표·실행 명령](research/scenarios/mnf-workflow.md). 기존 시나리오 해시에 장후 복기와 다음 거래일 계획을 연결하고, 장전 무응답과 장중 시장 허가 하향에도 기존 보유 조건을 별도로 평가한다. 장중 발견은 장후 후보로 이월하고, 주말 교정은 출처와 채택 여부를 다음 계획에 적는다. 실제 포워드로 확인할 범위는 사용자 소요 시간, 예외와 누락, 계획 준수다.

- **시나리오 제품 첫 납품:** [WSL 실행 및 인수 기록](research/scenarios/README.md). 불변 자료 판본에서 추세·평균회귀·Qlib을 동일 Lean 조건으로 실행했다. 재량의 결과 가림 복기와 가짜 브로커 부분체결·타임아웃·재시작을 검증했다. 다음 확인은 이용권한이 확인된 KRX 원가격·FDR·pykrx의 한국 소표본 결합이다. FDR 4종목·2지수는 원본과 Qlib `.bin`을 대조했고, 공식 KRX 키와 pykrx 접근이 없는 세션에서 통합은 보류했다.

- **우선순위 · 입력 계층:** [MNF 입력 원장](research/investor-methods/mnf-input-sources.md)에 본문 15개에서 추출한 입력, 공식 원천, 실제 증거와 가입 절차를 정리했다. 같은 기준일·범위의 입력을 기존 경로에서 얻을 수 있으면 재사용한다. KIS 현재 동종군·ECB 환율·DART 공개 정정 원문을 확인했고, OpenDART는 사용자가 `dart-verify` 성공을 확인했다.
- **KRX 인수 완료 · 2026-12-02 표본:** 사용자 로컬 `krx-verify`에서 유가증권·코스닥 일별매매정보가 모두 `ok`였다. 같은 날짜의 고정 FinanceDataReader 파일과 양 시장의 종목 수, 상승·하락·보합·미거래·결측 수, 거래대금이 일치했다. KRX 공식 갱신 일정은 다음 영업일 08:00 KST이며 표본의 실제 최초 게시·정정 시각은 미확인이다. KIS 일별 지수 거래대금과 KRX 종목 합계의 집계 범위 대조는 남았다. [실데이터 인수 기록](research/investor-methods/mnf-input-sources.md#실데이터-인수)
- **스윙 운용:** 활성 신규 시나리오는 한 번에 하나다. 시장 허가 → 업종·테마 → 후보 압축 → 진입 계획 → 보유 → 청산 또는 미진입 종료 → 복기를 단계별로 연결한다. [시장 허가 리플레이](research/mnf_workflow.py)는 구현됐고 관련 테스트 17개를 통과했다. 최근 KIS 일봉으로 후보 초안을 만들고, 선택 종목의 시나리오 근거를 초안 ID에 연결하는 MCP를 검증했다. 다일 상태 갱신·보유·종료 자동 연결은 후속 범위다.
- **MNF 독해:** 「시장의 구조」 6-3 「돈의 이동과 상대적 매력도」까지 본문을 확인했다. 다른 카테고리의 입력 관련 글은 [입력 원장](research/investor-methods/mnf-input-sources.md)에 기록했다. 「시장의 구조」 연재는 [독해 원장](research/investor-methods/mnf-aside-reading.md)에서 이어간다.
- **KIS·MNF 도구:** 프로젝트 격리 플러그인(`.agents/plugins/invos/`)에 등록된 KIS 문서(`kis-code`, 4종 fail-closed 래퍼)·전략(`kis-strategy`)·시세(`kis-market`)·연구(`kis-research`)·`mnf-obs` 및 `aside` MCP를 사용한다. 기존 일봉·Lean 결과와 후보 초안은 로컬 자료를 참조한다. 실시간 WebSocket과 계좌·주문은 별도 검증/승인 대상이다. [기능 매트릭스](docs/10_KIS_CAPABILITY_MATRIX.md)

- **실데이터 리허설:** KIS에서 다시 조회한 일봉으로 후보를 압축하고 기아 1건을 관찰했다. 시장 허가 근거가 부족해 진입 보류를 유지했고, 다음 두 세션을 별도 복기에 기록했다. 최근 완료 일봉과 시장 폭·거래대금·업종의 장중 스냅샷은 후속 KIS 조회에서 검증했다. 장중 스냅샷과 확정봉은 판단에 섞지 않는다. [사전 기록](research/2025-03-27-mnf-krx/scenario-v1.md) · [복기와 AlgoLab 대조](research/2025-03-27-mnf-krx/review-2026-12-03.md)

- **공개 구현 적용:** AlgoLab 공개 사례 52건의 판단과 대표 오픈소스의 적용을 [기능 매트릭스](docs/10_KIS_CAPABILITY_MATRIX.md)에 기록했다.
- **로컬 회귀:** 일상 운용 변경은 `python3 -B -m unittest discover -s tests -p 'test_mnf_operations.py' -q`로 확인한다. Telegram 응답과 발송 경계는 `test_mnf_remote.py`, Qlib 검증은 연구 전용 환경에서 확인한다. [거래일 검증](docs/13_MNF_DAILY_FLOW_REPORT.md#현재-운용-경계)

## 운영 전환 · 2026-12-03 KST

- Hermes Gateway는 중지하고 자동 시작을 해제했다. Hermes Telegram·Webapp·예약 경로는 퇴역했다. Codex에서 `hermes-tools` 등록과 실행 중이던 해당 프로세스를 제거했다. Hermes 로컬 세션과 설정 및 아래 검증 기록은 보존한다.
- KIS 시장 조회 소켓은 활성 상태다. TradingView, 반복 시장 관찰, live WS 및 계좌·주문은 별도 승인 또는 검증 대기다. Codex Remote Control 페어링은 확인하지 않았다.
- WSL의 Codex 전역 훅에서 Caveman 기본 모드와 Ponytail `full`의 자동 적용 및 훅 4개 신뢰를 확인했다. 새 Codex 스레드는 프로젝트의 `AGENTS.md`를 시작점으로 쓴다.
- 확인 명령은 `systemctl --user show hermes-gateway.service -p ActiveState -p UnitFileState -p MainPID`, `systemctl is-active kis-investment-market.socket`, `codex mcp list`다. [이전 운영 기록](docs/07_HERMES_OPERATING_PROFILE.md) · [초기 전환 기록](CODEX_HANDOFF.md)

## 전환 전 검증 기록

다음은 이전 채널의 당시 기록이다. Telegram 재로드나 Hermes 재가동 절차는 현재 작업에 적용하지 않는다.

- 승인된 실행 범위: [.hermes/plans/2026-12-02_083716-kis-algolab-product.md](.hermes/plans/2026-12-02_083716-kis-algolab-product.md), 로컬 브랜치 `work/kis-mnf-mcp`. 실계좌·주문·유료 서비스·원격 배포 및 Cron/Heartbeat 운영 활성화는 아직 하지 않았다. 기존 staged 파일을 보존한다.
- A1–A5: 소유자 WSL 업데이트 후 해시·health를 대조했다. Telegram `/reload-mcp`로 13개 도구를 재발견했고 기존 DM에서 **실제 일봉 저장 → Lean 실행 → 결과 조회**를 MCP로 검증했다. `005930`/KOSPI 동일 58거래일, 평가 38일, 실주문 0·내부 모의 1. DM 결과 `r-135e7415029f076443f70f81e4ecbb54`. 키 재등록·Gateway 재시작 없음. Webapp·Cron·Heartbeat·live WS는 별도 인수 대상이다.
- A3/A4 및 C1/C2: [기능·증거 매트릭스](docs/10_KIS_CAPABILITY_MATRIX.md)에 재현 기록을 추가했다. 고정 Lean 엔진에서 합성 63일 중 평가 43일의 양 시계열 날짜 일치와 모의 주문 0을 결과 JSON으로 검증했다. MNF 6단계 무주문 리플레이 및 반례 13개를 통과했다. 실제 일봉·전략 채택·운영 채널 검증과 별개다.
- C3–C6: KRX WebSocket 파서와 구독 복구 루프를 주입 소켓으로 검증했다. 문서의 `ws://`에 실전 접속키를 보내지 않으며 `get_monitor_health`는 `blocked`. `mnf-observation` MCP 3개를 등록해 합성 6단계·실제 저장 일봉 관찰·WS 준비 상태를 로컬에서 검증했다. Cron 로컬 1회 MCP 호출 및 격리 Heartbeat/실제 결과 조회도 확인했다. 운영 반복 Cron·Heartbeat와 live WS는 미활성이다. 자세한 증거는 [10 기능 매트릭스](docs/10_KIS_CAPABILITY_MATRIX.md#mnf운영-채널-후속-구현--2026-12-02-kst). 기존 DM에서 새 MNF 도구 이용 시 `/reload-mcp` 한 번이 남았다.
- 후보 압축 리허설 (MNF-F01~F03 일부): [공통 규칙 실행 기록](research/investor-methods/mnf-rule-foundation.md#kis-데이터로-실행한-후보-압축-리허설). KIS 실데이터 3종목×58봉을 `create_mnf_screen_draft`로 계산·저장하고, 격리 stdio에서 `get_mnf_screen_draft`로 같은 결과를 확인했다. 리뷰에서 발견한 저장 중단 경계는 잠금 하의 원자적 rename으로 바꾸고, 비교 기간에는 관측 봉과 달력 검증 여부를 명시했다. 회귀 110개 및 실제 KIS 재실행·재조회 확인: `mnf-screen-075666eb67d9c3e7c77acb5229eceb5d403d69b5bd0f4d993920bb5a23b1fdb0`. Hermes 허용 목록에도 두 도구를 추가했다. 현재 Telegram 세션 인수는 아직이며 `/reload-mcp` 뒤 도구 호출로 확인한다. 신규 진입 허가, 최신 일봉 스캔, 시장 폭·거래대금·업종 조회는 이 검증 범위에 없다.

- 전환 전 MNF 학습 상태: [읽기 원장](research/investor-methods/mnf-aside-reading.md) 기준 「시장의 구조」 6-2 본문까지 확인했다. 다음은 6-3 「돈의 이동과 상대적 매력도」(`224257761499`). Aside는 현재 Telegram Codex 런타임에서 Windows CLI 실행 시 WSL 소켓 오류가 나며, 공개 웹 조회로도 6-3 본문을 확인하지 못했다. 로컬 입력용 Cron `ece157472555`는 사용자 요청으로 삭제했고 재생성하지 않았다. Aside에서 공개 글을 한 편씩 열어 본문 끝까지 확인한 결과만 원장에 반영한다.

- 프로젝트 루트: 이 파일이 있는 디렉터리. 현재 WSL은 `/home/marce/investment-os`.
- 완료: systemd Gateway 자동 시작·단일 인스턴스, Telegram DM 왕복과 CLI→Telegram 세션 인수인계. Telegram 기존 도구 유지. [복원 리허설](docs/05_LOCAL_OPS_AND_VPS.md#로컬-복원-리허설--2026-12-01-kst): 임시 프로필의 설정·스킬·세션·프로젝트와 실제 Git 저장소 복원 검증. 운영 프로필과 비밀은 복사하지 않았다.
- Webapp: 2026-12-01 루프백 `127.0.0.1:9120`에서 일회용 로그인 교환과 동일 세션·프로젝트 파일의 인증 접근을 HTTP로 확인했다. 컴퓨터에서 `hermes webapp`으로 열면 된다. 사용자 브라우저에서의 화면 표시는 아직 확인하지 않았다. 일회용 링크는 그 기기에서만 열고 채팅에 공유하지 않는다. 복구·이관 점검은 [05 운영 문서](docs/05_LOCAL_OPS_AND_VPS.md)를 따른다.
- 외부 연동: [KIS 로컬 설치·검증 기록](docs/09_KIS_LOCAL_SETUP.md) · [외부 도구](docs/06_EXTERNAL_TOOLS.md). KIS 공식 문서 MCP 4개 활성, Trading MCP는 전용 환경에서 무인증 stdio 발견만 확인(운영 프로필 미등록). KIS AI Extensions는 공식 npm을 별도 참조 체크아웃에 설치하고 Hermes 연구 스킬만 등록했다. 실계좌 키는 사용자가 로컬 숨김 입력으로 1회 등록했으며 별도 조회 서비스만 암호화 자격증명을 사용한다. 사용자가 2026-12-01 KST `005930` 실전 REST 시세 한 건을 성공했다고 결과를 제공했다. Hermes에는 공식 전략/지표·YAML용 `kis-strategy` MCP를 활성 등록했고 기존 Telegram 대화는 `/reload-mcp`가 필요하다. TradingView는 사용자 결정으로 도입 보류(비활성 유지, OAuth·결제 안 함). KIS 우선. [AlgoLab 사례 50건](research/algolab-case-review.md)은 설계 참고다. Hermes 운영 설정에 현재가 도구를 활성화했다. 기존 대화에서의 조회, 계좌·주문은 별도다.
- KIS 실행 환경: 공식 Strategy Builder·Backtester 설치 및 격리 루프백 UI/API 확인. 2026-12-02 KST Docker rootless의 고정 Lean 이미지에서 합성 일봉 4건과 결과 JSON을 검증했다. [09 실행 환경](docs/09_KIS_LOCAL_SETUP.md#kis-연구-앱-실행-환경) 참조. 실제 일봉·전략 검증·주문은 별도다.
- KIS 운영 목표: WSL 명령은 초기 관리자 적용·진단용이다. 일봉/Lean 샘플은 기존 키를 조회 서비스에만 두고 Telegram에서 허용된 MCP로 실행할 수 있다. Hermes 공용 환경에 실전 키를 넣거나 주문 가능 MCP를 연결하지 않는다.
- 인수 기준: [08 인프라 체크리스트](docs/08_INFRA_ACCEPTANCE.md). `python3 -m ops.doctor`로 Gateway·Telegram·Webapp 접근 경계·KIS 문서·TradingView 설정을 읽기 전용으로 점검한다.
- 전략 방향: 주력은 **스윙매매**, 시장·국가·자산군 일괄 제한 없음. 상세 정책은 [02 투자 정본](docs/02_INVESTMENT_PLAYBOOK.md)을 따른다. 위 계획에 지정한 샘플과 무주문 검증만 재개한다. 정기 시장 Cron·실전 WS 연결·계좌·주문·유료 서비스·원격 이전은 별도 승인/검증 전 비활성이다.
- 현재 연구: [MNF 전체 범위·진척과 비판 검토 기준](research/investor-methods/mnf-corpus-study.md)에서 이어간다. MNF를 가설·반례의 출처로 쓰되 그대로 채택하지 않는다. 표시 전체 6,681편은 열람 완료 건수가 아니다. [스윙 네 역할](research/investor-methods/mnf-swing-system-assessment.md)과 [시스템매매 적용안](research/investor-methods/mnf-system-trading-assessment.md)은 제안이고 새 매매 규칙은 아직 미채택이다.
- 과거 합성 테스트: [SYN-SWING-V1](research/synthetic-swing-v1.md)은 단위 테스트 이력으로만 둔다. 이 테스트 결과를 실제 장·KIS 계약·체결 환경 검증으로 쓰지 않는다.
