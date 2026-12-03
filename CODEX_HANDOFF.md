# Investment OS — Codex 전환 인수인계

> 이 문서는 초기 전환 기록이다. 현재 Codex 운영과 작업 진척은 [HANDOFF.md](HANDOFF.md)를 따른다.

2026-12-03 KST · 시작 경로 `/home/marce/investment-os` · 브랜치 `work/kis-mnf-mcp` · 기준 커밋 `3bc867c`. 이 문서는 전환 시점의 작업 상태다. 새 작업, 운영 전환, 계좌 접근·주문을 승인하지 않는다. 최신 사용자 지시와 [AGENTS.md](AGENTS.md)를 우선한다.

## 첫 메시지: 인수 확인만

> `/home/marce/investment-os/AGENTS.md`와 `CODEX_HANDOFF.md`를 읽고, `git status --short --branch`로 경로·브랜치·미커밋 변경을 확인해. MNF 독해 다음 시작점, KIS 쪽에서 검증된 것과 미검증인 것, 네가 손대지 않을 범위를 짧게 알려줘. 첫 응답은 읽기 전용 인수 확인이며 파일·설정·예약을 변경하거나 외부 API·계좌·주문을 호출하지 마.

## 인수 순서와 작업 경계

1. [AGENTS.md](AGENTS.md) → 이 문서 → [HANDOFF.md](HANDOFF.md). 실제 개발이나 정책 판단 전에는 [02 투자 정본](docs/02_INVESTMENT_PLAYBOOK.md)과 [03 인프라 정본](docs/03_INFRASTRUCTURE_SPEC.md)을 처음부터 끝까지 읽는다. 채팅의 모든 문맥·Hermes 도구·실행 상태가 Codex로 넘어왔다고 가정하지 않는다.
2. 전환 직후에는 **현재 작업 폴더에서 읽기 전용**으로 인수한다. `HANDOFF.md`, `docs/08_INFRA_ACCEPTANCE.md`, `research/README.md` 등은 staged/unstaged 변경이 섞여 있고, `ops/mnf_mcp.py`, `research/mnf_screen.py`, `research/mnf_workflow.py`, `tests/test_mnf_screen.py` 등 주요 파일은 미추적이다. `HEAD`에서 새 worktree를 만들면 이 상태가 그대로 따라오지 않는다. 변경을 보존하고 두 에이전트가 같은 파일을 동시에 편집하지 않는다. `git add -A`, stash, reset, 강제 checkout, 원격 push는 하지 않는다. 정리나 커밋이 필요하면 먼저 범위별로 대조한다.
3. 역할은 **Codex: 개발·테스트·리뷰 / Hermes: 연구·운영 조율 / 사용자: 채택·위험·승인**. 전환해도 시장 감시·Cron/Heartbeat 운영·TradingView·브로커 및 계좌·주문 경로를 새로 켜지 않는다. 자격증명 읽기·복사·이전, 새 유료 서비스·외부 전달·원격 배포는 별도 승인 사항이다. 연구용 `approved`도 주문 승인이 아니다.

## 이어갈 상태

- **MNF 읽기:** [독해 원장](research/investor-methods/mnf-aside-reading.md) 기준 「시장의 구조」 **5-2 본문까지** 확인. 다음은 **5-3 「참여자별 자본 규모와 행동 차이」** (`224257735813`), 목록만 확인했다. 백그라운드 배치는 끝났고 새 배치 없음. `ece157472555`는 일시정지 유지. 독해 재개와 코드 인수는 별개다.
- **KIS·MNF 코드:** [기능 매트릭스](docs/10_KIS_CAPABILITY_MATRIX.md)와 [반영 감사](research/investor-methods/mnf-import-audit.md). 실제 저장 KIS 일봉 3종목으로 과거 후보 분류 → 초안 로컬 저장·ID 재조회를 검증했다. 기준일 `2025-03-31`, 초안 `mnf-screen-075666eb67d9c3e7c77acb5229eceb5d403d69b5bd0f4d993920bb5a23b1fdb0`. 이는 후일 받은 수정 일봉의 **회고용 표본**이며 거래 달력과 대조한 완전성, 시장·업종 허가, 매매 신호나 성과를 증명하지 않는다. 새 MNF 도구의 Telegram·Webapp 경로는 아직 별도 확인 대상이다. 실데이터 KIS→Lean Telegram 고정 샘플과 합성 6단계 리플레이는 별도 증거다.
- **개발 재개를 요청받으면:** 작은 첫 과제로 보유 1개·신규 후보 1개·관찰 전용 1개가 여러 거래일을 통과하는 **무주문 흐름**을 제안한다. 공시 정정·갭·결측·만료를 재현해 신규 진입 보류와 기존 보유 보호를 분리하고, 장후에 손익과 규칙 준수를 따로 보여준다. 먼저 기존 코드·테스트에서 이미 되는 것과 빈칸을 확인한다. 문헌 예시값을 기본 위험 수치로 정하거나 DART·텔레그램 리포트·실시간 WS를 임의 연동하지 않는다. [리포트 비교](research/quant-report-feed-pilot.md)는 자료 조사 기록이지 구독·연동 상태가 아니다.

## 전환 전 확인한 것과 전환 후 검사

- 전환 전 로컬 회귀 **110개 통과**. 저장소 루트에서 재현: `"$HOME/.local/share/investment-os/kis-research-mcp-f098dc7/.venv/bin/python" -m unittest discover -s tests -q`. `pydantic_settings`의 `lifespan` 경고가 있었지만 종료 코드는 0이었다. 이 테스트는 App Server 동작을 보증하지 않는다.
- 전환 전 Hermes Gateway와 KIS 시장 소켓은 active였다. `codex`는 WSL 셸과 Gateway `PATH` 양쪽에서 발견되지 않았고 `model.codex_bin` 미설정이었다. 기존 Windows 앱이나 Hermes의 `openai-codex` 인증만으로 Gateway가 CLI를 실행할 수 있다고 보지 않는다. 현재 설치본은 CLI `0.125.0` 이상을 검사한다. 실행 파일을 마련하면 **Gateway에서 발견 가능한 경로**를 확인한 다음 상태 명령 `/codex-runtime`으로 점검한다.
- `hermes codex-runtime migrate --dry-run --json`에서 설정 쓰기 없이 확인: `written: false`. `tools`가 제외되므로 Hermes의 MCP 도구별 허용 목록이 자동 보존되지 않는다. 활성화 뒤 외부 도구를 호출하기 전에 Codex 쪽 실제 노출 도구와 권한을 검토한다. 비활성 TradingView 설정이나 새 계좌·주문 도구를 켜지 않는다. Codex `~/.codex/config.toml`의 이전 결과와 Hermes 설정은 별도이며, `/codex-runtime off`가 Codex에 복제된 MCP 설정까지 지우지는 않는다.
- **사용자가 전환한 뒤:** 새 런타임에서 위 첫 메시지로 저장소·파일 확인까지 성공해야 인수 완료다. 도구·승인·샌드박스 문제가 생기면 우회 권한을 주지 말고 `/codex-runtime off`로 돌아가 원인을 분리한다. 이 준비 단계에서는 설치·전환·Gateway 재시작을 하지 않았다.
