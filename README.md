# Investment OS

Investment OS는 개인 스윙매매의 계획·관측·CIO 검토·복기를 연결한다. 개발과 전략 연구는 WSL의 Antigravity CLI (`agy`)가 맡고, 원격 Hermes가 목표 운용 전반을 주도한다.

| 할 일 | 진입점 |
| --- | --- |
| 목표 실운영 시장 조사, 계획 초안, 장전·장중 예외, CIO 검토와 복기 | Hermes 전용 세션. Telegram `/invest`는 선택 접속 채널이다. [Hermes 기능 활용과 인수](docs/12_INVESTMENT_OS_TARGET_C4.md#hermes-공식-기능-활용과-인수) |
| 현재 로컬 운용 검증 | WSL `./operate/invest` 또는 읽기 전용 `./operate/agy-ops`. [운용표](research/scenarios/mnf-workflow.md#로컬-에이전트-실행-계약) |
| 시나리오 판본, 전략 비교, Qlib과 합성 리허설 | `python -m research.scenarios`. 연구 환경을 사용한다. [시나리오 검증](research/scenarios/README.md) |
| KIS·KRX·DART·ECB 자료 확인 | 승인된 조회 도구를 필요할 때 사용한다. [입력 근거](research/investor-methods/mnf-input-sources.md) |

- 정본: [투자 운영 02](docs/02_INVESTMENT_PLAYBOOK.md) · [인프라 03](docs/03_INFRASTRUCTURE_SPEC.md)
- 시작/진행 상태: [연구 저널](research/README.md) · [Antigravity CLI에서 이어서 작업](HANDOFF.md) · [거래일 운용과 CIO 선택지](research/scenarios/mnf-workflow.md#cio-검토와-답변) · [구현 현황과 현재 C4](docs/11_INVESTMENT_OS_C4.md) · [목표 C4와 제품 인수 기준](docs/12_INVESTMENT_OS_TARGET_C4.md)
- 결정 및 이관: [운용 판단 감사](docs/14_MNF_OPERATING_AUDIT.md) · [독립 검토](docs/04_CANONICAL_REVIEW.md) · [운영/이관](docs/05_LOCAL_OPS_AND_VPS.md) · [외부 도구 채택 판단](docs/06_EXTERNAL_TOOLS.md) · [이전 Hermes 운영 기록](docs/07_HERMES_OPERATING_PROFILE.md)

```sh
cd /home/marce/investment-os
agy
```

다른 Linux 환경에서도 체크아웃 루트에서 `agy`를 실행한다. 운용을 검토할 때는 `거래일 YYYY-MM-DD의 저장된 계획과 CIO 결정 사항을 보여줘.`처럼 거래일을 지정한다.

저널은 Markdown이 정본이다. Antigravity CLI 세션이 달라도 같은 작업 폴더에서 같은 파일을 읽는다. 채널의 실제 검증 범위와 보류 사항은 운영 문서를 따른다. 로컬 Git에는 공개 출처 링크와 최소 파생 관측만 두며 계좌 정보·비밀·이용 제한 데이터는 두지 않는다. `origin`은 [비공개 GitHub 저장소](https://github.com/marcellokim/investment-os)다.
