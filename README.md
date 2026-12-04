# Investment OS

개인 투자 판단을 기록하고 복기하는 로컬 연구 저장소. 실계좌 연결, 주문(모의 포함), 자동 신호 발송 기능이 없다. Python 패키지·Docker·서버·API 키 설치 없이 사용할 수 있다.

- 정본: [투자 운영 02](docs/02_INVESTMENT_PLAYBOOK.md) · [인프라 03](docs/03_INFRASTRUCTURE_SPEC.md)
- 시작/진행 상태: [연구 저널](research/README.md) · [Codex에서 이어서 작업](HANDOFF.md) · [거래일 운용과 CIO 선택지](research/scenarios/mnf-workflow.md#cio-검토와-답변) · [구현 현황과 현재 C4](docs/11_INVESTMENT_OS_C4.md) · [목표 C4와 제품 인수 기준](docs/12_INVESTMENT_OS_TARGET_C4.md)
- 결정 및 이관: [운용 판단 감사](docs/14_MNF_OPERATING_AUDIT.md) · [독립 검토](docs/04_CANONICAL_REVIEW.md) · [운영/이관](docs/05_LOCAL_OPS_AND_VPS.md) · [외부 도구 채택 판단](docs/06_EXTERNAL_TOOLS.md) · [이전 Hermes 운영 기록](docs/07_HERMES_OPERATING_PROFILE.md)

```sh
cd /home/marce/investment-os
codex
```

다른 Linux 환경에서는 체크아웃 루트에서 `codex`를 실행한다. 첫 입력으로 `research/README.md와 최신 시나리오를 읽고, 반증과 정보 부족만 요약해. 파일은 바꾸지 마.`를 사용할 수 있다.

저널은 Markdown이 정본이다. Codex 세션이 달라도 같은 작업 폴더에서 같은 파일을 읽는다. 채널의 실제 검증 범위와 보류 사항은 운영 문서를 따른다. 로컬 Git에는 공개 출처 링크와 최소 파생 관측만 두며 계좌 정보·비밀·이용 제한 데이터는 두지 않는다. `origin`은 [비공개 GitHub 저장소](https://github.com/marcellokim/investment-os)다.
