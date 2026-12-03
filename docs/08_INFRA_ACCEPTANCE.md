# 인프라 인수·재현 체크리스트

> 현재 Codex 전환 확인은 [작업 시작점](../HANDOFF.md)을 따른다. 아래 Hermes 검사와 결과는 이전 운영 기록이다. `ops.doctor`는 Hermes 전용 검사다.

03 정본을 바꾸지 않는다. 이 문서는 현재 구현 범위와 남은 활성화 조건을 구분한다. 서비스는 WSL의 단일 Hermes Gateway만 사용한다. Webapp과 Telegram은 같은 Gateway를 쓰며 장애 도메인을 공유한다.

## 인수 검사 (텔레그램에서도 실행 가능)

프로젝트 루트에서 **Hermes 설치 Python 환경의** `python3 -m ops.doctor`를 1회 실행한다. 추가 서버·Cron·LLM 호출·계좌 접근이 없다. `python3 -m unittest discover -s tests -v`로 판정 기준을 재현할 수 있다.

- `gateway: ready` = `systemd` 서비스의 활성 PID와 Hermes 런타임 PID 일치. `telegram: connected` = 현재 Gateway의 연결 상태. DM 왕복과 별개다.
- `webapp: pending` = 루프백 접근이 아직 안 된다. `http_ready` = UI HTTP 응답과 비인증 세션 접근 차단만 확인; 사용자의 로그인과 프로젝트 뷰는 별도. `auth_missing`이나 `unsafe_config`는 구성 실패다.
- `kis_docs: verified` = 고정된 문서 서버 연결과 허용 목록 검사 통과; 실시간 시세 아님. `tradingview: awaiting_oauth`는 비활성 등록 상태이며 `enabled_unverified`도 실제 조회 성공을 뜻하지 않는다. `orders: not_implemented`는 구현 의도이며 이 도구가 호스트 전체에 주문 경로가 없는지 검증한다는 뜻은 아니다.
- 종료 코드 0은 Gateway·Telegram·KIS 문서와 허용된 보류 상태 검사 통과. 1은 핵심 검사 실패 또는 위험한 구성. 결과에는 토큰·계좌·시세가 포함되지 않는다. 항상 같은 호스트/프로필을 검사한다.

## 구성요소와 활성화 순서

1. **완료 — 운영 기반:** Gateway 자동 기동, Telegram DM 왕복과 세션 인수인계, Aside Windows 연결, Git과 격리된 Hermes 프로필 복원 시험. Aside가 꺼졌거나 Linux VPS로 옮기면 기본 검색을 사용한다. AlgoLab은 이미 검토한 기술 참고자료로 두며 별도 서비스를 설치하지 않는다.
2. **로컬 HTTP 인수 완료 — 내장 Webapp:** `127.0.0.1:9120` 단일 루프백 리스너, 활성 Gateway. 2026-12-01 기본 CLI가 발급한 일회용 링크로 로컬 교환 `200`, 사용 후 재교환 `403`; 같은 세션과 `HANDOFF.md`는 비인증 `401`, 인증 `200`(세션 ID·프로젝트 경로 일치 및 파일 바이트 대조). 실제 사용자의 브라우저 렌더링·입력은 별개다. 컴퓨터에서 `hermes webapp`으로 열며 이 상태에서는 Gateway를 재시작하지 않는다. 로그인 링크는 로컬에서만 쓴다.
3. **KIS — 문서·전략 YAML MCP 등록 / 사용자 직접 REST 시세 확인:** [09 로컬 설치 검증](09_KIS_LOCAL_SETUP.md). 2026-12-01 사용자가 실전 토큰을 숨김 입력 경로로 발급하고 `005930` 시세 응답을 확인했다. `kis-strategy`의 공식 프리셋·YAML 검증 4개는 별도로 호출 확인했으며, 기존 Gateway 대화에는 `/reload-mcp`가 필요하다. 주문 기능을 가진 공식 Trading MCP는 설치·무인증 discovery만 검증했다. Hermes 시세 자동 호출, WebSocket·계좌·주문은 별개이며 미연결이다. 아래 공식 샘플은 참고 계약이다.
4. **TradingView — 도입 보류:** 등록된 설정은 비활성으로 유지한다. OAuth나 결제를 진행하지 않고 KIS 연구 환경을 우선한다. TradingView는 사용자가 별도로 재개할 때만 검토하며 Runner·스케줄 작업에는 붙이지 않는다.
5. **Runner와 VPS — 별도 승인:** 03 §7의 집행·승인·중지·격리 계약을 따른다. 이 단계에서 가짜 체결과 주문 코드를 만들어 준비 완료로 표시하지 않는다. 현재 텔레그램 도구를 줄이지 않되, 운영자 도구 권한은 브로커 권한이 아니다. VPS는 PC 독립 운용이 필요할 때만 단일 인스턴스로 이전. [05 복원과 롤백](05_LOCAL_OPS_AND_VPS.md) 참조.

## KIS 계약 근거

- [ETF 현재가 공식 샘플](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/etfetn/inquire_price/inquire_price.py) · [국내 기간별](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_itemchartprice/inquire_daily_itemchartprice.py) · [해외 일봉](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/overseas_stock/inquire_daily_chartprice/inquire_daily_chartprice.py). 샘플 코드를 실행하거나 금융 데이터로 대체하지 않았다.
