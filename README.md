# Investment OS

Investment OS는 개인 스윙매매의 시장국면·펀더멘털·기술/미시구조 분석과 계획·관측·CIO 검토·복기를 연결한다. 개발과 전략 연구는 WSL의 Antigravity CLI (`agy`)가 맡고, Hermes가 무주문 운용 데스크를 주도한다.

| 할 일 | 진입점 |
| --- | --- |
| 일상 시장 조사, 계획 초안, 장전·장중·장후 점검, 3대 분석 축 조회, CIO 검토·복기 | Hermes `invos` 프로필 (`mnf-observation` 28개 읽기전용 도구, `order_authorized: false`). Telegram `/invest` 및 일일 `.md` 번들은 선택 채널이다. [Hermes 기능 활용과 인수](docs/12_INVESTMENT_OS_TARGET_C4.md#hermes-공식-기능-활용과-인수) |
| 현재 로컬 운용 검증 | WSL `./operate/invest` 또는 읽기 전용 `./operate/agy-ops`. [운용표](lab/scenarios/mnf-workflow.md#로컬-에이전트-실행-계약) |
| 자체 검증 게이트 (`L1–L6` / `--deep` `L7–L8` / `L9` 11/11) | `./operate/self-verify` · `python3 -m lab.verify.parity_gate`. [자가검증 청사진](docs/16_INVESTMENT_OS_100X_SELF_VERIFICATION.md) |
| 시나리오 판본, 전략 비교, 5년 PIT 절제, Qlib·LEAN 리허설 | `python3 -m runtime.core.mnf_cli` · `python3 -m lab.scenarios`. [시나리오 검증](lab/scenarios/README.md) · [5년 PIT 절제 리포트](lab/scenarios/krx-5y-pit-ablation-report.md) |
| KIS·KRX·OpenDART·FRED·ECOS 자료 확인 | 승인된 조회 도구를 필요할 때 사용한다. [입력 근거](lab/study/investor-methods/mnf-input-sources.md) · [유료 피드 비교](lab/study/premium-data-feeds-comparison-2026-12-30.md) |

## 구조 (2-Plane)

- **`runtime/`** (배포 전용, 순수 stdlib + `python3-cryptography`, `lab/` 역의존 0건 AST 강제): `runtime/analysis/`(시장국면·펀더멘털·33기법·미시구조·리포트 빌더·`calibrated_registry.json`), `runtime/core/`(원장·규칙·IR v1.1·백로그·CLI), `runtime/broker/`(KIS TLS/IPC/WS 링버퍼), `runtime/ops/`(수집·분봉 누적·파이프라인·번들 알림), `runtime/hermes/`(`mnf_mcp.py` 28도구·프로필·타이머).
- **`lab/`** (개발·연구·검증 전용): `lab/scenarios/`(5년 전종목 PIT DB 생성·OOS 절제·Qlib/LEAN), `lab/verify/`(`L1–L9` 게이트), `lab/mcp/`(`kis-code`·`kis-strategy`·`kis-research`), `lab/study/`(투자 코퍼스·MNF 6,744편 정본 명세·사례·복기).

- 정본: [투자 운영 02](docs/02_INVESTMENT_PLAYBOOK.md) · [인프라 03](docs/03_INFRASTRUCTURE_SPEC.md)
- 시작/진행 상태: [연구 저널](lab/study/README.md) · [Antigravity CLI에서 이어서 작업](HANDOFF.md) · [거래일 운용과 CIO 선택지](lab/scenarios/mnf-workflow.md#cio-검토와-답변) · [구현 현황과 현재 C4](docs/11_INVESTMENT_OS_C4.md) · [목표 C4와 제품 인수 기준](docs/12_INVESTMENT_OS_TARGET_C4.md) · [폐루프 아키텍처와 격차 감사](docs/17_CLOSED_LOOP_ARCHITECTURE_AND_GAP_AUDIT.md)
- 결정 및 이관: [운용 판단 감사](docs/14_MNF_OPERATING_AUDIT.md) · [독립 검토](docs/04_CANONICAL_REVIEW.md) · [운영/이관](docs/05_LOCAL_OPS_AND_VPS.md) · [외부 도구 채택 판단](docs/06_EXTERNAL_TOOLS.md) · [이전 Hermes 운영 기록](docs/07_HERMES_OPERATING_PROFILE.md)

```sh
cd /home/marce/investment-os
agy
```

다른 Linux 환경에서도 체크아웃 루트에서 `agy`를 실행한다. 운용을 검토할 때는 `거래일 YYYY-MM-DD의 저장된 계획과 CIO 결정 사항을 보여줘.`처럼 거래일을 지정한다.

저널은 Markdown이 정본이다. Antigravity CLI 세션이 달라도 같은 작업 폴더에서 같은 파일을 읽는다. 채널의 실제 검증 범위와 보류 사항은 운영 문서를 따른다. 로컬 Git에는 공개 출처 링크와 최소 파생 관측만 두며 계좌 정보·비밀·이용 제한 데이터·`.local/` PIT DB는 두지 않는다. `origin`은 [비공개 GitHub 저장소](https://github.com/marcellokim/investment-os)다.
