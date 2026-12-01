# Investment OS — 이어서 작업하기

이 파일은 채널 전환용 시작점이다. 명세는 [03 인프라 정본](docs/03_INFRASTRUCTURE_SPEC.md), 운영 상태는 [07 운영 문서](docs/07_HERMES_OPERATING_PROFILE.md)를 참조한다. 채팅 자체를 별도 데이터베이스로 복제하지 않는다.

## 이어갈 작업 — 인프라와 투자 철학 비교

- 프로젝트 루트: 이 파일이 있는 디렉터리. 현재 WSL은 `/home/marce/investment-os`.
- 완료: systemd Gateway 자동 시작·단일 인스턴스, Telegram DM 왕복과 CLI→Telegram 세션 인수인계. Telegram 기존 도구 유지. [복원 리허설](docs/05_LOCAL_OPS_AND_VPS.md#로컬-복원-리허설--2026-12-01-kst): 임시 프로필의 설정·스킬·세션·프로젝트와 실제 Git 저장소 복원 검증. 운영 프로필과 비밀은 복사하지 않았다.
- Webapp: 2026-12-01 로컬 루프백 `127.0.0.1:9120`에서 HTTP 200과 Gateway 활성 상태를 확인했다. 컴퓨터에서 `hermes webapp`으로 연다. 이 확인은 인증 후 세션 접근 검증과는 별개다. 일회용 링크는 그 기기에서만 열고 채팅에 공유하지 않는다. 복구·이관 점검은 [05 운영 문서](docs/05_LOCAL_OPS_AND_VPS.md)를 따른다.
- 외부 연동: [06 외부 도구](docs/06_EXTERNAL_TOOLS.md). KIS 공식 문서 MCP 4개 검증, REST/WebSocket은 무인증 도달성만 확인. TradingView 공식 MCP는 등록했고 사용자 브라우저 OAuth 대기(비활성), 인증 후 읽기 도구만 검증/활성화. 실계좌 키·주문 연결은 하지 않는다. AlgoLab의 기존 검토를 재사용한다.
- 인수 기준: [08 인프라 체크리스트](docs/08_INFRA_ACCEPTANCE.md). `python3 -m ops.doctor`로 Gateway·Telegram·Webapp 접근 경계·KIS 문서·TradingView 설정을 읽기 전용으로 점검한다.
- 전략 방향: 주력은 **스윙매매**, 시장·국가·자산군 일괄 제한 없음. 상세 정책은 [02 투자 정본](docs/02_INVESTMENT_PLAYBOOK.md)을 따른다. 시장 관찰·기존 사례 복기·백테스트·시장 Cron은 별도 요청까지 보류한다. 계좌·주문·유료 서비스·원격 이전은 별도 승인 전 금지.
- 현재 연구: [MNF 전체 범위·진척과 비판 검토 기준](research/investor-methods/mnf-corpus-study.md)에서 이어간다. MNF를 가설·반례의 출처로 쓰되 그대로 채택하지 않는다. 표시 전체 6,681편은 열람 완료 건수가 아니다. [스윙 네 역할](research/investor-methods/mnf-swing-system-assessment.md)과 [시스템매매 적용안](research/investor-methods/mnf-system-trading-assessment.md)은 제안이고 새 매매 규칙은 아직 미채택이다.

## 채널 전환

- 같은 대화: 현재 CLI 응답이 끝난 다음 입력창에 `/handoff telegram`. 홈은 본인 허용 DM으로 이미 확인했다. 새 토픽이 생기면 그 토픽에서 답하고, 토픽을 열 수 없으면 홈 DM에서 이어간다. 이 명령은 세션을 옮기므로 현재 작업의 두 채널 동시 조작은 피한다.
- 새 대화: Telegram에 `투자 OS 이어서. /home/marce/investment-os/HANDOFF.md를 먼저 읽고, 다음 작업만 확인해줘.` 절대 경로는 현재 WSL용이다. 각 채널의 다른 프로젝트 기본 경로는 바꾸지 않았다.
- CLI로 돌아오기: `hermes chat --in /home/marce/investment-os --resume "투자 연구 루프 구축 및 첫 리서치"`. 제목이 바뀌었으면 `hermes sessions list --workspace investment-os`에서 고른다.

공식 Hermes 세션 문서: https://hermes-agent.nousresearch.com/docs/user-guide/sessions
