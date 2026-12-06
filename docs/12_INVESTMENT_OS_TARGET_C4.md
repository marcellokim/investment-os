# Investment OS · 목표 C4와 제품 인수 기준

**최종 목표는 VPC에서 스윙매매 전 사이클을 운영하는 Investment OS다.** 시장 조사, 보유 점검, 후보 선정, 시나리오 제안, CIO 승인, 장중 주문·체결·보호, 장후 대사·복기, 다음 거래일 계획까지 이어진다. 시스템은 수집·계산·조건 감시와 승인된 실행·대사·보고를 맡는다. LLM은 출처나 코드 결과로 쉽게 검산할 수 있는 정보만 정리한다. CIO는 Codex에서 근거를 확인하고, 규칙으로 정하지 않은 국면·후보·보유 가설·예외를 판단하며 새 위험을 승인한다. [운용 판단 배분](02_INVESTMENT_PLAYBOOK.md#43-운용-판단-배분-결정)

**원격 운영 기준 [결정].** AWS Lightsail 서울 Linux 4GB와 호스트 로컬 SQLite에서 무주문 원격 운용을 인수한다. 최종 AWS 서울 사설 VPC는 이후에 구축한다. 증권사 모의 단계는 제외한다. 로컬 가짜 브로커, 실계좌 읽기 검증, 오프라인 KIS 계약과 VPC 복구를 거쳐 소액 실거래를 별도 인수한다. [단계별 마일스톤](#단계별-마일스톤)

이 문서의 구성과 계약은 **목표 설계**다. 기능 뷰는 Codex에서 검증한 운용 계약을 설명한다. 아래 배포 뷰에는 로컬 개발·연구와 원격 Hermes 운용을 분리하는 배치 제안을 반영했다. [현재 구현과 검증 증거](11_INVESTMENT_OS_C4.md) · [투자 운영 정본](02_INVESTMENT_PLAYBOOK.md) · [개발과 운용 분리 제안](03_INFRASTRUCTURE_SPEC.md#60-개발과-운용-분리-제안)

**설명 순서** · [L1 참여자와 범위](#c4-레벨-1-시스템-컨텍스트) · [L2 실행 책임](#c4-레벨-2-컨테이너) · [기술 스택](#목표-기술-스택) · [L3 내부 책임](#c4-레벨-3-컴포넌트) · [L4 구현 계약](#c4-레벨-4-코드와-구현-계약)

**지원 뷰** · [시스템 랜드스케이프](#c4-지원-뷰-시스템-랜드스케이프) · [동적 · 전체 사이클](#c4-지원-뷰-동적) · [배포 · Lightsail과 최종 VPC](#c4-지원-뷰-배포)

**제품 논의** · [CIO 결정 사항](#cio와-논의할-결정) · [단계별 마일스톤](#단계별-마일스톤)

## C4 레벨 1 시스템 컨텍스트

Investment OS와 운영에 직접 관여하는 사람·외부 시스템을 보여준다. 시장정보 원천과 증권사 거래 시스템은 역할로 구분했다. 같은 사업자가 두 역할을 제공할 수 있다.

```mermaid
---
title: Investment OS 목표 L1 - 시스템 컨텍스트
---
flowchart TB
    cio["<b>CIO</b><br/>사람<br/>새 위험과 운용 정책을 승인하고 예외를 결정한다"]
    codex["<b>Codex</b><br/>외부 시스템<br/>CIO가 조사 및 운용 현황을 검토하는 인터페이스"]
    ios["<b>Investment OS</b><br/>시스템<br/>스윙 조사부터 주문과 사후 복기까지 이어서 운영한다"]
    sources["<b>시장·공시·리서치 원천</b><br/>외부 시스템<br/>거래일별 시장 자료와 근거 문서를 제공한다"]
    broker["<b>증권사 거래 시스템</b><br/>외부 시스템<br/>주문을 접수하고 체결·미체결·잔고를 제공한다"]
    cio -->|"운용 상태와 제안 검토"| codex
    cio -->|"시나리오 승인·중단"| ios
    codex -->|"근거 조회·시나리오 제안"| ios
    ios -->|"허용된 자료 취득"| sources
    ios -->|"승인 범위 집행·대사"| broker
    classDef actor fill:#123b64,stroke:#123b64,color:#fff
    class cio actor
    classDef external fill:#f0f1f4,stroke:#747b85,color:#232833
    class codex,sources,broker external
    classDef primary fill:#e6f0fb,stroke:#3d6590,color:#173652
    class ios primary
```

범례에서 사람은 CIO, 시스템은 Investment OS, 외부 시스템은 Codex·자료 원천·증권사다. 화살표는 요청 또는 결정의 주체에서 상대 시스템을 향한다. CIO가 Codex에서 검토한 제안은 실제 승인 경로에서 신원과 판본을 확인한 뒤 효력이 생긴다.

## C4 레벨 2 컨테이너

Investment OS가 소유할 애플리케이션과 데이터 저장소를 표시한다. 프로세스·데이터 계약은 목표 책임을 기준으로 잡았다. 장비, 네트워크 및 배치는 [배포 뷰](#c4-지원-뷰-배포)를 참조한다.

```mermaid
---
title: Investment OS 목표 L2 - 애플리케이션과 저장소
---
flowchart TB
    cio["<b>CIO</b><br/>사람<br/>승인·중단·예외 판단"]
    codex["<b>Codex CLI</b><br/>KIS AI Extensions<br/>근거 검토·전략 작성"]
    sources["<b>시장·공시·리서치 원천</b><br/>외부 시스템<br/>허용된 관측과 문서"]
    broker["<b>KIS 거래 시스템</b><br/>KIS Open API<br/>주문·체결·포지션"]
    subgraph ios["시스템 경계 · Investment OS"]
        ops["<b>운용 런타임</b><br/>MNF 운용 CLI<br/>Python · 시장 판정·복기"]
        ingest["<b>근거 수집기</b><br/>FastMCP · Python CLI<br/>KIS REST · KRX · OpenDART · ECB"]
        research["<b>연구·검증 CLI</b><br/>Qlib / pyqlib · PyYAML<br/>FDR · pykrx · KRX 원가격"]
        lean["<b>QuantConnect LEAN</b><br/>KIS Backtester · rootless Docker<br/>비용·체결 시뮬레이션"]
        approval["<b>CIO 승인 경로</b><br/>애플리케이션 · 독립 인증, 인터페이스 미정<br/>권한 확인, 승인·회수·중단 접수"]
        exec["<b>주문 실행·대사</b><br/>Python 서비스<br/>python-kis 예정"]
        journal[("<b>운용 원장</b><br/>저장소 · 불변 자료 판본 / 지속 저장 형식 미정<br/>증거, 시나리오, 주문 의도·상태, 복기")]
        approvals[("<b>권한 원장</b><br/>저장소 · 보호된 지속 저장 형식 미정<br/>승인 범위, 유효기간, 회수·중단 이력")]
    end
    cio -->|"현황·선택지 검토"| codex
    cio -->|"본인 확인 후 승인·회수"| approval
    codex -->|"조회·제안<br/>운용 도구"| ops
    codex -->|"전략 검증 요청<br/>CLI"| research
    ingest -->|"공식·허용 자료 읽기<br/>공급자 API·문서"| sources
    ingest -->|"관측과 자료 판본 기록"| journal
    research -->|"연구 원천 수집<br/>KRX · FDR 캐시 · pykrx"| sources
    research -->|"판본 읽기·비교 근거 기록"| journal
    research -->|"규칙·Qlib 점수로 백테스트"| lean
    ops -->|"증거 읽기·계획과 복기 기록"| journal
    ops -->|"시나리오 판본의 승인 상태 조회"| approvals
    ops -->|"판본을 지정해 주문 의도 전달<br/>계약 인터페이스 미정"| exec
    approval -->|"승인·중단 기록"| approvals
    exec -->|"유효성·회수·중단 조회"| approvals
    exec -->|"제출·취소·상태 조회<br/>python-kis → KIS Open API"| broker
    exec -->|"주문 이벤트·대사 결과 기록"| journal
    classDef actor fill:#123b64,stroke:#123b64,color:#fff
    class cio actor
    classDef external fill:#f0f1f4,stroke:#747b85,color:#232833
    class codex,sources,broker external
    classDef primary fill:#e6f0fb,stroke:#3d6590,color:#173652
    class ops,ingest,research,lean,approval,exec primary
    classDef store fill:#e8f3ef,stroke:#4b7569,color:#163c30
    class journal,approvals store
    style ios fill:none,stroke:#747b85,stroke-dasharray:5 4
```

범례에서 컨테이너는 애플리케이션, 저장소는 지속 기록이다. 화살표에 호출 또는 기록 책임을 표시했다.

| 경계 | 입력과 출력 | 책임 |
| --- | --- | --- |
| 근거 수집기 | 원문·시세·거래일별 자료 → 출처, 관측·가용·조회 시각, 판본, 결측 상태 | 기존 KIS·KRX·DART·ECB 조회를 재사용한다. 리포트는 원문 접근과 이용 권한을 확인한 경우 후보 근거로 쓴다. |
| 연구·검증 CLI / LEAN | 고정 자료와 전략 YAML → 후보 점수, 체결 재현, 위험·비용 비교 | Qlib으로 피처와 모델 점수를 만들고, QuantConnect LEAN에서 규칙·모델을 동일한 조건으로 대조한다. 승인된 새 규칙만 운용에 적용한다. |
| 운용 런타임 | 근거·포지션·고정 계획 → 비교, 조건 판정, 주문 의도, 복기 | 규칙으로 조건과 검토 가능 대안을 판정한다. Codex는 적격 대안의 차이를 보여주고 전체 목록과 제외 사유를 유지한다. CIO의 연구 판단 기록과 실행 권한은 구분한다. [현행 검토 계약](../research/scenarios/mnf-workflow.md#cio-검토와-답변) |
| CIO 승인 경로 | 시나리오 판본·위험 요약·유효기간 → 확인된 승인·회수·중단 | CIO 신원과 사용 권한을 검증하고 승인 이력을 보호한다. |
| 주문 실행·대사 | 주문 의도·시세·승인·계좌 상태 → 주문 및 대사 결과 | 브로커 주문 키는 격리된 실행 권한에서 관리한다. 제출 직전 승인과 위험을 재검증한다. |
| 운용 원장 | 거래일·시나리오 판본·근거·주문 의도 ID·브로커 참조 | 계획, 관측, 승인 참조, 실제 체결, 복기를 연결한다. 장후 및 주간 연구가 동일한 판본을 사용한다. |
| 권한 원장 | 확인된 승인·회수·중단과 효력 범위 | 권한의 정본이다. Codex는 제안을 남긴다. 승인·회수 쓰기 권한은 승인 경로에 둔다. |

연구·검증 CLI는 기존 `python -m research.scenarios`를 연구 작업에 재사용한다. 실행할 때만 별도 연구 프로세스로 기동하는 구성을 전제로 한다. Codex 진입점은 [제안] `operate/AGENTS.md`의 투자 운용 세션과 상위 저장소의 개발 세션으로 나눈다. 투자 운용 세션은 근거 조회, 제안, 허용된 기록 작업을 맡는다. 개발 세션은 코드·정책·배포 변경을 다룬다. 실제 접근 범위는 OS 및 실행 권한으로 검증한다.

### 목표 기술 스택

| 영역 | 기술과 배치 | 적용 상태·확인 사항 |
| --- | --- | --- |
| 투자 인터페이스 | **Codex CLI**, **KIS AI Extensions**, MCP Python SDK `FastMCP` / stdio | 기존 CLI와 MCP를 재사용한다. `kis-code`와 `kis-strategy`는 명세·초안 검토에, `kis-strategy-builder`·`kis-backtester`는 대화형 연구에 사용한다. [KIS AI Extensions](https://github.com/koreainvestment/kis-ai-extensions) |
| 시장·공시 입력 | **KIS Open API REST** 조회 전용 서비스, **KRX Open API**, **OpenDART**, **ECB** | 기존 조회를 활용해 시각·출처·결측이 명시된 판본을 만든다. 자동 갱신과 장전·장중 결측 대응은 인수 대상이다. [원천 목록과 인수](../research/investor-methods/mnf-input-sources.md#실데이터-인수) |
| 연구 데이터 | **FinanceDataReader(FDR) 공개 KRX 캐시**, **pykrx**, **KRX Open API** | FDR은 일봉·지수, pykrx는 종목별 외국인·기관 순매수, KRX 공식 API는 체결용 원가격·기준일별 종목군을 담당한다. 통합 판본과 가용 시점 검증이 남아 있다. [국내 자료 계약](../research/scenarios/README.md#판본과-한국-자료) |
| 연구 모델·백테스트 | **Microsoft Qlib (`pyqlib`)**, **QuantConnect LEAN**, KIS Backtester `kis_backtest`, **rootless Docker** | Qlib은 `.bin`·피처·모델 점수, LEAN은 체결·비용·위험 비교를 맡는다. 기존 합성 검증의 기준 모델은 Ridge다. [Qlib](https://github.com/microsoft/qlib) · [QuantConnect LEAN](https://github.com/QuantConnect/Lean) · [연구 인수](../research/scenarios/README.md#합성-인수) |
| 스윙 운용 | **Python**, 기존 **MNF 운용 CLI**, **PyYAML**, **systemd** | 계획·장전·장중·장후 판정 계약을 재사용한다. 승인된 예약과 재시작 절차는 후속 VPC 검증 대상으로 둔다. [MNF 명령 계약](../research/scenarios/mnf-workflow.md#codex-실행-계약) |
| 독립 주문 실행기 | **Python**, **KIS Open API REST**, SDK 후보 **`python-kis` (모듈 `pykis`)** | Codex의 연구 도구와 별도 프로세스에서 운용한다. SDK는 현재 공식 계약, 오프라인 응답, 전송 후 대사와 재시도 경계를 통과한 버전만 채택한다. [SDK 검증](10_KIS_CAPABILITY_MATRIX.md) |
| 저장·승인 | **SQLite** 단일 호스트 운용 원장. **Markdown/Git**, **YAML·JSON/CSV**, **Qlib `.bin`** 재사용 | 주문 의도·상태·대사 이벤트를 SQLite에 저장하고 근거 판본을 참조한다. 승인은 보호된 경로를 거치며 정본의 쓰기 권한을 분리한다. 여러 VPC 호스트가 DB에 직접 접근하면 PostgreSQL을 검토한다. [인프라 기술 기준](03_INFRASTRUCTURE_SPEC.md#35-현재-채택-기술) · [SQLite 적용 기준](https://sqlite.org/whentouse.html) |
| 배포 | **WSL2 → Lightsail 서울 4GB → AWS 서울 사설 VPC**, **systemd**, 연구용 **rootless Docker**, **Git/GitHub** | Lightsail에서 무주문 원격 운용을 확인한다. 사설 EC2의 독립 실행기와 CIO 승인 권한을 Codex·연구에서 분리한다. [배포 뷰](#c4-지원-뷰-배포) |

## C4 레벨 3 컴포넌트

각 그림은 컨테이너 하나의 내부를 확대한다. 범례에서 컴포넌트는 내부 코드 책임, 애플리케이션·저장소는 직접 연결된 이웃이다. 화살표는 호출 또는 기록의 방향이다.

### 운용 런타임

```mermaid
---
title: Investment OS 목표 L3 - 운용 런타임
---
flowchart TB
    codex["<b>Codex</b><br/>외부 시스템<br/>근거 추출·규칙 결과 조회·CIO 검토"]
    exec["<b>주문 실행·대사 서비스</b><br/>애플리케이션 · Python<br/>주문 경계"]
    journal[("<b>운용 원장</b><br/>저장소 · 지속 저장소<br/>관측·계획·대사 결과")]
    subgraph ops["애플리케이션 경계 · 운용 런타임"]
        cycle["<b>거래일 진행</b><br/>컴포넌트 · Python / 거래일 시계<br/>장전·장중·장후에 해당 작업을 기동한다"]
        evaluate["<b>MNF 조건 평가</b><br/>컴포넌트 · Python / 기존 판정<br/>시장 허가·후보·보유 보호를 평가한다"]
        plan["<b>시나리오 관리</b><br/>컴포넌트 · Python / 기존 계획 계약<br/>초안·판본·만료·활성 상태와 근거를 연결한다"]
        review["<b>복기와 다음 계획</b><br/>컴포넌트 · Python / 기존 복기 계약<br/>당시 판단과 실제를 대조하고 주간 교정으로 이월한다"]
    end
    codex -->|"근거 조회·계획 제안"| plan
    cycle -->|"거래일과 유효기간 확인"| plan
    cycle -->|"확정 관측 또는 장중 관측 평가"| evaluate
    cycle -->|"장후·주간 작업 기동"| review
    evaluate -->|"관측을 읽고 규칙 판정 기록"| journal
    plan -->|"계획 판본·승인 참조 기록"| journal
    evaluate -->|"고정된 판본의 주문 의도 전달"| exec
    review -->|"결정·체결·잔고 비교 및 이월 저장"| journal
    classDef external fill:#f0f1f4,stroke:#747b85,color:#232833
    class codex external
    classDef primary fill:#e6f0fb,stroke:#3d6590,color:#173652
    class exec,cycle,evaluate,plan,review primary
    classDef store fill:#e8f3ef,stroke:#4b7569,color:#163c30
    class journal store
    style ops fill:none,stroke:#747b85,stroke-dasharray:5 4
```

거래일 진행이 밤사이 자료, 개장 전 기준시각, 장중 관측, 장후 대사 결과를 구분한다. 확정봉·잠정 값·미확인 입력을 함께 계산해야 할 경우 판정별로 허용 범위를 적용한다. MNF 운용의 신규 진입 시나리오는 한 번에 하나다. 기존 보유 보호와 신규 진입은 별도 조건으로 평가한다. 규칙의 출처와 적용 예외는 [MNF 운영 절차](../research/investor-methods/mnf-office-worker-operating-manual.md) · [시장 기본 규칙](../research/investor-methods/mnf-market-rules.md) · [시나리오 판단 규칙](../research/investor-methods/mnf-scenario-judgment-rules.md) · [Codex 판단 지침](../research/investor-methods/mnf-ai-market-judgment.md)을 따른다.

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
        order["<b>주문 수명주기</b><br/>Python · python-kis 예정<br/>의도 ID·중복 제출·정정·취소"]
        reconcile["<b>체결·잔고 대사</b><br/>Python · KIS Open API 조회<br/>부분 체결·미체결·잔고·재시작"]
    end
    ops -->|"주문 의도와 시나리오 판본 전달"| gate
    gate -->|"승인·회수·중단 조회"| approvals
    gate -->|"허용된 의도 전달"| order
    order -->|"제출 상태와 브로커 참조 저장"| journal
    order -->|"주문·정정·취소<br/>python-kis / REST"| broker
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
| 시나리오와 승인 | 시나리오 ID·콘텐츠 해시·규칙 버전, 승인자·효력·회수, 종목·진입 거래일·허용 행위, 최대 위험, 진입·추가·축소·청산 조건, 만료와 보호 조건. 제출 의도와 승인 판본이 일치해야 한다. |
| 주문 의도 | 계좌 식별 참조, 의도 ID, 시나리오 해시, 대상, 매수·매도, 가격·수량 제약, 시간, 근거. 제출 전에 의도를 지속 저장한다. 실제 주문 ID와 체결 기록은 추가 연결한다. |
| 주문 상태 | 접수 대기, 결과 불명, 접수 확인, 부분 체결, 체결 완료, 취소 확인, 거절을 구분한다. 중복 이벤트와 순서가 뒤바뀐 이벤트의 처리를 시험한다. 결과 불명은 증권사 조회 후 확정한다. |
| 포지션·보호 | 목표 포지션, 확인된 체결, 실제 보유, 활성 보호를 각각 추적한다. 부분 체결과 장외 수기 개입 후 확인된 수량으로 다시 대사한다. |
| 재시작 | 미종결 의도, 증권사 미체결·체결·잔고, 승인·중단을 다시 읽는다. 불일치가 해소되기 전까지 신규 위험은 차단한다. |

## C4 지원 뷰 시스템 랜드스케이프

범위는 **CIO의 목표 투자 운영 전체**다. 시장 조사와 운용, 프로젝트 문서·코드 관리, 증권사를 통한 수동 대응이 어떤 시스템에서 이루어지는지 한눈에 보여준다. 코드를 배포하는 권한과 스윙 시나리오를 승인하는 권한은 각각 관리한다. [C4 시스템 랜드스케이프](https://c4model.com/diagrams/system-landscape)

```mermaid
---
title: Investment OS 목표 지원 뷰 - CIO 투자 운영의 시스템 랜드스케이프
---
flowchart TB
    CIO["CIO · 사람"]
    CODEX["<b>Codex</b><br/>근거 검토·제안"]
    IOS["<b>Investment OS</b><br/>스윙매매 전체 운용"]
    GITHUB["<b>GitHub</b><br/>비공개 코드·문서"]
    MARKET["<b>시장·공시 원천</b><br/>거래소·공시·시세"]
    RESEARCH["<b>리서치 발행처</b><br/>허용된 리포트 원문"]
    MANUAL["<b>증권사 앱</b><br/>수동 주문·취소·조회"]
    BROKER["<b>증권사 거래 시스템</b><br/>주문·체결·계좌"]
    CIO -->|"운용 질의·선택지 검토"| CODEX
    CIO -->|"운용 판본 승인·긴급 중단"| IOS
    CIO -->|"설계와 변경 이력 검토"| GITHUB
    CIO -->|"장애 시 잔고·미체결 확인 및 수동 대응"| MANUAL
    CODEX -->|"근거 조회·시나리오 제안"| IOS
    IOS -->|"코드·정책 판본 관리"| GITHUB
    IOS -->|"시장 자료·공시 취득"| MARKET
    IOS -->|"권한 확인 후 원문 확인"| RESEARCH
    IOS -->|"승인된 주문 집행·대사"| BROKER
    MANUAL -->|"사용자 직접 조회·주문·취소"| BROKER
    classDef actor fill:#123b64,stroke:#123b64,color:#fff
    classDef system fill:#f0f1f4,stroke:#747b85,color:#232833
    class CIO actor
    class CODEX,IOS,GITHUB,MARKET,RESEARCH,MANUAL,BROKER system
```

범례에서 남색은 사람, 회색은 소프트웨어 시스템 또는 같은 역할을 하는 외부 원천 묶음이다. 화살표는 사용·조회·실행 또는 판본 관리 방향이다. GitHub는 코드와 정책 판본을 관리한다. 운용 승인과 주문 이벤트는 Investment OS의 권한·운용 원장에 남는다. 증권사 앱은 CIO가 직접 사용하는 별도 대응 경로다. 사용한 조치는 실행기의 재대사에서 확인한다. [보안 및 장애 대응](03_INFRASTRUCTURE_SPEC.md#75-보안-및-장애-대응)

## C4 지원 뷰 동적

동적 뷰는 한 포지션의 여러 거래일을 포함한 운용 시나리오다. 참가자는 L1/L2와 같은 역할이다. 번호는 상호작용 순서, 실선은 호출·전달, 점선은 응답이다. [C4 동적 다이어그램](https://c4model.com/diagrams/dynamic)

```mermaid
sequenceDiagram
    title Investment OS 목표 동적 뷰 - 조사부터 다음 시나리오까지
    autonumber
    actor CIO
    participant C as Codex
    participant R as 근거 수집기
    participant O as 운용 런타임
    participant J as 운용 원장
    participant A as CIO 승인 경로
    participant P as 권한 원장
    participant E as 주문 실행·대사 서비스
    participant B as 증권사 거래 시스템
    R->>J: 전일·밤사이 자료 판본 기록
    C->>O: 시장·업종·보유·후보 및 기존 가설 조회
    O->>J: 기준시각에 가용한 근거·계획 조회
    C->>CIO: 확인된 변화·반증·결측·대응 선택지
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
        O->>O: 당시 계획과 실제 행동의 장후 복기
    end
    C->>O: 결과·예외·다음 계획 및 주간 교정 후보 조회
    O-->>C: 복기 후 다음 거래일에 이어질 근거
    C->>CIO: 변경 또는 예외 결정이 필요한 사안 제시
```

그림의 승인 확인은 승인 경로가 관리하는 권한 원장을 뜻한다. 기존 승인 기준에 따라 CIO는 **종목·진입 거래일·행위·위험 한도가 명시된 시나리오 판본**을 검토한다. 승인된 기존 보호는 다음 거래일에도 효력 범위 안에서 이어진다. 승인 범위 밖 선택, 중대한 불일치, 보호 조건 변경은 CIO에게 올린다.

**설명 예시.** 개장 전 정정 공시가 신규 후보의 가설을 훼손하면 해당 후보의 신규 진입을 보류하고 보유 중인 다른 종목의 사전 보호를 따로 확인한다. 다른 날 승인된 시나리오가 부분 체결되면 실행기가 실제 체결 수량과 보호 상태를 대조한다. 장후에 정정 공시, 승인 여부, 주문·체결 결과와 다음 계획을 각각 원래 판본에 연결한다.

## C4 지원 뷰 배포

### 1차 원격 운영 · Lightsail 서울 [제안]

WSL에서 Codex로 개발·연구하고 Git에서 검증한 운용 코드만 Lightsail에 배포한다. Lightsail에서 자료 조회, `systemd` 거래일 작업, SQLite 복원, Hermes 개인 DM 조회·전달을 검증한다. 판정·기록은 운용 코드가 맡고 Hermes는 결과와 예외를 전달한다. [SQLite 백업 API](https://sqlite.org/backup.html) · [Hermes Telegram 문서](https://hermes-agent.nousresearch.com/docs/user-guide/messaging/telegram)

```mermaid
---
title: Investment OS 1차 원격 배포 - AWS Lightsail 서울 4GB
---
flowchart TB
    CIO["CIO · 사용자 단말"]
    BOT["외부 시스템 · Telegram 개인 DM"]
    subgraph WSL["배포 노드 · 로컬 WSL 개발·연구"]
        DEV["인스턴스 · Codex CLI / 연구 CLI / Qlib / Lean"]
    end
    DATA["외부 시스템 · 허용된 시세·공시 원천"]
    subgraph LIGHTSAIL["배포 노드 · Lightsail 서울 단일 Linux 인스턴스"]
        CLIENT["인스턴스 · Hermes Gateway"]
        INGEST["인스턴스 · FastMCP / 원천 입력 CLI"]
        RUN["인스턴스 · MNF 운용 CLI / systemd"]
        STATE[("로컬 디스크 · SQLite 운용 원장")]
        EVIDENCE[("로컬 디스크 · 운용에 쓰는 근거 판본")]
    end
    CIO -->|"연구·개발"| DEV
    CIO <-->|"개인 DM에서 브리핑·예외 확인"| BOT
    CLIENT <-->|"승인된 조회·전달"| BOT
    DEV -->|"검증한 커밋 배포"| RUN
    CLIENT -->|"권한을 제한한 계획·거래일 조회"| RUN
    RUN -->|"승인된 거래일 자료 조회"| INGEST
    INGEST -->|"조회 전용 경로"| DATA
    INGEST -->|"시점·출처·해시 기록"| EVIDENCE
    RUN -->|"근거 판본 참조"| EVIDENCE
    RUN -->|"운용 상태 기록·재시작 복구"| STATE
```

그림은 1차 무주문 원격 운용 범위다. 원통은 같은 호스트의 로컬 저장, 화살표는 접속·조회·기록 방향이다. 실계좌 읽기 검증은 WSL에서 별도 승인 후 수행한다.

### 최종 실운영 · 사설 VPC [제안]

Lightsail 무주문 운용을 인수한 뒤 AWS 서울 사설 VPC로 이전한다. 사설 EC2 한 대에 Hermes와 거래일 작업을 두고, 별도 인수 후 독립 실행기와 CIO 승인 경로를 분리 배치한다. Session Manager와 고정 출구 IP, 권한 분리, 비용·복원 검증은 실운용의 전제다. [C4 배포 다이어그램](https://c4model.com/diagrams/deployment)

```mermaid
---
title: Investment OS 목표 배포 뷰 - 실운영 VPC
---
flowchart TB
    CIO["CIO · 사용자 단말"]
    MODEL["외부 시스템 · Codex 모델 서비스"]
    BOT["외부 시스템 · Telegram 개인 DM"]
    DATA["외부 시스템 · 시장·공시·리서치 원천"]
    BROKER["외부 시스템 · 증권사"]
    subgraph WSL["배포 노드 · CIO의 WSL"]
        CLIENT["인스턴스 · Codex CLI 개발·연구 세션"]
        subgraph DOCKER["배포 노드 · rootless Docker"]
            LEAN["인스턴스 · QuantConnect Lean"]
        end
        STUDY["인스턴스 · 연구 CLI / Qlib"]
    end
    ACCESS["외부 시스템 · AWS Session Manager"]
    subgraph VPC["AWS 서울 VPC · 사설 서브넷"]
      subgraph HOST["배포 노드 · 사설 EC2 한 대"]
        subgraph OPS["권한 영역 · 무주문 운용"]
            HERMES["인스턴스 · Hermes Gateway"]
            INGEST["인스턴스 · FastMCP / Python 근거 수집기"]
            RUN["인스턴스 · Python MNF 운용 / systemd"]
        end
        subgraph TRUST["권한 영역 · 승인·주문"]
            APPROVAL["인스턴스 · CIO 승인 경로"]
            EXEC["인스턴스 · Python / KIS REST"]
        end
        J[("저장소 인스턴스 · 로컬 SQLite 운용 원장")]
        A[("저장소 인스턴스 · 권한 원장")]
      end
    end
    CIO -->|연구·초안 작성| CLIENT
    CIO <-->|브리핑·예외·조회| BOT
    HERMES <-->|승인된 개인 DM 조회·전달| BOT
    CIO -->|별도 인증 및 권한| ACCESS
    ACCESS -->|승인·긴급 중단| APPROVAL
    CLIENT -->|허용된 근거와 질의| MODEL
    CLIENT -->|검증한 커밋·허용된 계획 판본| RUN
    CLIENT -->|연구 요청| STUDY
    STUDY -->|허용된 연구 자료 조회| DATA
    STUDY -->|규칙·점수 검증| LEAN
    STUDY -->|고정 판본·비교 결과| CLIENT
    INGEST -->|승인된 외부 조회| DATA
    INGEST -->|시장·공시·리서치 판본 기록| J
    HERMES -->|권한을 제한한 읽기| RUN
    RUN -->|판본을 지정한 의도| EXEC
    RUN -->|근거 읽기·계획·복기 기록| J
    RUN -->|승인 상태 조회| A
    EXEC -->|고정 출구 IP·제한된 브로커 연결| BROKER
    EXEC -->|주문과 대사 기록| J
    EXEC -->|승인 효력 확인| A
    APPROVAL -->|승인 및 중단 기록| A
```

큰 경계는 VPC 또는 WSL, 원통은 로컬 저장소, 화살표는 허용하려는 연결이다. Codex 개발·연구는 WSL에, 거래일 작업과 Hermes 운영 창구는 원격에 둔다. 외부 전달 자료는 승인한 항목과 개인 DM으로 제한한다. 브로커 키와 CIO 승인 쓰기는 격리한다. 복원 후 실행 권한을 가진 활성 인스턴스 하나를 확인한다. [개발과 운용 분리 제안](03_INFRASTRUCTURE_SPEC.md#60-개발과-운용-분리-제안)

## CIO와 논의할 결정

| 논의 | 제안 또는 선택지 | 확인할 결과 |
| --- | --- | --- |
| 승인 내용 | 신규 진입의 승인 단위는 종목과 진입 거래일. 추가·축소·청산과 예외의 재승인 기준은 논의. | CIO가 실제 무엇을 보고 승인하는지, 승인 후 어디까지 자동 집행되는지 결정. |
| 만료·미응답·중단 | 새 위험은 보류. 기존 보호는 유효한 권한과 실제 집행 가능성을 따로 검사. | 휴가, 갭, 보호 주문 실패, 계좌 불일치에서 무엇을 유지·취소·차단하고 누구에게 알리는지 결정. |
| 운용 채널과 CIO 개입 | 로컬 Codex로 개발·연구하고 원격 Hermes로 브리핑·조회·예외를 확인하는 배치 제안. 승인과 긴급 중단은 권한 경계를 통과. | 같은 계획에 대한 양쪽 결과와 사용 시간을 대조. Hermes 중단과 로컬 PC 종료에서도 거래일 작업 상태를 확인. |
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
| 5. Lightsail 4GB 원격 운용 | **별도 비용·배포 승인** 후 서울 Linux에서 조회·MNF·SQLite 무주문 운용을 검증한다. Hermes는 개인 DM 조회·전달 후보로 검증한다. | 인증된 접근, 동일 판본 재현, 단일 활성 인스턴스, SQLite 백업·복원, 자원·실제 월비용을 확인한다. DM 발송 범위는 별도 승인한다. |
| 6. 최종 사설 VPC 이전 | **별도 비용·배포·키 이전 승인** 후 AWS 서울에서 승인·실행 권한을 분리한다. | 사설 접근·고정 출구 IP·외부 장애 알림·백업 복원·롤백을 검증한다. Codex 세션 종료 뒤에도 승인된 작업과 보호가 이어지고 실행 인스턴스는 하나여야 한다. |
| 7. 최대 5만 원 실거래 인수 | **별도 실주문 승인** 후 국내 현물 1종목·1주·지정가 한 사이클을 인수한다. | 주문 접수·체결·보호·청산·잔고 대사·복기를 같은 승인 판본으로 연결한다. 실제로 관측한 동작만 실거래 증거로 기록하고 완료 후 실행을 비활성화한다. |

첫 연결은 기존 계획과 근거를 읽어 **확인된 변화 / 기존 보유 영향 / 신규 후보와 금지 조건 / 다음 확인 및 CIO 결정 사항**을 만드는 장전 브리핑이다. 그 출력을 같은 계획으로 장중과 장후까지 이어야 1단계를 인수한다. 검증 증거는 [구현 현황](11_INVESTMENT_OS_C4.md)에 누적한다.

표기와 범위는 [C4 모델](https://c4model.com/diagrams) · [C4 다이어그램 점검 기준](https://c4model.com/diagrams/checklist) · [GitHub Mermaid 지원](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/creating-diagrams)을 따른다.
