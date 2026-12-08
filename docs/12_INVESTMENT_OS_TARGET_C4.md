# Investment OS · 목표 C4와 제품 인수 기준

**최종 목표는 VPC에서 스윙매매 전 사이클을 운영하는 Investment OS다.** 시장 조사, 보유 점검, 후보 선정, 시나리오 제안, CIO 승인, 장중 주문·체결·보호, 장후 대사·복기, 다음 거래일 계획까지 이어진다. 시스템은 수집·계산·조건 감시와 승인된 실행·대사·보고를 맡는다. LLM은 출처나 코드 결과로 쉽게 검산할 수 있는 정보를 정리한다. [운용 판단 배분](02_INVESTMENT_PLAYBOOK.md#43-운용-판단-배분-결정)

**Hermes가 주 운용 에이전트다 [결정].** Hermes는 운용 요청을 받아 시장·공시 근거 수집, 장전 준비, 계획 초안, 장중 예외 대응, CIO 검토 후속 처리, 복기·다음 계획, 작업·장애 확인까지 주도한다. Hermes의 승인된 세션이 기본 접점이며 Telegram `/invest`는 연결할 수 있는 채널 하나다. **Antigravity CLI (`agy`)는 WSL 개발·전략 연구·검증**을 맡는다. 시각 제약이 있는 자료 캡처, 규칙 판정, 정본 기록과 승인된 주문 실행은 독립 서비스가 담당한다. CIO는 별도 인증 경로에서 실행 권한을 승인·회수한다. [Hermes 기능 활용과 인수](#hermes-공식-기능-활용과-인수) · [개발과 운용 분리](03_INFRASTRUCTURE_SPEC.md#60-개발과-운용-분리)

**원격 운영 기준 [결정].** AWS Lightsail 서울 Linux 4GB와 호스트 로컬 SQLite에서 무주문 원격 운용을 인수한다. 최종 AWS 서울 사설 VPC는 이후에 구축한다. 증권사 모의 단계는 제외한다. 로컬 가짜 브로커, 실계좌 읽기 검증, 오프라인 KIS 계약과 VPC 복구를 거쳐 소액 실거래를 별도 인수한다. [단계별 마일스톤](#단계별-마일스톤)

이 문서는 **목표 설계**다. 현재 WSL 포워드와 `/invest`의 격리 테스트, 실제 DM 표본 등 인수 증거는 현재 뷰에 기록한다. [현재 구현과 검증 증거](11_INVESTMENT_OS_C4.md) · [투자 운영 정본](02_INVESTMENT_PLAYBOOK.md)

**설명 순서** · [L1 참여자와 범위](#c4-레벨-1-시스템-컨텍스트) · [L2 실행 책임](#c4-레벨-2-컨테이너) · [기술 스택](#목표-기술-스택) · [L3 내부 책임](#c4-레벨-3-컴포넌트) · [L4 구현 계약](#c4-레벨-4-코드와-구현-계약)

**지원 뷰** · [시스템 랜드스케이프](#c4-지원-뷰-시스템-랜드스케이프) · [동적 · 전체 사이클](#c4-지원-뷰-동적) · [배포 · Lightsail과 최종 VPC](#c4-지원-뷰-배포)

**제품 논의** · [Hermes 공식 기능 활용과 인수](#hermes-공식-기능-활용과-인수) · [CIO 결정 사항](#cio와-논의할-결정) · [단계별 마일스톤](#단계별-마일스톤)

## C4 레벨 1 시스템 컨텍스트

Investment OS와 직접 상호작용하는 사람·외부 시스템을 보여준다. CIO는 Hermes에 일상 운용을 맡기고, 개발·연구에는 Antigravity CLI (`agy`)를 사용한다.

```mermaid
---
title: Investment OS 목표 L1 - 시스템 컨텍스트
---
flowchart TB
    cio["<b>CIO</b><br/>사람<br/>새 위험과 운용 정책을 승인하고 예외를 결정한다"]
    agy["<b>Antigravity CLI (agy)</b><br/>외부 시스템<br/>개발·전략 연구·검증을 지원한다"]
    telegram["<b>Telegram</b><br/>외부 시스템 · 선택 접속 채널"]
    ios["<b>Investment OS</b><br/>시스템<br/>Hermes가 스윙 전 사이클의 운용과 후속 조치를 관리한다"]
    model["<b>승인된 모델 서비스</b><br/>외부 시스템 · Hermes의 검산 가능한 보조 작업"]
    sources["<b>시장·공시·리서치 원천</b><br/>외부 시스템<br/>거래일별 시장 자료와 근거 문서를 제공한다"]
    broker["<b>증권사 거래 시스템</b><br/>외부 시스템<br/>주문을 접수하고 체결·미체결·잔고를 제공한다"]
    cio <-->|"Hermes 운용 요청·검토·복기"| ios
    cio <-->|"선택 채널로 접속"| telegram
    telegram <-->|"승인된 Hermes 세션의 요청·응답 전달"| ios
    cio -->|"별도 인증 후 실행 승인·회수·중단"| ios
    cio -->|"설계·개발·연구"| agy
    agy -->|"개발 환경에서 변경·전략 검증"| ios
    ios -->|"허용된 근거와 운용 질의로 모델 호출"| model
    ios -->|"허용된 자료 취득"| sources
    ios -->|"승인 범위 집행·대사"| broker
    classDef actor fill:#123b64,stroke:#123b64,color:#fff
    class cio actor
    classDef external fill:#f0f1f4,stroke:#747b85,color:#232833
    class agy,telegram,model,sources,broker external
    classDef primary fill:#e6f0fb,stroke:#3d6590,color:#173652
    class ios primary
```

범례에서 사람은 CIO, 시스템은 Investment OS, 회색은 외부 시스템이다. 화살표는 요청·전달·결정 방향이다. 어느 접속 채널에서든 연구 답변은 같은 운용 원장에 남긴다. 실행 권한은 별도 인증 경로에서 확인한 승인에 따라 생긴다. [C4 시스템 컨텍스트](https://c4model.com/diagrams/system-context)

## C4 레벨 2 컨테이너

Investment OS가 소유할 애플리케이션과 데이터 저장소를 표시한다. 프로세스·데이터 계약은 목표 책임을 기준으로 잡았다. 장비, 네트워크 및 배치는 [배포 뷰](#c4-지원-뷰-배포)를 참조한다.

```mermaid
---
title: Investment OS 목표 L2 - 애플리케이션과 저장소
---
flowchart TB
    cio["<b>CIO</b><br/>사람<br/>승인·중단·예외 판단"]
    agy["<b>Antigravity CLI (agy)</b><br/>외부 시스템 · WSL<br/>개발·연구·검증"]
    telegram["<b>Telegram</b><br/>외부 시스템 · 선택 접속 채널"]
    model["<b>승인된 모델 서비스</b><br/>외부 시스템 · 모델 판본과 허용 자료 범위 별도 인수"]
    sources["<b>시장·공시·리서치 원천</b><br/>외부 시스템<br/>허용된 관측과 문서"]
    broker["<b>KIS 거래 시스템</b><br/>KIS Open API<br/>주문·체결·포지션"]
    subgraph ios["시스템 경계 · Investment OS"]
        hermes["<b>Hermes 운용 에이전트</b><br/>애플리케이션 · Profiles / Skills / MCP / Cron<br/>조사·계획 초안·예외 해결·CIO 후속 처리·복기"]
        notify["<b>알림 발송기</b><br/>애플리케이션 · Python / systemd<br/>승인 채널 전송·발송 대사"]
        ops["<b>결정론적 운용 런타임</b><br/>Python / systemd · Unix 소켓<br/>시각 제약 관측·규칙 판정·원장 기록"]
        ingest["<b>근거 수집기</b><br/>FastMCP · Python CLI<br/>KIS REST · KRX · OpenDART · ECB"]
        research["<b>연구·검증 CLI</b><br/>Qlib / pyqlib · PyYAML<br/>FDR · pykrx · KRX 원가격"]
        lean["<b>QuantConnect LEAN</b><br/>KIS Backtester · rootless Docker<br/>비용·체결 시뮬레이션"]
        approval["<b>CIO 승인 경로</b><br/>애플리케이션 · 독립 인증, 인터페이스 미정<br/>권한 확인, 승인·회수·중단 접수"]
        exec["<b>주문 실행·대사</b><br/>Python 서비스<br/>KIS REST · SDK 후보 계약 인수 대기"]
        journal[("<b>운용 원장</b><br/>저장소 · SQLite / 고정 자료 판본<br/>계획·근거·연구 답변·발송·대사·복기")]
        lab[("<b>연구 저장소</b><br/>저장소 · WSL 로컬 판본<br/>연구 자료·전략·실험 결과")]
        approvals[("<b>권한 원장</b><br/>저장소 · 보호된 지속 저장 형식 미정<br/>승인 범위, 유효기간, 회수·중단 이력")]
    end
    cio -->|"개발·연구 요청"| agy
    cio <-->|"운용 요청·결정·후속 확인 / 승인된 Hermes 세션"| hermes
    cio <-->|"선택 채널로 접속"| telegram
    cio -->|"본인 확인 후 승인·회수"| approval
    telegram <-->|"승인된 요청·응답 전달"| hermes
    hermes -->|"허용된 근거 요약·대조 요청"| model
    hermes -->|"자료 요청·검토·계획 초안·복기·장애 점검<br/>허용 도구와 Unix 소켓"| ops
    notify -->|"발송 건 수령·결과 기록<br/>제한된 Unix 소켓"| ops
    notify -->|"승인된 요약·예외 전송"| telegram
    agy -->|"전략 검증 요청<br/>CLI"| research
    ops -->|"거래일 자료 요청"| ingest
    ingest -->|"공식·허용 자료 읽기<br/>공급자 API·문서"| sources
    ingest -->|"관측과 자료 판본 기록"| journal
    research -->|"연구 원천 수집<br/>KRX · FDR 캐시 · pykrx"| sources
    research -->|"판본 읽기·비교 근거 기록"| lab
    research -->|"규칙·Qlib 점수로 백테스트"| lean
    ops -->|"근거 읽기·판정·계획·연구 답변·발송 상태 기록"| journal
    ops -->|"시나리오 판본의 승인 상태 조회"| approvals
    ops -->|"판본을 지정해 주문 의도 전달<br/>계약 인터페이스 미정"| exec
    approval -->|"승인·중단 기록"| approvals
    exec -->|"유효성·회수·중단 조회"| approvals
    exec -->|"제출·취소·상태 조회<br/>KIS REST"| broker
    exec -->|"주문 이벤트·대사 결과 기록"| journal
    classDef actor fill:#123b64,stroke:#123b64,color:#fff
    class cio actor
    classDef external fill:#f0f1f4,stroke:#747b85,color:#232833
    class agy,telegram,model,sources,broker external
    classDef primary fill:#e6f0fb,stroke:#3d6590,color:#173652
    class hermes,notify,ops,ingest,research,lean,approval,exec primary
    classDef store fill:#e8f3ef,stroke:#4b7569,color:#163c30
    class journal,lab,approvals store
    style ios fill:none,stroke:#747b85,stroke-dasharray:5 4
```

범례에서 컨테이너는 애플리케이션, 저장소는 지속 기록이다. 화살표에 호출 또는 기록 책임을 표시했다.

| 경계 | 입력과 출력 | 책임 |
| --- | --- | --- |
| Hermes 운용 에이전트 | CIO 요청·거래일 일정·예외 → 준비, 근거 조사, 계획 초안, 검토·후속 조치, 복기 | 운용 프로필에 승인한 Skills·도구·예약을 조합해 일을 끝까지 추적한다. CIO 응답을 받은 뒤 현재 요청을 다시 확인하고, 처리 결과 또는 다음 조치를 남긴다. [기능 활용과 인수](#hermes-공식-기능-활용과-인수) |
| 알림 발송기 | 발송 대기·전송 결과 → 승인 채널 알림·발송 기록 | Hermes가 준비한 보고와 독립 런타임의 중요 상태를 전달한다. 발송 결과가 불명확하면 수신 여부를 원장에 남긴다. |
| 근거 수집기 | 원문·시세·거래일별 자료 → 출처, 관측·가용·조회 시각, 판본, 결측 상태 | 기존 KIS·KRX·DART·ECB 조회를 재사용한다. 리포트는 원문 접근과 이용 권한을 확인한 경우 후보 근거로 쓴다. |
| Antigravity CLI 개발·연구와 연구 CLI / LEAN | 고정 자료와 전략 YAML → 후보 점수, 체결 재현, 위험·비용 비교 | WSL에서 코드·규칙을 개발하고 Qlib·Lean으로 검증한다. 승인 판본과 허용된 산출물은 배포 절차를 통해 운용에 반영한다. |
| 운용 런타임 | 근거·포지션·고정 계획 → 조건 판정, 적격 선택지, 주문 의도, 복기 | 거래일 작업을 독립 실행한다. 비교 가능한 선택지 전체와 제외 사유를 반환하고, 현재 요청에 대한 연구 답변만 기록한다. [현행 검토 계약](../research/scenarios/mnf-workflow.md#cio-검토와-답변) |
| CIO 승인 경로 | 시나리오 판본·위험 요약·유효기간 → 확인된 승인·회수·중단 | CIO 신원과 사용 권한을 검증하고 승인 이력을 보호한다. |
| 주문 실행·대사 | 주문 의도·시세·승인·계좌 상태 → 주문 및 대사 결과 | 브로커 주문 키는 격리된 실행 권한에서 관리한다. 제출 직전 승인과 위험을 재검증한다. |
| 운용 원장 | 거래일·시나리오 판본·근거·주문 의도 ID·브로커 참조 | 계획, 관측, 승인 참조, 실제 체결, 복기를 연결한다. 장후 및 주간 연구가 동일한 판본을 사용한다. |
| 권한 원장 | 확인된 승인·회수·중단과 효력 범위 | 권한의 정본이다. 승인·회수 쓰기 권한은 CIO 승인 경로에 둔다. |

WSL의 `operate/agy-ops`는 읽기 전용 인수와 재현에 쓴다. 전략 비교는 기존 `python -m research.scenarios`를 사용한다. 실운영 원장은 원격에 두며, Antigravity CLI는 허용된 결과·복원본과 연구용 판본으로 변경을 검증한다. [원격 인수 절차](05_LOCAL_OPS_AND_VPS.md#investment-os-원격-인수-절차)

### 목표 기술 스택

| 영역 | 기술과 배치 | 적용 상태·확인 사항 |
| --- | --- | --- |
| 주 운용 에이전트 | **Hermes Agent** / Profiles, Skills, Sessions, Memory, MCP, Cron, Heartbeat, Plugins·Hooks | Hermes가 자료·계획·예외·복기의 작업 흐름을 관리한다. 기본 인수는 자체 세션에서 한다. Telegram `/invest`는 승인할 수 있는 접속·알림 경로다. 모델 제공자의 Google AI Studio(`GOOGLE_API_KEY`) 또는 GCP Vertex AI(`provider: vertex`) 전환은 별도 검증·승인 검토 대상이다. [기능 활용과 인수](#hermes-공식-기능-활용과-인수) |
| 개발·연구 인터페이스 | **Antigravity CLI (`agy`)** / WSL, 프로젝트 격리 플러그인(`.agents/plugins/invos/`), **KIS AI Extensions**, MCP Python SDK `FastMCP` / stdio | 명세·전략 초안·회귀·배포 후보 판본 검증에 쓴다. [KIS AI Extensions](https://github.com/koreainvestment/kis-ai-extensions) |
| 시장·공시 입력 | **KIS Open API REST** 조회 전용 서비스, **KRX Open API**, **OpenDART**, **ECB** | 기존 조회를 활용해 시각·출처·결측이 명시된 판본을 만든다. 자동 갱신과 장전·장중 결측 대응은 인수 대상이다. [원천 목록과 인수](../research/investor-methods/mnf-input-sources.md#실데이터-인수) |
| 연구 데이터 | **FinanceDataReader(FDR) 공개 KRX 캐시**, **pykrx**, **KRX Open API** | FDR은 일봉·지수, pykrx는 종목별 외국인·기관 순매수, KRX 공식 API는 체결용 원가격·기준일별 종목군을 담당한다. 통합 판본과 가용 시점 검증이 남아 있다. [국내 자료 계약](../research/scenarios/README.md#판본과-한국-자료) |
| 연구 모델·백테스트 | **Microsoft Qlib (`pyqlib`)**, **QuantConnect LEAN**, KIS Backtester `kis_backtest`, **rootless Docker** | Qlib은 `.bin`·피처·모델 점수, LEAN은 체결·비용·위험 비교를 맡는다. 기존 합성 검증의 기준 모델은 Ridge다. [Qlib](https://github.com/microsoft/qlib) · [QuantConnect LEAN](https://github.com/QuantConnect/Lean) · [연구 인수](../research/scenarios/README.md#합성-인수) |
| 결정론적 스윙 운용 | **Python**, 기존 **스윙 운용 CLI**, **PyYAML**, **systemd** | 정시에 얻어야 하는 관측·위험 판정과 원장 기록을 담당한다. Hermes는 승인된 도구로 실행을 요청하거나 결과를 읽어 후속 조치를 진행한다. [스윙 운용 명령 계약](../research/scenarios/mnf-workflow.md#로컬-에이전트-실행-계약) |
| 독립 주문 실행기 | **Python**, **KIS Open API REST**, SDK 후보 **`python-kis` (모듈 `pykis`)** | 로컬 연구 도구와 별도 프로세스에서 운용한다. SDK는 현재 공식 계약, 오프라인 응답, 전송 후 대사와 재시도 경계를 통과한 버전만 채택한다. [SDK 검증](10_KIS_CAPABILITY_MATRIX.md) |
| 저장·승인 | **SQLite** 단일 호스트 운용 원장. **Markdown/Git**, **YAML·JSON/CSV**, **Qlib `.bin`** 재사용 | 주문 의도·상태·대사 이벤트를 SQLite에 저장하고 근거 판본을 참조한다. 승인은 보호된 경로를 거치며 정본의 쓰기 권한을 분리한다. 여러 VPC 호스트가 DB에 직접 접근하면 PostgreSQL을 검토한다. [인프라 기술 기준](03_INFRASTRUCTURE_SPEC.md#35-현재-채택-기술) · [SQLite 적용 기준](https://sqlite.org/whentouse.html) |
| 배포 | **WSL2 → Lightsail 서울 4GB → AWS 서울 사설 VPC**, **systemd**, 연구용 **rootless Docker**, **Git/GitHub** | Lightsail에서 무주문 원격 운용을 확인한다. 사설 EC2의 독립 실행기와 CIO 승인 권한을 로컬 개발·연구에서 분리한다. [배포 뷰](#c4-지원-뷰-배포) |

## C4 레벨 3 컴포넌트

각 그림은 컨테이너 하나의 내부를 확대한다. 범례에서 컴포넌트는 내부 코드 책임, 애플리케이션·저장소는 직접 연결된 이웃이다. 화살표는 호출 또는 기록의 방향이다. [C4 컴포넌트 뷰](https://c4model.com/diagrams/component)

### Hermes 운용 에이전트

```mermaid
---
title: Investment OS 목표 L3 - Hermes 운용 에이전트
---
flowchart TB
    cio["<b>CIO</b><br/>사람 · 승인된 Hermes 세션 사용"]
    telegram["<b>Telegram</b><br/>외부 시스템 · 선택 접속 채널"]
    model["<b>승인된 모델 서비스</b><br/>외부 시스템 · 검산 가능한 입력·출력"]
    runtime["<b>결정론적 운용 런타임</b><br/>애플리케이션 · 제한된 Unix 소켓"]
    subgraph hermes["애플리케이션 경계 · Hermes 운용 에이전트"]
        guard["<b>신원·도구 권한 확인</b><br/>컴포넌트 · Profiles / Gateway / Hooks"]
        trigger["<b>예약과 후속 점검</b><br/>컴포넌트 · Cron / Heartbeat<br/>장전 준비·장후 복기·대기 항목 확인"]
        flow["<b>운용 작업 흐름</b><br/>컴포넌트 · Agent / Skills<br/>자료 대조·시나리오 초안·예외·복기·장애 대응"]
        memory["<b>업무 맥락</b><br/>컴포넌트 · Sessions / Memory<br/>이전 대화와 미완료 작업 참조"]
        tools["<b>운용 도구 경계</b><br/>컴포넌트 · MCP / Plugins<br/>스키마·도구 허용 범위·인수 기록"]
        reply["<b>CIO 검토 처리</b><br/>컴포넌트 · 검토·사유·최종 확인"]
        screen["<b>운용 결과</b><br/>컴포넌트 · 출처·가용 시각·상태·다음 조치"]
    end
    cio -->|"운용 요청과 검토 응답"| guard
    telegram <-->|"선택 채널의 요청·응답"| guard
    guard -->|"허용된 CIO 요청 전달"| flow
    trigger -->|"승인된 예약·미완료 점검 기동"| flow
    flow -->|"맥락 참조·요청 재개"| memory
    flow -->|"허용된 근거 요약·검토"| model
    flow -->|"조회·근거 대조·초안·복기·운용 진단"| tools
    flow -->|"CIO가 선택한 요청과 사유 전달"| reply
    reply -->|"연구 답변의 현재 요청 검증·저장 요청"| tools
    tools -->|"정형 요청과 결과 대조"| runtime
    flow -->|"운용 판정·근거 표시 요청"| screen
    reply -->|"저장 결과 표시 요청"| screen
    screen -->|"검증한 결과와 남은 조치"| cio
    screen -->|"승인된 발송 요청과 판본 참조"| runtime
    classDef external fill:#f0f1f4,stroke:#747b85,color:#232833
    class telegram,model external
    classDef primary fill:#e6f0fb,stroke:#3d6590,color:#173652
    class runtime,guard,trigger,flow,memory,tools,reply,screen primary
    style hermes fill:none,stroke:#747b85,stroke-dasharray:5 4
```

Hermes는 작업 시작부터 검증·CIO 응답·후속 처리를 관리한다. 결정론적 런타임이 판정과 쓰기 권한을 재검증하고, 운용 원장에 남은 결과로 작업 완료를 판단한다. [기능 활용과 인수](#hermes-공식-기능-활용과-인수)

### 운용 런타임

```mermaid
---
title: Investment OS 목표 L3 - 운용 런타임
---
flowchart TB
    hermes["<b>Hermes 운용 에이전트</b><br/>애플리케이션 · 조사·초안·예외·복기·장애 대응"]
    notify["<b>알림 발송기</b><br/>애플리케이션 · 승인된 채널 전송"]
    exec["<b>주문 실행·대사 서비스</b><br/>애플리케이션 · Python<br/>주문 경계"]
    journal[("<b>운용 원장</b><br/>저장소 · 지속 저장소<br/>관측·계획·대사 결과")]
    subgraph ops["애플리케이션 경계 · 운용 런타임"]
        cycle["<b>거래일 진행</b><br/>컴포넌트 · Python / 거래일 시계<br/>장전·장중·장후에 해당 작업을 기동한다"]
        bridge["<b>운용 소켓</b><br/>컴포넌트 · Unix 소켓 / 요청·응답 계약"]
        evaluate["<b>스윙 조건 평가</b><br/>컴포넌트 · Python / 기존 판정<br/>시장 허가·후보·보유 보호를 평가한다"]
        plan["<b>시나리오 관리</b><br/>컴포넌트 · Python / 기존 계획 계약<br/>초안·판본·만료·활성 상태와 근거를 연결한다"]
        review["<b>복기와 다음 계획</b><br/>컴포넌트 · Python / 기존 복기 계약<br/>당시 판단과 실제를 대조하고 주간 교정으로 이월한다"]
    end
    hermes -->|"근거·초안·검토·복기·진단 도구 요청"| bridge
    notify -->|"발송 항목과 결과 대조"| bridge
    bridge -->|"계획 근거 조회·연구 답변 연결"| plan
    bridge -->|"거래일·주간 복기 조회"| review
    bridge -->|"발송 기록 읽기·쓰기"| journal
    cycle -->|"거래일과 유효기간 확인"| plan
    cycle -->|"확정 관측 또는 장중 관측 평가"| evaluate
    cycle -->|"장후·주간 작업 기동"| review
    evaluate -->|"관측을 읽고 규칙 판정 기록"| journal
    plan -->|"계획 판본·승인 참조 기록"| journal
    evaluate -->|"고정된 판본의 주문 의도 전달"| exec
    review -->|"결정·체결·잔고 비교 및 이월 저장"| journal
    classDef primary fill:#e6f0fb,stroke:#3d6590,color:#173652
    class hermes,notify,exec,bridge,cycle,evaluate,plan,review primary
    classDef store fill:#e8f3ef,stroke:#4b7569,color:#163c30
    class journal store
    style ops fill:none,stroke:#747b85,stroke-dasharray:5 4
```

거래일 진행이 밤사이 자료, 개장 전 기준시각, 장중 관측, 장후 대사 결과를 구분한다. 확정봉·잠정 값·미확인 입력을 함께 계산해야 할 경우 판정별로 허용 범위를 적용한다. 스윙 운용의 신규 진입 시나리오는 한 번에 하나다. 기존 보유 보호와 신규 진입은 별도 조건으로 평가한다. 규칙의 출처와 적용 예외는 [MNF 운영 절차](../research/investor-methods/mnf-office-worker-operating-manual.md) · [시장 기본 규칙](../research/investor-methods/mnf-market-rules.md) · [시나리오 판단 규칙](../research/investor-methods/mnf-scenario-judgment-rules.md) · [AI 판단 지침](../research/investor-methods/mnf-ai-market-judgment.md)을 따른다.

### 주문 실행·대사 서비스

```mermaid
---
title: Investment OS 목표 L3 - 주문 실행·대사 서비스
---
flowchart TB
    ops["<b>운용 런타임</b><br/>애플리케이션 · Python<br/>조건을 충족한 주문 의도"]
    approvals[("<b>권한 원장</b><br/>저장소 · 보호된 저장소<br/>효력 있는 승인과 중단 이력")]
    journal[("<b>운용 원장</b><br/>저장소 · 지속 저장소<br/>의도·브로커 참조·계좌 상태")]
    broker["<b>증권사 거래 시스템</b><br/>외부 시스템<br/>주문·취소·체결·잔고"]
    subgraph exec["애플리케이션 경계 · 주문 실행·대사 서비스"]
        gate["<b>실행 전 검사</b><br/>컴포넌트 · Python / 결정론적 검사<br/>판본·효력·한도·거래일·계좌 최신성을 검사한다"]
        order["<b>주문 수명주기</b><br/>Python · KIS REST<br/>의도 ID·중복 제출·정정·취소"]
        reconcile["<b>체결·잔고 대사</b><br/>Python · KIS Open API 조회<br/>부분 체결·미체결·잔고·재시작"]
    end
    ops -->|"주문 의도와 시나리오 판본 전달"| gate
    gate -->|"승인·회수·중단 조회"| approvals
    gate -->|"허용된 의도 전달"| order
    order -->|"제출 상태와 브로커 참조 저장"| journal
    order -->|"주문·정정·취소<br/>KIS REST"| broker
    reconcile -->|"주문·체결·잔고 조회<br/>KIS Open API REST"| broker
    reconcile -->|"대조 결과와 불일치 기록"| journal
    gate -->|"신규 실행 전 최신 대사 상태 확인"| journal
    classDef primary fill:#e6f0fb,stroke:#3d6590,color:#173652
    class ops,gate,order,reconcile primary
    classDef store fill:#e8f3ef,stroke:#4b7569,color:#163c30
    class approvals,journal store
    classDef external fill:#f0f1f4,stroke:#747b85,color:#232833
    class broker external
    style exec fill:none,stroke:#747b85,stroke-dasharray:5 4
```

우선순위는 **긴급 차단과 위험 한도 → 승인된 보호·청산 → 기존 보유 관리 → 신규 진입**이다. 신규는 시세 결측, 승인 만료, 잔고 불일치, 제출 결과 불명에서 차단한다. 기존 보유의 보호는 별도 상태로 계산한다. 실제 집행 범위는 유효한 승인, 검증된 실행 조건과 CIO가 정한 중단 정책을 따른다. 제출 결과가 불명인 경우 증권사 조회로 결과를 대조하고 재시도 가능 여부를 확정한다. [상태·보안 정본](03_INFRASTRUCTURE_SPEC.md#73-상태-및-권한-경계)

## C4 레벨 4 코드와 구현 계약

실주문 구성은 설계 단계다. C4 코드 뷰는 실제 구현 기호가 검증되면 한 컴포넌트씩 추가한다. 현재 재사용 후보인 [거래일 판정 코드 뷰](11_INVESTMENT_OS_C4.md#c4-레벨-4-코드)와 [오프라인 실행 리허설](../research/scenarios/rehearsal.py)이 구현 기준점이다. 아래는 구현 논의를 위한 계약이다.

| 계약 | 보존하거나 검사할 내용 |
| --- | --- |
| Hermes 요청·답변 | `guard`가 승인된 개인 DM과 명령을 검증한다. `Interaction.confirm`은 선택과 사유를 확인한다. `Runtime.dispatch`가 현재 요청을 조회하고 `record`가 경합·기한·중복을 검증해 연구 답변을 저장한다. [Hermes 명령 훅](../ops/hermes_mnf/__init__.py) · [연구 답변 흐름](../ops/hermes_mnf/interaction.py) · [운용 소켓](../ops/mnf_gateway.py) |
| 예약과 전달 | `systemd`가 `ops.mnf_observer`를 기동하고 관측과 알림 항목을 남긴다. `DeliveryQueue`가 발송 전 권리를 한 건에 부여하고 결과를 보존한다. [관찰기](../ops/mnf_observer.py) · [발송 상태](../ops/mnf_delivery.py) |
| 시나리오와 승인 | 시나리오 ID·콘텐츠 해시·규칙 버전, 승인자·효력·회수, 종목·진입 거래일·허용 행위, 최대 위험, 진입·추가·축소·청산 조건, 만료와 보호 조건. 제출 의도와 승인 판본이 일치해야 한다. |
| 주문 의도 | 계좌 식별 참조, 의도 ID, 시나리오 해시, 대상, 매수·매도, 가격·수량 제약, 시간, 근거. 제출 전에 의도를 지속 저장한다. 실제 주문 ID와 체결 기록은 추가 연결한다. |
| 주문 상태 | 접수 대기, 결과 불명, 접수 확인, 부분 체결, 체결 완료, 취소 확인, 거절을 구분한다. 중복 이벤트와 순서가 뒤바뀐 이벤트의 처리를 시험한다. 결과 불명은 증권사 조회 후 확정한다. |
| 포지션·보호 | 목표 포지션, 확인된 체결, 실제 보유, 활성 보호를 각각 추적한다. 부분 체결과 장외 수기 개입 후 확인된 수량으로 다시 대사한다. |
| 재시작 | 미종결 의도, 증권사 미체결·체결·잔고, 승인·중단을 다시 읽는다. 불일치가 해소되기 전까지 신규 위험은 차단한다. |

다음 코드 뷰는 재사용할 **현재 `/invest` 연구 답변 경로**를 보여준다. 화살표는 호출 또는 검사 순서다. 모델 기반 운용과 자연어 도구 경로는 기능별 인수 후 추가한다. 최종 실주문 승인·집행 구현은 별도 계약으로 인수한다.

```mermaid
---
title: Investment OS 목표 L4 - 재사용하는 Hermes 연구 답변 경로
---
flowchart LR
    guard["guard / restrict<br/>승인된 개인 DM과 명령 확인"]
    run["Interaction.run<br/>요청·선택·사유 확인"]
    confirm["Interaction.confirm<br/>CIO 최종 확인과 요청 전송"]
    dispatch["Runtime.dispatch<br/>인증과 현재 거래일·요청 조회"]
    record["mnf_operations.record<br/>잠금 안에서 연구 답변 검증·저장"]
    ledger[("거래일 원장 · 연구 답변")]
    guard -->|"허용된 명령 디스패치"| run
    run -->|"결정 초안과 사유"| confirm
    confirm -->|"Unix 소켓 · decide"| dispatch
    dispatch -->|"one_cio_reply 검증"| record
    record -->|"현재 요청·기한·중복 대조 후 기록"| ledger
```

## C4 지원 뷰 시스템 랜드스케이프

범위는 **CIO의 목표 투자 운영 전체**다. 시장 조사와 운용, 프로젝트 문서·코드 관리, 증권사를 통한 수동 대응이 어떤 시스템에서 이루어지는지 한눈에 보여준다. 코드를 배포하는 권한과 스윙 시나리오를 승인하는 권한은 각각 관리한다. [C4 시스템 랜드스케이프](https://c4model.com/diagrams/system-landscape)

```mermaid
---
title: Investment OS 목표 지원 뷰 - CIO 투자 운영의 시스템 랜드스케이프
---
flowchart TB
    CIO["CIO · 사람"]
    AGY["<b>Antigravity CLI (agy)</b><br/>WSL 개발·연구·검증"]
    IOS["<b>Investment OS</b><br/>Hermes 및 스윙 운용 서비스"]
    TELEGRAM["<b>Telegram</b><br/>선택 접속·알림 채널"]
    GITHUB["<b>GitHub</b><br/>비공개 코드·문서 및 CI 패키지"]
    MARKET["<b>시장·공시 원천</b><br/>거래소·공시·시세"]
    RESEARCH["<b>리서치 발행처</b><br/>허용된 리포트 원문"]
    MANUAL["<b>증권사 앱</b><br/>수동 주문·취소·조회"]
    BROKER["<b>증권사 거래 시스템</b><br/>주문·체결·계좌"]
    CIO <-->|"Hermes에 운용 위임·결정·후속 검토"| IOS
    CIO -->|"선택 채널로 접속"| TELEGRAM
    TELEGRAM <-->|"요청·응답·승인 알림 전달"| IOS
    CIO -->|"개발·연구·변경 검토"| AGY
    CIO -->|"운용 판본 승인·긴급 중단"| IOS
    CIO -->|"설계와 변경 이력 검토"| GITHUB
    CIO -->|"장애 시 잔고·미체결 확인 및 수동 대응"| MANUAL
    AGY -->|"검증한 코드·정책 판본 반영"| GITHUB
    GITHUB -->|"CI 패키지 제공 · 승인 후 관리자 적용"| IOS
    IOS -->|"시장 자료·공시 취득"| MARKET
    IOS -->|"권한 확인 후 원문 확인"| RESEARCH
    IOS -->|"승인된 주문 집행·대사"| BROKER
    MANUAL -->|"사용자 직접 조회·주문·취소"| BROKER
    classDef actor fill:#123b64,stroke:#123b64,color:#fff
    classDef system fill:#f0f1f4,stroke:#747b85,color:#232833
    class CIO actor
    class AGY,IOS,TELEGRAM,GITHUB,MARKET,RESEARCH,MANUAL,BROKER system
```

범례에서 남색은 사람, 회색은 소프트웨어 시스템 또는 같은 역할을 하는 외부 원천 묶음이다. 화살표는 사용·조회·실행 또는 판본 관리 방향이다. GitHub는 코드와 정책 판본을 관리한다. 운용 승인과 주문 이벤트는 Investment OS의 권한·운용 원장에 남는다. 증권사 앱은 CIO가 직접 사용하는 별도 대응 경로다. 사용한 조치는 실행기의 재대사에서 확인한다. [보안 및 장애 대응](03_INFRASTRUCTURE_SPEC.md#75-보안-및-장애-대응)

## C4 지원 뷰 동적

동적 뷰는 한 포지션의 여러 거래일을 포함한 운용 시나리오다. 참가자는 L1/L2와 같은 역할이다. 번호는 상호작용 순서, 실선은 호출·전달, 점선은 응답이다. [C4 동적 다이어그램](https://c4model.com/diagrams/dynamic)

```mermaid
sequenceDiagram
    title Investment OS 목표 동적 뷰 - 조사부터 다음 시나리오까지
    autonumber
    actor CIO
    participant H as Hermes 운용 에이전트
    participant R as 근거 수집기
    participant O as 운용 런타임
    participant J as 운용 원장
    participant N as 알림 발송기
    participant A as CIO 승인 경로
    participant P as 권한 원장
    participant E as 주문 실행·대사 서비스
    participant B as 증권사 거래 시스템
    Note over CIO,H: Hermes 기본 세션 또는 승인된 접속 채널
    O->>R: 고정 시각의 거래일 자료 요청
    R->>J: 관측·가용 시각을 붙인 자료 판본 기록
    H->>H: Cron으로 장전 준비 Skill 시작
    H->>O: 밤사이 근거·시장·업종·보유·후보 및 적격 선택지 요청
    O->>J: 기준시각에 가용한 근거·계획 조회
    O-->>H: 판정·전체 대안·제외 사유·근거 반환
    H->>H: 확인된 변화·반증·결측을 대조하고 다음 확인 정리
    H->>O: 장전 보고·계획 초안 또는 검토 요청 기록
    O->>J: 출처·판본·가용 시각과 발송 항목 연결
    opt 승인된 알림 채널 사용
        N->>O: 장전 발송 항목 수령
        N-->>CIO: 승인 채널에 장전 요약 전달
        N->>O: 발송 결과 확인 요청
    end
    CIO->>H: 검토할 일과 근거 확인
    opt CIO가 연구 답변을 남김
        CIO->>H: 선택·사유·최종 확인
        H->>O: 현재 요청을 대상으로 저장 요청
        O->>J: 기한·근거·중복 대조 후 연구 답변 기록
        O-->>H: 확정 기록과 후속 점검 상태
        H-->>CIO: 기록 결과와 다음 할 일 안내
    end
    alt CIO가 새 위험 범위를 승인
        CIO->>A: 판본·대상·한도·만료 확인 후 승인
        A->>P: 확인된 승인 기록
        O->>P: 고정 계획의 승인 상태 확인
    else 보류 또는 미응답
        O->>O: 신규 위험 보류, 유효한 기존 보호 평가
    end
    loop 개장 전 검사 및 보유 기간의 거래일
        E->>B: 잔고·체결·미체결 대조
        R->>J: 시각과 확정 상태를 붙인 관측 기록
        O->>J: 판정 시점의 자료와 보유 상태 조회
        opt 승인된 진입·관리·청산 조건 충족
            O->>E: 근거·판본을 연결한 주문 의도
            E->>P: 유효 승인·중단 상태 확인
            alt 실행 검사 통과
                E->>B: 승인 범위 안에서 주문
                E->>B: 체결·부분 체결·미체결 대사
                E->>J: 확인된 체결·보유 기록
            else 실행 검사 실패
                E->>J: 차단 사유와 예외 기록
            end
        end
        opt 예외·누락 또는 상태 변화
            H->>O: 현 상태와 적용 가능한 복구·검토 도구 확인
            H->>O: 허용된 후속 조치 또는 CIO 검토 항목 기록
        end
        O->>J: 장후 관측·계획 대비 평가 기록
        H->>O: 장후·주간 복기와 다음 계획에 쓸 근거 대조
        H->>O: 복기·다음 계획 초안·발송 요청 기록
        N->>O: 승인된 발송의 항목 수령·결과 기록
    end
    CIO->>H: 거래일·주간 복기 또는 다음 고정 계획 조회
    H->>O: 복기·다음 계획·주간 교정 조회
    O-->>H: 원장 기준 복기와 이월 근거 반환
    H-->>CIO: 원장과 연결된 복기·다음 확인 사항 응답
```

그림은 최종 VPC의 거래일이다. CIO는 **종목·진입 거래일·행위·위험 한도가 명시된 시나리오 판본**을 별도 승인 경로에서 승인한다. Hermes는 작업을 시작하고 예외를 추적하며 허용된 복구를 요청한다. 중요 상태의 판정·보호·대사는 독립 실행으로 지속한다.

**설명 예시.** 개장 전 정정 공시가 신규 후보의 가설을 훼손하면 해당 후보의 신규 진입을 보류하고 보유 중인 다른 종목의 사전 보호를 따로 확인한다. 다른 날 승인된 시나리오가 부분 체결되면 실행기가 실제 체결 수량과 보호 상태를 대조한다. 장후에 정정 공시, 승인 여부, 주문·체결 결과와 다음 계획을 각각 원래 판본에 연결한다.

### 개발 변경에서 릴리스 적용까지

```mermaid
sequenceDiagram
    title Investment OS 목표 동적 뷰 - 개발·검증·배포
    autonumber
    actor CIO
    participant A as Antigravity CLI 개발 세션 (WSL)
    participant G as 비공개 GitHub와 CI
    participant R as 원격 호스트의 관리자 배포 절차
    CIO->>A: 설계·규칙·코드 변경 검토 요청
    A->>A: 로컬 연구·회귀·경계 시험
    A->>G: 검증한 코드와 문서를 main에 반영
    G->>G: 회귀 후 커밋·해시가 붙은 런타임 패키지 생성
    CIO->>R: 배포할 판본과 이관 범위 승인
    R->>G: 승인 판본과 해시를 대조해 패키지 확보
    R->>R: 복원본 대조 후 릴리스 교체·서비스 인수
```

GitHub CI는 배포 패키지를 만든다. 원격 호스트의 설치·롤백은 CIO가 승인한 판본으로 관리자 절차를 거친다. [릴리스 및 계정 경계](05_LOCAL_OPS_AND_VPS.md#배포-패키지와-계정-경계)

## C4 지원 뷰 배포

### 1차 원격 운영 · Lightsail 서울

WSL에서 Antigravity CLI (`agy`)로 개발·연구하고, 관리자가 GitHub CI의 승인된 릴리스를 Lightsail에 적용한다. CIO는 원격 Hermes 운용 세션에서 시장 조사·계획·예외·복기를 검토한다. Hermes 자체 세션의 운용을 먼저 인수하고, 승인된 채널별 접속과 발송을 확인한다. `systemd` 거래일 작업과 SQLite 복원을 함께 검증한다. [SQLite 백업 API](https://sqlite.org/backup.html) · [Hermes 세션](https://hermesagent.com/docs/user-guide/sessions)

```mermaid
---
title: Investment OS 1차 원격 배포 - AWS Lightsail 서울 4GB
---
flowchart TB
    CIO["CIO · 사용자 단말"]
    BOT["외부 시스템 · Telegram 선택 채널"]
    MODEL["외부 시스템 · 승인된 Hermes 모델 제공자"]
    GH["외부 시스템 · 비공개 GitHub 및 CI 릴리스"]
    subgraph WSL["배포 노드 · 로컬 WSL 개발·연구"]
        DEV["인스턴스 · Antigravity CLI (agy) / 연구 CLI / Qlib / Lean"]
    end
    DATA["외부 시스템 · 허용된 시세·공시 원천"]
    subgraph LIGHTSAIL["배포 노드 · Lightsail 서울 단일 Linux 인스턴스"]
        ADMIN["관리 절차 · 승인 릴리스 설치·복원"]
        HERMES["인스턴스 · Hermes 운용 에이전트<br/>전용 Profile · Skills · MCP · Cron"]
        NOTIFY["인스턴스 · 승인 채널 발송기 / systemd"]
        INGEST["인스턴스 · FastMCP / 원천 입력 CLI"]
        RUN["인스턴스 · 스윙 운용 CLI / systemd"]
        STATE[("로컬 디스크 · SQLite 운용 원장")]
        EVIDENCE[("로컬 디스크 · 운용에 쓰는 근거 판본")]
    end
    CIO -->|"연구·개발"| DEV
    CIO <-->|"사설 접근 · Hermes 운용 세션"| HERMES
    CIO <-->|"선택 채널로 접속"| BOT
    BOT <-->|"인증된 개인 DM 명령·응답"| HERMES
    DEV -->|"검증한 코드·문서 커밋"| GH
    CIO -->|"배포 판본·이관 범위 승인"| ADMIN
    ADMIN -->|"승인 커밋·해시 대조 후 산출물 확보"| GH
    ADMIN -->|"릴리스 적용·롤백"| RUN
    ADMIN -->|"같은 릴리스의 운용 프로필 적용"| HERMES
    HERMES -->|"승인된 모델 호출"| MODEL
    HERMES -->|"도구 요청 / 조사·초안·예외·복기·진단"| RUN
    NOTIFY -->|"발송 항목 수령·결과 기록"| RUN
    NOTIFY -->|"승인된 장전·장후 요약·장중 예외"| BOT
    RUN -->|"승인된 거래일 자료 조회"| INGEST
    INGEST -->|"조회 전용 경로"| DATA
    INGEST -->|"시점·출처·해시 기록"| EVIDENCE
    RUN -->|"근거 판본 참조"| EVIDENCE
    RUN -->|"운용 상태 기록·재시작 복구"| STATE
```

그림은 1차 무주문 원격 운용 범위다. 원통은 같은 호스트의 저장소, 화살표는 접속·자료·기록·설치의 방향이다. 실계좌 읽기 검증은 WSL에서 별도 승인 후 수행한다.

### 최종 실운영 · 사설 VPC

Lightsail 무주문 운용을 인수한 뒤 AWS 서울 사설 VPC로 이전한다. 사설 EC2 한 대에 Hermes와 거래일 작업을 두고, 별도 인수 후 독립 실행기와 CIO 승인 경로를 분리 배치한다. Session Manager와 고정 출구 IP, 권한 분리, 비용·복원 검증은 실운용의 전제다. [C4 배포 다이어그램](https://c4model.com/diagrams/deployment)

```mermaid
---
title: Investment OS 목표 배포 뷰 - 실운영 VPC
---
flowchart TB
    CIO["CIO · 사용자 단말"]
    MODEL["외부 시스템 · Antigravity 모델 서비스"]
    HERMES_MODEL["외부 시스템 · 승인된 Hermes 모델 제공자"]
    BOT["외부 시스템 · Telegram 선택 채널"]
    GH["외부 시스템 · 비공개 GitHub 및 CI 릴리스"]
    DATA["외부 시스템 · 시장·공시·리서치 원천"]
    BROKER["외부 시스템 · 증권사"]
    subgraph WSL["배포 노드 · CIO의 WSL"]
        CLIENT["인스턴스 · Antigravity CLI (agy) 개발·연구 세션"]
        subgraph DOCKER["배포 노드 · rootless Docker"]
            LEAN["인스턴스 · QuantConnect Lean"]
        end
        STUDY["인스턴스 · 연구 CLI / Qlib"]
    end
    ACCESS["외부 시스템 · AWS Session Manager"]
    subgraph VPC["AWS 서울 VPC · 사설 서브넷"]
      subgraph HOST["배포 노드 · 사설 EC2 한 대"]
        ADMIN["관리 절차 · 승인 릴리스 설치·복원"]
        subgraph OPS["권한 영역 · 무주문 운용"]
            HERMES["인스턴스 · Hermes 운용 에이전트<br/>전용 Profile · Skills · MCP · Cron"]
            NOTIFY["인스턴스 · 승인 채널 발송기 / systemd"]
            INGEST["인스턴스 · FastMCP / Python 근거 수집기"]
            RUN["인스턴스 · Python 스윙 운용 / systemd"]
        end
        subgraph TRUST["권한 영역 · 승인·주문"]
            APPROVAL["인스턴스 · CIO 승인 경로"]
            EXEC["인스턴스 · Python / KIS REST"]
        end
        J[("저장소 인스턴스 · 로컬 SQLite 운용 원장")]
        A[("저장소 인스턴스 · 권한 원장")]
      end
    end
    CIO -->|설계·개발·연구| CLIENT
    CIO <-->|사설 접근 · Hermes 운용 세션| HERMES
    CIO <-->|선택 채널로 접속| BOT
    BOT <-->|인증된 개인 DM 명령·응답| HERMES
    CIO -->|별도 인증 후 실행 승인·회수·중단| APPROVAL
    CIO -->|배포 승인 후 관리자 접속| ACCESS
    ACCESS -->|호스트 관리 접속| ADMIN
    CLIENT -->|허용된 근거와 질의| MODEL
    HERMES -->|허용된 운용 근거와 질의| HERMES_MODEL
    CLIENT -->|검증한 코드·문서 커밋| GH
    ADMIN -->|승인 커밋·릴리스 해시 대조| GH
    ADMIN -->|릴리스·허용된 자료 판본 적용| RUN
    ADMIN -->|같은 릴리스의 운용 프로필 적용| HERMES
    CLIENT -->|연구 요청| STUDY
    STUDY -->|허용된 연구 자료 조회| DATA
    STUDY -->|규칙·점수 검증| LEAN
    STUDY -->|고정 판본·비교 결과| CLIENT
    INGEST -->|승인된 외부 조회| DATA
    INGEST -->|시장·공시·리서치 판본 기록| J
    RUN -->|거래일 자료 요청| INGEST
    HERMES -->|허용 도구로 조사·초안·예외·복기·진단| RUN
    NOTIFY -->|발송 항목 수령·결과 기록| RUN
    NOTIFY -->|승인된 요약·예외 알림 전달| BOT
    RUN -->|판본을 지정한 의도| EXEC
    RUN -->|근거 읽기·계획·복기 기록| J
    RUN -->|승인 상태 조회| A
    EXEC -->|고정 출구 IP·제한된 브로커 연결| BROKER
    EXEC -->|주문과 대사 기록| J
    EXEC -->|승인 효력 확인| A
    APPROVAL -->|승인 및 중단 기록| A
```

큰 경계는 VPC 또는 WSL, 원통은 로컬 저장소, 화살표는 허용하려는 연결이다. Hermes 기본 세션은 인증된 사설 접근으로 연다. Session Manager의 호스트 관리와 CIO 실행 승인 인터페이스는 각각 권한을 인수한다. 외부 전달은 승인된 채널과 허용 자료 범위를 따른다. 브로커 키와 CIO 승인 쓰기는 격리한다. 복원 후 실행 권한을 가진 활성 인스턴스 하나를 확인한다. [개발과 운용 분리](03_INFRASTRUCTURE_SPEC.md#60-개발과-운용-분리)

## Hermes 공식 기능 활용과 인수

**현재 기준선.** 릴리스는 Hermes `a428f5344f77`에 고정된다. 현재 Investment OS 프로필은 `/invest` 명령과 네이티브 선택 UI를 사용한다. `platform_toolsets.telegram: []`와 DM 명령 검사로 일반 에이전트 턴·운용 도구를 제한한다. 새 운영 프로필은 아래 계약을 충족시키는 방식으로 확장한다. 과거 범용 프로필에서 실행한 표본은 현 제품의 합격 증거와 분리한다. [현 프로필](../ops/hermes_mnf/config.yaml) · [명령 경계](../ops/hermes_mnf/__init__.py) · [핀 고정](../ops/mnf_release.py)

**활용 기준.** 목표는 필수 운용 시나리오를 Hermes에서 처음부터 결과 확인까지 완료하는 비율을 100%에 가깝게 만드는 것이다. 분모는 장후 조사와 다음 계획, 장전 준비, 장중 예외, CIO 답변·후속 조치, 장후·주간 복기, 누락·재시작·장애 대응 등 승인된 운용 시나리오다. 정상 흐름과 예외에서 실제로 완료한 건수를 집계하고, 사용한 네이티브 기능의 버전·검증 증거를 남긴다. 외부 서비스나 채널을 추가할 때는 해결하는 운용 작업과 비용을 함께 평가한다.

| 공식 기능 | Investment OS에서 맡길 작업 | 단계별 인수 증거 |
| --- | --- | --- |
| **Profiles, SOUL.md, AGENTS.md** | 전용 운용 프로필에서 CIO 대상 행동·단위·근거 형식·업무 순서·허용 도구를 적용한다. Git에서 검토한 정책과 Skills를 운영 릴리스에 포함한다. | 다른 프로필과 세션·설정·키가 분리되고, 같은 구성으로 깨끗한 환경에서 시작한다. [Profiles](https://hermesagent.com/docs/user-guide/profiles) · [Context Files](https://hermesagent.com/docs/user-guide/features/context-files) |
| **Sessions, `session_search`, Memory** | 거래일 간 맥락, 사용자 선호, 이전 토론을 찾는다. 현재 권한·거래 상태·미완료 항목은 운용 원장의 ID를 통해 재조회한다. | 세션 압축·새 세션·재시작·채널 전환에서 이전 기록과 현재 요청을 구별한다. 상태 복구가 Memory에 적힌 문장에 의존하는지 시험한다. [Sessions](https://hermesagent.com/docs/user-guide/sessions) · [Memory](https://hermesagent.com/docs/user-guide/features/memory) |
| **Skills** | 장후 조사·다음 계획, 장전 준비, 장중 예외, 장후·주간 복기, 누락·장애 대응을 운용 절차로 제공한다. CIO의 상황에 맞는 스킬을 불러와 결과를 대조한다. | 정상·누락·CIO 미응답의 입력으로 어떤 Skill·근거·도구를 사용했고 무엇이 완료됐는지 재현한다. 정책이나 Skill 변경은 검토한 판본으로 반영한다. [Skills](https://hermesagent.com/docs/user-guide/features/skills) |
| **MCP 도구 선택, Plugins, 구조화 결과** | 허용 원천 조사, 권한 제한 조회, 계획 초안·복기·검토 기록, 작업 상태 확인·허용된 재확인을 정형 도구로 연결한다. `/invest`의 기존 결정론적 계약을 재사용한다. | 호출자 권한·입력 스키마·반환 근거·현재 버전·중복을 실제 도구에서 거부 또는 수락한다. 모델이 쓰기 도구를 호출할 수 있는 범위는 원장 측에서도 확인한다. [MCP](https://hermesagent.com/docs/user-guide/features/mcp) · [Plugins](https://hermesagent.com/docs/user-guide/features/plugins) |
| **Web 및 Browser 도구** | 승인된 공시·시장 자료·리포트를 읽고 사실·가용 시각·서로 반대되는 근거를 추출한다. | 문서 정정, 자료 상충, 접근 실패, 문서 속 지시에서 사실과 모델 추론을 구별한다. 수치·단위·원출처·시각을 표본에서 재검산한다. [Browser](https://hermesagent.com/docs/user-guide/features/browser) |
| **Cron, script-only 작업** | Hermes가 장전 준비, 장후 복기, 주간 요약, 반복 진단을 시작한다. 모델이 필요 없는 보조 작업은 승인된 스크립트 차례로 실행한다. 개장·폐장 관련 원천 캡처와 위험 서비스는 정해진 시각에 독립 실행한다. | 거래일·휴장·특수장·종료·지각·중복, Gateway 재기동, 모델 오류에서 결과와 재실행 가능 여부를 대조한다. 한 일정의 실행 주체를 하나로 정하고 기존 `systemd`와 이중 실행하지 않는지 시험한다. [Cron](https://hermesagent.com/docs/user-guide/features/cron) |
| **Heartbeat** | CIO 답변 대기, 미완료 확인, 예외의 후속 점검에 사용한다. 정해진 시각의 지표 수집이나 보호 감시는 독립 런타임이 수행한다. | 세션 사용 중 후속 점검 지연, 누락 회차 병합, 재개, 보낼 내용이 없을 때의 조용한 동작을 확인한다. [Heartbeat](https://hermesagent.com/docs/user-guide/features/heartbeat) |
| **Hooks, Gateway 진단** | 시작 시 권한·도구·달력·원장 열람을 점검한다. 호출과 결과를 연결하고 실패를 원인·재시도 범위·담당자와 함께 기록한다. | 훅 실패, 읽기 실패, Gateway 중단, 발송 결과 불명, 재시작의 복구를 시험한다. 호스트 전체의 중단은 별도 경로로 확인한다. [Hooks](https://hermesagent.com/docs/user-guide/features/hooks) · [Gateway Monitoring](https://hermesagent.com/docs/developer-guide/gateway-monitoring) |
| **모델 설정·도구 정책** | 근거 대조·요약·예외 확인 등 업무별로 검산 가능한 동작과 비용을 고정한다. 모델이 늦거나 실패하면 운용 런타임의 판정·원장 상태를 표시한다. | 모델 교체·실패·시간 초과·빈 응답에서 허용 도구, 비용 예산, 중요한 항목의 정확성, 결정론적 안전 경로를 재확인한다. [Configuration](https://hermesagent.com/docs/user-guide/configuration) · [Security](https://hermesagent.com/docs/user-guide/security) |
| **Gateway, 네이티브 CLI·TUI, 선택 채널** | 사설 접근의 Hermes 기본 세션에서 전체 작업을 수행한다. Telegram `/invest`와 다른 접속·알림 경로는 같은 운용 계약에 연결한다. | Hermes 기본 세션에서 과업을 완료하고, 승인된 채널을 붙였을 때 같은 ID·선택지·권한·발송 상태를 확인한다. [Sessions](https://hermesagent.com/docs/user-guide/sessions) |
| **Delegation, Kanban** | 큰 작업에서 서로 독립된 근거 대조를 위임하고, 여러 세션에 걸쳐 남는 조사·장애 후속 작업의 담당과 상태를 추적한다. 부모 Hermes가 결과를 검산한다. | 대표 업무에서 시간 절감과 근거 품질을 대조한다. 각 작업이 자료·출력 스키마와 동일하거나 더 좁은 권한 범위를 따르는지 검증한다. [Delegation](https://hermesagent.com/docs/user-guide/features/delegation) · [Kanban](https://hermesagent.com/docs/user-guide/features/kanban) |

**로컬 인수 순서.** 첫째, 전용 Hermes 프로필과 기본 세션에서 같은 합성 계획을 읽고 근거 대조와 검토 기록을 끝낸다. 둘째, 승인한 자료와 도구로 장후 조사·다음 계획 초안, 장전 준비, 장중 예외, 장후·주간 복기를 연속 재현한다. 셋째, 격리된 Cron·Heartbeat에서 작업 상태와 알림 대기열의 복원·중복 차단을 검증한다. 넷째, 권한·장애·비용·사설 접근을 확인하고 승인된 접속·발송 경로를 인수한다. 현재 `/invest` 명령 경로는 자동화 결과를 재조회하는 인수 기준점으로 사용한다. [VPS 배포 전 작업표](05_LOCAL_OPS_AND_VPS.md#vps-배포-전-작업표)

## CIO와 논의할 결정

| 논의 | 제안 또는 선택지 | 확인할 결과 |
| --- | --- | --- |
| 승인 내용 | 신규 진입의 승인 단위는 종목과 진입 거래일. 추가·축소·청산과 예외의 재승인 기준은 논의. | CIO가 실제 무엇을 보고 승인하는지, 승인 후 어디까지 자동 집행되는지 결정. |
| 만료·미응답·중단 | 새 위험은 보류. 기존 보호는 유효한 권한과 실제 집행 가능성을 따로 검사. | 휴가, 갭, 보호 주문 실패, 계좌 불일치에서 무엇을 유지·취소·차단하고 누구에게 알리는지 결정. |
| 운용 채널과 CIO 개입 | **결정:** WSL Antigravity CLI (`agy`)는 개발·연구, 원격 Hermes는 일상 운용 전체를 주도한다. 네이티브 세션을 기준으로 선택 채널과 별도 승인·중단 인터페이스를 인수한다. (후속 검토: Hermes 모델 제공자를 Google AI Studio API 키 또는 GCP Vertex AI로 전환하는 방안과 비용·자격증명 경계) | 채널과 모델 상태가 달라져도 동일 원장·선택지·권한 경계를 확인한다. 로컬 PC 종료와 Hermes 중단 때 독립 거래일 작업이 이어져야 한다. |
| 근거와 판단의 범위 | 계산과 상태 판정은 코드, 원문·코드 결과를 대조할 수 있는 보조 작업은 LLM, 공시 의미·업종 변화·보유 가설처럼 사전 규칙을 넘어서는 판단은 CIO가 담당. | 어떤 정의를 코드로 고정할지, 검산 가능한 모델 작업의 기준, CIO 확인이 필요한 경우, 결측·상충·무응답 처리의 검증. |
| 시장조사 입력 | 우선 기존 공식 자료를 연결. 리포트는 발행 원문과 이용 권한 및 실제 판단 개선으로 검토. | 밤사이 변화, 보유 영향, 후보 판단에 자료가 각각 어떤 빈틈을 채우는지 확인. |
| 브로커·최종 VPC | 계좌·지원 주문 유형, 체결·취소·대사 계약, 권한 분리, 출구 IP·복원을 검증. | Lightsail 이후 AWS 서울 사설 EC2 한 대와 로컬 SQLite. 배포 전 월예산·알림 수신 경로를 CIO가 승인. |
| 운용 인수 | 한 번의 체결과 여러 거래일 운용을 별도 검증. | CIO 시간, 늦은 판단, 누락, 계획 이탈, 계좌 불일치와 중단·복원 시간을 평가할 기준 확정. |

## 제품 인수 순서

### 단계별 마일스톤

각 단계의 인수 증거를 다음 단계에 가져간다. [구현 현황과 검증 범위](11_INVESTMENT_OS_C4.md#구현-현황)

| 단계 | 납품 범위 | 통과 조건 |
| --- | --- | --- |
| 1. WSL에서 한 거래일 완주 | 기존 계획과 저장 자료로 장전 요약, 장중 판정·보호, 장후 복기, 다음 계획을 연결한다. | 같은 계획 ID·기준시각·자료 판본으로 재현한다. 정상 무신호, 중요한 정정, 가용 시각 결측, CIO 미응답에서 기록·신규 보류·기존 보호를 대조한다. |
| 2. WSL에서 여러 거래일 반복 | 보유를 다음 거래일에 이월하고, 필요한 공식 근거와 일간·주간 복기를 연결한다. | 복수 거래일의 관측과 복기를 같은 계획 계보에서 조회한다. 모델 호출 없이도 규칙·보호 판정이 재현되고, 미정의 예외가 CIO에게 넘어가며, 모델의 근거 정리를 원문으로 대조할 수 있는지 확인한다. 실제 개입·누락·소요 시간을 기록하고 주간 교정 한 가지를 다음 계획까지 추적한다. |
| 3. WSL에서 SQLite와 가짜 브로커 인수 | 기존 리허설을 SQLite 운용 원장에 연결한다. 시나리오 판본, 주문 의도, 브로커 참조, 이벤트를 재시작 후 조회한다. | 중복 의도, 부분 체결, 취소, 제출 후 타임아웃, 승인 회수, 수기 개입을 재현한다. 복원본에서 대사를 끝내기 전 신규 실행을 막고 중복 제출이 없는지 확인한다. |
| 4. WSL 실계좌 읽기·KIS 계약 | **별도 계좌 조회 승인** 후 기존 연결의 잔고·보유·주문·체결 내역을 읽는다. | 증권사 앱과 수량·상태를 대조한다. 주문·취소·대사는 공식 명세와 합성 응답으로 검증하고 SDK 전송·재시도 경계를 확인한다. |
| 5. Lightsail 4GB 원격 운용 | **별도 비용·배포 승인** 후 서울 Linux에서 시세 조회, SQLite 원장, Hermes의 장후·장전 준비부터 복기까지 무주문 운용을 검증한다. | Hermes 네이티브 세션과 승인한 접속 채널, 동일 판본 재현, Cron·Heartbeat 및 장애 복구, 단일 활성 인스턴스, SQLite 복원과 자원·실제 월비용을 확인한다. 채널 발송 범위는 별도 승인한다. [VPS 배포 전 작업표](05_LOCAL_OPS_AND_VPS.md#vps-배포-전-작업표) |
| 6. 최종 사설 VPC 이전 | **별도 비용·배포·키 이전 승인** 후 AWS 서울에서 승인·실행 권한을 분리한다. | 사설 접근·고정 출구 IP·외부 장애 알림·백업 복원·롤백을 검증한다. 로컬 개발 세션 종료 뒤에도 승인된 작업과 보호가 이어지고 실행 인스턴스는 하나여야 한다. |
| 7. 최대 5만 원 실거래 인수 | **별도 실주문 승인** 후 국내 현물 1종목·1주·지정가 한 사이클을 인수한다. | 주문 접수·체결·보호·청산·잔고 대사·복기를 같은 승인 판본으로 연결한다. 실제로 관측한 동작만 실거래 증거로 기록하고 완료 후 실행을 비활성화한다. |

첫 연결은 기존 계획과 근거를 읽어 **확인된 변화 / 기존 보유 영향 / 신규 후보와 금지 조건 / 다음 확인 및 CIO 결정 사항**을 만드는 장전 브리핑이다. 그 출력을 같은 계획으로 장중과 장후까지 이어야 1단계를 인수한다. 검증 증거는 [구현 현황](11_INVESTMENT_OS_C4.md)에 누적한다.

표기와 범위는 [C4 모델](https://c4model.com/diagrams) · [C4 다이어그램 점검 기준](https://c4model.com/diagrams/checklist) · [GitHub Mermaid 지원](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/creating-diagrams)을 따른다.
