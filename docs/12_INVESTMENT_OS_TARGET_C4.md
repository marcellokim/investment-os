# Investment OS · 목표 C4와 제품 인수 기준

Codex를 인터페이스로 사용하는 무주문 투자 연구·운용의 목표다. 검증된 구현과 현재 연결은 [구현 현황과 현재 C4](11_INVESTMENT_OS_C4.md)에 있다. 투자·권한은 [투자 운영 정본](02_INVESTMENT_PLAYBOOK.md)과 [인프라 정본](03_INFRASTRUCTURE_SPEC.md)을 따른다.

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

## 제품 인수 순서

| 단계 | 확인할 산출물 |
| --- | --- |
| 1. 어제 계획을 이어받는 장전 브리핑 | 저장 자료와 계획 ID로 확인된 변화, 보유 영향, 후보·금지, 다음 확인을 한 번에 제시한다. |
| 2. 하나의 결정이 다음 계획에 남는 하루 | 조사와 반증, CIO 결정 또는 미응답, 고정된 계획, 장중 관측, 결과를 가린 복기, 다음 계획이 같은 근거로 연결된다. 미진입도 기록한다. |
| 3. 직장 중에도 유지되는 반복 운용 | 실제 개입 시간·누락·결측·정상 무신호를 대조한다. 반복 실수 한 가지를 찾아 교정하고 적용한 다음 계획에서 추적한다. |
| 4. 일상 운용과 개발 진입점 분리 | 운용 세션에서 자료·계획을 읽고 허용 기록을 남긴다. 개발 세션에서 변경을 검증한다. 두 경로에서 같은 판본·규칙을 참조한다. |

첫 제품 인수는 2단계까지다. 그 뒤 운용의 시간·누락·개입을 실제로 확인한다. 서버, 배포 채널, 신규 데이터 공급자는 각 단계에 필요성이 생겼을 때 검토한다.

### 기능별 인수 기준

| 항목 | 인수 기준 |
| --- | --- |
| 시장·공시 자료 | 실제 출처별 관측·최초 가용 시각의 차이를 브리핑에 드러낸다. 기준시각 뒤의 자료와 미확인 자료는 별도 상태로 둔다. |
| 시장·업종·후보 | 시장→업종→후보의 판단을 같은 자료 묶음에서 추적한다. 후보 0개와 판단 부족을 구분한다. |
| 계획·버전·권한 | 같은 계획 ID에서만 장전 변경을 비교한다. 기존 보호를 변경하는 제안은 별도 선택지와 새 근거를 원 계획에 연결한다. |
| 장중·장후·주간 | 동일 기록을 바탕으로 실제 업무 일정 속에서 개입·누락·소요 시간을 측정하고 다음 계획으로 되돌린다. |
| MNF를 읽는 Codex | Codex가 브리핑의 각 결론에 실제 사용한 규칙·근거·반증·결측을 붙인다. 문서의 모든 항목을 임의 수치로 강제하지 않는다. |
| 연구·검증 | 해당 작업이 필요할 때 실제 원가격·자료 판본으로 분석과 비교를 재현한다. 장전 브리핑 자체의 선행조건에 포함하지 않는다. |
| 장전 브리핑 제품 경로 | 승인·주문·반복 실행 없이 저장 자료로 한 번 재현한다. |
| 운용 전용 시작점 | 운용 경로의 입력·출력이 안정되면 분리한다. CLI·기록 계약을 공유해 인터페이스를 교체할 수 있게 한다. |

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

장전 브리핑을 연결한 뒤 같은 계획으로 장중 관측·장후 복기·다음 계획까지 확인한다. 검증을 마친 경로의 증거는 [구현 현황](11_INVESTMENT_OS_C4.md)에 기록한다. [C4 모델](https://c4model.com/diagrams) · [Mermaid C4 구문](https://mermaid.js.org/syntax/c4.html)
