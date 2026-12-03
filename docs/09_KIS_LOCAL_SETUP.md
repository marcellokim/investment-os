# 09 · KIS 로컬 설치와 연결 상태

확인일: 2026-12-01 KST. 사용자 보유: **KIS 실전 계좌와 APP KEY/SECRET, 모의 계좌 없음**. 키는 사용자 로컬 숨김 프롬프트에서만 입력했으며, Hermes에는 전달하지 않았다. 키 저장 파일은 만들지 않았다. 계좌 조회, 모의/실주문, 새 유료 서비스, Gateway 재시작은 하지 않았다. 02·03의 주문/격리 기준은 그대로다.

## 운영 Hermes 연결

- **`kis-strategy` 활성 등록.** KIS 공식 Backtester에서 프리셋 목록, 지표 목록, 프리셋 YAML, 인라인 YAML 검증만 노출한다. 별도 환경에서 외부 네트워크 차단·환경 변수 제거 상태의 stdio로 실행하며 주문·백테스트 실행·최적화 도구나 키는 없다. 공식 프리셋 10개, 지표 80개, 공식 YAML 검증과 파일 경로·재귀 alias 거부를 실제 MCP로 확인했다. 운영 프로필 등록과 `hermes mcp test kis-strategy`도 통과했다. 기존 Telegram 대화의 도구 목록은 `/reload-mcp`로 갱신한다. CLI 테스트만으로 현재 Gateway 대화 갱신을 단정하지 않는다.
- **KIS 우선:** TradingView 설정은 비활성으로 보존한다. 사용자 재개 요청 전에는 OAuth·결제·데이터 조회를 하지 않는다. 공식 Trading MCP는 조회와 주문이 같은 분류 도구에 섞여 있어 키를 넣어 운영 Hermes에 연결하지 않았다. 아래 시세 검사의 성공은 Hermes에 브로커 권한을 준 것이 아니다.
- **Lean 로컬 실행 검증 완료:** 2026-12-02 KST, Docker rootless에서 고정 이미지와 공식 KIS 실행기로 합성 일봉을 처리하고 결과 JSON을 확인했다. 실제 일봉·전략·주문 및 운영 MCP 실행 도구는 별도다.
- **이전 계획:** AWS 이전 시 Secrets Manager를 쓰고, Hermes가 아니라 별도 KIS 실행 주체가 필요한 시크릿만 읽도록 설계한다. 이번에는 AWS 리소스나 시크릿을 만들지 않았다.

## Aside로 확인한 KIS 공식 포털

- [MCP 소개](https://apiportal.koreainvestment.com/tools-mcp): Code Assistant는 API 탐색·예제 생성, Trading MCP는 Open API 직접 호출이다.
- [Trading MCP](https://apiportal.koreainvestment.com/tools-trading): 시세·계좌·주문·정정취소를 포함한다. 포털의 Docker 가이드와 달리 [공식 저장소](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/MCP/Kis%20Trading%20MCP)에는 Linux stdio 경로도 있다.
- [툴킷 개요](https://apiportal.koreainvestment.com/toolkit-overview), [전략 빌더](https://apiportal.koreainvestment.com/toolkit-strategy), [백테스트 엔진](https://apiportal.koreainvestment.com/toolkit-backtest): Playground는 설계·YAML, Lean은 과거 검증, 주문 환경은 별도다. 로컬 웹앱 및 Backtester MCP의 검증 범위는 아래 실행 환경 항목 참조.

## 설치된 것과 검증 범위

- **KIS AI Extensions:** 공식 npm `@koreainvestment/kis-quant-plugin@0.1.0`을 `~/.local/share/investment-os/kis-ai-extensions-0.1.0/package`에 로컬 설치. npm 레지스트리 SHA-512 일치와 [공개 소스의 설치 CLI](https://github.com/koreainvestment/kis-ai-extensions/tree/104b87a8f0c2cd4c9e8073efa3de6ae46ff776a6)와 바이트 일치를 확인했다. tarball 전체가 현재 공개 HEAD와 동일한 것은 아니다. 패키지 설치 시 lifecycle 스크립트를 실행하지 않았다.
- **참조 저장소:** 같은 디렉터리의 `open-trading-api`를 공식 커밋 `f098dc73cd418042d74f3c09c8dc6b80ee50f6a0`에 고정했다. 공식 `init --agent codex`와 `doctor --agent codex`를 네트워크가 차단된 진단 환경에서 실행했다. 파일 설치와 진단이 종료 코드 0이었고 스킬 9개 및 설정 파일을 확인했다. 이 Codex 형식 스캐폴드는 참조 저장소 안에만 있으며 Codex 프로그램을 설치하거나 실행하지 않았다. 진단상 Docker·백테스트 서버·인증 없음은 예상된 상태다.
- **Hermes:** 공식 설치기는 Hermes를 대상으로 지원하지 않는다. 현재 프로필에는 `kis-research-toolkit`을 별도 연구 스킬로 등록하고 활성 목록과 본문을 확인했다. 기존 `kis-code` 문서 검색 MCP와 공식 YAML·예제에 연결하는 지침만 포함한다. 주문 스킬·인증 명령·타 에이전트 승인 훅은 가져오지 않았다. TradingView 비활성 유지(도입 보류).
- **KIS Trading MCP:** 공식 고정 소스와 `uv.lock`의 전용 Python 3.12 환경을 `~/.local/share/investment-os/kis-trading-mcp-f098dc7`에 설치. 일회용 HOME·작업 디렉터리·차단된 네트워크에서 stdio `initialize`/`list_tools`를 실행해 `domestic_stock`, `domestic_futureoption`, `domestic_bond`, `overseas_stock`, `overseas_futureoption`, `elw`, `etfetn`, `auth` 분류 8개를 확인했다. **8개는 주문/조회 겸용 분류 도구의 발견이지, 시세·계좌·거래 호출 검증이 아니다.** 현재 Hermes 운영 프로필에는 등록하지 않았다. 소스가 실행 시 `main`에서 코드를 내려받아 호출하고 환경에 따라 사용자의 HOME에 키 설정을 쓴다. 따라서 도구 이름만 허용하는 것을 조회 전용 보안 경계로 보지 않는다.

## KIS 연구 앱 실행 환경

- 별도 로컬 설치 경로: `~/.local/share/investment-os/kis-research-apps-f098dc7`. 공식 고정 커밋에서 Strategy Builder와 Backtester를 설치했다. Python 환경과 `uv.lock`은 앱별로 별도 유지하며 Backtester는 공식 코드의 FastMCP import가 작동하도록 `mcp<2`로 제한했다. 프론트엔드 두 빌드와 운영 의존성 `npm audit --omit=dev`를 확인했다. 패키지 변경은 실행용 사본에만 적용했다.
- 앱별 격리 네트워크에서 루프백으로 `/builder`, `/backtest`, 프론트엔드의 `/api/health` 프록시, 백엔드 프리셋 목록 응답을 확인했다. 임시 HOME의 테스트용 비밀 없는 설정만 사용했다. 테스트 후 서버를 내렸다. 사용자 브라우저 렌더링, Lean 실행, 실제 일봉, 브로커 인증·거래 검증과는 별개다. 공식 Backtester MCP는 격리 stdio에서 11개 도구 발견과 프리셋 호출을 확인했다. 실행 도구는 운영 Hermes에 붙이지 않았다.
- Lean 메타데이터는 QuantConnect 공식 커밋 `c1c7ef32ed2cbcf65c7b81ad73d7f70bce97a3fb`에서 가져왔다. KIS 공개 KOSPI·KOSDAQ 종목 마스터도 받았다. 공식 스크립트가 동일 코드 `200030`에 서로 다른 이름을 생성하여 두 행을 별도 `symbol-properties-krx-conflicts.csv`에 보존하고 활성 메타데이터에서는 제외했다. 현재 파일은 종목 마스터·거래시간·심볼 속성만 준비된 상태이며 역사 일봉이 아니다.
- Docker Engine 29.10.1과 rootless extras를 공급자 SHA-256과 대조해 `~/.local/share/investment-os/docker-rootless-29.10.1/bin`에 설치했다. 사용자가 `uidmap`, `iptables`, `slirp4netns`를 설치했고 필수 조건 검사를 통과했다. 프로젝트 전용 Unix 소켓으로 rootless Engine 및 `hello-world`의 네트워크 없는 실행을 확인했다. 서비스는 `systemd-run --user`로 필요한 때만 시작하며 자동 시작은 등록하지 않는다. `Type=notify` 때 RootlessKit의 자식 프로세스가 준비 신호를 보내므로 해당 전용 서비스에서 `NotifyAccess=all`을 지정한다.
- `bash ops/kis_lean_runtime.sh start|pull|check|smoke|stop` 중 한 동작을 선택한다. `pull`은 공식 `quantconnect/lean` Linux amd64 이미지를 다이제스트로 고정한다(레지스트리 레이어 약 14 GB). 실행용 복사본의 `LeanExecutor`는 해당 이미지로 고정하고 자동 pull·컨테이너 네트워크·Linux capabilities를 끄며 `no-new-privileges`를 사용한다. `smoke`는 빈 환경에서 합성 일봉 4건을 공식 변환기와 Lean에 통과시키고 실제 산출 JSON을 대조한다. 실제 시세나 매매 전략은 사용하지 않는다.
- 최초 엔진 검증은 `~/.local/share/investment-os/lean-results/kis-lean-smoke-60ho1dd9/projects/smoke/backtests/Algorithm.json`을 생성했다. `SmokeCloses=102,104,103,105`, 주문 0건, 실행 약 7초. Docker와 이미지는 `bash ops/kis_lean_runtime.sh check`, 엔진 재검증은 `bash ops/kis_lean_runtime.sh smoke`로 확인한다.

## 선택적 다음 검사 — 본인 PC에서 시장 시세 읽기 한 번

온보딩이 필요할 때만 사용자가 직접 WSL 터미널에서 실행한다. **실전 서버의 토큰 발급 1회와 KRX 종목 가격 조회 1회만** 한다. 예시 `005930`은 공식 샘플의 연결 검사 코드이지 매매 후보가 아니다. 실전 키를 모의 키로 넣지 않는다. [공식 시세 예제](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_price)와 [공식 인증 예제](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/kis_auth.py)의 계약을 사용한다.

```bash
cd /home/marce/investment-os
/usr/bin/python3.12 -I ops/kis_quote_check.py --live-quote-only --symbol 005930
```

- 키는 터미널의 숨김 프롬프트에서만 입력한다. Telegram·Hermes 채팅, 셸 인자, 환경 변수, 설정 파일에 넣지 않는다. 사용자 직접 실행만 허용한다. 토큰·키는 저장하거나 출력하지 않는다. 잔고·계좌·주문·정정취소 경로는 구현하지 않았다.
- 성공 기준: `status=ok`, 요청·응답 종목 일치, 양의 가격, `fetched_at_utc`. 반환 시각은 **조회 시각**, 거래소 체결 시각은 아니다. 장외에 이 검사가 성공해도 장중 실시간성이나 WebSocket 구독을 입증하지 않는다. 실패 출력엔 단계와 안전한 사유만 담기며 원시 응답은 출력하지 않는다. 연속 재실행하지 말고 정식 문서에서 토큰 정책을 확인한다.
- 이 코드의 계약과 실패 경로는 오프라인 테스트했다. **2026-12-01 23:23:24 KST 사용자가 자신의 터미널 출력으로 실전 KRX `005930` 가격 조회 성공을 확인했다.** 요청·응답 종목은 일치했다. WebSocket, 계좌, 모의/실주문은 확인하지 않았다.

- **기능 인수 검사(2026-12-02 KST):** 운영 `kis-code` 4개·`kis-strategy` 4개 실제 호출, Strategy Builder의 규칙 미리보기와 생성 Python 컴파일을 확인했다. 별도 네트워크·HOME·워크스페이스로 공식 Backtester MCP 11개를 호출했고, 합성 일봉으로 프리셋·YAML 실행, 결과 조회, JSON/HTML 리포트, 데이터 누락 실패 후 재시도, 배치 2건, 최적화 2조합을 확인했다. 실제 Lean 결과 JSON 7건은 각각 백테스트 내부 주문 2건을 기록했다. 증거: `~/.local/share/investment-os/lean-results/kis-mcp-acceptance-20261202/`. 거래 계좌 및 주문은 사용하지 않았으며, 운영 Hermes에는 Backtester 실행 도구를 등록하지 않았다.

## KIS 시세 전용 등록 — 현재가·실제 일봉·격리 Lean 검증

- 본인만 통제하는 Windows/WSL을 신뢰 경계로 사용한다. Unix 소켓에 연결된 별도 서비스는 로컬에서 APP KEY/SECRET을 호스트 키로 암호화해 보관하고 토큰은 메모리와 서비스 전용 상태 디렉터리의 암호화 캐시에서 재사용한다. 키에 증권사 조회 전용 권한이 있다는 뜻은 아니다. 요청은 서비스 코드가 시세·일봉으로 제한한다. Windows 관리자와 WSL root에 대해서는 별도 격리를 주장하지 않는다.
- **본인 WSL 터미널에서 한 번** `bash /home/marce/investment-os/ops/kis_market_enroll_local.sh`. 이 명령은 고정 설치본의 SHA-256을 root 전용 스테이징에서 재검증하고, sudo 승인 뒤 APP KEY와 APP SECRET을 숨김 입력으로 받는다. Chat, Git, 개발 Codex, Hermes 환경에 키를 주지 않는다. 첫 설치만 지원하며 기존 설치를 덮어쓰지 않는다. 설치 실패 시 이번에 설치한 파일과 소켓을 되돌린다. 격리 환경에서 테스트 자격증명으로 소켓 활성화, MCP health, 주문 요청 거부를 확인했다. 실제 관리자 설치와 인증은 사용자 입력 전까지 미검증이다.
- 2026-12-02 KST 사용자 최초 등록 후 운영 서비스·UID 1000 소켓 `0600`과 실전 REST `005930` 현재가를 확인했다. MCP stdio 호출로 08:21:58 KST에 `193,200원`과 종목 일치 확인(조회 시각, 체결 시각 아님). Hermes 운영 설정에는 `market_status`와 `read_krx_quote` 두 개만 활성. 기존 Telegram 대화에서 `/reload-mcp`와 실제 조회는 별도 확인해야 한다. 계좌·주문·WebSocket은 노출하지 않는다.
- 일봉은 초기 운영 서비스에서 `index daily: coverage incomplete`로 실패했다. 공식 XLSX의 업종기간별시세 시트는 호출당 최대 50건을 명시한다. 패치는 최대 두 페이지를 합치고 범위를 무시하는 응답과 주식·지수 날짜 불일치를 거부한다. 2026-12-02 KST 소유자가 키 재입력 없이 `bash /home/marce/investment-os/ops/kis_market_update_local.sh`로 적용했다. 설치본 SHA-256 `f07b6692e687f6d8ec8f67be3d97ba204e3c4cb3fc9d965864626c7092ec3fd1`과 서비스 health를 확인했다.
- `005930`(수정)·KOSPI 일봉 같은 날짜 58건(2025-01-02~03-31)과 저장 메타데이터를 확인했다. 데이터 `kis-history-40hza2nq`로 격리 Lean이 평가 38일(2025-02-05~03-31)의 두 시계열을 일치하게 소비했고, 모의 주문 1건/브로커 주문 0건. 연구 MCP 결과 `r-8fc0987cd4c5e948a74d64e5e29a415b`를 다시 조회했다. 실행 로그와 데이터는 [기능·증거 매트릭스](10_KIS_CAPABILITY_MATRIX.md)의 경로에 로컬 보존했다. 기능 인수용이지 수익성 증거가 아니다.
- 운영 `kis-market`은 세 번째 `save_krx_history_sample`, `kis-research`는 `run_history_sample`·`get_research_run`만 추가 활성화했다. `hermes mcp test` 및 Telegram 도구 목록에 더해, 기존 DM의 `/reload-mcp` 뒤 세 도구를 실제 호출했다. 데이터 `kis-history-v6izvamd`, 결과 `r-135e7415029f076443f70f81e4ecbb54`; 평가 38일과 모의 1/실주문 0을 결과 JSON에 대조했다. 되돌릴 경우 `mcp_servers.kis-market.tools.include`를 기존 2개로 되돌리고 `mcp_servers.kis-research.enabled=false`로 바꾼 뒤 해당 대화만 갱신한다.
- 중지: 관리자 `systemctl disable --now kis-investment-market.socket` 및 `systemctl stop kis-investment-market.service`, Hermes에서 `kis-market` 비활성화. 영구 철회 시 소유자가 암호화 파일을 제거하고 필요 시 KIS에서 기존 키를 교체한다. 키 교체는 서버 전체의 호스트 암호화 키를 변경하는 작업이 아니다.

## 실제 일봉 인수 검사 — 단발 연결 진단 경로

```bash
cd /home/marce/investment-os
/usr/bin/python3.12 -I ops/kis_quote_check.py --live-history-only --symbol 005930
```

- 위 명령은 숨김 입력 후 실전 토큰 발급 1회, `005930` 수정 일봉 1회와 KOSPI 지수(`0001`) 일봉 최대 2회만 읽는다. 고정 샘플 기간은 2025-01-02~2025-03-31이고, 종목은 기능 검사용이지 매매 추천이 아니다. [공식 주식 일봉](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_itemchartprice/inquire_daily_itemchartprice.py) · [공식 업종 일봉](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_indexchartprice/inquire_daily_indexchartprice.py).
- 응답 식별자·OHLC·중복·날짜 범위·두 시계열 날짜의 일치를 확인한 뒤 `~/.local/share/investment-os/kis-history/`의 사용자 전용 디렉터리에 시세 CSV와 메타데이터만 쓴다. 실제 일봉을 Git·채팅 등에 붙이지 않는다. 계좌·주문·원시 응답·키/토큰 저장은 없다. 오프라인 계약 검사는 통과했지만 실제 REST 호출 결과는 사용자 실행 전까지 미검증이다.

## 토큰 갱신 운영 방향 · 2026-12-03 KST

기존 조회 서비스는 첫 시세 요청 또는 메모리 내 토큰 만료 직전에 토큰을 받는다. 2026-12-03 10:31 KST 서비스가 기동하고 실데이터 조회가 성공했다. 사용자가 이 작업 직후 KIS 발급 알림을 받았으며 시점이 일치한다. 보호된 서비스의 발급 기록은 일반 사용자 권한에서 열지 않았다.

장중 만료를 피하기 위한 목표 시각은 장전 **06:30 KST**다. 로컬 systemd 달력 타이머에 `Persistent=true`를 사용해, PC가 꺼져 있거나 WSL이 실행되지 않아 놓친 점검을 **다음 WSL 시작 시 한 번 보충**한다. Windows가 켜져 있어도 해당 WSL 배포판과 타이머가 시작돼야 동작한다.

- 예정 시각과 보충 실행은 같은 조회 서비스에서 토큰 상태를 검사한다. 유효 토큰을 재사용하고, 토큰이 없거나 만료돼 시세 조회에 필요하면 KIS 발급 정책이 허용하는 시점에 발급한다. 예약 점검과 첫 시세 요청이 겹쳐도 발급 판단은 한 곳에서 직렬화한다.
- 꺼져 있던 날이 여러 날이어도 누락 횟수만큼 발급하지 않는다. 부팅 직후 네트워크가 아직 준비되지 않았으면 연결이 돌아온 시점에 보충한다. 요청 결과가 불명확하거나 발급이 제한되면 실패 상태를 기록하고 즉시 재발급을 반복하지 않는다.
- 재시작 뒤에는 서비스 전용 암호화 캐시에서 토큰과 만료 시각을 복원한다. 예약과 조회를 같은 소켓 서비스에서 직렬로 처리한다. 정해진 시각에 실행이 실패하면 5분 간격으로 총 3회까지 시도하고, 이후에는 다음 정상 시세 요청이 토큰 상태를 다시 검사한다. 평일 타이머이며 주말 보충 실행은 발급 없이 종료한다. WSL은 기존 Windows 로그인 시작 작업으로도 실행된다.

2026-12-03 KST 설치 완료. 타이머는 `enabled/active`, `Persistent=yes`이며 첫 정기 실행은 12-04 06:30 KST로 확인했다. 설치 후 실제 준비 작업 1회가 `ready`로 끝났고 서비스 전용 암호화 캐시 권한은 0600이다. 조회 서비스 재시작 뒤 암호화 캐시가 그대로 재사용됐다. 별도 시험 타이머에서 놓친 실행 한 번을 재활성화 직후 보충하는 동작도 확인했다. 첫 정기 실행과 Windows 콜드 부팅은 별도 확인 대상이다. [KIS 공식 접근토큰 발급 명세](https://apiportal.koreainvestment.com/apiservice-apiservice%3F/tryitout/H0STCNT0)

## 복구와 재현

- 프로젝트의 `python3 -m unittest discover -s tests -q`는 Hermes가 제공하는 Python 환경에서 실행한다. 독립 조회 CLI의 테스트만 `/usr/bin/python3.12 -m unittest discover -s tests -p test_kis_quote_check.py`로 실행할 수 있다. 어느 테스트도 KIS에 요청을 보내지 않는다.
- 별도 시스템 서비스나 리스너는 추가하지 않았다. 확장 설치본·Trading MCP 빌드는 각각 위 로컬 디렉터리 안에 있다. 업데이트 때 자동으로 최신 npm/npx를 실행하지 말고 패키지 무결성과 공식 커밋을 다시 비교한다.
