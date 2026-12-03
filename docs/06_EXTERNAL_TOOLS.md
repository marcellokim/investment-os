# 외부 도구 채택 메모

2026-11-30 최초 검토, 2026-12-01 KIS 문서 MCP 연결 확인. 아래 표는 공개 문서/코드 검토와 실제 API 연결을 구분한다.

## 최신 KIS 설치·연결 상태

[09 KIS 로컬 설치와 연결 상태](09_KIS_LOCAL_SETUP.md)가 2026-12-01 후속 설치와 검증의 기록이다. 아래 무인증 테스트는 당시 결과이며, 최신 기록에는 Trading MCP 별도 설치·discovery 확인, KIS AI Extensions 격리 설치, Hermes 연구 스킬, 사용자 전용 시세 확인 CLI가 추가되었다. 계좌·주문 활성화는 하지 않았다.

## 검증 완료 · KIS Code Assistant MCP (문서 검색만)

- 한국투자증권 [공식 Code Assistant MCP](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/MCP/KIS%20Code%20Assistant%20MCP)의 npm 패키지 `@koreainvestment/kis-code-assistant-mcp@0.1.1`을 공식 레지스트리 SHA-512로 검증했다. 사용자 로컬 `~/.local/share/investment-os/kis-code-assistant-0.1.1`에 설치했다. 기존 Hermes의 uv와 Ubuntu Python 3.12를 사용해 배포된 `uv.lock`을 `uv sync --frozen --no-install-project --no-default-groups --python /usr/bin/python3.12`로 적용했다. Hermes 공용 Python 환경은 변경하지 않았다. 최초 wheel-only 설치에서 wheel 없는 배포물 `pyperclip`이 막혀 lock의 소스 배포본으로 설치했다.
- Hermes Native stdio MCP `kis-code`를 등록했다. 서버 도구 9개 중 `search_etfetn_api`, `search_domestic_stock_api`, `search_overseas_stock_api`, `search_auth_api`만 노출; 소스 다운로드 도구·resources·prompts·sampling은 제외했다. 네 도구 모두 공개 카탈로그 검색이며 계좌/시세 서버를 호출하거나 주문을 실행하지 않는다. 상시 네트워크 서비스나 별도 포트가 없다.
- 네 도구를 직접 호출해 ETF/ETN 현재가, 국내 기간별 시세, 해외 일봉, 토큰 발급의 **문서 메타데이터** 반환 확인. `hermes mcp test kis-code` 연결 검증에 더해 허용 목록을 읽어 확인했다. 현재 세션은 `/reload-mcp` 또는 새 세션에서 도구를 갱신한다. 운영 Gateway를 재시작하지 않았다.
- 공식 실전/모의 REST 호스트 TLS 연결 확인, 두 호스트의 무인증 시세 요청은 HTTP 500으로 시세를 반환하지 않았다. 공식 실전 WebSocket은 무인증 HTTP 101 핸드셰이크만 확인(구독 안 함). 모의 WebSocket `31000`은 TCP 접속만 확인, 무인증 WebSocket 핸드셰이크는 유효 HTTP 응답을 받지 못했다. 이 결과는 인증·구독·시세 권한 검증이 아니다. 운영 환경에서 KIS 이름의 키 변수나 공식 샘플의 설정 파일은 확인되지 않았다. 계좌·실계좌 키·주문 권한은 별도 승인 사항이다. 거래 MCP·Backtester·샘플 실행은 하지 않았다. [AlgoLab 공개 사례 50건과 실제 연동 설계 대조](../research/algolab-case-review.md) 참조. 이관 때는 동일 버전/lock을 새 호스트에서 다시 설치하고 절대 경로를 갱신한다.

## TradingView MCP · 도입 보류 / 비활성 유지

- [공식 MCP 문서](https://www.tradingview.com/mcp/docs)의 `https://mcp.tradingview.com/mcp`를 `tradingview`로 등록하되 로그인 전에는 비활성. 무인증 `initialize`의 HTTP 401, 보호 리소스 문서와 `www.tradingview.com`의 OAuth 메타데이터를 대조했다. OAuth는 S256 PKCE의 브라우저 로그인(authorization code); 기기 코드 방식은 메타데이터에 없다.
- 허용 예정 도구는 `search_symbols`, `get_ohlcv`, `get_symbol_data`, `get_symbol_data_batch`, `get_technicals_rating` 다섯 개, 사람 요청에 의한 화면 검토만. 감시목록/알림/스크립트 변경, 자동 판단·주문·Runner 데이터 경로는 제외. Resources·prompts·sampling은 끔. 인증 후 실제 도구 이름과 권한을 다시 대조한다.
- 2026-12-01 사용자 결정: KIS를 먼저 활용하고 TradingView 도입은 뒤로 미룬다. 설정은 비활성으로 보존하고 별도 재개 요청 전에는 가입·OAuth·구독·데이터 조회를 하지 않는다.

| 후보 | 공식·원본 근거와 로컬 판정 |
| --- | --- |
| KIS Open API·Backtester | [공식 저장소](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0)와 [Backtester README](https://raw.githubusercontent.com/koreainvestment/open-trading-api/main/backtester/README.md): `LeanClient` Python 호출 경로는 있으나 실제 실행은 Lean/Docker; 공식 예시 중 인증·데이터 경로가 있다. 인증 없는 로컬 데이터와 체결 의미는 미실행 검사 과제. [Trading MCP](https://github.com/koreainvestment/open-trading-api/tree/main/MCP/Kis%20Trading%20MCP)는 실행 시 코드 다운로드·주문 권한이 가능해 미설치. 이 커밋에서 두 MCP 서브폴더는 MIT, 저장소 전체의 LICENSE는 발견하지 못했다. MIT는 API/시장 데이터 권리가 아니다. 키/ISA/호출량/고정 IP/이용권 확인은 도입 전 별도 게이트. |
| KIS AI Extensions | [고정 커밋](https://github.com/koreainvestment/kis-ai-extensions/tree/104b87a8f0c2cd4c9e8073efa3de6ae46ff776a6). 공개 설치 대상 Claude Code·Cursor·Codex·Gemini CLI, Hermes 전용 설치 경로 없음. 스킬 포팅은 가정, 훅·권한의 호환 보장 없음. 고정 커밋에 LICENSE 파일 미발견. 복제·포팅 전 사용권 재확인. |
| AlgoLab | [사업자 원문](https://algolab.co.kr/blog/kis-strategy-builder-limits-real-order-2026)이 이전 커밋 `3a9be59`를 조사했다. 실거래 어댑터가 아니라 기술 체크리스트로 사용. 최신 확인 커밋의 [일봉 경로](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/strategy_builder/core/data_fetcher.py#L119-L203)는 요청 1회 뒤 결과를 정렬/tail하므로 이 함수에 페이지네이션이 없다는 점을 정적 확인했다. API의 실제 100건 제한·장기선 HOLD·주문 TR·손절·기본 청산·루프 동작은 입증하지 않았다. 필요한 연구나 승인된 후속 단계에서만 합성 fixture로 재검증한다. |
| Aside | [Aside 개발 문서](https://aside.com/developers)는 CLI stdio MCP와 macOS/Windows 브라우저를 문서화, Linux/headless 단일 VPS의 전체 브라우저 세션은 미입증. [커뮤니티 플러그인](https://hermes-agent.nousresearch.com/marketplace/aside-browser)은 로그인된 브라우저와 JS 도구를 연결하며 Hermes 승인 프롬프트를 거치지 않는 경로가 있다고 공개한다(플러그인 소스 MIT, 서비스 권한과 별개). [가격](https://aside.com/pricing)은 Free/Pro/Max 공개, Pro $20·Max $200 월표시; 추가 사용자·금융 세션·비용 미도입. 기본 검색/HTTPS가 충분하여 Windows 의존이나 플러그인/CLI 설치 없음. |
| TradingView MCP | [공식 MCP](https://www.tradingview.com/mcp/docs)는 Streamable HTTP+OAuth 2.1, 계정 플랜별 호출 한도(유료 플랜/추가 AI 구독 조건)와 지연 가능성을 명시. 로컬 `hermes mcp add --help`의 HTTP URL/OAuth와 형식상 호환, 실제 OAuth/도구 발견·데이터는 미검증. [정책 §3·§27](https://www.tradingview.com/policies/)상 사람 표시/질의 범위만 후보이며 비표시·자동 매매·알고리즘 판단·자동 주문 데이터 경로에서 제외. 가입·토큰·설치 없음. |
