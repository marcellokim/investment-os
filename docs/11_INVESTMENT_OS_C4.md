# Investment OS · C4와 구현 현황

워크트리 기준 `work/kis-mnf-mcp`. 범위는 Codex를 인터페이스로 사용하는 무주문 투자 연구·운용이다. 실조회 완료, 코드의 합성 검증, 실제 업무 흐름 검증을 구분한다. 투자·권한 정본은 [02 투자 운영](02_INVESTMENT_PLAYBOOK.md)과 [03 인프라](03_INFRASTRUCTURE_SPEC.md)다.

## 목표 제품 · 조사가 다음 판단으로 이어지는 Investment OS

사용자가 시장이나 기존 계획에 대해 물으면 Codex가 허용된 자료를 찾고 사실·시점·결측을 확인한다. 같은 기준으로 계산할 항목은 코드가 처리한다. Codex는 공시와 리포트의 의미, 시장·업종의 맥락, 기존 가설을 깨는 근거를 해석해 선택지를 좁힌다. 사용자가 결정하면 근거와 시나리오 판본을 남긴다. 나중에 관측과 실제 행동을 당시의 계획과 비교해 다음 판단에 연결한다. 반복해서 나타난 교정은 연구와 검증을 거쳐 CIO가 채택한다.

### C4 레벨 2 · 목표 구조

`operate/`와 개발 진입점은 Codex를 여는 두 위치다. 다이어그램은 각 역할과 기록의 연결을 나타낸다. 배포할 서비스 목록은 별도로 결정한다. 기록과 계산은 기존 도구 계약을 재사용하고 다른 인터페이스도 같은 기록을 읽을 수 있게 한다.

```mermaid
C4Container
    title Investment OS - 목표 컨테이너
    Person(cio, "CIO · 사용자", "질문·검토·위험 및 전략 결정")
    System_Ext(sources, "허용된 외부 자료", "시장·공시·발행사 원문")
    Container_Boundary(ios, "Investment OS · 무주문 연구와 운용") {
        Container(codex, "운용 Codex", "Codex CLI", "조사·근거 대조·반증·제안")
        Container(evidence, "자료 조회와 계산", "기존 CLI / MCP", "출처·가용 시각·규칙 판정")
        Container(operations, "시나리오 운용", "기존 MNF CLI", "고정·관측·보호·복기·이월")
        Container(research, "검증과 개발", "저장소 루트 / 연구 도구", "반례·재현·규칙 변경 검토")
        ContainerDb(records, "공유 기록", "Markdown / Git / JSON", "근거·계획 버전·결정·관측·복기")
    }
    Rel(cio, codex, "질문·선택지 검토")
    Rel(cio, research, "규칙 변경을 검토")
    Rel(codex, evidence, "사실과 계산 요청")
    Rel(evidence, sources, "허용 자료 조회")
    Rel(codex, operations, "기존 계획 조회·결정 기록")
    Rel(evidence, records, "출처와 판본 보존")
    Rel(operations, records, "관측·복기와 다음 계획 연결")
    Rel(research, records, "반례 검증·채택 기록")
    UpdateRelStyle(cio, research, $offsetX="-15", $offsetY="-20")
    UpdateRelStyle(codex, evidence, $offsetY="-14")
    UpdateRelStyle(codex, operations, $offsetY="22")
    UpdateLayoutConfig($c4ShapeInRow="3", $c4BoundaryInRow="1")
```

### C4 동적 뷰 · 판단이 이어지는 전체 흐름

```mermaid
flowchart TD
    Q["시장·업종·보유·후보를 조사"] --> F["사실·가용 시각 확인 / 계산·규칙 판정"]
    F --> J["Codex 판단 / 기존 가설과 반증, 선택지와 보류"]
    J --> C["CIO 결정 / 유지·관찰·조건부 계획·미진입"]
    C --> P["근거와 시나리오 판본 고정"]
    P --> O["장전 변화 / 장중 관측과 사전 보호 확인"]
    O --> R["장후 복기 / 당시 판단과 행동부터 확인"]
    R --> N["다음 계획에 적용할 근거와 금지 조건"]
    N --> Q
    R --> W["반복된 오류·반례를 주간 연구로 이동"]
    W --> D["검증 후 CIO가 교정·규칙 채택 결정"]
    D --> N
```

사용자가 브리핑만 읽거나 개입하지 않은 날도 흐름이 이어져야 한다. 새 정보가 없으면 기존 근거와 보호를 보여준다. 신규 판단에 필요한 자료가 없으면 해당 신규 위험을 보류한다. 계획대로 맞은 손실, 계획을 어긴 이익, 적격 후보가 없어 쉰 날을 복기에서 구분한다. [투자 운영 02](02_INVESTMENT_PLAYBOOK.md#4-판단-기준선-및-예외-기반-운영) · [직장인 스윙 운영 절차](../research/investor-methods/mnf-office-worker-operating-manual.md) · [Codex 판단 지침](../research/investor-methods/mnf-ai-market-judgment.md)

## 구현 현황

**현재 단계는 운용 기능의 구현과 개별 확인이다.** 국내 주식 데이터 조회, 후보 초안, 거래일 계획 고정, 보유 보호 판정과 복기는 실행할 수 있다. 목표 제품의 미검증 구간은 **Codex가 자료를 판단으로 바꾸고, 그 판단을 다음 거래일까지 추적하는 연결**이다. 장전 브리핑은 그 연결의 첫 인수 항목이다.

| 항목 | 현재 확인 범위 | 다음 인수 기준 |
| --- | --- | --- |
| 시장·공시 자료 | **실조회**. KIS 일봉·시장·업종·거래일, KRX 과거 시장 폭, DART 원문·정정과 ECB 환율의 개별 표본. KIS 조회 소켓은 이번 확인에서 `active`. [입력 인수](../research/investor-methods/mnf-input-sources.md#실데이터-인수) | 실제 출처별 관측·최초 가용 시각의 차이를 브리핑에 드러낸다. 기준시각 뒤의 자료와 미확인 자료는 별도 상태로 둔다. |
| 시장·업종·후보 | **부분 실자료 검증**. 저장 일봉에서 후보 압축과 시나리오 초안 근거를 만들었다. 시장 허가 등 전제는 별도 입력 또는 판단이다. [기능 인수](10_KIS_CAPABILITY_MATRIX.md#로컬-운영-인수) | 시장→업종→후보의 판단을 같은 자료 묶음에서 추적한다. 후보 0개와 판단 부족을 구분한다. |
| 계획·버전·권한 | **구현·합성 검증**. 가설·보호·위험 조건·만료를 고정하고 기존 시나리오 ID·버전과 거래일을 연결한다. [운용 CLI](../research/scenarios/mnf-workflow.md#codex-실행-계약) | 같은 계획 ID에서만 장전 변경을 비교한다. 기존 보호를 변경하는 제안은 별도 선택지와 새 근거를 원 계획에 연결한다. |
| 장중·장후·주간 | **구현·합성 검증**. 무응답·허가 하향·가격 종류·만료, 기존 보유의 보호, 결과 가림 복기, 다음 거래일과 주간 교정 이월. 기존 실자료 사례에는 관찰과 미진입 복기 기록이 있다. [운용 회귀](../tests/test_mnf_operations.py) · [기존 미진입 사례](../research/2025-03-27-mnf-krx/review-2026-12-03.md) | 동일 기록을 바탕으로 실제 업무 일정 속에서 개입·누락·소요 시간을 측정하고 다음 계획으로 되돌린다. |
| MNF를 읽는 Codex | **문서화·부분 규칙 구현**. 시장 기본 87개, 시나리오 규칙 192개, 판단 지침 61개가 문서에 있다. 조건 평가 코드와 문서의 판단 항목은 적용 범위가 다르다. [시장 기본 규칙](../research/investor-methods/mnf-market-rules.md) · [판단 지침](../research/investor-methods/mnf-ai-market-judgment.md) | Codex가 브리핑의 각 결론에 실제 사용한 규칙·근거·반증·결측을 붙인다. 문서의 모든 항목을 임의 수치로 강제하지 않는다. |
| 연구·검증 | **합성 인수와 국내 자료 일부 대조**. Lean 비교, Qlib 파생, 가짜 브로커 재시작·대사, 국내 4종목·2지수의 자료 변환 검증. [연구 인수](../research/scenarios/README.md#2026-12-03-kst-인수-기록) | 해당 작업이 필요할 때 실제 원가격·자료 판본으로 분석과 비교를 재현한다. 장전 브리핑 자체의 선행조건에 포함하지 않는다. |
| 장전 브리핑 제품 경로 | **미연결**. Codex가 기존 도구와 CLI를 수동으로 조합할 수 있고, CLI는 구조화된 장전 입력을 받는다. 원천 자료와 계획을 묶어 브리핑을 만드는 단일 경로의 인수 증거는 없다. [운용 입력 계약](../research/scenarios/mnf-workflow.md#codex-실행-계약) | 아래 첫 작업. 승인·주문·반복 실행 없이 저장 자료로 한 번 재현한다. |
| 운용 전용 시작점 | **설계 후보**. Codex는 현재 저장소 세션이 인터페이스다. 전용 `operate/` 세션과 별도 쓰기 경계는 미적용이다. | 운용 경로의 입력·출력이 안정되면 분리한다. CLI·기록 계약을 공유해 인터페이스를 교체할 수 있게 한다. |

2026-12-03 KST 워크트리 재검증에서 기본 회귀 148개 중 147개가 통과했다. 기본 환경에서 건너뛴 Qlib 1개는 전용 환경의 시나리오 시험 9개에 포함해 통과했다. 로컬 회귀와 서비스 상태를 대조했으며 실제 하루 운용의 인수는 남아 있다.

### 제품 인수 순서

| 단계 | 확인할 산출물 | 현황 |
| --- | --- | --- |
| 1. 어제 계획을 이어받는 장전 브리핑 | 저장 자료와 계획 ID로 확인된 변화, 보유 영향, 후보·금지, 다음 확인을 한 번에 제시한다. | 입력·판정 도구 있음. Codex에서 한 번에 이어지는 경로 미인수. |
| 2. 하나의 결정이 다음 계획에 남는 하루 | 조사와 반증, CIO 결정 또는 미응답, 고정된 계획, 장중 관측, 결과를 가린 복기, 다음 계획이 같은 근거로 연결된다. 미진입도 기록한다. | 개별 실자료 사례와 합성 흐름 있음. 실제 자료로 한 흐름 검증이 남음. |
| 3. 직장 중에도 유지되는 반복 운용 | 실제 개입 시간·누락·결측·정상 무신호를 대조한다. 반복 실수 한 가지를 찾아 교정하고 적용한 다음 계획에서 추적한다. | 측정·교정 항목과 주간 기록 경로 있음. 실제 업무 시간표의 반복 운용 미인수. |
| 4. 일상 운용과 개발 진입점 분리 | 운용 세션에서 자료·계획을 읽고 허용 기록을 남긴다. 개발 세션에서 변경을 검증한다. 두 경로에서 같은 판본·규칙을 참조한다. | `operate/` 분리와 쓰기 권한 검증이 남음. |

첫 제품 인수는 2단계까지다. 그 뒤 운용의 시간·누락·개입을 실제로 확인한다. 서버, 배포 채널, 신규 데이터 공급자는 각 단계에 필요성이 생겼을 때 검토한다.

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

## C4 동적 뷰 · 구현의 첫 구간인 장전 브리핑

**목표 흐름이다.** 기존 거래일 계획·자료·Codex 응답을 연결한다. 공시 정정이나 업종 변화가 있어도 관련 종목에 어떤 판단이 달라지는지만 올린다. 관련된 원천 입력의 시점이 검증되지 않으면 영향을 판단하는 데 필요한 자료를 명시한다.

```mermaid
C4Dynamic
    title 목표 - 기존 계획을 읽는 장전 브리핑
    Person(cio, "CIO · 사용자")
    Container(codex, "Codex", "운용 응답")
    Container(operations, "기존 MNF 운용 CLI", "거래일 계획과 직전 복기")
    Container(tools, "기존 조회 도구", "출처와 시각이 있는 관측")
    ContainerDb(records, "로컬 기록", "계획 ID · 증거 · 장전 기록")
    Rel(cio, codex, "장전 브리핑 요청")
    Rel(codex, operations, "계획·보호·복기 조회")
    Rel(operations, records, "계획 ID·버전 읽기")
    Rel(codex, tools, "관측·정정 시각 대조")
    Rel(codex, cio, "변화·영향·다음 확인")
    UpdateRelStyle(cio, codex, $offsetY="-25")
    UpdateRelStyle(codex, cio, $offsetY="35")
    UpdateRelStyle(codex, operations, $offsetY="-22")
    UpdateLayoutConfig($c4ShapeInRow="3", $c4BoundaryInRow="1")
```

### 첫 작업의 인수 기준

- 같은 거래일·기준시각·계획 ID와 저장된 원천 자료로 재현한다. 입력이 모자라면 무엇이 빠졌고 어느 결론에 영향을 주는지 표시한다.
- 출력 네 부분을 고정한다. **확인된 변화 / 기존 보유 영향 / 신규 후보·금지 조건 / 다음 확인과 CIO 결정**.
- 자료 세 가지 상태를 대조한다. 관련 변화 없음, 특정 후보에 중요한 정정, 시각 또는 원천 결측. 영향 없는 보유의 사전 보호는 독립적으로 확인한다.
- 확정된 기존 계획은 그대로 조회 가능해야 한다. 사용자가 기록을 요청하면 새 해석·관측을 원 계획 ID에 연결하고 근거의 시각과 규칙을 붙인다. 테스트용 입력을 실자료로 집계하지 않는다.

장전 브리핑을 연결한 뒤 같은 계획으로 장중 관측·장후 복기·다음 계획까지 확인한다. 다음 변경 시 영향을 받는 다이어그램의 관계와 위 구현 현황의 인수 근거를 같이 갱신한다. 상세 코드 구조는 각 진입점에서 확인한다. [C4 모델](https://c4model.com/diagrams) · [Mermaid C4 구문](https://mermaid.js.org/syntax/c4.html)
