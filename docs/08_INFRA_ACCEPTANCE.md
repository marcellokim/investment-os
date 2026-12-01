# 인프라 인수·재현 체크리스트

03 정본을 바꾸지 않는다. 이 문서는 현재 구현 범위와 남은 활성화 조건을 구분한다. 서비스는 WSL의 단일 Hermes Gateway만 사용한다. Webapp과 Telegram은 같은 Gateway를 쓰며 장애 도메인을 공유한다.

## 인수 검사 (텔레그램에서도 실행 가능)

프로젝트 루트에서 **Hermes 설치 Python 환경의** `python3 -m ops.doctor`를 1회 실행한다. 추가 서버·Cron·LLM 호출·계좌 접근이 없다. `python3 -m unittest discover -s tests -v`로 판정 기준을 재현할 수 있다.

- `gateway: ready` = `systemd` 서비스의 활성 PID와 Hermes 런타임 PID 일치. `telegram: connected` = 현재 Gateway의 연결 상태. DM 왕복과 별개다.
- `webapp: pending` = 루프백 접근이 아직 안 된다. `http_ready` = UI HTTP 응답과 비인증 세션 접근 차단만 확인; 사용자의 로그인과 프로젝트 뷰는 별도. `auth_missing`이나 `unsafe_config`는 구성 실패다.
- `kis_docs: verified` = 고정된 문서 서버 연결과 허용 목록 검사 통과; 실시간 시세 아님. `tradingview: awaiting_oauth`는 비활성 등록 상태이며 `enabled_unverified`도 실제 조회 성공을 뜻하지 않는다. `orders: not_implemented`는 구현 의도이며 이 도구가 호스트 전체에 주문 경로가 없는지 검증한다는 뜻은 아니다.
- 종료 코드 0은 Gateway·Telegram·KIS 문서와 허용된 보류 상태 검사 통과. 1은 핵심 검사 실패 또는 위험한 구성. 결과에는 토큰·계좌·시세가 포함되지 않는다. 항상 같은 호스트/프로필을 검사한다.

## 구성요소와 활성화 순서

1. **완료 — 운영 기반:** Gateway 자동 기동, Telegram DM 왕복과 세션 인수인계, Aside Windows 연결, Git과 격리된 Hermes 프로필 복원 시험. Aside가 꺼졌거나 Linux VPS로 옮기면 기본 검색을 사용한다. AlgoLab은 이미 검토한 기술 참고자료로 두며 별도 서비스를 설치하지 않는다.
2. **준비 완료 — 내장 Webapp:** `127.0.0.1:9120`, 공개 URL 없음. PC를 사용할 수 있을 때 WSL에서 `hermes gateway restart && hermes webapp`으로 반영한 뒤, 비인증 세션 API 차단과 실제 로그인·프로젝트 파일 읽기·Telegram 재연결을 확인한다. 일회용 링크는 로컬에서만 연다. 외부 서비스나 새 웹앱은 만들지 않는다.
3. **KIS — 문서 연결 완료 / 데이터 인증 대기:** [연동 검증 및 재현](06_EXTERNAL_TOOLS.md). 첫 데이터 통과 기준은 REST 읽기 한 건에서 오류 코드·심볼·응답 관측시각 확인, 그 후 WebSocket 구독과 타임아웃/재연결 검증이다. 공식 샘플의 REST 계약을 확인했다: ETF 현재가 `FHPST02400000`, 국내 기간별 시세 `FHKST03010100`(실전·모의 같은 TR ID, 호스트는 다름), 해외 일봉 샘플 `FHKST03030100`(샘플에서 실전 표시; 모의 지원으로 해석 금지). 승인된 조회 자격증명을 보유하기 전에는 인증하지 않는다. 이후 실제 권한 범위를 별도 확인하고, 주문 기능·키·이전은 아직 연결하지 않는다.
4. **TradingView — OAuth 대기:** 공식 MCP 설정과 읽기 허용 목록은 준비됨. 본인 브라우저 OAuth 이후에만 도구 발견·한 건의 직접 조회를 검증한다. 현재 플랜으로 안 된다면 결제 없이 비활성에 둔다. Runner·스케줄 작업에는 붙이지 않는다.
5. **Runner와 VPS — 별도 승인:** 03 §7의 집행·승인·중지·격리 계약을 따른다. 이 단계에서 가짜 체결과 주문 코드를 만들어 준비 완료로 표시하지 않는다. 현재 텔레그램 도구를 줄이지 않되, 운영자 도구 권한은 브로커 권한이 아니다. VPS는 PC 독립 운용이 필요할 때만 단일 인스턴스로 이전. [05 복원과 롤백](05_LOCAL_OPS_AND_VPS.md) 참조.

## KIS 계약 근거

- [ETF 현재가 공식 샘플](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/etfetn/inquire_price/inquire_price.py) · [국내 기간별](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_itemchartprice/inquire_daily_itemchartprice.py) · [해외 일봉](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/overseas_stock/inquire_daily_chartprice/inquire_daily_chartprice.py). 샘플 코드를 실행하거나 금융 데이터로 대체하지 않았다.
