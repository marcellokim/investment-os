# Investment OS — 이어서 작업하기

이 파일은 채널 전환용 시작점이다. 명세는 [03 인프라 정본](docs/03_INFRASTRUCTURE_SPEC.md), 운영 상태는 [07 운영 문서](docs/07_HERMES_OPERATING_PROFILE.md)를 참조한다. 채팅 자체를 별도 데이터베이스로 복제하지 않는다.

## 이어갈 작업 — 인프라 구축만

- 프로젝트 루트: 이 파일이 있는 디렉터리. 현재 WSL은 `/home/marce/investment-os`.
- 완료: systemd Gateway 자동 시작·단일 인스턴스, Telegram DM 왕복과 CLI→Telegram 세션 인수인계. Telegram 기존 도구 유지.
- 다음: 별도 웹앱을 만들지 말고 기존 Hermes Webapp의 로컬 인증과 프로젝트 접근을 검증한다. Telegram 연결을 끊는 Gateway 변경은 현재 대화 안에서 하지 않는다. 이후 복구·이관 점검은 [05 운영 문서](docs/05_LOCAL_OPS_AND_VPS.md)를 따른다.
- 보류: 새 시장 조사·시나리오·복기·백테스트·시장 Cron은 사용자가 재개를 요청할 때까지 하지 않는다. 과거 Git 기록과 정본은 보존한다. 계좌·주문·유료 서비스·원격 이전은 별도 승인 전 금지.

## 채널 전환

- 같은 대화: 현재 CLI 응답이 끝난 다음 입력창에 `/handoff telegram`. 홈은 본인 허용 DM으로 이미 확인했다. 새 토픽이 생기면 그 토픽에서 답하고, 토픽을 열 수 없으면 홈 DM에서 이어간다. 이 명령은 세션을 옮기므로 현재 작업의 두 채널 동시 조작은 피한다.
- 새 대화: Telegram에 `투자 OS 이어서. /home/marce/investment-os/HANDOFF.md를 먼저 읽고, 다음 작업만 확인해줘.` 절대 경로는 현재 WSL용이다. 각 채널의 다른 프로젝트 기본 경로는 바꾸지 않았다.
- CLI로 돌아오기: `hermes chat --in /home/marce/investment-os --resume "투자 연구 루프 구축 및 첫 리서치"`. 제목이 바뀌었으면 `hermes sessions list --workspace investment-os`에서 고른다.

공식 Hermes 세션 문서: https://hermes-agent.nousresearch.com/docs/user-guide/sessions
