# Investment OS · 구현 현황과 현재 C4

현재 구현, 실행 구조, 검증 증거를 기록한다. 기본 브랜치는 `main`이다. 제품의 [목표 C4와 인수 기준](12_INVESTMENT_OS_TARGET_C4.md), 투자·권한의 [투자 운영 정본](02_INVESTMENT_PLAYBOOK.md)과 [인프라 정본](03_INFRASTRUCTURE_SPEC.md)을 함께 참조한다.

## 구현 현황

**현재 단계는 운용 기능의 구현과 개별 확인이다.** 국내 주식 데이터 조회, 후보 초안, 거래일 계획 고정, 보유 보호 판정과 복기는 실행할 수 있다. Codex가 자료를 판단으로 바꾸고 그 판단을 다음 거래일까지 추적하는 경로의 인수 증거는 아직 없다.

| 항목 | 현재 확인 범위 |
| --- | --- |
| 시장·공시 자료 | **실조회**. KIS 일봉·시장·업종·거래일, KRX 과거 시장 폭, DART 원문·정정과 ECB 환율의 개별 표본. 2026-12-03 확인에서 KIS 조회 소켓은 `active`. [입력 인수](../research/investor-methods/mnf-input-sources.md#실데이터-인수) |
| 시장·업종·후보 | **부분 실자료 검증**. 저장 일봉에서 후보 압축과 시나리오 초안 근거를 만들었다. 시장 허가 등 전제는 별도 입력 또는 판단이다. [기능 인수](10_KIS_CAPABILITY_MATRIX.md#로컬-운영-인수) |
| 계획·버전·권한 | **구현·합성 검증**. 가설·보호·위험 조건·만료를 고정하고 기존 시나리오 ID·버전과 거래일을 연결한다. [운용 CLI](../research/scenarios/mnf-workflow.md#codex-실행-계약) |
| 장중·장후·주간 | **구현·합성 검증**. 무응답·허가 하향·가격 종류·만료, 기존 보유의 보호, 결과 가림 복기, 다음 거래일과 주간 교정 이월. 기존 실자료 사례에는 관찰과 미진입 복기 기록이 있다. [운용 회귀](../tests/test_mnf_operations.py) · [기존 미진입 사례](../research/2025-03-27-mnf-krx/review-2026-12-03.md) |
| MNF를 읽는 Codex | **문서화·부분 규칙 구현**. 시장 기본 87개, 시나리오 규칙 192개, 판단 지침 61개가 문서에 있다. 조건 평가 코드와 문서의 판단 항목은 적용 범위가 다르다. [시장 기본 규칙](../research/investor-methods/mnf-market-rules.md) · [판단 지침](../research/investor-methods/mnf-ai-market-judgment.md) |
| 연구·검증 | **합성 인수와 국내 자료 일부 대조**. Lean 비교, Qlib 파생, 가짜 브로커 재시작·대사, 국내 4종목·2지수의 자료 변환 검증. [연구 인수](../research/scenarios/README.md#2026-12-03-kst-인수-기록) |
| 장전 브리핑 제품 경로 | **미연결**. Codex가 기존 도구와 CLI를 수동으로 조합할 수 있고, CLI는 구조화된 장전 입력을 받는다. 원천 자료와 계획을 묶어 브리핑을 만드는 단일 경로의 인수 증거는 없다. [운용 입력 계약](../research/scenarios/mnf-workflow.md#codex-실행-계약) |
| 운용 전용 시작점 | **설계 후보**. Codex는 현재 저장소 세션이 인터페이스다. 전용 `operate/` 세션과 별도 쓰기 경계는 미적용이다. |

2026-12-03 KST 워크트리 재검증에서 기본 회귀 148개 중 147개가 통과했다. 기본 환경에서 건너뛴 Qlib 1개는 전용 환경의 시나리오 시험 9개에 포함해 통과했다. 로컬 회귀와 서비스 상태를 대조했다. 실제 하루 전체를 잇는 운용과 업무 일정 속 반복 사용의 개입·누락·소요 시간은 미검증이다.

## C4 레벨 1 · 시스템 컨텍스트

운영자의 판단과 외부 자료가 Investment OS에 어떻게 들어오는지 보여준다. DART와 ECB의 개별 확인은 입력 증거이며 자동 갱신 경로를 의미하지 않는다.

```mermaid
C4Context
    title Investment OS - 시스템 컨텍스트
    Person(cio, "CIO · 사용자", "가설·예외·위험을 검토하고 연구 방향을 정한다")
    System(ios, "Investment OS", "Codex로 투자 자료·사전 계획·관측·복기를 이어간다")
    System_Ext(kis, "한국투자증권 KIS", "시세·지수·업종·거래일")
    System_Ext(krx, "한국거래소 KRX", "과거 시장 폭과 거래 통계")
    System_Ext(dart, "금융감독원 DART", "원문 공시와 정정")
    System_Ext(reference, "ECB 및 리서치 발행사", "환율 관측과 공개 리포트")
    Rel(cio, ios, "질문·검토·근거 보완")
    Rel(ios, kis, "시장 자료 읽기")
    Rel(ios, krx, "과거 표본 대조")
    Rel(ios, dart, "공시·정정 확인")
    Rel(ios, reference, "환율·리포트 개별 확인")
    UpdateLayoutConfig($c4ShapeInRow="4", $c4BoundaryInRow="1")
```

## C4 레벨 2 · 현재 실행 구조

Codex는 일반 저장소 세션이다. 같은 WSL에 있는 Python CLI와 MCP는 서로 다른 호출 경로를 가진다. KIS 시장 조회는 로컬 서비스가 담당한다. Lean은 별도 연구 실행 경로에 있다. `로컬 기록`은 Git의 근거 문서와 로컬 런타임 산출물을 함께 표시한 것으로, 저장 위치·가용 판본은 각 계약을 따른다.

```mermaid
C4Container
    title Investment OS - 현재 컨테이너
    Person(cio, "CIO · 사용자", "Codex로 연구·운용")
    System_Ext(sources, "KRX · DART · ECB", "공식 자료와 공시")
    System_Ext(kis, "KIS 시세 API", "공개 시장 자료")
    Container_Boundary(ios, "Investment OS · 로컬 WSL") {
        Container(codex, "Codex 저장소 세션", "Codex CLI", "근거 해석·사용자 상호작용")
        Container(tools, "조회·연구 도구", "Python MCP / 입력 CLI", "조회 중계·후보 압축·연구 실행 호출")
        Container(market, "KIS 시장 조회 서비스", "systemd / Unix socket", "조회 자격증명과 KIS REST 호출")
        Container(operations, "시나리오·MNF 운용 CLI", "Python", "계획 고정·조건 판정·복기")
        ContainerDb(records, "로컬 기록", "Markdown / Git / JSON", "규칙·자료·계획·관측·검증 결과")
        Container(research, "연구 실행 환경", "Lean / Qlib", "저장 판본의 전략 비교와 파생")
    }
    Rel(cio, codex, "질문·검토")
    Rel(codex, tools, "자료·후보 조회")
    Rel(codex, operations, "계획·복기 호출")
    Rel(tools, market, "시세 읽기")
    Rel(market, kis, "시세·지수·휴장 조회", "REST")
    Rel(tools, sources, "공식 자료를 개별 확인", "입력 CLI")
    Rel(tools, records, "판본·초안 저장")
    Rel(operations, records, "계획·관측 기록")
    Rel(tools, research, "연구 요청")
    Rel(research, records, "연구 결과")
    UpdateRelStyle(codex, tools, $offsetY="-12")
    UpdateRelStyle(tools, market, $offsetY="-12")
    UpdateRelStyle(operations, records, $offsetY="-12")
    UpdateRelStyle(research, records, $offsetY="-12")
    UpdateRelStyle(tools, research, $offsetX="35", $offsetY="-14")
    UpdateLayoutConfig($c4ShapeInRow="3", $c4BoundaryInRow="1")
```

실제 경로는 [시장 조회 MCP](../ops/kis_market_mcp.py), [시장 조회 서비스](../ops/kis_market_service.py), [MNF 후보 MCP](../ops/mnf_mcp.py), [공식 원천 입력 CLI](../ops/mnf_inputs.py), [시나리오 CLI](../research/scenarios/__main__.py)와 [MNF 로컬 판정](../research/mnf_operations.py)에 있다.

[C4 모델](https://c4model.com/diagrams) · [Mermaid C4 구문](https://mermaid.js.org/syntax/c4.html)
