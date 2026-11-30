# 외부 도구 채택 메모

2026-11-30 최초 검토, 2026-12-01 KIS 문서 MCP 연결 확인. 아래 표는 공개 문서/코드 검토와 실제 API 연결을 구분한다.

## 검증 완료 · KIS Code Assistant MCP (문서 검색만)

- 한국투자증권 [공식 Code Assistant MCP](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/MCP/KIS%20Code%20Assistant%20MCP)의 npm 패키지 `@koreainvestment/kis-code-assistant-mcp@0.1.1`을 공식 레지스트리 SHA-512로 검증했다. 사용자 로컬 `~/.local/share/investment-os/kis-code-assistant-0.1.1`에 설치했다. 기존 Hermes의 uv와 Ubuntu Python 3.12를 사용해 배포된 `uv.lock`을 `uv sync --frozen --no-install-project --no-default-groups --python /usr/bin/python3.12`로 적용했다. Hermes 공용 Python 환경은 변경하지 않았다. 최초 wheel-only 설치에서 wheel 없는 배포물 `pyperclip`이 막혀 lock의 소스 배포본으로 설치했다.
- Hermes Native stdio MCP `kis-code`를 등록했다. 서버 도구 9개 중 `search_etfetn_api`, `search_domestic_stock_api`만 노출; 소스 다운로드 도구·resources·prompts·sampling은 제외했다. 공개 카탈로그 검색이며 이 두 도구는 계좌/시세 서버를 호출하거나 주문을 실행하지 않는다. 상시 네트워크 서비스나 별도 포트가 없다.
- 핸드셰이크와 두 도구 호출로 `ETF/ETN 현재가`와 `국내주식기간별시세(일/주/월/년)`의 메타데이터 반환을 확인. `hermes mcp test kis-code` 성공. 현재 세션은 `/reload-mcp` 또는 새 세션에서 도구를 갱신한다. 운영 Gateway를 재시작하지 않았다.
- 실제 시세·계좌 연결, 외부 금융 인증정보, Trading MCP·Backtester·주문 실행은 범위 밖. 기존 AlgoLab 검토는 아래 기록을 재사용. 이관 때는 동일 버전/lock을 새 호스트에서 다시 설치하고 절대 경로를 갱신한다. 롤백은 `hermes mcp remove kis-code` 후 세션 도구 갱신부터 한다.

| 후보 | 공식·원본 근거와 로컬 판정 |
| --- | --- |
| KIS Open API·Backtester | [공식 저장소](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0)와 [Backtester README](https://raw.githubusercontent.com/koreainvestment/open-trading-api/main/backtester/README.md): `LeanClient` Python 호출 경로는 있으나 실제 실행은 Lean/Docker; 공식 예시 중 인증·데이터 경로가 있다. 인증 없는 로컬 데이터와 체결 의미는 미실행 검사 과제. [Trading MCP](https://github.com/koreainvestment/open-trading-api/tree/main/MCP/Kis%20Trading%20MCP)는 실행 시 코드 다운로드·주문 권한이 가능해 미설치. 이 커밋에서 두 MCP 서브폴더는 MIT, 저장소 전체의 LICENSE는 발견하지 못했다. MIT는 API/시장 데이터 권리가 아니다. 키/ISA/호출량/고정 IP/이용권 확인은 도입 전 별도 게이트. |
| KIS AI Extensions | [고정 커밋](https://github.com/koreainvestment/kis-ai-extensions/tree/104b87a8f0c2cd4c9e8073efa3de6ae46ff776a6). 공개 설치 대상 Claude Code·Cursor·Codex·Gemini CLI, Hermes 전용 설치 경로 없음. 스킬 포팅은 가정, 훅·권한의 호환 보장 없음. 고정 커밋에 LICENSE 파일 미발견. 복제·포팅 전 사용권 재확인. |
| AlgoLab | [사업자 원문](https://algolab.co.kr/blog/kis-strategy-builder-limits-real-order-2026)이 이전 커밋 `3a9be59`를 조사했다. 실거래 어댑터가 아니라 기술 체크리스트로 사용. 최신 확인 커밋의 [일봉 경로](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/strategy_builder/core/data_fetcher.py#L119-L203)는 요청 1회 뒤 결과를 정렬/tail하므로 이 함수에 페이지네이션이 없다는 점을 정적 확인했다. API의 실제 100건 제한·장기선 HOLD·주문 TR·손절·기본 청산·루프 동작은 입증하지 않았다. 필요한 연구나 승인된 후속 단계에서만 합성 fixture로 재검증한다. |
| Aside | [Aside 개발 문서](https://aside.com/developers)는 CLI stdio MCP와 macOS/Windows 브라우저를 문서화, Linux/headless 단일 VPS의 전체 브라우저 세션은 미입증. [커뮤니티 플러그인](https://hermes-agent.nousresearch.com/marketplace/aside-browser)은 로그인된 브라우저와 JS 도구를 연결하며 Hermes 승인 프롬프트를 거치지 않는 경로가 있다고 공개한다(플러그인 소스 MIT, 서비스 권한과 별개). [가격](https://aside.com/pricing)은 Free/Pro/Max 공개, Pro $20·Max $200 월표시; 추가 사용자·금융 세션·비용 미도입. 기본 검색/HTTPS가 충분하여 Windows 의존이나 플러그인/CLI 설치 없음. |
| TradingView MCP | [공식 MCP](https://www.tradingview.com/mcp/docs)는 Streamable HTTP+OAuth 2.1, 계정 플랜별 호출 한도(유료 플랜/추가 AI 구독 조건)와 지연 가능성을 명시. 로컬 `hermes mcp add --help`의 HTTP URL/OAuth와 형식상 호환, 실제 OAuth/도구 발견·데이터는 미검증. [정책 §3·§27](https://www.tradingview.com/policies/)상 사람 표시/질의 범위만 후보이며 비표시·자동 매매·알고리즘 판단·자동 주문 데이터 경로에서 제외. 가입·토큰·설치 없음. |
