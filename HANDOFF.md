# Investment OS — 이어서 작업하기

이 파일은 채널 전환용 시작점이다. 투자·운영 정책은 02·03, 연구 상태는 [research/README.md](research/README.md), 인프라 상태는 [07 운영 문서](docs/07_HERMES_OPERATING_PROFILE.md)가 정본이다. 채팅 자체를 별도 데이터베이스로 복제하지 않는다.

## 이어갈 작업

- 프로젝트 루트: 이 파일이 있는 디렉터리. 현재 WSL은 `/home/marce/investment-os`.
- 진행: [KODEX 200 첫 연구](research/2026-11-30-069500/research.md), [사전 시나리오 S-20261130-069500-v1](research/2026-11-30-069500/scenario-v1.md), [초기 복기](research/2026-11-30-069500/review-initial.md). 사전 시나리오 동결 커밋 `29068d2b170288f7b0636e21d1b1940d0725131e`.
- 다음: 2026-12-01 정규장 마감 후 공개 시세 두 곳에서 해당 날짜의 확정 종가를 대조하고 별도 복기를 기록한다. 이 날짜/조건이 아직 미래면 결과를 만들지 않는다. 기존 복기가 있으면 중복 작성하지 않는다. 시나리오 원본은 그대로 둔다.
- 운영: 사용자 확인으로 Telegram DM 왕복 검증 완료. 기존 도구 유지. 계좌·주문·유료 서비스·원격 이전은 별도 승인 전 금지.

## 채널 전환

- 같은 대화: 현재 CLI 응답이 끝난 다음 입력창에 `/handoff telegram`. 홈은 본인 허용 DM으로 이미 확인했다. 새 토픽이 생기면 그 토픽에서 답하고, 토픽을 열 수 없으면 홈 DM에서 이어간다. 이 명령은 세션을 옮기므로 현재 작업의 두 채널 동시 조작은 피한다.
- 새 대화: Telegram에 `투자 OS 이어서. /home/marce/investment-os/HANDOFF.md를 먼저 읽고, 다음 작업만 확인해줘.` 절대 경로는 현재 WSL용이다. 각 채널의 다른 프로젝트 기본 경로는 바꾸지 않았다.
- CLI로 돌아오기: `hermes chat --in /home/marce/investment-os --resume "투자 연구 루프 구축 및 첫 리서치"`. 제목이 바뀌었으면 `hermes sessions list --workspace investment-os`에서 고른다.

공식 Hermes 세션 문서: https://hermes-agent.nousresearch.com/docs/user-guide/sessions
