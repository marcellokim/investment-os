# Investment OS · 구현 현황과 현재 C4

## v2.2 아키텍처 현행화 (2026-12-31 KST)

> 아래 본문은 2026-12-07~09 기준 초기 C4 기록(경로는 현행 2-Plane 기준으로 복구됨)이다. **현재 실제 운용 구조(`e69294c`)**는 다음과 같다.

- **물리 2-Plane 분리**: `runtime/`(배포 전용, 순수 Python 3.12 stdlib + `python3-cryptography`, `lab/` 역의존 0건 AST 강제) ↔ `lab/`(개발·연구·검증 전용).
- **MNF 3대 분석 축 (`runtime/analysis/`, 순수 stdlib 9모듈 + `calibrated_registry.json`)**: `schema.py`, `params.py`, `pit_reader.py`, `market_regime.py`(`MNF-MKT-001~035`), `fundamental.py`(`MNF-FND-001~031`, 지주사/금융업 폴백), `technical.py`(33기법 `T01..T33`+보완 3종, `T18`/`T24` dedup, 확정 ISO 주봉 MTF), `microstructure.py`(3-스크린·허매수 필터·`TRIANGLE_MISMATCH_WAIT`), `report_builder.py`, `calibrated_registry.json`(`v2.2-5y-pit-2026-12-29`).
- **5년 전종목 PIT DB (`.local/datasets/krx-pit-5y/pit.sqlite3`, `676 MB`, gitignored)**: `daily_ohlcv` `3,210,955` rows(`2022-01-03`~`2026-12-29`, `1,220`거래일), `symbols_meta` `2,987`종목(상장폐지 `315`, 관리이력 `523`, 금융업 `41`), `index_ohlcv` `6,201` rows, `financials_pit` `103,547` rows(OCF `1,367`), `corporate_events` `113` rows, `macro_pit` `14,809` rows / `18`계열(FRED 12 + ECOS 6, 오류 `0`건), Qlib export `.local/datasets/krx-pit-5y/qlib_csv`.
- **Hermes 실프로필 (`~/.hermes/profiles/invos/`) & 자동화**: `mnf-observation` MCP 도구 **28개**(`order_authorized: false`, `kis-exec: enabled: false`, `.env 0600`), `hermes-gateway.service` `active`, 텔레그램 요약+`.md` 풀 리포트 번들(`send_daily_bundle`, `doc_key = f"{key}:doc"` 멱등성) 실수신 검증 완료, 사용자 타이머 **4개** 활성(`08:10` 장전 · `08:50` WS · `15:50` 장후 · `15:55` 분봉 누적).
- **루트 데몬**: `kis-investment-market.{socket,service}` `active`, `kis-investment-exec.socket` `active`(`account-read-only` 전용, `dev_live_locked: true`).
- **최신 상세 현황**: [HANDOFF.md](../HANDOFF.md) · [5년 PIT 절제 리포트](../lab/scenarios/krx-5y-pit-ablation-report.md).

---

현재 구현, 실행 구조, 검증 증거를 기록한다. 기본 브랜치는 `main`이다. 제품의 [목표 C4와 인수 기준](12_INVESTMENT_OS_TARGET_C4.md), 투자·권한의 [투자 운영 정본](02_INVESTMENT_PLAYBOOK.md)과 [인프라 정본](03_INFRASTRUCTURE_SPEC.md)을 함께 참조한다.

**읽는 순서** · [검증 범위](#구현-현황) · [기술 스택](#현재-기술-스택) · [L1 시스템 컨텍스트](#c4-레벨-1-시스템-컨텍스트) · [L2 컨테이너](#c4-레벨-2-컨테이너) · [L3 컴포넌트](#c4-레벨-3-컴포넌트) · [L4 코드](#c4-레벨-4-코드)

**지원 뷰** · [시스템 랜드스케이프](#c4-지원-뷰-시스템-랜드스케이프) · [동적](#c4-지원-뷰-동적) · [배포](#c4-지원-뷰-배포)

## 구현 현황

**이 뷰의 범위는 현재 WSL과 격리 인수다.** Antigravity CLI (`agy`)는 개발·연구·로컬 검증에 쓴다. 현재 Hermes 인수는 `/invest` 명령·선택 UI와 제한된 소켓의 검증이다. Hermes 자체 세션에서 시장 조사부터 복기·예외 대응까지 진행하는 구조는 목표 뷰에 있다. [Hermes 목표와 기능 인수](12_INVESTMENT_OS_TARGET_C4.md#hermes-공식-기능-활용과-인수)

**WSL에서 첫날의 장전·장중·장후 지수 관찰을 기록했다.** 2026-12-07 22:48 KST 기준 예약 3/9회다. 장후 관측은 잠정이며 다음 날 확정 일봉과 계획 연결을 대조할 예정이다. 실제 보유와 CIO 대응은 별도 인수 범위다. 이미 마감한 일봉 4거래일은 회고 검증으로 기록했다. [포워드 인수 기록](15_MNF_FORWARD_PILOT.md#2026-12-07-2248-kst-장후-기록-확인)

**2026-12-09 KST 기준 단계 1 준비 파이프라인과 계획 기반 종목 추적 관찰기를 구현·검증했다.** `./operate/invest survey|screen|size|draft`와 `mnf-obs` MCP(`survey_krx_market`, `screen_krx_symbols`, `size_mnf_plan`, `draft_mnf_plan`)가 읽기 전용 KIS 소켓과 3중 위험 한도 규칙으로 시장·업종 조사, 후보 압축, 수량 계산, 미승인 계획 초안(`order_authorized: false`)을 제공한다. `runtime/ops/observer.py`는 고정 계획의 보유·활성 진입 종목 시세를 함께 조회해 `open_gap`·`entry_check`·`intraday`에서 보유 보호와 사전 승인 진입 조건을 평가하고 익일 장전 확정 지수 일봉을 전일 `outcome`으로 연결한다. [3일차 중간 확인](15_MNF_FORWARD_PILOT.md#2026-12-09-1020-kst-3일차-중간-확인)

장전 브리핑, 장중 신규 판정·보유 보호, 장후 복기, 다음 계획은 합성 사례에서 같은 계획 계보로 대조했다. 가짜 브로커의 제출·대사와 SQLite 복원도 확인했다. 계좌 읽기, Lightsail, 사설 VPC와 소액 실거래는 단계별 인수 대기다.

| 항목 | 현재 확인 범위 |
| --- | --- |
| 시장·공시 자료 | **실조회**. KIS 일봉·시장·업종·거래일, KRX 과거 시장 폭, DART 원문·정정과 ECB 환율의 개별 표본. 2026-12-07 KST에 승인된 자동 지수 관찰 3회가 기록됐다. [입력 인수](../lab/study/investor-methods/mnf-input-sources.md#실데이터-인수) |
| 시장·업종·후보 | **실조회·단계 1 준비 파이프라인 구현**. 저장 일봉 초안(`mnf-daily-screen-research-v1`) 호환을 유지한 채, 읽기 전용 KIS 소켓으로 시장·VKOSPI·업종 상대강도(`survey` / `survey_krx_market`), 20봉 거래대금·변동폭·고점 괴리·강제 제외 후보 압축(`screen` / `screen_krx_symbols`, v2), 3중 위험 한도 수량(`size` / `size_mnf_plan`), 미승인 계획 초안(`draft` / `draft_mnf_plan`)을 구현하고 2026-12-09 KRX 장중 실조회로 검증했다. 시장 허가·공시 판단은 CIO 검토 항목으로 남긴다. [기능 인수](10_KIS_CAPABILITY_MATRIX.md#로컬-운영-인수) |
| 계획·버전·권한 | **구현·합성 검증**. 가설·보호·위험 조건·만료를 고정하고 기존 시나리오 ID·버전과 거래일을 연결한다. [운용 CLI](../lab/scenarios/mnf-workflow.md#로컬-에이전트-실행-계약) |
| 장중·장후·주간 | **구현·합성 검증**. 무응답·허가 하향·가격 종류·만료, 기존 보유의 보호, 결과 가림 복기, 다음 거래일과 주간 교정 이월. 기존 실자료 사례에는 관찰과 미진입 복기 기록이 있다. [운용 회귀](../tests/test_mnf_operations.py) · [기존 미진입 사례](../lab/study/2025-03-27-mnf-krx/review-2026-12-03.md) |
| MNF를 읽는 AI 에이전트 | **문서화·부분 규칙 구현**. 시장 기본 87개, 시나리오 규칙 192개, 판단 지침 61개가 문서에 있다. 조건 평가 코드와 문서의 판단 항목은 적용 범위가 다르다. [시장 기본 규칙](../lab/study/investor-methods/mnf-market-rules.md) · [판단 지침](../lab/study/investor-methods/mnf-ai-market-judgment.md) |
| 연구·검증 | **합성 인수와 국내 자료 일부 대조**. Lean 비교, Qlib 파생, 가짜 브로커 재시작·대사, 국내 4종목·2지수의 자료 변환 검증. [연구 인수](../lab/scenarios/README.md#2026-12-03-kst-인수-기록) |
| 장전 브리핑 제품 경로 | **구현·합성 검증**. `./operate/invest brief`가 저장 장전 관측과 계획·사전 보호를 기준시각에 맞춰 묶는다. 정상 무신호, 중요 정정, 결측·잠정 입력, CIO 미응답을 재현했다. 장전·장중·복기·다음 계획의 ID를 CLI에서 대조했다. [장전 계약](../lab/scenarios/mnf-workflow.md#장전-브리핑) · [CLI 인수](../tests/test_mnf_operations.py#L111) |
| CIO 선택지 | **구현·합성 검증**. `./operate/invest options`가 계획·근거·시한과 전체 대안·제외 사유를 반환한다. 강조할 대안은 적격 ID만 받는다. `./operate/invest record … decision`은 요청 범위 안에서 사람의 선택을 연구 판단으로 기록한다. [CIO 검토 계약](../lab/scenarios/mnf-workflow.md#cio-검토와-답변) · [운용 감사](14_MNF_OPERATING_AUDIT.md) |
| 운용 진입점 | `./operate/invest`는 표준 라이브러리와 로컬 기록으로 단계 1 준비·초안(`survey`, `screen`, `size`, `draft`)과 거래일 브리핑·판정·선택지·복기(`freeze`, `brief`, `day`, `options`, `record`, `week`)를 처리한다. 전략 검증, Qlib, 가짜 브로커는 `lab.scenarios`에서 실행한다. 장전은 이후 관측을 읽지 않고 선택지 조회는 장중 이력 판정을 다시 만들지 않는다. [운용 CLI](../runtime/core/mnf_cli.py) · [준비·초안](../runtime/ops/mnf_prep/) · [연구 CLI](../lab/scenarios/__main__.py) |
| 주문·대사 리허설 | **SQLite 합성 검증**. 타임아웃, 제출 직후 종료, 부분체결 중 잔량 취소, 승인 회수, 수기 주문, 복원 후 중복 제출 차단을 재현했다. `brief`, `day`, `options`는 요청한 리허설을 동일 합성 계획 ID와 조회 시각에서만 표시한다. [원장·복원 절차](../lab/scenarios/README.md#재량-복기와-가짜-브로커) |
| 계좌·배포 | **인수 대기**. 기존 KIS 시세 경로를 사용한다. 계좌 조회 및 원격 배포는 별도 승인 단계다. `python-kis` 2.1.6은 오프라인 요청 계약 불일치로 실행기 버전을 고정할 수 없다. [SDK 요청 대조](10_KIS_CAPABILITY_MATRIX.md#실운용-sdk-오프라인-요청-대조) |
| 운용 전용 시작점 | **로컬 Antigravity CLI 인수**. `operate/agy-ops`의 읽기 전용 세션(`operate/agy-ops.settings.json`)은 `brief|day|options|week|survey|screen|size|draft`만 허용하고 `write_file`, `edit_file`, `record`, `freeze`, `week --review`를 차단한다(이전 Codex 세션 `operate/codex-ops`는 2026-12-09 전환 후 제거). |
| Telegram과 원격 패키지 | **`/invest` 구현·격리 검증**. 오늘 화면, CIO 선택지·근거·연구 답변, 거래일·주간 복기와 다음 계획을 구현했다. `systemd` 거래일 작업, 제한된 Unix 소켓, SQLite 발송 대기열을 CI 배포 패키지로 만든다. 12월 7일 WSL에서 기존 Hermes Gateway는 `inactive`·`disabled`, 새 운용 유닛은 미설치 상태였다. 실제 기기의 새 화면과 자동 발송은 인수 대기다. [운용 화면과 인수](05_LOCAL_OPS_AND_VPS.md#telegram-운용-화면과-인수) |

2026-12-06 KST에 Hermes 격리 프로필에서 공식 플러그인 검사와 등록된 명령 디스패치를 확인했다. 합성 개인 DM으로 장전 조회·선택지·연구 답변·중복 입력·미승인 발신자를 대조했다. 실제 `systemd-socket-activate`로 운용 소켓을 기동했고 Codex 읽기 전용 샌드박스에서 파일 쓰기가 거부됐다. 전체 로컬 회귀 162개가 통과했다.

2026-12-06 11:24:11 KST에 WSL 임시 Hermes 세션이 Telegram 개인 DM의 `/mnf_brief 2025-03-10`을 받아 합성 계획 `16d83c620fea`를 조회했다. Telegram Bot API는 응답 한 건을 접수했다. 기존 테스트 세션이 닫힌 뒤 대기했던 요청은 재연결 시 처리됐다. 인수 후 임시 Gateway와 소켓을 종료했다.

이후 `/invest` 화면에서 단일 합성 요청까지 버튼 1회, 사유 선택과 최종 확인을 거쳐 연구 답변을 저장하기까지 5회를 고정 Hermes 어댑터에서 대조했다. 전송은 테스트로 주입했다. 로컬 회귀 168개와 구현 커밋 `99ffce3`의 GitHub CI가 통과했다. [CI와 런타임 패키지](https://github.com/marcellokim/investment-os/actions/runs/47625164325)

2026-12-04 KST에 WSL의 일회성 `systemd` 서비스 두 개로 SQLite 리허설을 분리 실행했다. 체크포인트 4에서 저장·복원한 뒤 같은 ID `8af40ed70272`의 체크포인트 7까지 이어졌다. 가짜 주문 1개, 최종 보유·잔량 0, 실제 주문 0이었다. Qlib와 MCP 의존성을 갖춘 전체 회귀 158개가 통과했다. [원격 인수 절차](05_LOCAL_OPS_AND_VPS.md#investment-os-원격-인수-절차)

2026-12-04 KST WSL의 합성 저장소에서 별도 CLI 호출로 장전 기록 ID, 장중 보호 판정, 장후 복기 ID와 다음 계획의 직전 참조를 대조했다. 기본 회귀 150개 중 149개가 통과했다. 기본 환경에서 건너뛴 Qlib 1개는 전용 환경의 시나리오 시험 9개에 포함해 통과했다. 실자료 연결과 실제 업무 일정에서 개입·누락·소요 시간을 측정하는 검증은 남았다.

## C4 레벨 1 시스템 컨텍스트

현재 운영에서 CIO와 Investment OS, 직접 사용하는 외부 시스템을 보여준다. 공개 리포트는 CIO와 Antigravity CLI가 필요할 때 확인한다.

```mermaid
---
title: Investment OS 현재 L1 - 시스템 컨텍스트
---
flowchart TB
    cio["<b>CIO</b><br/>사람<br/>가설과 예외를 검토하고 연구 방향을 정한다"]
    agy["<b>Antigravity CLI (agy)</b><br/>외부 시스템 · WSL<br/>개발·전략 연구·로컬 운용 검증"]
    ios["<b>Investment OS</b><br/>시스템<br/>자료·시나리오·관측·복기와 연구를 관리한다"]
    kis["<b>한국투자증권 KIS 시장정보</b><br/>외부 시스템<br/>시세·지수·업종·거래일"]
    krx["<b>한국거래소 KRX</b><br/>외부 시스템<br/>과거 시장 폭과 거래 통계"]
    dart["<b>금융감독원 DART</b><br/>외부 시스템<br/>공시 원문·정정"]
    ecb["<b>ECB</b><br/>외부 시스템<br/>기준 환율"]
    fdr["<b>FDR 공개 자료</b><br/>외부 시스템<br/>연구용 일봉·지수"]
    cio -->|"개발·연구·로컬 인수"| agy
    agy -->|"로컬 자료·계획·판정·복기 검증"| ios
    ios -->|"시장 자료 조회"| kis
    ios -->|"과거 표본 확인"| krx
    ios -->|"공시 원문 및 정정 확인"| dart
    ios -->|"환율 표본 확인"| ecb
    ios -->|"연구용 일봉·지수 판본 확인"| fdr
    classDef actor fill:#123b64,stroke:#123b64,color:#fff
    class cio actor
    classDef external fill:#f0f1f4,stroke:#747b85,color:#232833
    class agy,kis,krx,dart,ecb,fdr external
    classDef primary fill:#e6f0fb,stroke:#3d6590,color:#173652
    class ios primary
```

범례에서 CIO는 사람, Investment OS는 초점 시스템, Antigravity CLI와 자료 원천은 외부 시스템이다. 화살표는 요청 주체에서 상대를 향한다. KRX·DART·ECB는 개별 입력 확인까지 검증됐다. 2026-12-03 검증의 실계좌 상태 및 주문·체결 경로는 미연결이다.

## C4 레벨 2 컨테이너

Investment OS의 호출 가능한 애플리케이션과 지속 기록을 보여준다. 컨테이너의 실행 위치는 [배포 뷰](#c4-지원-뷰-배포)에 있다.

```mermaid
---
title: Investment OS 현재 L2 - 애플리케이션과 저장소
---
flowchart TB
    agy["<b>Antigravity CLI (agy)</b><br/>외부 시스템<br/>프로젝트 격리 플러그인 · .agents/plugins/invos/"]
    kis["<b>KIS Open API</b><br/>외부 시스템<br/>시장정보 REST"]
    sources["<b>KRX · DART · ECB · FDR</b><br/>외부 시스템<br/>개별 입력·연구 원천"]
    subgraph ios["시스템 경계 · Investment OS"]
        market_mcp["<b>시장 조회 MCP</b><br/>FastMCP / stdio<br/>kis-market"]
        market["<b>KIS 시장 조회 서비스</b><br/>Python 3.12 / systemd<br/>KIS Open API REST 호출"]
        inputs["<b>공식 원천 입력 CLI</b><br/>Python / HTTP<br/>KRX Open API · OpenDART · ECB"]
        screen["<b>준비·검토 MCP</b><br/>FastMCP / stdio<br/>mnf-obs"]
        operation["<b>스윙 운용 CLI</b><br/>Python 표준 라이브러리<br/>조사·압축·수량·초안·계획·판정·복기"]
        pilot["<b>거래일 관찰기</b><br/>Python / systemd<br/>지수·계획 종목 시세 조회 및 기록"]
        scenarios["<b>시나리오 연구 CLI</b><br/>Python · PyYAML<br/>Qlib / pyqlib · FDR · pykrx"]
        research_mcp["<b>KIS 연구 MCP</b><br/>FastMCP / stdio<br/>kis-research"]
        lean["<b>QuantConnect LEAN</b><br/>KIS Backtester · rootless Docker<br/>오프라인 백테스트"]
        evidence[("<b>시장·후보·표본 연구</b><br/>저장소 · 로컬 파일<br/>KIS 이력, 후보 초안, 표본 연구 결과")]
        records[("<b>시나리오 저장소</b><br/>JSON 판본 · Qlib .bin<br/>계획·관측·복기·연구 결과")]
        rehearsal[("<b>합성 주문 원장</b><br/>SQLite<br/>승인·의도·브로커 대사")]
    end
    agy -->|"시장 조회<br/>MCP"| market_mcp
    agy -->|"공식 원천 개별 확인<br/>CLI"| inputs
    agy -->|"시장조사·후보압축·수량·초안<br/>MCP"| screen
    agy -->|"준비·계획·판정·CIO 선택·복기<br/>CLI"| operation
    agy -->|"자료 판본·검증·리허설<br/>CLI"| scenarios
    agy -->|"저장 자료 검증<br/>MCP"| research_mcp
    market_mcp -->|"조회 요청<br/>Unix socket"| market
    screen -->|"시장·시세 조회<br/>Unix socket"| market
    operation -->|"시장·종목 조회<br/>Unix socket"| market
    pilot -->|"지수·계획 종목 시세<br/>Unix socket"| market
    market -->|"시세·지수·거래일 조회<br/>REST"| kis
    inputs -->|"자료 취득·표본 확인<br/>HTTP"| sources
    scenarios -->|"연구 판본 수집<br/>KRX · FDR 캐시 · pykrx"| sources
    market_mcp -->|"조회 이력 보존"| evidence
    screen -->|"일봉 읽기·초안 쓰기"| evidence
    research_mcp -->|"KIS 이력 읽기·표본 연구 기록"| evidence
    operation -->|"계획·관측·선택·복기 읽기 및 쓰기"| records
    pilot -->|"계획에 연결한 관측·복기 기록"| records
    scenarios -->|"연구 자료·시나리오 판본과 결과 읽기 및 쓰기"| records
    scenarios -->|"가짜 브로커 주문 의도·대사 저장"| rehearsal
    operation -->|"같은 계획·시각의 리허설 조회"| rehearsal
    scenarios -->|"비교에 사용할 오프라인 작업 실행"| lean
    research_mcp -->|"정해진 오프라인 연구 호출"| lean
    classDef external fill:#f0f1f4,stroke:#747b85,color:#232833
    class agy,kis,sources external
    classDef primary fill:#e6f0fb,stroke:#3d6590,color:#173652
    class market_mcp,market,inputs,screen,operation,pilot,scenarios,research_mcp,lean primary
    classDef store fill:#e8f3ef,stroke:#4b7569,color:#163c30
    class evidence,records,rehearsal store
    style ios fill:none,stroke:#747b85,stroke-dasharray:5 4
```

범례에서 컨테이너는 애플리케이션, 저장소는 지속 기록이다. 화살표는 호출 또는 기록의 방향이다. Qlib 자료 변환은 시나리오 CLI가 호출하는 Python 코드로 실행된다. 정책·시나리오 설명은 Git의 Markdown에서 관리한다. 로컬 런타임 원본·판본은 별도 파일에 둔다. [시장 조회 MCP](../runtime/hermes/kis_market_mcp.py) · [시장 조회 서비스](../runtime/broker/kis_market_service.py) · [원천 입력 CLI](../runtime/ops/inputs.py) · [후보 MCP](../runtime/hermes/mnf_mcp.py) · [연구 MCP](../lab/mcp/kis_research_mcp.py)

### 현재 기술 스택

| 영역 | 패키지·도구 | 적용 상태와 연결 |
| --- | --- | --- |
| 로컬 개발·연구 인터페이스 | **Antigravity CLI (`agy`)**, 프로젝트 격리 플러그인(`.agents/plugins/invos/`), MCP Python SDK `FastMCP` / stdio, **KIS AI Extensions** | `kis-code`(`lab/mcp/kis_code_mcp.py` 4종 허용 래퍼)로 공식 API 명세와 예제를 찾고 `kis-strategy`로 프리셋·지표·초안 YAML을 확인한다. `mnf-daily-ops`·`kis-research-toolkit` 스킬과 `aside` MCP를 프로젝트 플러그인에 격리했다. [KIS AI Extensions](https://github.com/koreainvestment/kis-ai-extensions) · [KIS 도구 인수](10_KIS_CAPABILITY_MATRIX.md#로컬-운영-인수) |
| 시장 조회 | **KIS Open API REST**, Python 3.12, Unix domain socket, 시스템 `systemd` | `kis-market` → 조회 전용 서비스 → KIS. 로컬 서비스는 `DynamicUser`와 `LoadCredentialEncrypted`를 사용한다. [조회 서비스 유닛](../runtime/broker/systemd/kis-investment-market.service) |
| 공식 근거 | **KRX Open API**, **OpenDART**, **ECB 기준 환율** | 원천별 입력·표본을 조회·보존한다. [입력 인수](../lab/study/investor-methods/mnf-input-sources.md#실데이터-인수) |
| 국내 연구 데이터 | **FinanceDataReader(FDR) 공개 KRX 캐시**, **pykrx 1.2.8**, KRX Open API | FDR 일봉·지수 CSV는 고정 Git 커밋에서 읽는다. KRX 원가격·기준일 종목군과 pykrx 종목별 외국인·기관 순매수는 수집기 경로가 있다. FDR 4종목·2지수는 대조했다. 세 원천 통합과 수급 인수는 남아 있다. [수집기](../lab/scenarios/providers.py) · [인수 기록](../lab/scenarios/README.md#2026-12-03-kst-인수-기록) |
| 모델·점수 | **Microsoft Qlib (`pyqlib==0.9.7`)**, pandas, Qlib `LinearModel`의 Ridge | 불변 자료를 Qlib `.bin`으로 변환해 원본 값과 대조한다. 합성 자료에서 학습·검증과 표본 외 점수 비교를 실행했다. [패키지 고정값](../lab/scenarios/requirements.txt) · [모델 코드](../lab/scenarios/model.py) |
| 체결 시뮬레이션 | **QuantConnect LEAN**, KIS Backtester의 `kis_backtest`, **Docker Engine 29.10.1 rootless** | 규칙과 Qlib 점수를 같은 체결·비용 조건으로 비교한다. `quantconnect/lean` Linux amd64 이미지를 다이제스트로 고정한다. [고정 실행기](../lab/scenarios/kis_lean_runtime.sh) · [연구 인수](../lab/scenarios/README.md#합성-인수) |
| 시나리오·증거 저장 | **PyYAML 6.0.3**, JSON/CSV, Qlib `.bin`, Markdown/Git | YAML은 선언형 전략, JSON은 자료 판본·계획·관측·실행 결과, Markdown/Git은 정책과 연구 기록을 보존한다. [자료·판본 계약](../lab/scenarios/README.md#판본과-한국-자료) |
| 주문·대사 리허설 | **Python `sqlite3`**, **독립 파일 가짜 브로커** | 실행기 의도를 먼저 커밋하고 브로커 응답·대사를 별도로 저장한다. 보관한 SQLite 복원본으로 재시작해 중복 제출을 확인했다. [리허설 계약](../lab/scenarios/README.md#재량-복기와-가짜-브로커) |

## C4 레벨 3 컴포넌트

거래일 운용 CLI를 확대한다. 시나리오 Markdown 판본은 연구 CLI에서 고정하고, 거래일 계획은 그 판본을 참조한다. 위험 계산 함수는 로컬 운용과 연구 리플레이에서 함께 읽는다.

```mermaid
---
title: Investment OS 현재 L3 - 스윙 운용 CLI
---
flowchart TB
    agy["<b>Antigravity CLI (agy)</b><br/>외부 시스템 · WSL<br/>연구·로컬 운용 검증"]
    records[("<b>시나리오 저장소</b><br/>저장소 · 로컬 파일<br/>자료 판본·계획·관측·결과")]
    research["<b>시나리오 연구 CLI</b><br/>애플리케이션 · lab.scenarios<br/>Markdown 고정·전략 비교·리허설"]
    subgraph operation["애플리케이션 경계 · 스윙 운용 CLI"]
        cli["<b>운용 명령 진입점</b><br/>컴포넌트 · runtime.core.mnf_cli<br/>survey · screen · size · draft · freeze · brief · day · options · record · week"]
        prep["<b>준비·초안</b><br/>컴포넌트 · mnf_prep.py · mnf_screen.py<br/>시장·업종 조사, 후보 압축, 계획 초안"]
        mnf["<b>거래일 운용</b><br/>컴포넌트 · mnf_operations.py<br/>판본·근거·판정과 복기 조회"]
        choices["<b>CIO 검토</b><br/>컴포넌트 · mnf_decisions.py<br/>대안·제외 사유·답변 검증"]
        risk["<b>공유 위험 계산</b><br/>컴포넌트 · mnf_rules.py<br/>계획 가격·수량·노출 한도 검증"]
    end
    agy -->|"운용 명령"| cli
    agy -->|"연구 명령"| research
    cli -->|"읽기 전용 조사·압축·초안"| prep
    cli -->|"위험 기반 수량 계산"| risk
    cli -->|"조회 또는 기록 호출"| mnf
    prep -->|"수량·위험 검증"| risk
    mnf -->|"계획과 근거를 비교 입력으로 전달"| choices
    mnf -->|"최대 위험 계산"| risk
    mnf -->|"거래일 기록 및 참조할 판본 조회"| records
    research -->|"판본과 연구 결과"| records
    classDef external fill:#f0f1f4,stroke:#747b85,color:#232833
    class agy external
    classDef store fill:#e8f3ef,stroke:#4b7569,color:#163c30
    class records store
    classDef primary fill:#e6f0fb,stroke:#3d6590,color:#173652
    class cli,prep,mnf,choices,risk,research primary
    style operation fill:none,stroke:#747b85,stroke-dasharray:5 4
```

범례에서 컴포넌트는 운용 CLI의 코드 책임이다. 화살표는 호출 및 기록 방향이다. [운용 진입점](../runtime/core/mnf_cli.py) · [준비·초안](../runtime/ops/mnf_prep/) · [후보 압축](../runtime/core/mnf_screen.py) · [거래일 운용](../runtime/core/mnf_operations.py) · [CIO 검토](../runtime/core/mnf_decisions.py) · [공유 규칙](../runtime/core/mnf_rules.py) · [연구 진입점](../lab/scenarios/__main__.py)

## C4 레벨 4 코드

거래일 운용 컴포넌트 중 `day_view()`의 구현을 보여준다. 계획 유효 시점, 관측, 신규 진입 조건, 기존 보유의 보호 조건을 같은 거래일에 대조한다.

```mermaid
flowchart LR
    VIEW["함수 · day_view()"]
    BRIEF["함수 · briefing() / options()"]
    SUMMARY["함수 · _day_summary()"]
    PLAN[("파일 · plan.json")]
    VISIBLE["함수 · _visible()"]
    OBS[("파일 · 장전·장중·장후 관측과 결과")]
    ENTRY["함수 · _entry_view()"]
    GUARD["함수 · _protection()"]
    VIEW -->|공통 판정 요청| SUMMARY
    BRIEF -->|요약과 선택지만 요청| SUMMARY
    SUMMARY -->|판본 및 기준시각이 확인된 계획| PLAN
    SUMMARY -->|필요한 단계의 관측을 조회| VISIBLE
    VISIBLE -->|판본과 가용 시각 확인| OBS
    SUMMARY -->|현재 진입 조건 평가| ENTRY
    VIEW -->|장중 관측별 진입 이력 평가| ENTRY
    VIEW -->|장중·종가 보호 조건 평가| GUARD
```

범례에서 사각형은 실제 Python 함수, 원통은 읽는 파일의 역할, 화살표는 데이터의 요청 방향이다. 브리핑과 선택지 조회는 거래일 판정에 쓰는 요약을 공유한다. 전체 장중 이력과 보호·복기 상세는 `day`로 읽는다. `--reveal`은 기준시각에 장후 과정 기록이 있을 때 결과를 공개한다. [거래일 판정 코드](../runtime/core/mnf_operations.py)

## C4 지원 뷰 시스템 랜드스케이프

범위는 CIO의 현재 로컬 투자 연구·운용과 프로젝트 문서 관리다. CIO가 사용하는 Antigravity CLI (`agy`)와 GitHub, 투자 기록을 관리하는 Investment OS, 자료를 제공하는 시스템을 같은 수준에서 본다. GitHub는 코드와 문서 동기화에 쓰인다. 시장 조회, 장중 판정과 복기의 실행 경로는 로컬이다. [C4 시스템 랜드스케이프](https://c4model.com/diagrams/system-landscape)

```mermaid
---
title: Investment OS 현재 지원 뷰 - 개인 투자 운영의 시스템 랜드스케이프
---
flowchart TB
    CIO["CIO · 사람"]
    AGY["<b>Antigravity CLI (agy)</b><br/>로컬 개발·연구·인수"]
    IOS["<b>Investment OS</b><br/>연구·계획·관측·복기"]
    GITHUB["<b>GitHub</b><br/>비공개 코드·문서"]
    KIS["<b>KIS 시장정보</b><br/>시세·지수·업종"]
    KRX["<b>KRX</b><br/>시장 통계"]
    DART["<b>DART</b><br/>공시·정정"]
    ECB["<b>ECB</b><br/>환율"]
    FDR["<b>FDR 공개 자료</b><br/>연구용 일봉·지수"]
    CIO -->|"설계·개발·로컬 검토"| AGY
    CIO -->|"문서·변경 이력 검토"| GITHUB
    AGY -->|"자료·계획·판정·복기 호출"| IOS
    IOS -->|"코드·문서 동기화"| GITHUB
    IOS -->|"시장정보 조회"| KIS
    IOS -->|"과거 통계 표본 확인"| KRX
    IOS -->|"공시 표본 확인"| DART
    IOS -->|"환율 표본 확인"| ECB
    IOS -->|"일봉·지수 판본 확인"| FDR
    classDef actor fill:#123b64,stroke:#123b64,color:#fff
    classDef system fill:#f0f1f4,stroke:#747b85,color:#232833
    class CIO actor
    class AGY,IOS,GITHUB,KIS,KRX,DART,ECB,FDR system
```

범례에서 남색은 사람, 회색은 소프트웨어 시스템이다. 화살표는 사용, 조회 또는 동기화 방향이다. GitHub 동기화는 운영자의 Git 작업이다. [로컬 운영 인수](10_KIS_CAPABILITY_MATRIX.md#로컬-운영-인수) · [인수인계](../HANDOFF.md#현재-작업)

## C4 지원 뷰 동적

시나리오는 **장전에 CIO 확인이 없고, 장중에 신규 진입과 기존 보유 보호를 평가한 뒤 복기하는 거래일**이다. 그림은 합성 회귀를 WSL의 Antigravity CLI (`agy`)와 스윙 운용 CLI로 재현한 순서다. Hermes의 목표 실운영 흐름은 별도 뷰에서 설명한다. [합성 인수 테스트](../tests/test_mnf_operations.py#L111) · [목표 동적 뷰](12_INVESTMENT_OS_TARGET_C4.md#c4-지원-뷰-동적)

```mermaid
sequenceDiagram
    title Investment OS 현재 동적 뷰 - 장전 미확인과 기존 보유 보호 복기
    autonumber
    actor CIO
    participant A as Antigravity CLI (agy)
    participant CLI as 스윙 운용 CLI
    participant S as 시나리오 저장소
    CIO->>A: 거래일 계획과 기존 보호 검토
    A->>CLI: 기존 판본을 참조해 invest freeze
    CLI->>S: 거래일 계획과 시나리오 판본 기록
    A->>CLI: CIO 미확인 상태로 pre_open 기록
    CLI->>S: 장전 관측과 확인 여부 기록
    A->>CLI: invest brief로 개장 전 기준시각 조회
    CLI-->>A: 관측 판본·보유 영향·신규 보류·다음 확인
    A->>CLI: invest record로 장중 관측 기록
    CLI->>S: 출처·가용 시각·가격 종류를 갖춘 관측 추가
    A->>CLI: invest day로 해당 시점의 판정 요청
    CLI->>S: 계획과 기준시각에 가용한 관측 읽기
    CLI-->>A: 장전 확인이 필요한 신규 보류와 기존 보유 보호 판정
    A->>CIO: 보류 사유와 보호 조건 표시
    A->>CLI: outcome으로 결과 기록
    CLI->>S: 과정 기록과 분리해 결과 보존
    A->>CLI: 보고된 행동과 과정을 post_close로 기록
    CLI->>S: 과정 복기 기록
    A->>CLI: invest day --reveal로 결과 공개 요청
    CLI->>S: 장후 과정 기록과 결과 판본 조회
    CLI-->>A: 과정과 결과를 연결한 복기
    A->>CLI: 다음 거래일 계획 고정
    CLI->>S: 직전 계획 ID와 복기 ID 연결
```

범례에서 CIO는 사람, 3개 참가자는 L2의 시스템·CLI·저장소다. 번호는 호출 순서, 실선은 전달·호출, 점선은 응답이다. 가격 조건의 진입·보호 판정은 관측 결과로 남는다. [로컬 에이전트 실행 계약](../lab/scenarios/mnf-workflow.md#로컬-에이전트-실행-계약)

## C4 지원 뷰 배포

환경은 **현재 로컬 운용·연구용 WSL2 Ubuntu**다. Antigravity CLI (`agy`)는 프로젝트 격리 플러그인(`.agents/plugins/invos/`)을 통해 FastMCP 도구를 stdio로 호출한다. KIS 시세 서비스는 시스템 `systemd` 소켓에서 기동한다. LEAN은 필요한 연구에서만 사용자 `systemd`로 기동하는 rootless Docker에서 실행한다. [조회 서비스 설치 경로](../runtime/broker/kis_market_install.sh) · [LEAN 환경](09_KIS_LOCAL_SETUP.md#kis-연구-앱-실행-환경) · [C4 배포 다이어그램](https://c4model.com/diagrams/deployment)

```mermaid
---
title: Investment OS 현재 배포 뷰 - 로컬 WSL2
---
flowchart TB
    CIO["CIO · 사용자"]
    SOURCES["외부 시스템 · KIS·KRX·DART·ECB·FDR"]
    GH["외부 시스템 · 비공개 GitHub 저장소"]
    subgraph WSL["배포 노드 · 개인 PC WSL2"]
        SESSION["인스턴스 · Antigravity CLI (agy)"]
        TOOLS["인스턴스 · FastMCP stdio와 원천 입력 CLI"]
        OPERATION["인스턴스 · Python 스윙 운용 CLI"]
        PILOT["인스턴스 · 거래일 관찰기 / 사용자 systemd"]
        SCENARIOS["인스턴스 · Python 시나리오 연구 CLI / Qlib"]
        MARKET["인스턴스 · KIS Open API REST / systemd"]
        DATA[("저장소 인스턴스 · 시장·후보·표본 연구")]
        JOURNAL[("저장소 인스턴스 · 시나리오 저장소")]
        REHEARSAL[("저장소 인스턴스 · 합성 SQLite 주문 원장")]
        REPO[("저장소 인스턴스 · Git 워크트리")]
        subgraph DOCKER["배포 노드 · rootless Docker Engine"]
            LEAN["인스턴스 · quantconnect/lean"]
        end
    end
    CIO -->|개발·연구·로컬 인수| SESSION
    SESSION -->|MCP와 입력 CLI 호출| TOOLS
    SESSION -->|준비·계획·판정·복기 명령| OPERATION
    SESSION -->|자료 판본·검증·리허설| SCENARIOS
    SESSION -->|정책·기록 읽기| REPO
    TOOLS -->|시장 조회 소켓| MARKET
    OPERATION -->|시장·종목 조회 소켓| MARKET
    PILOT -->|지수·계획 종목 시세 소켓| MARKET
    MARKET -->|KIS 시장정보 요청| SOURCES
    TOOLS -->|공식 자료 개별 확인| SOURCES
    SCENARIOS -->|허용된 연구 자료 수집| SOURCES
    TOOLS -->|시장 자료·후보 초안·표본 연구| DATA
    OPERATION -->|계획·관측·CIO 판단·복기| JOURNAL
    PILOT -->|시범 운용 로컬 기록| JOURNAL
    OPERATION -->|합성 원장 조회| REHEARSAL
    SCENARIOS -->|가짜 브로커 대사 쓰기| REHEARSAL
    SCENARIOS -->|시나리오 판본·비교 결과| JOURNAL
    TOOLS -->|오프라인 표본 연구 요청| LEAN
    SCENARIOS -->|전략 비교 실행| LEAN
    REPO -->|문서·코드 동기화| GH
```

범례에서 WSL2와 Docker는 배포 노드, 내부 상자와 원통은 실행 또는 저장 인스턴스다. 화살표는 현재 호출과 Git 동기화 방향을 보여준다. GitHub 경로는 문서·코드 동기화에 쓰인다. 일반 시나리오 저장소는 `.local/scenarios`, 3거래일 시범 운용 자료는 `.local/mnf-forward-pilot/`에 보관한다. [로컬 배포 인수 기록](08_INFRA_ACCEPTANCE.md) · [3거래일 포워드 기록](15_MNF_FORWARD_PILOT.md) · [시나리오 로컬 실행](../lab/scenarios/README.md)

표기와 범위는 [C4 모델](https://c4model.com/diagrams) · [C4 다이어그램 점검 기준](https://c4model.com/diagrams/checklist) · [GitHub Mermaid 지원](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/creating-diagrams)을 따른다.
