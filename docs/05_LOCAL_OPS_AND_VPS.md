# 로컬 운영과 단일 Linux VPS 이관

> 상단은 현재 Investment OS 배포 인수 절차다. 12월 1일 WSL 환경과 복원 사례는 당시 운영 기록이다. [03 인프라 정본](03_INFRASTRUCTURE_SPEC.md) · [현재 구현 상태](11_INVESTMENT_OS_C4.md#구현-현황)

2026-12-04 KST 1차 원격 운영 기준으로 Lightsail 서울 4GB와 로컬 SQLite를 확정했다. 아래 VPS 표는 당시 비교 기록이다. 현행 인수 순서와 별도 배포 승인은 [목표 C4 마일스톤](12_INVESTMENT_OS_TARGET_C4.md#단계별-마일스톤)을 따른다.

## Investment OS 원격 인수 절차

2026-12-07 KST 기준 `/invest` 명령 프로필을 CI에서 패키징하고 격리 환경에서 검증했다. WSL에서는 Antigravity CLI (`agy`)와 승인된 3거래일 지수 관찰을 사용한다. 다음 인수 대상은 Hermes 자체 세션과 도구·Skills·예약을 활용한 운용 전 과정이다. 실제 채널 연결·발송 및 Lightsail 배포는 승인 대상이다. [CI 결과](https://github.com/marcellokim/investment-os/actions/runs/47625164325) · [Hermes 기능 인수](12_INVESTMENT_OS_TARGET_C4.md#hermes-공식-기능-활용과-인수)

### VPS 배포 전 작업표

1차 배포의 범위는 **Lightsail 서울에서 Hermes로 장전·장중·장후·복기와 CIO 연구 답변을 이어가는 무주문 운용**이다. 로컬 WSL에는 Antigravity CLI (`agy`), 전략 개발, Qlib·Lean, 실험 자료와 회귀 테스트를 둔다. 사설 VPC와 실거래 인수는 이후 마일스톤을 따른다. 승인과 투자 정책은 인프라·투자 정본을 따른다. [인프라 승인 게이트](03_INFRASTRUCTURE_SPEC.md#8-단계별-납품-및-승인-게이트) · [목표 C4](12_INVESTMENT_OS_TARGET_C4.md#단계별-마일스톤)

| 순서 | 배포 전 작업 | 현재 상태와 완료 증거 |
| --- | --- | --- |
| 1 | **3거래일 시범 운용 마감.** 기존 12월 7~9일 예약에서 장전·장중·장후 기록과 다음 날 확정 일봉을 대조한다. | **진행 중.** 12월 7일 22:48 KST에 예약 9회 중 첫날 장전·장중·장후 3회를 확인했다. 거래일별 실행·가용 시각, 계획 ID, 누락 또는 늦은 도착 사유, 잠정·확정 상태, 장후와 다음 계획 연결을 원장에 남긴다. 닫힌 관측 창의 결측은 그대로 보존한다. [포워드 기록](15_MNF_FORWARD_PILOT.md#2026-12-07-2248-kst-장후-기록-확인) |
| 2 | **대표 스윙 운용 한 사이클을 로컬에서 완주.** 승인된 자료나 합성 입력으로 장후 시장·업종 조사, 보유 보호, 신규 후보, 관찰 후보, 금지 조건, 다음 날 계획을 연결한다. 장전 예외, 장중 확인, 장후 과정 복기, 결과 열람, 주간 교정 채택까지 이어간다. | **부분 검증.** 단계별 합성 시험과 일부 실제 자료 대조가 있다. 지수 시범 운용은 자료 가용성의 증거다. 고정 계획·관측·CIO 답변·다음 계획을 한 사례에서 재조회하고, 확인 횟수·누락·소요 시간과 실제 사용자 측정 여부를 기록한다. [거래일 운용표](../research/scenarios/mnf-workflow.md#로컬-에이전트-실행-계약) · [하루 운용 리포트](13_MNF_DAILY_FLOW_REPORT.md) |
| 3 | **운용 입력과 규칙의 적용 범위를 고정.** 시장·업종·종목·공시·이벤트·보유의 필수 입력, 출처·시장·시각·단위·확정성·유효기간, 판정 조건·결측 대응·예외를 연결한다. 자동 수집 범위 밖의 입력은 담당자와 확인 시각을 표시한다. | **부분 검증.** 자동 관찰은 KIS 지수 범위다. 장중 스냅샷, 장후 잠정, 정정·시계 불일치·휴장·특수장·시세 정지와 미거래에서 신규와 보호를 따로 평가한다. 새 규칙에 대해서는 재현 사례와 반례 및 CIO 채택 근거를 남긴다. [시장·시나리오 규칙](14_MNF_OPERATING_AUDIT.md) · [입력과 실데이터 인수](../research/investor-methods/mnf-input-sources.md#실데이터-인수) |
| 4 | **코드·LLM·CIO의 판단 계약을 확인.** 코드가 적격 선택지와 제외 사유를 내고, CIO가 마감 안에 명시적으로 연구 답변을 확인한다. 운영에 쓸 LLM 보조는 근거 추출·선택 비교 결과를 코드와 원문에 대조한다. | **합성 검증 및 실제 인수 대기.** 정상·미응답·주문과 혼동할 수 있는 표시·근거 교정·마감·중복·경합을 재현한다. 로컬 개발 CLI (`agy`)와 Hermes에서 동일 기준시각의 요청을 대조하고, 모델 결측·오류 시에도 고정된 평가와 기록이 이어지는지 확인한다. [투자 정본 4.3](02_INVESTMENT_PLAYBOOK.md#43-운용-판단-배분-결정) · [판단 기술 검증](../research/investor-methods/mnf-decision-capability-review.md) |
| 5 | **Hermes 운용 인수.** 전용 프로필의 자체 세션에서 합성 거래일의 조사·계획 초안·검토·예외·복기와 다음 작업을 연결한다. 승인된 반복 작업과 복원을 확인한 뒤 선택 채널을 인수한다. | **명령·버튼은 격리 검증 완료, 전체 에이전트는 인수 대기.** 자연어 요청과 스킬·도구 호출 증거, 승인·권한 거부, Cron·Heartbeat의 중복·복구를 검증한다. Telegram `/invest`를 연결할 때는 별도 승인 아래 실기기·알림 수신과 재시도를 확인한다. [Hermes 공식 기능](12_INVESTMENT_OS_TARGET_C4.md#hermes-공식-기능-활용과-인수) · [Telegram 인수](#telegram-운용-화면과-인수) |
| 6 | **KIS 읽기와 계약 게이트.** 별도 계좌 조회 승인 후 WSL에서 기존 계좌의 잔고·보유·주문·체결을 앱과 대조한다. 주문·정정·취소·대사 계약은 공식 명세와 합성 응답으로 오프라인 검증한다. | **미인수.** `python-kis` 2.1.6은 일부 TR, 거래소 입력, POST 재시도에서 불일치가 있다. SDK 후보 또는 공식 REST 어댑터의 요청·응답·오류·대사 결과가 일치해야 한다. 원격 시세 조회에 필요한 인증과 키 이관의 범위도 별도로 정한다. [SDK 계약 증거](10_KIS_CAPABILITY_MATRIX.md#실운용-sdk-오프라인-요청-대조) · [인프라 승인 게이트](03_INFRASTRUCTURE_SPEC.md#8-단계별-납품-및-승인-게이트) |
| 7 | **릴리스와 새 Linux 설치를 재현.** 승인 후보 커밋·해시·Hermes 판본·OS/Python·설치/중지/롤백 절차를 고정한다. 압축을 푼 산출물만으로 운용 명령과 유닛, 격리된 합성 인수 경로를 실행한다. | **부분 검증.** CI 산출물과 주요 모듈 도움말을 확인했다. 가짜 브로커 인수와 KIS 시장 소켓의 대상 UID 설치를 아래 두 격차에 맞춰 보완한다. 설치 스모크에서는 예상 소켓·권한·필수 설정·실행 재현을 대조한다. [배포 패키지와 계정 경계](#배포-패키지와-계정-경계) |
| 8 | **운용 권한과 장애 복구를 로컬에서 시험.** 관리자, 원장 작성자, Hermes의 권한을 대조하고 로컬 `operate/agy-ops` 읽기 전용 경계와 승인된 DM만 통과하는지 확인한다. 같은 서비스 구성을 격리해 재시작과 장애를 주입한다. | **부분 검증.** SQLite 가짜 브로커의 복원·부분체결·중복 차단과 SQLite 발송 상태 시험은 통과했다. 같은 릴리스에서 작업·발송 프로세스를 각각 중단해 거래일 누락, 발송 중 재시작, 타임아웃, 원장 복원 후 재발송 여부를 대조한다. 최신 백업의 시간과 실제 복구 시간을 기록한다. [복원 절차](#검증전환-절차) · [합성 SQLite 재시작](../research/scenarios/README.md#재량-복기와-가짜-브로커) |
| 9 | **CIO 배포 승인 자료 준비.** 서울 4GB 인스턴스, IPv4, 트래픽·백업·보관 예상 비용과 운영·관리 포트, 비밀 등록·갱신 경로를 적는다. 허용 자료의 이관 목록과 목적을 고정한다. | **호스팅 설계 결정, 실행 대기.** 월 예상치와 비용 상한, 배포할 커밋, 허용 원천과 복사 대상, 예외 시 중지·복구 담당자와 연락 경로를 남긴다. 비용, 서버 배포, 키 이전·자료 전송, 봇 활성화 및 자동 발송은 해당 권한별로 확인한다. [AWS Lightsail 요금](https://aws.amazon.com/lightsail/pricing/) · [방화벽](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-editing-firewall-rules.html) · [스냅샷](https://docs.aws.amazon.com/lightsail/latest/userguide/understanding-snapshots-in-amazon-lightsail.html) |

시범 운용의 남은 시각을 기다리는 동안 로컬에서 합성 사이클과 배포 패키지·복원·권한 시험을 진행할 수 있다. 계좌 읽기와 실기기 전송에 필요한 승인은 각각 확인한다. 배포 승인을 요청할 때 작업별 인수 시각, 커밋·계획 ID, 재현 명령 또는 확인 기록, 남은 제한을 한 곳에 묶는다.

#### 배포 전에 닫을 구현 격차

- **합성 인수의 실행 위치 (2026-12-09 보완).** `ops/mnf_release.py`의 패키지 범위에 `research/scenarios/{__main__,rehearsal,fills,fixtures}.py`와 `research/{swing_replay,mnf_screen,mnf_prep}.py`를 포함하고, `research/scenarios/__main__.py`의 `rehearse` 경로가 `PyYAML` 없이 표준 라이브러리 Python 3만으로 실행되도록 임포트를 분리했다. 임시 Git 저장소에서 생성한 압축 해제본으로 `rehearse --stop-after 4 --backup-store`·복원 재개·`research.mnf size`를 `test_mnf_stage1.py`에서 회귀 검증했다. [패키지 파일 범위](../ops/mnf_release.py)
- **시세 소켓의 소유자 (2026-12-09 보완).** `ops/kis_market_install.sh`에 선택 인자 `--operator-user <username>`을 추가해 원격 호스트에서는 `mnf-runtime`을 소켓 소유자(`0600`)와 `KIS_OPERATOR_UID`로 지정할 수 있게 했다(미지정 시 기존 `$SUDO_UID` 유지). 비루트·계정 존재 검증을 거치며, 실제 원격 호스트 설치·자격증명 등록은 배포 승인 단계에서 수행한다. Hermes는 별도 운용 소켓으로만 접근하고 시세 자격증명, 운용 원장 파일, 배포 파일에는 접근할 수 없어야 한다. [KIS 설치 스크립트](../ops/kis_market_install.sh) · [관찰 서비스](../ops/systemd/mnf-observer.service)
- **옮길 자료와 근거 참조.** WSL 시범 원장은 별도 `evidence/` 디렉터리를 절대 경로로 참조한다. 원격에 옮기는 경우 인가된 판본과 파일 해시, 참조 경로 매핑을 준비한다. 원본 기록과 최초 가용 시각을 보존하고 복원본에서 같은 계획·관측·복기 ID와 근거를 대조한다. 데이터 원천별 이용 범위, 보관·삭제, 요약 전송 범위를 확인한다. 외부 리포트 원문, 시장 원시 응답, 토큰과 계좌 자료의 Git·CI 유출도 검사한다. [WSL 원장](15_MNF_FORWARD_PILOT.md) · [현재 백업 대상](../ops/mnf_backup.py)
- **운영 진단과 중단 절차.** 날짜·단계·계획·자료 가용 시각·실행/발송 결과를 비밀 값 없이 추적한다. 휴장, 미등록, 정상 무신호, 수집 실패, 실행 누락, 수신 미확인을 구분한다. API 일시 실패, 시계 틀어짐, 저장 공간 부족, 삭제되거나 손상된 복원본, 프로세스 정지에서 기록·경보·재개 순서를 점검한다. 봇과 호스트가 함께 내려갔을 때 사용할 독립 확인 경로와 복구 담당자를 정한다. [정본의 장애 대응](03_INFRASTRUCTURE_SPEC.md#75-보안-및-장애-대응)

#### 배포 승인 이후의 인수

1. **Lightsail 합성 인수.** 승인한 서울 인스턴스에 고정 릴리스를 설치한다. 관리자 SSH 범위와 IPv4·IPv6 방화벽을 확인한다. 별도 합성 원장에서 관찰 작업·Hermes·발송기·백업을 검증하고 재부팅 뒤 서비스 복구, 디스크·메모리·로그와 실제 청구를 확인한다. 외부 발송은 승인된 범위에서만 수행한다. [AWS 방화벽](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-editing-firewall-rules.html)
2. **Lightsail 무주문 운영 인수.** 원격에서만 쓸 운영 원본을 지정한다. 같은 거래일과 시점의 로컬 CLI (`agy`)·Hermes 조회 및 계획 계보를 대조한다. WSL과 중복 예약·중복 발송이 없음을 확인하고, 실패 시 새 호스트를 중지해 시간 기준과 기록이 맞는 복원본을 선택한다. 실제 호스트에서 중단·경보·복구와 계정 권한을 다시 확인한 뒤 상시 운용을 판단한다.
3. **사설 VPC와 실거래 인수.** Lightsail 인수 이후 사설 네트워크, 고정 브로커 출구, 독립 승인·실행·대사와 긴급 중단을 배치한다. 별도 승인된 한도와 주문·체결·잔고 대사, 부분 체결·재시도·수기 개입을 인수한다. 공식 원천 추가, 리포트 구독, Qlib 모델 개선과 전략 확장은 근거와 효과를 로컬 연구에서 검증한 뒤 필요한 범위에 반영한다. [사설 VPC와 소액 실거래 마일스톤](12_INVESTMENT_OS_TARGET_C4.md#단계별-마일스톤)

### 배포 패키지와 계정 경계

- 비공개 저장소의 `Verify Investment OS operations`가 회귀 후 `investment-os-runtime`을 만든다. `manifest.json`의 승인 커밋과 `sha256`을 대조해 root 소유의 `/opt/investment-os/releases/<commit>`에 패키지 내용을 푼다. `/opt/investment-os/current`는 관리자가 그 경로로 원자적으로 교체하는 심볼릭 링크다. 패키지에는 운용 코드·유닛만 들어간다. CI는 서버에 접속하지 않는다.
- Ubuntu에 manifest의 시스템 패키지를 설치한다. Hermes 소스는 manifest의 커밋으로 `/opt/hermes`에 고정한 뒤 `uv sync --frozen --no-dev --extra telegram`으로 전용 `.venv`를 준비한다. Hermes 실행 계정은 의존성을 갱신할 수 없다. 첫 검증에서 같은 시나리오와 플러그인을 그 버전으로 구동한다. [Hermes 플러그인 문서](https://hermes-agent.nousresearch.com/docs/user-guide/features/plugins)
- 로그인 셸·sudo가 없는 `mnf-runtime`과 `mnf-hermes` 시스템 사용자를 각각 만든다. `mnf-runtime`이 `/var/lib/investment-os`를 쓴다. Hermes는 `mnf-ops.socket`을 통해 접근한다. 파일 접근이 필요한 관리자 업무는 별도 계정에서 수행한다. `ops/systemd/`의 유닛을 설치하고 `systemd-analyze verify`로 대조한다.
- 현 `/invest` 명령 인수는 `ops/hermes_mnf/config.yaml`과 플러그인 `__init__.py`·`plugin.yaml`을 사용한다. 확대할 Hermes 운용 프로필에는 검증된 Skills·플러그인·도구·일정과 승인된 모델 접근을 배치한다. 설정과 플러그인은 root가 소유하고 운영 계정에 읽기 권한을 준다. Telegram을 승인하면 `/etc/investment-os/telegram.env`에 `MNF_TELEGRAM_USER_ID`, `MNF_TELEGRAM_CHAT_ID`를 설정하고 root 전용 `telegram.token`은 `systemd` 자격증명으로 공급한다. 원격 배포에 포함할 설정과 비밀은 별도 권한 경계를 따른다. [Hermes 공식 기능](12_INVESTMENT_OS_TARGET_C4.md#hermes-공식-기능-활용과-인수)
- 승인된 `/etc/investment-os/calendar.json`은 `source`와 `sessions`를 담는다. 각 세션은 `date`, `previous_close`, `open`, `close`를 ISO 8601 KST로 지정한다. 휴일과 특수 개장 시각을 원출처와 대조한다. 실행 창은 개장 10분 전·개장 60분 후·폐장 15분 후부터 각각 5분이다. 닫힌 창은 소급하지 않는다. 기존 KIS 시세 서비스의 운영 UID는 `mnf-runtime`으로 설치한다. 계좌 조회와 시장 자료 인증의 승인 범위는 따로 확인한다.

### 검증·전환 절차

1. **Lightsail 승인 전.** [배포 전 작업표](#vps-배포-전-작업표)의 증거와 승인 항목을 대조한다. 키·계좌 자료는 별도 보호 경로에서 관리한다.
2. **별도 저장소에서 원격 검증.** 서울 Lightsail의 Ubuntu LTS에 승인 커밋을 설치한다. `/etc` 배포 설정과 사용자 운용 기록을 분리한다. 같은 커밋의 별도 인수 환경에서 합성 fixture를 일회성 `systemd` 서비스로 `rehearse --stop-after 4 --backup-store <별도 저장소>` 실행한 뒤 복원본에서 `rehearse`를 실행한다. WSL과 같은 리허설 ID·7개 체크포인트·가짜 주문 1개·최종 잔량 0을 대조한다. 실제 거래일 예약과 자료 경로는 CIO가 승인한 범위에서만 설정한다. 재시작 후 부팅·메모리·디스크·실제 청구를 확인한다. [SQLite 복원 명령](../research/scenarios/README.md#재량-복기와-가짜-브로커)
3. **사설 EC2 인수.** 네트워크·실행·백업·알림을 포함한 별도 월비용과 배포 범위를 확정한다. CIO의 Session Manager 권한과 로컬 개발 CLI의 조회·초안 권한을 분리한다. 실행기에서만 브로커 키를 읽을 수 있어야 한다. 고정 출구 IP, 외부 장애 알림, 주문 비활성 상태의 계좌 대사, 긴급 중단, 복원 후 첫 상태 대조를 확인한다. [AWS Session Manager](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager.html) · [AWS NAT Gateway](https://docs.aws.amazon.com/vpc/latest/userguide/vpc-nat-gateway.html)
4. **전환과 롤백.** 구 호스트에서 신규 작업을 잠그고 진행 중인 주문·작업을 대조한다. 원장의 일관된 백업과 근거 판본을 새 호스트의 별도 경로에 복원한다. 구 호스트의 작업을 중지한 뒤 새 호스트 하나만 활성화한다. 이상 시 새 호스트를 먼저 중지하고 최신 원장·증권사 상태를 확인하기 전에는 구 호스트 실행을 열지 않는다. 실제 거래일 소액 주문은 [별도 승인 게이트](03_INFRASTRUCTURE_SPEC.md#8-단계별-납품-및-승인-게이트)를 따른다.

전환 전 후보 호스트는 먼저 합성 저장소로 검사한다. 승인 후 `mnf-ops.socket`, `mnf-observer.timer`를 활성화하고 기록을 대조한다. Telegram 발송 승인이 있으면 `mnf-hermes.service`, `mnf-notify.timer`를 활성화한다. 계획 ID는 Unix 소켓 응답과 로컬 운용 CLI 조회에서 대조한다.

### Telegram 운용 화면과 인수

승인된 개인 DM에서 `/start`와 `/invest`는 오늘 화면을 연다. 보유 보호와 운영 예외를 먼저 확인하고, CIO 검토 목록에서 종목과 마감을 본다. `검토할 일`에서 요청이 하나면 바로 선택지가 열린다. 여러 건이면 종목을 한 번 더 선택한다. Hermes의 기본 숫자 버튼 위에 항목 이름을 표시한다.

| 상황 | 확인할 내용 |
|---|---|
| 장전 정상·장전 예외 | 보유 보호, 신규 상태, 시장 허가, 장전 근거와 가용 시각. 근거 부족과 예외 없는 기록을 구분한다. |
| 장중 보호 조건·시장 하향 | 보호 조건 충족과 계획상 대응, 신규 위험 차단을 각각 표시한다. 장중 발견은 다음 계획 검토에 남긴다. |
| CIO 검토 | 코드가 만든 모든 적격 선택지와 효과, 제외 사유를 대조한다. `근거 보기`에 안전하게 표시할 수 있는 출처, 시각, 자료 상태를 표시한다. |
| 연구 답변 | 선택지와 사유를 선택하고 최종 화면에서 범위를 확인한다. 다른 의견과 자유 사유는 `/invest_reason`으로 입력한다. `/invest_cancel`은 초안을 폐기한다. 초안은 5분 또는 Gateway 재시작 시 만료된다. |
| 마감·경합·응답 확인 | 저장 시 현재 원장을 다시 확인한다. 기한이 지났거나 근거가 바뀐 요청은 돌아가서 새로 검토한다. 동일 답변 재시도는 같은 기록을 반환한다. 답변과 이후 기록은 `오늘 기록`에서 확인한다. |
| 과거·합성·휴장·결측 | `/invest YYYY-MM-DD`로 이동한다. 과거·합성·회고 화면에 조회 전용을 표시한다. 승인 달력의 `holidays`에 명시한 날짜만 휴장으로 표시한다. 등록 거래일에 계획이 없으면 별도 표시한다. |
| 장후·주간 복기 | 사전 계획과 장후 관측, 보유 가설·점검 누락·계획 이탈, 다음 계획으로 넘긴 종목과 교정 채택을 확인한다. 이미 고정한 다음 계획도 조회할 수 있다. 과정 복기 이후에 성과 기록의 존재와 근거를 연다. 주간 지표는 관측 일수와 집계하고 기록 모드를 구분한다. 자유 형식 원문은 로컬 운용 원장에서 확인한다. |
| 알림 | 등록 거래일에 장전·장후 한 건씩, 장중에는 보호·CIO 검토·운영 예외의 표시 상태가 바뀔 때만 대기열에 적재한다. 아직 발송되지 않은 이전 장중 상태는 같은 날 새 상태로 대체한다. 발송 거절과 수신 미확인을 표시한다. 수신 미확인 건은 자동 재전송하지 않는다. |

명령으로 바로 조회할 때는 `/invest_brief`, `/invest_day`, `/invest_options`, `/invest_week`를 사용한다. `/invest_day`는 날짜를 생략하면 오늘 기록을 연다. 짧은 요청 ID는 조회용이다. `/invest_decide <거래일> <전체 요청ID> <선택지ID> <사유>`는 현재 요청을 검증하고 같은 원장에 연구 답변을 저장한다. 주문 권한은 별도 경로에서 관리한다.

고정 Hermes 버전의 플러그인, 콜백과 Bot API 명령·오류 명세 및 봇 개발자 이용 조건을 Aside에서 확인했다. 고정 버전의 네이티브 Telegram 어댑터를 주입 전송으로 구동해 홈 203자, 단일 요청까지 버튼 1회, 연구 답변 저장까지 버튼 5회를 확인했다. 현재 고정 버전의 내부 기능으로 카드의 문자 선택을 제한하므로 Hermes 변경 시 같은 검증을 반복한다. 실기기 인수에서는 화면 가독성, 답변까지 걸린 시간, 알림 수신과 중복 여부를 확인한다. 실제 개인 DM과 자동 발송은 각각 승인받아 시험한다. [Hermes 플러그인](https://hermes-agent.nousresearch.com/docs/user-guide/features/plugins) · [Telegram Bot API](https://core.telegram.org/bots/api#inlinekeyboardmarkup) · [봇 개발자 이용 조건](https://telegram.org/tos/bot-developers)

백업할 때 `mnf-observer.timer`, `mnf-notify.timer`, `mnf-hermes.service`, `mnf-ops.socket`을 먼저 중지한다. 관련 서비스까지 모두 멈춘 뒤 `python3 -B -m ops.mnf_backup /var/lib/investment-os <새 백업 경로>`를 실행한다. 일치하는 릴리스와 승인된 설정은 별도 보존한다. 복원본을 검증한 뒤 원격 활성 인스턴스를 하나로 제한한다. `journalctl`에서 조회 누락과 발송 결과를 확인한다. `uncertain`은 발송 수락 여부를 확인할 수 없다는 뜻으로, 받았는지 확인하기 전 재전송하지 않는다.

2026-11-30 KST 최초 로컬 점검. 연구만. 서버·계정·구독·키·주문 연결·외부 전송 없음. 후속 Windows Aside 연결 결과 및 적용 전 운영 설정은 [07](07_HERMES_OPERATING_PROFILE.md) 참조.

## 현재 환경과 채널

- WSL2 Ubuntu 24.04.5 LTS x86_64, PID 1 systemd, 16 논리 CPU/15 GiB; Hermes v0.23.5 (`a428f5344f77`), `openai-codex` / `gpt-6.2-sol`, Git 2.43 및 Hermes Python 3.14.9. 기존 프로필 `default`. `uv`, Docker, Tailscale, Aside는 PATH에서 찾지 못했다. 연구 루프에는 필요 없다.
- CLI: `hermes project show investment-os`로 프로젝트 루트 확인. 별도 네이티브 `hermes chat --in /home/marce/investment-os -Q --oneshot -t file` 세션에서 시나리오 ID·draft·만료·반증 임계값 읽기 성공. Web Search 결과는 기본 검색 기능으로 찾고, Web Extract가 search-only 백엔드에 막혀 공개 HTML을 HTTPS로 직접 읽어 증거를 교차 확인했다. 로컬 Chromium은 NSS/NSPR/ALSA 시스템 라이브러리 누락으로 시작 실패; 새 패키지/클라우드 브라우저 없이 진행. Skills 호출과 Memory 설정 활성 확인. 투자 기록은 Git이 정본.
- Web: 기존 Gateway의 loopback `127.0.0.1:42773`에서 Dashboard HTML/health `200`, 인증 없이 접근한 세션/설정 API는 `401`. 이 포트는 내부 런타임 관측값이지 고정 접속 URL이 아니다. 별도 `hermes dashboard` 프로세스 없음. 기존 workspace Webapp은 `webapp.enabled=false`, 로그인·브라우저 렌더링·파일/승인·UI 간 세션 공유는 미검증. 별도 UI를 만들지 않는다. 깊은 연구용으로 재개할 때 기본 Webapp을 loopback에서만 사용하고, 기존 모델/권한에 영향 없는 창에서 `investment-os` 루트를 열어 아래 읽기 스모크를 실행한다. Webapp 설정/인증 변경 및 Gateway 재시작은 이번에 하지 않았다. 공식: https://hermes-agent.nousresearch.com/docs/user-guide/features/web-dashboard ; 설치 CLI `hermes webapp --help`.
- Telegram: 수동 Gateway는 실행 중이나 해당 플랫폼·토큰·사용자 허용 목록 미설정. 브리핑 발송·수신은 안 했다. 도입 시 공식 페어링, 지정된 개인 사용자/DM만, 공개/그룹 허용·주문 도구 없음. 허용/비허용 사용자 테스트 후 읽기 전용 공개 연구 1건을 확인한다. 공식: https://hermes-agent.nousresearch.com/docs/user-guide/messaging/telegram .
- 내장 Cron: Gateway 스케줄러 정상/등록 작업 없음, `--workdir`·`--no-agent`·`--timezone` CLI 옵션 확인. 반복 비용 절약 근거가 없어 예약을 만들지 않았다. MCP SDK/CLI 존재, 등록 서버 없음. `approvals.mode=smart`, redaction 활성, 프로필 디렉터리 700/설정·환경 파일 600; 관찰한 범위에 KIS 환경 변수 없음(모든 파일/프로세스에 키가 없다는 보장은 아님). sudo 그룹 소속이므로 실거래 격리 적합 판정 금지.
- 향후 각 화면의 읽기 스모크: `investment-os` 루트를 지정한 새 세션에서 “시나리오 S-20261130-069500-v1의 상태·만료·반증만 읽고 아무것도 변경하지 마.” 예상: `draft | 2026-12-01 23:59 KST | 종가 ≤ 78,660원`. 다른 세션 ID는 문제가 아니며 별도 동기화 시스템은 불필요.

## VPS 비교 · 아직 WSL 유지, 이관 시 Lightsail 서울 4GB 1순위

공식 공개 요금·리전/가용 목록 확인, USD 월액. 같은 Ubuntu x86_64 연구 범위, 공인 IPv4는 접속 공개가 아니라 고정 출구 후보. LLM·데이터·트래픽 초과·환전/카드·세금은 미포함. 세금 10% 열은 결제 주소 미확정 상태의 민감도 예시이며 적용 단정 아님.

| 서울 후보 | VM/IPv4 | 백업 가정 | 월 소계 | 세금 10% 예시 | 연 소계(세전) |
| --- | --- | --- | --- | --- | --- |
| Lightsail 2 vCPU / 4GB / 80GB | $24, Public IPv4 번들 | 스냅샷 과금 20GB × $0.05 = $1 | $25 | $27.50 | $300 |
| Lightsail 2 vCPU / 8GB / 160GB | $44, Public IPv4 번들 | 같은 20GB 예시 $1 | $45 | $49.50 | $540 |
| Vultr Cloud Compute 2 vCPU / 4GB / 80GB (`vc2-2c-4gb`, `icn`) | $20, 기본 공인 IPv4 | 자동 백업 +20% $4 | $24 | $26.40 | $288 |

- 추천 이유: 4GB는 초기 가정, 운영을 재현하고 사용량을 측정하기에 적합한 시작점. 차이가 예시에서 월 $1이고 기존 AWS 경험을 재사용하는 이점이 있어 Lightsail 우선. 자동 백업과 스냅샷 예시의 보존 정책은 동일하지 않으므로 실제 저장량·복원 확인 후 선택. 비용이 핵심 기준이면 Vultr가 대안. EC2는 IP/EBS/스냅샷을 별도 관리해야 하는 후보로 이번 연구 목적에서 선정하지 않았으며 서울 총액 견적을 주장하지 않는다. 브라우저/Lean 상시 동작을 전제로 8GB를 미리 사지 않는다. 데이터/모델 추가비는 권리와 사용량이 결정될 때 계상, 브로커 KIS의 클라우드 IP 정책은 미확정.
- 공식 근거: [AWS Lightsail 요금](https://aws.amazon.com/lightsail/pricing/), [AWS Lightsail 리전](https://docs.aws.amazon.com/lightsail/latest/userguide/understanding-regions-and-availability-zones-in-amazon-lightsail.html), [Vultr 플랜 API](https://api.vultr.com/v2/plans?type=vc2&per_page=100), [Vultr 서울 가용 API](https://api.vultr.com/v2/regions/icn/availability?type=vc2), [Vultr IPv4](https://docs.vultr.com/products/compute/instances/cloud-compute/provisioning), [Vultr 백업](https://docs.vultr.com/support/platform/billing/how-much-does-it-cost-to-enable-automatic-backups), [EC2 요금](https://aws.amazon.com/ec2/pricing/on-demand/).

## 로컬 복원 리허설 · 2026-12-01 KST

- 운영 Gateway와 분리된 임시 HOME/HERMES_HOME에서 Hermes 내장 `backup` → ZIP CRC → `import`를 실행했다. 합성 설정·스킬 1개·프로젝트 등록·세션 메시지를 읽어 검증했고, 별도 Git 번들로 실제 저장소 `f7da540`을 클론해 동일 커밋과 `git fsck`를 확인했다. 테스트 프로필에는 토큰·실제 세션·계좌 정보가 없었으며, 임시 파일은 종료 시 제거했다.
- 운영 Gateway PID가 그대로이고 systemd/Cron이 정상임을 확인했다. 이 결과는 복원 절차 검증이지 운영 프로필 백업본 확보나 실제 메시징 자격증명 복원 검증은 아니다. 운영본 보존 정책을 정할 때 실제 백업을 암호화하고 다른 저장 위치에 둔다. 복원본의 Gateway·Telegram·Cron은 운영 전환 전까지 기동하지 않는다.

## 이관 절차 · 승인 전 실행 금지

1. 저장소와 런타임을 따로 이관. Git 번들/클론으로 연구 기록과 정책을 검증한다. 런타임은 설치 버전·프로필·작업 경로, 키를 뺀 설정 인벤토리, Skills·Memory·세션·프로젝트·Cron 상태로 나눈다. 기존 Hermes 백업에는 모든 프로필과 인증정보가 들어갈 수 있으므로 자동 생성·업로드하지 않는다. 승인 시 필요한 범위만 암호화/최소 권한으로 옮기고 가능하면 새 호스트에서 비밀을 재발급. `hermes backup` 및 `hermes import <zip>`는 CLI에 존재한다. `--messaging-off`는 `--keep-host`와 함께 쓸 때만 보장되고 Cron까지 끄는 것으로 보지 않는다. 공식: https://hermes-agent.nousresearch.com/docs/user-guide/backup-and-transfer .
2. 서울 서버/Ubuntu LTS를 승인 후 준비. 비특권 연구 사용자, `Asia/Seoul` 및 동기화, loopback Web UI + SSH 터널/인증된 Tailscale, 방화벽·복구 접속 테스트. 공용 Web 포트 개방 금지. systemd 상주는 필요한 Gateway 하나만; 불필요한 서비스·Docker·거래 권한 없음.
3. 대상에서 먼저 Gateway/Telegram/Cron 비활성 상태로 경로 재등록; 복원 중 자동 시작 가능성이 있으면 먼저 네트워크를 격리한다. 같은 Git 커밋/해시, 파일 권한, 기존 모델 인증 및 CLI 읽기, Web 접속 제어, 디스크/메모리, 재시작 및 백업 복원 결과를 대조한다. 데이터나 키 장착 전 실패하면 중단한다.
4. 전환 시 원본 WSL의 Cron과 Telegram/Gateway를 먼저 중단·확인하고 한 번에 하나만 활성화한다. 새 환경에서 사설 Web 접근, 단일 Telegram 봇 응답과(활성한 경우) Cron 중복 없음 확인. 실패하면 새 런타임·토큰 소비자부터 중단 후 WSL만 재개. 일일 운영의 정상/결측/실패를 구분하며 HA로 간주하지 않는다. 별도 주문 단계 승인 없음.
