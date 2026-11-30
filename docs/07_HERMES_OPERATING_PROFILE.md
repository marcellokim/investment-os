# Hermes 운영 설정 · 투자 OS 구축 전 체크리스트

2026-11-30 KST · 적용 지침, 미적용 제안 포함. 투자 정책과 승인 경계는 02·03이 정본이다. 이번에 실제 바꾼 운영 설정은 WSL에서 기존 Windows Aside CLI를 찾도록 `~/.local/bin/aside` 링크를 만든 것뿐이다. 자동 시작, Telegram, Webapp, 모델, 계정/브라우저 정책 및 Cron은 바꾸지 않았다.

## P0. 중단/복구 가능한 상시 구동

- 현재 WSL2의 PID 1은 systemd지만 Gateway는 수동 프로세스이고 사용자 linger는 `no`다. 이 상태를 24/7로 간주하면 안 된다. WSL 내내 켜져 있어야 하며 Windows 절전·전원 종료·`wsl --shutdown` 중에는 작동하지 않는다.
- WSL에서 유지하려면 대화가 없는 전환 창에 수동 Gateway를 정상 종료하고 기본 내장 `hermes gateway install` 사용자 유닛을 설치한다. 이 설치판은 `--no-start-now`와 `--start-on-login`을 지원하므로 설치와 시작을 분리할 수 있다. 사용자 서비스가 필요한 경우 `sudo loginctl enable-linger "$USER"`는 **사람이** 승인·실행. 구 인스턴스가 꺼진 뒤 `hermes gateway start`. `hermes gateway status` 및 `systemctl --user`로 자동 시작과 유닛을 확인한다. `--force`부터 사용하지 않는다.
- Windows 작업 스케줄러에는 해당 Windows 계정 로그인 시 `wsl.exe -d Ubuntu-24.04 --exec /bin/sleep infinity` 1개만 둔다. 이 프로세스가 WSL을 깨우고 Linux의 Hermes 유닛이 실제 Gateway를 책임진다. Windows에서 또 다른 Hermes Gateway를 만들지 않는다. Windows 재부팅/로그아웃 뒤 실제 시작, 복귀, 단일 Gateway, Cron heartbeat를 확인해야 완료다. 무인 부팅/Windows 전원과 독립적인 운용은 별도 승인 후 단일 Linux VPS로 이관한다. VPN/로컬 접속 점검, 복원, 단일 활성 인스턴스 전환은 05 참조.
- 안정 운용으로 넘어갈 때 소스 문서의 `gateway.systemd_watchdog_seconds: 120`은 후보: systemd Gateway 이벤트 루프 감지용이지 Telegram/모델/네트워크 종단 상태의 증거가 아니다. 설치판에서 키와 유닛 지원을 확인하고 별도 유지보수 창에서만 적용한다. 평상시 로그 회전·디스크·heartbeat를 점검하고, 실패를 정상/무변화로 숨기지 않는다. 호스트가 죽었을 때 자체 경보는 전달할 수 없으므로 독립 헬스체크가 필요한 시점에 따로 검토한다.

## P0. 인터페이스와 권한

| 채널 | 정상 용도 | 처음 부여할 권한 / 인수 테스트 |
| --- | --- | --- |
| Webapp / CLI | 심층 연구, 시나리오 검토, Git 기록, 유지보수 | `investment-os` 작업 폴더 명시. Webapp 현재 꺼짐; 필요 시 내장 Webapp, 127.0.0.1 바인딩, SSH 터널 또는 인증된 사설 경로만. `hermes dashboard password`의 숨김 프롬프트로 인증 설정; 실제 다이얼 경로에서 미인증 및 인증을 각각 검증. 공개 IP에 직접 노출하지 않는다. |
| Telegram 개인 DM | 짧은 읽기 브리핑, 결측·만료·장애 통지, 사람 의견 | 현재 미연결. 봇 소유자 숫자 ID만 `TELEGRAM_ALLOWED_USERS`, `gateway.allow_all_users=false`, 공개/그룹/관찰 없음. 페어링 전 도구 설정을 축소하고 본인·미허용 계정으로 시험한다. Telegram 답장은 거래·배포 승인이 아니다. |
| Cron | 반복해 가치가 입증된 점검 | 원칙은 no-agent + 허용/보유 데이터 + 로컬 출력. 결과가 유효한 정상건만 침묵 가능. 외부 발송·모델 사용·정책 변경은 별도 결정. 지금 등록하지 않는다. |

- 중요: 설치판에서 Telegram 플랫폼에 `terminal`, `file`, `browser`, `aside`, `memory`, `delegation`, `cronjob` 등이 현재 **활성**인 것을 확인했다. 봇 연결 전에 `hermes tools list --platform telegram`으로 목록을 확인하고 `hermes tools disable --platform telegram <이름>`으로 `terminal`, `file`, `browser`, `aside`, `memory`, `delegation`, `cronjob` 및 실행/쓰기/외부 전송 도구를 제거한다. 일반 `file`은 읽기 전용 도구 모음이 아니다. Telegram에서 프로젝트 전체 파일 접근을 다시 열지 말고, 필요하면 사전 작성한 공개 요약만 승인된 전달 경로로 보낸다. 새 Telegram 세션에서 도구를 다시 검사. 대시보드의 설정·키 관리 기능은 사용자 전용; DM과 같은 권한을 주지 않는다.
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
