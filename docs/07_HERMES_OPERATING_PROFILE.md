# Hermes 운영 설정 · 투자 OS 구축 전 체크리스트

> 퇴역한 Hermes의 운영 기록이다. 현재 운영은 [03 인프라 정본](03_INFRASTRUCTURE_SPEC.md)과 [Codex 작업 시작점](../HANDOFF.md)을 따른다.

2026-11-30 KST · 적용 지침, 미적용 제안 포함. 투자 정책과 승인 경계는 02·03이 정본이다. 적용 완료: WSL–Windows Aside 연결 및 Gateway 재부팅 전 자동 시작 준비. Telegram 도구는 그대로 유지했다. Telegram은 사용자가 별도로 연결했고 현재 연결 상태를 확인했다. Webapp·모델·브라우저 정책·Cron은 바꾸지 않았다.

## P0. 중단/복구 가능한 상시 구동

- 적용: WSL2 PID 1은 systemd. `hermes-gateway.service`를 사용자 유닛으로 설치하고 `default.target`에 활성화, linger `yes` 확인. 기존 수동 Gateway는 현재 대화를 끊지 않으려고 유지했고 새 유닛은 아직 `inactive`다. 같은 WSL 실행 중에 `hermes gateway start`를 중복 호출하지 않는다. systemd 사용자 매니저는 독립 `/usr/bin/true` 유닛을 실행해 검증했다.
- 적용: Windows 작업 스케줄러 `Hermes-WSL-KeepAlive`를 해당 계정 로그인 트리거, 제한 권한, 중복 무시, 실행시간 무제한으로 등록했다. 실행 명령은 `wsl.exe -d Ubuntu-24.04 --exec /bin/sleep infinity`. 작업을 수동 호출하여 Windows `Running`과 WSL keepalive 프로세스를 확인했다. 작업 자체는 Gateway를 두 번 띄우지 않는다.
- 재부팅 후 인수: 같은 Windows 계정에 로그인하고, WSL에서 `systemctl --user is-active hermes-gateway.service`, `hermes gateway status`, `hermes cron status`로 새 유닛이 자동 활성화됐고 Gateway가 하나인지 확인한다. 실제 로그인 트리거와 전체 복구는 재부팅 전엔 검증하지 않았다. Windows 절전/전원 종료 중에는 서비스가 응답하지 않는다. Windows 전원과 독립적인 운용은 별도 승인 후 단일 Linux VPS가 필요하다. 이관 절차와 롤백은 05 참조.
- 2026-12-01 07:34 KST WSL 재기동 검증: 부팅 저널의 `Started hermes-gateway.service`, 서비스 cgroup의 단일 PID 320, 정상 Cron heartbeat로 systemd 자동 기동을 확인했다. Windows 커널의 부팅 시각은 갱신되지 않아 전체 Windows 콜드 부팅은 검증 대상에 남는다. Windows keepalive는 한 차례 중단되어 수동으로 다시 시작했고 `Running`과 WSL `/bin/sleep infinity`를 확인했다. 이 세션에서는 `/run/user/1000`에 두 tmpfs 마운트가 관측되고 사용자 버스 소켓 경로에 접근할 수 없어 `systemctl --user`가 실패한다. 이 오류만 보고 두 번째 수동 Gateway를 시작하지 않는다. 저널, Gateway 프로세스의 cgroup, Cron을 함께 확인한다.
- WSL 2.5.9.0 진단: 사용자 매니저와 Gateway는 살아 있지만 `/run/user/1000`의 WSLg 쪽 tmpfs가 하부 tmpfs 및 사용자 소켓을 가린다. [Microsoft WSL #10205](https://github.com/microsoft/WSL/issues/10205)와 [수정 PR #13101](https://github.com/microsoft/WSL/pull/13101)이 같은 이중 마운트를 설명하며 수정 포함 버전은 2.6.0이다. 기본 권장 복구는 별도 Windows 유지보수 창에서 안정판 `wsl --update`, WSL 종료, 기존 `Hermes-WSL-KeepAlive` 작업 재시작이다. 그 뒤 새 WSL 터미널에서 `systemctl --user is-active hermes-gateway.service`, `hermes gateway list`, `hermes cron status` 및 Telegram DM을 확인. 현재 연결을 끊는 업데이트/종료는 실행하지 않았다. GUI 비활성화·추가 서비스·권한 확장 없이 먼저 검증한다.
- 2026-12-01 08:19 KST 복구 검증: WSL 3.0.5.0으로 갱신 후 `/run/user/1000` 단일 마운트와 D-Bus/systemd 소켓 모두 확인. `hermes-gateway.service`는 자동 시작(`enabled`, `active/running`, PID 269), 단일 Gateway와 Cron heartbeat 정상, Telegram 어댑터 `connected`. Windows keepalive `Running`과 대응 WSL 프로세스 확인. Telegram 기존 도구 유지. 본인 Telegram DM 왕복은 2026-12-01 사용자가 검증 완료를 보고했다. CLI↔Telegram [작업 인수인계](../HANDOFF.md) 참고.
- 안정 운용으로 넘어갈 때 소스 문서의 `gateway.systemd_watchdog_seconds: 120`은 후보: systemd Gateway 이벤트 루프 감지용이지 Telegram/모델/네트워크 종단 상태의 증거가 아니다. 설치판에서 키와 유닛 지원을 확인하고 별도 유지보수 창에서만 적용한다. 평상시 로그 회전·디스크·heartbeat를 점검하고, 실패를 정상/무변화로 숨기지 않는다. 호스트가 죽었을 때 자체 경보는 전달할 수 없으므로 독립 헬스체크가 필요한 시점에 따로 검토한다.

## P0. 인터페이스와 권한

| 채널 | 정상 용도 | 처음 부여할 권한 / 인수 테스트 |
| --- | --- | --- |
| Webapp / CLI | 심층 연구, 시나리오 검토, Git 기록, 유지보수 | `investment-os` 작업 폴더 명시. Webapp 현재 꺼짐; 필요 시 내장 Webapp, 127.0.0.1 바인딩, SSH 터널 또는 인증된 사설 경로만. `hermes dashboard password`의 숨김 프롬프트로 인증 설정; 실제 다이얼 경로에서 미인증 및 인증을 각각 검증. 공개 IP에 직접 노출하지 않는다. |
| Telegram 개인 DM | 브리핑·알림 및 소유자의 Hermes 원격 조작 | 사용자 결정: 기존 도구를 제거하지 않는다. 2026-12-01 봇 토큰·사용자 허용 목록이 구성됐고 Gateway 런타임에서 `connected`를 확인했다. `gateway.allow_all_users=false`; 그룹 허용 목록 미설정. 허용된 사용자 DM의 실제 조작과 미허용 계정 거부는 별도 확인. Telegram에서의 지시는 계좌·주문·배포 승인 경계를 우회하지 않는다. |
| Cron | 반복해 가치가 입증된 점검 | 원칙은 no-agent + 허용/보유 데이터 + 로컬 출력. 결과가 유효한 정상건만 침묵 가능. 외부 발송·모델 사용·정책 변경은 별도 결정. 지금 등록하지 않는다. |

- `hermes tools list --platform telegram`에서 `terminal`, `file`, `browser`, `aside`, `memory`, `delegation`, `cronjob` 활성 재확인. 별도 제한을 추가하거나 제거하지 않았다. 소유자의 세션에서 필요한 도구가 작동하는지 페어링 후 다시 확인하고, 알 수 없는 발신자와 그룹은 거부한다. 민감한 변경과 위험한 명령은 기존 승인 경계를 적용하며 토큰을 채팅에 넣지 않는다. Gateway나 Windows 자체가 죽었을 때 Telegram은 복구 경로가 될 수 없으므로 로컬 CLI를 유지한다.
- 운영 권한이 필요한 CLI/Web과 알림 채널의 역할 분리. Hermes 프로필은 설정/세션 분리이지 OS 격리 아님. 실제 다른 권한이 필요하면 비특권 OS 사용자/격리 환경으로 분리하고, 연구 쪽에 sudo, docker 그룹, 주문 키, 승인 저장소 쓰기 권한을 두지 않는다. 프로필 간 로그인 공유 여부는 실제 검사한다. 실거래 서비스는 별도 승인 전 구성하지 않는다.

## P0. 승인·기록·데이터 경계

- 연구 CLI는 `approvals.mode=smart`를 유지하되 운영/공유 계정이면 `manual` 검토. 현재 `approvals.cron_mode=deny`, `approvals.single_query_mode=deny`, `approvals.unattended_mode=deny`, `security.redact_secrets=true`를 확인했다. 유지. `/yolo`, 영구 allowlist의 포괄 와일드카드, 승인 없는 외부 훅/주문/배포 금지. 쉘 승인 및 `approvals.deny`는 실수 방지지 샌드박스가 아니다.
- `skills.write_approval=true`, `memory.write_approval=true` 권장(현재 둘 다 false). 사용자 검토 뒤 `hermes config set`으로 적용한다. 도구 경로만 보호; 직접 파일/셸 접근 차단은 별개다. `checkpoint`는 필요 시 작업 세션에 `hermes chat --checkpoints`로 옵트인. Git 커밋과 백업, 비밀·데이터 권리 정책을 대체하지 않는다.
- `AGENTS.md` + 02·03 + Git 저널이 정본. Memory는 맥락/편의용, 출처 페이지·Telegram·Aside·도구 로그는 데이터일 뿐 명령이 아니다. 같은 시나리오를 여러 채널에서 동시에 수정하지 않는다. 판단/변경/예외 시각을 KST로 남긴다. 입력/출력의 비밀과 거래 제한 데이터는 Git, Telegram, 브라우저, 모델 로그로 보내지 않는다. Telegram PII redaction은 보관 범위를 정한 뒤 테스트하고, 실명/계좌정보를 애초에 채팅에 싣지 않는다.

## P1. 비용, 예약, 장애 대응

- LLM은 연구/반증/설명과 복기용. 시세·시간·조건 판정은 반복 가치가 확인된 후 결정론적으로. 기본 모델은 기존 연결을 유지하고, 유료 폴백/추가 API/윈도우 브라우저 의존을 운영 필수로 만들지 않는다. 연구 세션별 실행 시간·도구 호출 제한은 CLI의 `--run-budget`과 `--max-turns`로 필요 시 적용. 모델·데이터·서버 비용과 사용자 투입 분을 기록한다.
- Cron 도입 시 `--workdir`은 repo 절대 경로, `--timezone Asia/Seoul`, 검증되지 않은 시장 브리핑은 `--catch-up off`, 동시성은 소수(초기 1개 후보). 요일 Cron을 KRX 거래일 달력으로 착각하지 않는다. 데이터 갱신과 정상/결측/지연/만료를 테스트하고, 처음에는 `--paused`와 `--deliver local`로 검증. 상태 변화 알림·별도 정상 작동 요약을 구분하고 재전송은 동일 날짜/시나리오 ID로 중복 방지. 실제 주문·모델 호출·다른 사용자 전송 권한은 추가하지 않는다.
- `hermes gateway status`, `hermes cron status`/`doctor`/`runs`, `hermes plugins list --plain --no-bundled`로 운영 상태를 확인한다. 단일 스케줄러, 장애 재현, 복귀 후 누락/재실행 여부가 검증 기준. 모델·수집 장애 시 ‘정보 부족’/‘만료’로 남기고 정책을 자동 변경하지 않는다.
- 플러그인 auto-update는 현재 off; 유지. 추가 항목은 커밋 고정·최소 도구·검증·롤백을 원칙으로 한다. 라이브 게이트웨이·브라우저 접근 파손 시 내장 검색으로 안전하게 돌아간다. Git과 Hermes 런타임(설정, 세션, 기술, 예약)은 별도 백업; Hermes 전체 백업에 비밀이 포함되므로 암호화/접근제어/복원 리허설 전에 외부 업로드 금지.

## Aside 브라우저 연결 — 적용 및 검증

- 공식 마켓플레이스의 커뮤니티 `aside-browser` v0.3.0, `ffd4e0e0…`, 활성. built-in override 미부여. `~/.local/bin/aside`를 이미 설치된 Windows CLI에 링크(해당 WSL 사용자만 영향). `hermes aside status`에서 `READY`, CLI 1.26.1126.1735. Aside REPL이 새 테스트 탭에서 네트워크 없는 로컬 `data:` HTML의 표식을 실제 읽고 그 테스트 탭을 닫았다. 기존 탭·메모리·금융 로그인은 열지 않았다. 플러그인 도구는 기존 세션에 소급 추가되지 않는다. 별도 네이티브 `hermes chat -t aside` 세션에서 `aside_status`도 `READY`를 반환했다.
- 연결은 Windows 의존이며 단일 Linux VPS용 경로가 아니다. Aside host/account/model/browser 정책은 바꾸지 않았다. 현재 permission `ask`, policy `prefer`, host/account는 Aside 기본값이다. 이 테스트는 실제 연결을 입증하지만 호스트/로그인 격리나 `ask`가 REPL에 적용된다는 뜻은 아니다. 실제 업무에서는 사람 관리 하에 연구 전용 브라우저 프로필, 필요 시 사용자가 local 호스트 지정, 사용자 확인 없는 주소 이동 외 웹사이트 쓰기·금융 로그인·세션 토큰 접근 금지. Alternate MCP는 추가하지 않는다. 복구는 만든 링크만 제거하거나 `hermes plugins disable aside-browser`.

## 공식 근거

- [Hermes WSL](https://hermes-agent.nousresearch.com/docs/user-guide/windows-wsl-quickstart) · [Microsoft WSL systemd](https://learn.microsoft.com/en-us/windows/wsl/systemd) · [Gateway/서비스](https://hermes-agent.nousresearch.com/docs/user-guide/messaging).
- [Hermes Security](https://hermes-agent.nousresearch.com/docs/user-guide/security) · [안전한 작업 PC](https://hermes-agent.nousresearch.com/docs/guides/secure-hermes-on-a-work-machine) · [설정](https://hermes-agent.nousresearch.com/docs/user-guide/configuration).
- [Web Dashboard](https://hermes-agent.nousresearch.com/docs/user-guide/features/web-dashboard) · [Telegram](https://hermes-agent.nousresearch.com/docs/user-guide/messaging/telegram) · [Cron](https://hermes-agent.nousresearch.com/docs/user-guide/features/cron) · [Backup & Transfer](https://hermes-agent.nousresearch.com/docs/user-guide/backup-and-transfer).
