# 10 · KIS 기능·증거 매트릭스 (B1)

검토 기준: **2026-12-02 KST**. [계획 B1 및 C1–C6](../.hermes/plans/2026-12-02_083716-kis-algolab-product.md), [09 기존 인수 기록](09_KIS_LOCAL_SETUP.md), [AlgoLab 사례 원장](../research/algolab-case-review.md). B1에서는 새 시장·계좌 호출, 설정 변경, 채널 실행을 하지 않았다. 표의 live/채널 판정은 기존 09 기준이며 오프라인 후속 증거를 아래에 분리한다.

- **문서** = 공식 계약/소스의 정적 확인. **Fixture** = 비밀 없는 오프라인 실행 증거. **Live read** = 승인된 실제 읽기에서 해당 범위를 입증. **채널** = 해당 Bot·Cron·Heartbeat에서 실제 MCP 호출과 동일 결과 ID를 대조. 등록·발견·독립 stdio는 채널 통과가 아니다. **미검증**은 증거 부족, **차단**은 승인·계약·보안 조건 때문에 비활성, **—**는 적용 불가. 서로 대체하지 않는다.
- 코드가 데이터 계약과 판정을 소유하고, 좁은 MCP는 결과·상태만 노출한다. Hermes는 검증된 정보를 소비·설명하고 CIO가 규칙, 위험, 승인 및 예외를 결정한다. MCP 실패 시 `unavailable`로 남기며 Hermes 셸/HTTP/다른 브로커로 우회하지 않는다. 계좌·주문·TradingView 활성화는 이 범위가 아니다.

## 공식 계약과 기능 인수

**정본 자료:** KIS Developers 포털의 공식 XLSX 내보내기 `20261201_030000`, SHA-256 `1d1d53f8563860c536be170120c0973e76d814ea4e083999fe7d5b2e17831156`. 원본 파일은 로컬 `docs/한국투자증권_오픈API_전체문서_20261201_030000.xlsx`에 보관한다.[1] 시트 번호는 `workbook.xml` 순번(332개)이며 XML은 `workbook.xml.rels`로 찾아야 한다. **비교 구현:** `koreainvestment/open-trading-api@f098dc73cd418042d74f3c09c8dc6b80ee50f6a0`의 Git 객체. 표에 링크된 주요 파일은 같은 커밋의 공개 원본으로 대조했다. 해당 트리 목록 수: `examples_llm` 669, `examples_user` 31, `backtester` 184, `strategy_builder` 151, `MCP` 77; 전체 파일 정독/실행 수가 아니다.

REST 공통: 시트 4의 `/oauth2/tokenP`는 HTTPS이며 실전/모의 도메인과 토큰을 분리한다. 허용 엔드포인트의 헤더/필수 입력과 `rt_cd`·`msg_cd`를 확인하고, HTTP 200이어도 거부·빈 값·오래된 데이터·다른 종목/거래일은 각각 분리한다. `fetched_at`을 거래소 시각으로 쓰지 않는다. 한도·호출 종료·정정·확정 기준은 TR별로 아래처럼 다르게 적용한다.[1][3]

| ID · 담당 / 경로 | 공식 XLSX 계약 / 고정 예제 | 최소 인수와 증거 분류 (문서 / fixture / live / 채널 / 게이트) |
| --- | --- | --- |
| **CAP-01 KRX 현재가** · `ops/kis_quote_check.py` → 시세 서비스 → `read_krx_quote` | 시트 29 `주식현재가 시세`: `/uapi/domestic-stock/v1/quotations/inquire-price`, 양 환경 `FHKST01010100`. `FID_COND_MRKT_DIV_CODE=J`, `FID_INPUT_ISCD`, `output.stck_shrn_iscd`·`stck_prpr`(KRX 주식 원). `NX`/`UN` 표기는 KRX `J` 검증에서 제외; `tr_cont` 없음.[24] | 문서 확인 / fixture 5개 통과(다른 종목, 비정상 응답, 비허용 입력 포함) / **기존 live 통과**: 12-02 KST `005930` 운영 서비스·stdio, 조회 시각만 확인 / 채널 미검증 / 승인된 KRX 읽기 범위만. |
| **CAP-02 국내 주식·KOSPI 일봉** · `ops/kis_quote_check.py` → `save_krx_history_sample` (A2/A5) | 시트 40 `국내주식기간별시세(일_주_월_년)`: `/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice`, `FHKST03010100`, 호출당 100행. `J`, `D`, 날짜 범위, `FID_ORG_ADJ_PRC=0` 수정/`1` 원주가; `output2.stck_bsop_date`·`stck_*` OHLC(원). 시트 73 `국내주식업종기간별시세(일_주_월_년)`: 같은 REST 접두사의 `inquire-daily-indexchartprice`, `FHKUP03500100`, `U`/`0001`/`D`, 호출당 50행, `output2.bstp_nmix_*`(지수 포인트). 양쪽 실전/모의 동일 TR, `tr_cont`로 다음 페이지 불가. `acml_vol`과 `acml_tr_pbmn`은 거래량과 거래대금으로 구별한다.[18][19] | 문서 확인 / fixture 5개 통과: 50행 절단 후 가장 오래된 유효일 전날로 최대 두 호출, 무진전·중복·OHLC·기간·종목/지수 날짜 불일치 거부 / 기존 live 한 번은 `index daily: coverage incomplete`; 패치 후 `005930`+KOSPI `2025-01-02`~`2025-03-31` 일치 CSV/manifest 미입증 / 채널 미검증 / 09 기준 관리자 반영과 A2 통과 전 운영 노출 차단(키 재등록 없음). |
| **CAP-03 분봉·후보·시장 문맥** · B2/C1–C3 읽기 어댑터 | 시트 49 `주식당일분봉조회` `FHKST03010200` (`inquire-time-itemchartprice`, 양 환경, 30개, 당일만, `tr_cont` 없음); 시트 39 `주식일별분봉조회` `FHKST03010230` (`inquire-time-dailychartprice`, 실전 전용, 날짜+시간 입력, 120개/호출, 보관 최대 1년). `stck_bsop_date`·`stck_cntg_hour`, `cntg_vol`은 `acml_vol`과 구별. 49는 미래 입력/첫 체결 전 첫 행의 거래량 혼입을 명시한다. 시트 143 `거래량순위` `FHPST01710000`, 실전 전용, 30건·다음 조회 없음: 시장 전수·시장 폭의 대체 아님. 공식 파일: `examples_llm/domestic_stock/{inquire_time_itemchartprice,inquire_time_dailychartprice,volume_rank}/`. | 문서 확인 / fixture 예정: 빈/중복·역순·정체 시간, 잠정→확정·수정, 장중/휴장, 시세 오류≠후보 없음, 비교군/공시 정정·발표시각 결측 / live·채널 미검증 / 외부 공시·일정은 승인 원천과 시점 없으면 `정보 부족`. 분봉 복원으로 과거 틱 순서를 만들지 않는다. |
| **CAP-04 KRX 공개 체결가 WS** · C3 전용 수신기 → 좁은 상태 MCP | 시트 2의 HTTPS `POST /oauth2/Approval` → `approval_key`를 WS 구독 헤더에 사용. 시트 167 실전·모의 `H0STCNT0`, `tr_type=1/2` 등록/해제, `tr_key` 종목; ACK 예 `rt_cd=0`·`OPSP0000`, 종목/TR 일치, `BSOP_DATE`·`STCK_CNTG_HOUR`·`STCK_PRPR`·`MARKET_CLS_CODE` 필수. 호가 `H0STASP0`(175)는 별도. NXT `H0NXCNT0`/`H0NXASP0`(179/177), 통합 `H0UNCNT0`/`H0UNASP0`(176/164)는 별도 실전 TR, 이 XLSX에서 모의 미지원.[3][4][20] | 문서·정적 불일치 확인 / `WS-SCHEMA`, `WS-RECOVER` fixture 예정(아래) / live·채널 미검증 / **전송 보안·읽기 승인 전 차단**. 시트 167 행 10–11은 `ws://` 실전 21000·모의 31000만 확인된다. HTTPS 키 발급은 WS 데이터 연결 암호화 증거가 아니다. 공식 보호 전송 경로 확인 또는 CIO의 명시적 전송 위험 결정 없이 평문으로 실전 접속키를 보내지 않는다. TLS/`wss://`를 가정하거나 프록시로 우회하지 않는다. |
| **CAP-05 기타 상품/호가/세션** · B2 개별 읽기 어댑터 | 시트 42 주식 호가·예상체결 `FHKST01010200`(양 환경); 47 ETF/ETN 현재가 `FHPST02400000` 및 38 ETF 호가 `FHPST02400200`(실전 문서만). 해외 250 현재체결가 `HHDFS00000300`·248 기간별시세 `HHDFS76240000`(양 환경, 248은 최대 100행·`BYMD`/`MODP`), 255 분봉 `HHDFS76950200`(실전, `NEXT`/`KEYB`, 최대 120행/호출); 해외 276/278 호가/지연체결 WS는 별도. 예: 203 국내 선물옵션 `FHMIF10000000`(양 환경), 291 해외선물 `HHDFC55010000`·322 장내채권 호가 `FHKBJ773401C0`(실전), 50 ELW `FHKEW15010000`(양 환경). 포털과 상품별 `examples_llm`에서 후보를 찾되 사양은 TR별 확정.[1] | 문서만 / fixture·live·채널 미검증 / 요구·권한 확인 전 보류. 세션·지연·익일 정정·통화/호가 단위·거래소·심볼 검증 후 개별 인수. 미국 0분 지연 표기는 모든 거래소 통합 체결/확정봉의 증거가 아니다(시트 248). |
| **CAP-06 종목 마스터** · 입력 검증기/B2 | `stocks_info/kis_kospi_code_mst.py`·`overseas_stock_code.py`: 공개 마스터이며 실전/모의 시세·계좌 TR이 아님. 공식 샘플의 전역 TLS 검증 해제는 가져오지 않는다.[23] | 문서 확인 / 09 기존 파일에서 `200030` 이름 충돌 격리, 실제 배포용 중복·상장 변경·해시·신선도 회귀는 예정 / live — / 채널 미검증 / 지원 상품·세션을 마스터 존재만으로 승인하지 않는다. |
| **CAP-07 문서·YAML·Lean 연구** · `kis-code`, `kis-strategy`, A3–A5/B3 | Code Assistant는 API/예제 검색(일부 예제 링크는 `main`); Builder는 규칙/YAML/생성 코드; `backtester/kis_mcp/server.py`는 전략·실행·결과/리포트 인터페이스. 공식 실행 MCP의 `kis_mcp/tools/backtest.py`는 `prepare_benchmark_data`·`prepare_market_data`를 호출하므로 캐시 누락 시 브로커 접근 없음이 증명되기 전 운영 재사용 금지.[2][6][7] | 문서 확인 / 09에서 문서·YAML 제한, Builder 미리보기·컴파일, 격리 합성 Lean 및 공식 MCP 11개 호출·결과 JSON 7건(내부 모의 체결)을 확인 / 실제 CSV 소비(양 시계열 non-fill-forward 날짜+입력 해시) 미검증 / A5 실데이터 `dataset_id → run_id → Algorithm.json`을 Bot에서 대조하기 전 채널 미검증 / 경로·키/네트워크 우회 금지. |
| **CAP-08 비공개 체결·주문·대사** · B5 fixture만 | 시트 20/13 `order-cash`·`order-rvsecncl`: 실전 `TTTC0011U` 매도/`TTTC0012U` 매수/`TTTC0013U` 정정취소, 모의 해당 `VTTC…`; `ODNO`·`ORD_TMD`는 접수 정보이지 체결이 아니다. 22 `inquire-daily-ccld`: 3개월 이내 `TTTC0081R`/`VTTC0081R`, 그 이전 `CTSC9215R`/`VTSC9215R`; 실전 100/모의 15, `F/M` 계속·`D/E` 종료와 `CTX_AREA_FK100`/`NK100`. 문서 요청 행은 `M`만 설명하나 응답 행과 예제는 `F/M`을 다룬다. 159 비공개 통보 `H0STCNI0`/`H0STCNI9`는 사용자 HTS ID 경로, CAP-04와 다름.[21][22][25] | 문서 확인 / 부분체결·대사·미확정·재시작 인수 fixture는 C1/C2/B5 / live 및 채널 **차단**: 계좌·모의/실주문은 [03 §7–8](03_INFRASTRUCTURE_SPEC.md) D/E/F 별도 승인. 공식 Trading MCP 8종은 09 격리 발견까지만; `tools/base.py`는 런타임 코드 다운로드/호출 경로가 있어 운영 읽기 allowlist 대안으로 제외.[8] |

### 계약·샘플 불일치와 회귀 요구

- **HIST-CLIP (CAP-02):** Builder `get_daily_prices`는 `FHKST03010100` **한 번** → 날짜 정렬 → `tail(days)`라 100행을 넘는 요청을 충족하지 못하고 잘린 성공을 따로 표시하지 않는다. `days=120`, 첫 응답 100행인 fixture는 `incomplete` 또는 범위가 입증된 제한 분할을 요구한다. 실제 로컬 실패는 **다른 TR** `FHKUP03500100`의 50행 제한이며, `test_index_page_truncation_fetches_older_days`·`test_index_ignoring_cursor_fails_without_publishing`으로 별도 확인했다.[2][18][19]
- **WS-SCHEMA (CAP-04/C3):** 공식 XLSX 시트 167 응답 **47개**, 행 70의 `MARKET_CLS_CODE`는 필수(`1` 프리·`2` 정규·`3` 애프터·`5` 종가). `examples_llm/.../ccnl_krx.py:70–83`과 `examples_user/.../domestic_stock_functions_ws.py:370–383`도 47개. 반면 `backtester/kis_backtest/providers/kis/websocket.py:79`의 `PRICE_COLUMNS`는 앞 46개만 동일, 마지막 필드 누락. `_handle_realtime_data:436–482`는 건수 필드를 사용하지 않고 `read_csv(names=…)`로 분리한다. **정적 확인만**: 47필드 정상/복수 레코드에서 종목·가격·세션이 밀리지 않는지, 46필드/누락·미지 세션·헤더 건수/필드 폭 불일치를 `invalid/gap`으로 차단하는지 별도 fixture에 넣는다. 운영 응답이 실제로 틀렸다는 뜻은 아니다.[4][5][20]
- **WS-RECOVER (CAP-04/C3):** 공식 `KISWebSocket`은 `PINGPONG`에 WS `pong` 제어 프레임, python-kis는 JSON 재전송을 사용한다. 참조 간 차이를 계약처럼 합치지 않는다. 가짜 소켓에서 `PINGPONG`/ACK/신선한 시세를 각각 독립 확인하고, 거절/중복 ACK·이전 세대·인증 만료·백오프/상한·순서 역전·휴장·단절 뒤 결측을 시험한다. 권한과 전송 게이트 통과 후 정규장 공개 TR 한 개에서 ACK→시세 시각→통제 재접속→재구독 ACK→REST 대조를 추적한다. REST로 채울 수 있는 스냅샷/봉만 복구하며 안전한 이벤트 키 없이는 틱의 정확히 한 번 복원을 주장하지 않는다.[3][9]
- **ORDER-CONTRACT (CAP-08):** AlgoLab의 Builder 실전 TR·손절/익절·백그라운드 루프 주장은 2026-11-08 `3a9be59` 표본에 관한 공급자 보고다. 여기서는 XLSX와 고정 **공식 예제** TR의 일치, 주문/체결조회 역할 및 위 Builder 일봉 한계만 확인했다. 현 Builder의 실전 주문이나 보호 동작을 재현했다고 쓰지 않는다. 신규 TR 옛 버전 혼용·`F/M`/커서 누락·접수/부분체결/취소·타임아웃 미확정은 오프라인 대사 시험에만 사용한다.[17][21][22]

## 우선 공개 구현 두 개 — 읽은 코드만, 의존성 추가 없음

| 소스·요구 | 가져올 패턴 / 공식 계약과 다른 점 / 시험 |
| --- | --- |
| **`Soju06/python-kis@3be3d012a4398cded24edf761351516a0d7d7083`** (MIT, `LICENCE`) · `pykis/client/websocket.py` · MNF-03/04, C3[9][10] | `subscribe` 희망 `_subscriptions`, `_handle_control`의 ACK 등록 `_registered_subscriptions`, `_on_open`의 등록 초기화→`_restore_subscriptions`, 이전 소켓 콜백 무시를 참고. `connected`는 ACK/데이터 정상과 별개이며 재연결 고정 간격 루프·자동 실전 경로·키 처리 또는 `OPSP0002` 일괄 수용은 복제하지 않는다. `WS-RECOVER`: 새 세대·요청한 TR/심볼의 ACK만 인정, ping 정상/데이터 stale, 재시도 상한 및 정지 후 호출 없음. |
| **`sharebook-kr/mojito@da87f1470b2b6f178138f506c30248832473c608`** (MIT, `LICENSE`) · `mojito/koreainvestment.py` · MNF-01/02/03, B2[11][12] | `fetch_price`/`fetch_domestic_price`(시트 29)/`fetch_oversea_price`(250)의 분기, `fetch_ohlcv_domestic`(40)/`fetch_ohlcv_oversea`(248)의 파라미터, `fetch_today_1m_ohlcv`(49)의 시간 역행, `fetch_symbols`의 KOSPI/KOSDAQ 분류만 참고. `fetch_ohlcv_recent30`(28) `FID_ORG_ADJ_PRC=1`과 기간별(40)의 `0`이 각각 수정주가; 해외 `MODP=1`이 수정주가. `fetch_ohlcv` 해외 분기가 존재하지 않는 `fetch_ohlcv_overesea`를 호출(정적 오타), 실제 함수 `fetch_ohlcv_oversea`는 단발; 국내 단발도 범위 보장 없음. 분봉 고정 장 시간/빈 응답·커서 무진전 방어 없음, `requests.get().json()` 성공 가정, 토큰 파일·압축 해제는 채택하지 않는다. `REST-SCOPE`: 거래소/거래일·조정 플래그·심볼·빈 응답·중복/무진전·오류·페이지 한도를 fixture로 분리. |

보조 대조: `kenshin579/korea-investment-stock@e7c8440571907c9a5c45e30c07a617f7d7635960` (MIT) `domestic/quote.go`의 `MarketCode`(`J` 기본)/NXT·통합 주석만 확인. 전체 환경·상품 지원은 인수하지 않으며 국내/해외 구현 전체 정독도 하지 않았다.[13][14]

## AlgoLab 사례 대사 및 적용표

2026-12-01 KST 보존 인덱스 HTML의 실제 상세 링크, 사이트맵 `<loc>`, 본문 메타 목록, 원장 `Sources`의 상세 경로를 파싱해 **같은 고유 50개**인지 확인했다. 원장 본문 메모 50개 및 기술 글 10개가 각각 출처 ID와 일치하고, 보존 상세 HTML 50개와 기술 자료 10개가 있는 것도 확인했다. 현재 공개 검색은 인덱스 표기 50건을 보여 주지만 직접 원문 재수집은 HTTP 403이라 **새 인덱스/사이트맵 전수를 확인한 것은 아니다**.[15][16] 아래 번호는 **[기존 사례 원장](../research/algolab-case-review.md)의 번호**이며, 인수 시험 ID는 예정(통과 표시 아님)이다.

| 기존 사례 번호 | 판단과 대응 시험 ID |
| --- | --- |
| `9,14,25,29,30,36,38` | **채택(패턴)** `AL-01`: 조회 실패≠후보 없음, 유니버스·거래대금 단위·공시 원문/정정/중복·발표시각 확인(MNF-01/02·C5). |
| `8,15,19,27,48` | **채택(패턴)** `AL-02`: 사용자 라벨·모호한 규칙·가설 무효·한도와 신호 독립, `manual_required`(MNF-03/04·C4). |
| `6,12,34,46` | **채택(패턴)** `AL-03`: 실제/추정/합성 구분, 시점·워밍업·증분/배치·비용 및 재현 범위(MNF-06·C4/C5). |
| `10,17,18,22,23,24,28,41,43,47,49,50,51,52` | **채택(반례만)** `AL-04`: 위험 충돌, 미확정·부분 성공, 누적/증분, 취소·재시작·대사 전 차단(MNF-03/04/05·B5). 타 브로커·출금·레버리지 기능 적용 아님. |
| `16,20,26,35,37,40,42,44,53,55` | **채택(경계만)** `AL-05`: 단일 주체, 거래일/세션·단위·시계, 오래되거나 중복된 이벤트와 상태 복원(MNF-04/05·C3/C4/C5). 공개 웹훅·다계좌·외부 전략/주문 제외. |
| `11,13,21,39,45` | **보류(기능)** `AL-06`: 만료/세션 승계·회차/잔량·환경/상품 제한은 무주문 반례만(MNF-04/05·B5); 자동 승계·장외 보호·자동 재전송 기본값 없음. |
| `7,31,32,33,54` | **제외(도입)** `AL-07`: BTC 규칙·지표 UI·공개 서비스·차익 스캐너는 범위 밖; 권한/부작용이 요청으로 활성화되지 않음과 표시 호가≠체결을 확인(C4). |

공개 본문과 두 웹훅 도식에서 확인한 것은 **업체가 설명한 책임 경계**(Pine → 별도 수신 서버 → KIS → 대사)다. Hermes/TradingView MCP 주문이나 실제 성과의 독립 증명은 아니다. 타임머신(6)은 업체 설명상 실제 과거 분봉 + 합성 틱/호가; 서버 완전 호환 또는 실제 체결로 분류하지 않는다. 6·11·12는 본문이 자체 제작이라고 명시한다. 14의 데이터 실패 구분, 42의 세션 복원, 12의 추정 시각 표시만 검증 아이디어로 채택한다. 비공개 코드·계좌·성과·두 도식 외 매체는 독립 확인하지 않았다. 기술 글 56–65는 별도 참고이며 사양 정본이 아니다.

## 공개 투자 프로젝트 대조와 실제 반영 · 2026-12-03 KST

기존 AlgoLab 50건 적용표에 [신규 2건](../research/algolab-case-review.md#12월-3일-추가-사례와-적용)을 추가했다. 공개 투자 프로젝트는 국내 데이터·시장 시간·성과 연구·시뮬레이션·실행 상태의 대표 구현을 확인했다. 코드와 제품을 복제하지 않았으며, 의존성을 추가하지 않고 기존 KIS·Lean·MNF 구성에 필요한 규칙을 구현했다.

| 공개 구현 | 채택·보류 판단 |
| --- | --- |
| [KIS 공식 예제](https://github.com/koreainvestment/open-trading-api) · [python-kis](https://github.com/Soju06/python-kis) · [mojito](https://github.com/sharebook-kr/mojito) · [korea-investment-stock](https://github.com/kenshin579/korea-investment-stock) | 공식 엔드포인트 계약과 네 자리 업종코드, 범위를 제한한 일봉 조회를 사용했다. 다른 공개 구현의 세션·복구·페이지 처리 방식을 대조했고 브로커 전체 래퍼는 도입하지 않았다. |
| [LEAN 시간 모델](https://www.quantconnect.com/docs/v2/writing-algorithms/key-concepts/time-modeling/timeslices) · [Freqtrade 미래 정보 감사](https://www.freqtrade.io/en/stable/lookahead-analysis/) | 조회·봉의 기준 시점 분리와 후보 단계 이후 자료 배제를 적용했다. 최근 일봉에서 당일을 거부하고 종목·지수 날짜와 요청 종료일을 대조한다. 미래 행 오염·결측 회귀는 기존 테스트로 확인한다. |
| [Zipline Reloaded](https://github.com/stefan-jansen/zipline-reloaded) · [pandas-market-calendars](https://github.com/rsheftel/pandas_market_calendars) · [PyKRX](https://github.com/sharebook-kr/pykrx) | 거래 달력과 데이터 날짜의 일치를 분리하고 공동 누락 가능성을 표시한다. 독립 달력과 KRX 시장 전체 정의를 실제 데이터로 대조할 때만 운영 판정에 반영한다. |
| [Backtrader](https://github.com/mementum/backtrader) · [Backtesting.py](https://kernc.github.io/backtesting.py/doc/backtesting/backtesting.html) · [NautilusTrader](https://github.com/nautechsystems/nautilus_trader) | 관측·시뮬레이션·체결 상태를 구분한다. 동일 봉 내 순서 불명과 부분 체결 등은 기존 무주문 검증에 둔다. 새 브로커나 추가 엔진은 도입하지 않았다. |
| [Mojito](https://github.com/sharebook-kr/mojito/blob/main/mojito/koreainvestment.py) · [python-kis](https://github.com/Soju06/python-kis) | Mojito의 KIS 서버 만료시각 처리와 TR별 연속조회, python-kis의 호출 제한과 구독 복구 구현을 확인했다. 현재 조회 서비스는 서버 만료시각과 암호화 캐시를 사용하고, 일봉은 공식 TR에 맞춰 날짜로 이어 읽는다. 추가 TR을 구현할 때 그 TR이 지원하는 연속조회 계약과 중단 조건을 확인한다. |
| [fredapi](https://github.com/mortada/fredapi/blob/master/fredapi/fred.py) · [ALFRED 실시간 기간](https://fred.stlouisfed.org/docs/api/fred/realtime_period.html) | 관측일, 값이 공개·수정된 유효 기간, 판단 기준일을 기록한다. 해당 관측일의 판본 중 판단 시점에 유효한 값을 고르고 일중 공개 시각이 없으면 그날 장중 판단에 소급하지 않는다. 시계열을 특정하면 공식 API로 대조한다. |
| [TA-Lib Python](https://github.com/TA-Lib/ta-lib-python) · [pandas-ta](https://pypi.org/project/pandas-ta/) | KIS 저장 일봉 `kis-history-v6izvamd` 58개에서 TA-Lib 0.8.3으로 마지막 봉 직전 SMA20 `57095`를 재현했다. SMA20 첫 유효값은 20번째, RSI14는 15번째 입력이었다. 중간 결측 뒤 SMA가 끝까지 결측인 경우도 확인했다. pandas-ta 0.4.71b0 배포 코드는 SMA·EMA·RSI에 TA-Lib이 설치돼 있으면 기본적으로 해당 구현을 사용할 수 있다. 연구 규칙 실행은 기존 Decimal 계산을 쓰고 신규 지표 검증 시 계산 구현·초기값·결측 처리를 고정한다. |
| [vectorbt](https://github.com/polakowo/vectorbt) | 대량 파라미터 탐색 후보. 가설과 표본 외 구간을 먼저 확정한다. |
| [Alphalens](https://github.com/quantopian/alphalens) · [QuantStats](https://github.com/ranaroussi/quantstats) | 순위 성능·성과 보고의 참고다. 시점 고정 후보군·비교 기준·충분한 후속 관측이 쌓이면 검증하고, 한 초안의 관측으로 성과 지표를 만들지 않는다. |

**예정 기능의 라이브러리 사전 검증 · 2026-12-03 15:38 KST**

- **후보 순위화:** LightGBM 4.7.0을 우선 연구 후보로 선정했다. 격리된 WSL Python 3.12.3에서 scikit-learn 1.8.0, NumPy 2.5.5, SciPy 1.18.1과 함께 검증했다. 합성 세 그룹 중 앞 두 그룹으로 `LGBMRanker`를 학습했고, 마지막 그룹의 순서와 모델 직렬화 전후 점수가 일치했다. 처음 로딩 시 `libgomp.so.1`이 없어 Ubuntu `libgomp1` 패키지를 임시 환경에 풀어 해결했다. 실제 자료의 시점·정답 정의와 표본 외 비교는 연구 인수 과제다. [LightGBM 4.7.0](https://pypi.org/project/lightgbm/4.7.0/) · [`LGBMRanker`](https://lightgbm.readthedocs.io/en/stable/pythonapi/lightgbm.LGBMRanker.html)
- **ML 연구 프레임워크:** Qlib 0.9.7은 모델 간 데이터 분할과 실험 기록을 재사용할 후보로 둔다. 2026-12-03 KST, WSL Python 3.12.3의 빈 환경에서 앞서 검증한 LightGBM·scikit-learn 버전과 함께 설치를 모의했다. 휠만 허용하면 `gym` 의존성에서 해석이 중단됐고, 소스 빌드를 허용한 모의 실행은 191개 패키지를 해석했다. 단독 LightGBM·scikit-learn 환경은 8개였다. 기본 `LGBModel`은 회귀·이진 분류 손실을 지원하며, 거래일별 `LGBMRanker`를 쓰려면 별도 모델 연동이 필요하다. 한국 종목군·거래일·데이터 가용 시점은 KIS·KRX 원천에서 공급한다. 설치 및 한국 자료 실행은 미검증이다. [Qlib 워크플로](https://qlib.readthedocs.io/en/latest/component/workflow.html) · [사용자 제공 데이터](https://qlib.readthedocs.io/en/latest/component/data.html#converting-csv-and-parquet-format-into-qlib-format) · [0.9.7 모델 구현](https://github.com/microsoft/qlib/blob/v0.9.7/qlib/contrib/model/gbdt.py#L15-L42)
- **KIS SDK:** `python-kis`의 최신 배포판 2.1.6은 2025-10-13 릴리스다. 구독 재연결을 지원하지만 실전 WebSocket 기본값은 `ws://`이며 CAP-04의 보호 전송 조건을 충족하지 않는다. REST는 검증된 조회 소켓을 기본 구현으로 유지한다. SDK 평가는 릴리스와 소스 대조 범위다. [PyPI 배포 기록](https://pypi.org/project/python-kis/2.1.6/) · [2.1.6 전송 설정](https://github.com/Soju06/python-kis/blob/v2.1.6/pykis/__env__.py#L5-L9)

### 한국 주식 Qlib 연구 흐름 [제안]

- **데이터:** FDR 일봉은 공급자와 수정주가 방식을 고정한다. pykrx 외국인·기관 순매수는 종목별 범위, 실제 가용 시각과 결측을 검증한 뒤 연결한다. 기준일별 상장 종목군에는 이후 상장폐지된 종목도 포함한다. 로컬 원본에 거래일·조회 시각·출처·판본을 남기고 Qlib `.bin`을 재생성 가능한 파생물로 둔다. `dump_update`는 종목의 기존 끝 날짜보다 새로운 행을 추가한다. 같은 날짜 정정은 원본 버전을 남기고 영향 범위를 재생성한다. [FDR 공식 문서](https://github.com/FinanceData/FinanceDataReader) · [pykrx 수급 문서](https://github.com/sharebook-kr/pykrx) · [Qlib 증분 구현](https://github.com/microsoft/qlib/blob/v0.9.7/scripts/dump_bin.py#L459-L502)
- **시각:** 당일 종가와 확정 수급으로 판단하는 전략은 다음 거래일부터 평가한다. pykrx 문서의 최종 수급은 18:00 이후이며 KRX 일별 API의 갱신 일정은 다음 영업일 08:00 KST다. 15:15를 유지하는 경우 전 거래일 확정 자료를 기본으로 하고, 당일 자료는 15:15 전에 가용성이 입증된 필드만 허용한다. 주문 시각과 체결 가정에 맞는 가격으로 라벨과 시뮬레이션을 맞춘다. [pykrx 수급 문서](https://github.com/sharebook-kr/pykrx) · [KRX FAQ](https://openapi.krx.co.kr/contents/OPP/COMM/faq/OPPCOMM004.cmd)
- **Qlib:** 다음 실행 가능 시점부터 5거래일의 수익률을 라벨 후보로 둔다. 학습 라벨의 수익률 구간이 검증 구간에 걸치는 표본은 학습에서 제외한다. 같은 시점의 동일 종목군에서 수식과 LightGBM 점수를 기존 상대강도 규칙과 비교한다. 표본 외 Rank IC는 종목 순위의 예측력을, 비용 차감 포트폴리오 MDD는 운용 위험을 평가한다. 순위·성과 기준은 결과 확인 전에 정한다. [Qlib 신호 분석 구현](https://github.com/microsoft/qlib/blob/v0.9.7/qlib/workflow/record_temp.py#L272-L324)
- **Lean·운영:** Qlib의 시점이 고정된 후보 점수를 검증된 KIS·Lean 경로에 넘긴다. 계좌·상품·시점에 맞는 비용과 체결 가정을 확인하고 손절 −5%, 익절 +10%는 연구 파라미터로 둔다. 15:15 진입 평가에는 해당 시점의 가격 자료가 필요하다. 일봉에서 손절가와 익절가를 모두 터치하면 순서 불명으로 기록한다. Codex는 Tailscale·SSH 경유 연구와 복기를 맡는다. 실거래는 별도 승인 후 고정된 규칙·위험 한도·만료를 검사하는 독립 실행기에서만 검토하며 예약이나 SDK가 승인·중복 방지·체결 대사를 대신하지 않는다. [KIS Backtester](https://raw.githubusercontent.com/koreainvestment/open-trading-api/main/backtester/README.md) · [운영 승인 경계](03_INFRASTRUCTURE_SPEC.md#7-후속-실거래-시나리오-계약-및-보안-별도-승인-전-구현연결-보류)
- **첫 인수 범위:** 고정한 소표본에서 원본과 `.bin`을 대조한다. 같은 배치 재실행, 과거 날짜 정정, 15:15 이후 공개된 입력 배제를 검증한다. 이후 가격만 쓴 기준선에 순매수 변수를 추가해 표본 외 개선 여부를 확인한다. 전수 수집과 반복 예약은 이 제안의 검증 결과와 별도 승인에 따른다.

### 로컬 운영 인수

- `save_recent_krx_history`: KIS 실제 6종목과 KOSPI의 56개 관측일 일치 및 끝 날짜 2026-12-02를 확인했다. 조회 2026-12-03 10:50:45–51 KST. 기존 고정 표본 API와 Lean 경로의 제한은 유지한다. 요청 종료일은 한국 시각의 이전 날짜이고, 독립 거래소 달력의 완전성은 미확인이다.
- `read_krx_index_snapshot`: KOSPI·KOSDAQ·KOSPI200 및 전기·전자·운송장비·부품·금융 코드에서 상승·하락·보합 및 거래대금을 읽었다. 조회 10:50:37–44, 10:52:11–13 KST. 장중 스냅샷이라 봉 확정 여부가 없고, 거래대금은 공급자 원단위로 보존한다. 전일 확정봉과 합쳐 진입 허가를 만들지 않는다. [KIS 공식 현재지수](https://github.com/koreainvestment/open-trading-api/tree/main/examples_llm/domestic_stock/inquire_index_price) · [KIS 공식 업종코드](https://github.com/koreainvestment/open-trading-api/blob/main/stocks_info/sector_code.py)
- `create_mnf_screen_draft` → `get_mnf_scenario_seed`: 실제 일봉으로 초안 `mnf-screen-d73f14554600f128681349a4daef5ccfc655f76fb690e83f344427e081c9706b` 저장 완료. 기아를 명시해 초안 ID·데이터·시장 결측이 붙은 시나리오 자료를 읽었고 관찰 전용 종목은 거부했다. 가설·위험·만료 등 사용자 판단은 공란으로 반환한다. 격리 stdio 호출과 운영 소켓에서 검증했다.
- 미진입 복기는 선택 기록을 증거로 연결하면 저장된 판단을 반환하도록 보완했다. 미진입을 체결 성과에 포함하지 않으며 보유·청산 자동 운용 및 실시간 호가 수집은 별개다. 회귀 120개 통과.

## MNF 입력 계층 · 2026-12-03 KST

현재 구현과 실제 자료에서 판정 근거를 확보한 뒤 후속 규칙을 붙인다. 국내 현물은 첫 인수 표본이다. 개별 필드마다 원천, 시장·종류와 세션, 날짜·최초 확인 시각·조회 시각, 확정·정정·결측, 단위·이용 범위를 확인한다. 종목 마스터와 금융 시계열을 후일에 다시 받으면 그 버전이 과거에 알려져 있었다고 간주하지 않는다.

| 입력과 사용 시점 | 현재 연결과 발굴 후보 |
| --- | --- |
| F01·F02 시장·업종·후보군 | **실조회 완료** · KIS 완료 일봉, 장중 폭·거래대금, 날짜별 시장·업종 종가와 거래대금, 현재 종목–업종 매핑. **과거 시장 폭**은 KRX 일별매매정보를 사용한다. 12월 2일 양 시장의 종목 수, 등락·미거래·결측 수, 거래대금이 [FinanceDataReader 고정 아카이브](../research/investor-methods/mnf-input-sources.md#실데이터-인수)와 일치했다. 실제 최초 게시·정정 시각과 과거 업종 소속은 미확인이다. |
| F03·F04·F07 가격·구조·보유 관측 | **일봉 실조회 완료** · KIS 반환 거래일과 OHLCV·수정주가 표시. 시가 갭과 같은 봉 안에서의 순서 불명은 구분한다. 원가격·권리락, 다중 시간축, 실시간 자료가 필요한 가설은 별도 계약 검증이 필요하다. |
| F09·F10 캘린더·공시·정정 | **KIS 개장일 실조회 완료**, 세션의 개폐 시각과 독립 거래소 달력은 별도. [OpenDART 공시검색](https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS001&apiId=2019001)은 접수번호·접수일과 정정 연결의 공식 후보. 장중 판단에 쓸 최초 공개 시각의 출처는 별도 확보한다. [Telegram 리포트 표본](../research/quant-report-feed-pilot.md)은 원문 발견·교차 점검에 사용하며, 날짜·시장 범위가 확인된 수치만 판단용 입력으로 검토한다. |
| 시장 간 자금 이동·거시 배경 | **공급자 후보** · [한국은행 ECOS](https://ecos.bok.or.kr/api/)와 [FRED 관측치·자료 버전](https://fred.stlouisfed.org/docs/api/fred/series_observations.html). 금리·환율·거시 발표의 관측일, 발표일, 정정 시점을 구별할 수 있는 항목부터 검토한다. |
| F05·F06·F08·F11·F12 계획·승인·행동·성과 | **사용자/로컬 기록** · 사전 위험 한도와 승인 범위는 CIO 입력, 관측·결과·복기와 규칙 버전은 로컬 기록. 공개 시장 데이터에서 보유·주문·체결을 추정하지 않는다. |

**실행 증거** · 2026-12-03 13:19:00–07 KST, 기존 조회 소켓과 격리 stdio에서 `read_krx_calendar_day`와 `read_krx_index_daily` 호출에 성공했다. 12월 2일을 기준으로 KOSPI·KOSDAQ·전기전자·운송장비부품·금융의 이전 5개 관측일(11-26, 11-27, 11-30, 12-01, 12-02)이 일치했다. 거래대금은 KIS 제공 단위로 저장하고 별도 원화 변환을 적용하지 않았다. 현재 요약 필드의 상승·하락·보합 개수를 이전 날짜 봉에 붙이지 않는다. KIS 11월 29일 응답은 `trading_day=true`, `market_open_day=false`였다. 개장 여부는 `opnd_yn`을 사용하고 각 플래그 원뜻을 보존한다. [KIS 일자별지수](https://github.com/koreainvestment/open-trading-api/tree/main/examples_llm/domestic_stock/inquire_index_daily_price) · [KIS 국내휴장일](https://github.com/koreainvestment/open-trading-api/tree/main/examples_llm/domestic_stock/chk_holiday)

## MNF 및 C3–C6 추적

| 요구 · 사람 게이트 | 코드 → MCP → 인수 | 판정 / 대표 반례 시험 (새 시험명은 제안) |
| --- | --- | --- |
| **MNF-01 시장 허가** · CIO가 범위·만료·기존 보유 정책 확정 | CAP-02/03 + 거래일·시장 폭/변동성 → `get_market_context` → C4/C5 | CAP-02 fixture는 입력 일부만. `test_market_permit_downgrade`: 허가 하향은 신규 위험 차단, 일괄 청산 아님; 잠정/상충/휴장 차단. 전체 live/채널 미검증. |
| **MNF-02 후보 압축** · CIO가 후보 또는 없음 선택 | CAP-03/05/06 + 승인 공시 원문 → `get_swing_candidates` → C4/C5 | 문서/계획. `test_candidates_missing_peers_and_corrected_disclosure`: 비교군·시점 빈칸, 강제 제외, 공시 정정 중복, 데이터 고장과 `no_signal` 분리. |
| **MNF-03 진입·위험** · 한도·가격 상한·충돌 우선순위 확정 | CAP-01/02/04 + 동결 계획·비용·수량 → `evaluate_swing_plan` → C4 | 기존 현재가 live는 판정 증거 아님. `test_next_eligible_entry_gap_and_expiry`: 장중 돌파 후 종가 실패, 확정 다음 관측 갭/상한, 만료·수량·동일 봉 충돌. 관찰 ≠ 주문. |
| **MNF-04 보유 재판정** · 추가 위험·보호 변경 별도 승인 | CAP-02/04·C3 → `get_swing_state` → C4/C5 | `test_hold_stale_feed_and_no_stop_widening`: 레코드 버전·잔존 위험·장애/정상 조정 분리, 새 근거 없는 손절 확대 금지. 전체 live/채널 미검증. |
| **MNF-05 청산·잔량** · 모호한 종료·재진입 수동 | CAP-04 공개 가격 관찰 + CAP-08 오프라인 상태 → `get_swing_state` → C4 | `test_exit_partial_fill_cancel_reconcile`: 1000 보유/500 제출/300 체결/200 취소 → 700 보유, 활성잔량 0, 전량 체결 아님. 우선순위·역순·중복·타임아웃/재시작 포함. 사적 live/채널 차단. |
| **MNF-06 복기·개선** · 유지/폐기/한 변수 변경은 CIO | CAP-07 + 무거래·탈락·편차/비용/개입 기록 → `get_swing_review`, `get_research_run` → C4/C5, 완료 확인만 C6 | 기존 합성 Lean fixture만. `test_review_point_in_time_and_no_trade`: 미래 자료 제외, 버전 불변, 결과 가림/공개 구분, 입력·결과 ID 재현. 실데이터 소비·채널 미검증. |

C1/C2 공통 인수는 계획의 `tests/test_swing_replay.py`·`tests/test_mnf_workflow.py` 고정 시간순 재생이다. 기존 합성 기록은 MNF 전체 통과가 아니다. 시나리오 ID·revision·허가 revision·`available_at`·세션/품질을 추적하고 모호한 것은 `manual_required`, 근거 부족은 fail closed. 아래 도구명은 예정 계약이며 같은 제한의 기존 도구가 있으면 재사용한다.

| 단계 · 재현 경로 (승인 뒤) | 필요한 관측과 현재 상태 |
| --- | --- |
| **C3 수집** · `tests/test_kis_market_stream.py` / `WS-SCHEMA`, `WS-RECOVER` | CAP-04 공개 정규장 데이터, ACK/시세/복구/REST 대조와 MCP `get_monitor_health`의 `closed/stale/gap/recovering` 확인. 정적 근거만; live/채널 미검증, 전송·승인 게이트 차단. |
| **C4 Bot** · 기존 Telegram DM/Webapp, 동일 요청과 MCP trace | 같은 관측/버전 → 같은 판정과 결과 ID, 빈 결과·잘못된 대상·도구 거부·무단 변경 없음. 실제 유효 allowlist에 셸/직접 HTTP/계좌/승인 쓰기가 없어야 무인 허용. A5와 C2 데이터는 각각 검증; 둘 다 예정이며 discovery는 불충분. |
| **C5 Cron** · 계획의 paused/local 수동 실행과 `hermes cron runs <job_id>` | 장전 놓친 실행은 미발송, 장후/주말은 보고서 재생성만. 휴장/조기종료/장애를 구분하고 보고서 키 중복 억제·최초/복구 전이·실제 MCP trace/결과/전송을 대조. 반복 등록·외부 발송은 미인수·별도 승인. |
| **C6 세션 Heartbeat** · 실제 채널 `/heartbeat status`, 미지원 시 `/loop status` 별도 대조 | 제한된 작업이 `running → completed/failed`, 동일 상태 조용함, 사용자 우선·중지 후 호출 없음. 도구 목록이나 Cron ticker/KIS PING/PONG은 증거 아님. 채널 지원/호출 미검증, 미지원 시 지원으로 표시하지 않는다. |

### 재현 (B1은 무호출)

- 공식 트리: `git -C "$HOME/.local/share/investment-os/kis-ai-extensions-0.1.0/open-trading-api" ls-tree -r -z --name-only f098dc73cd418042d74f3c09c8dc6b80ee50f6a0 -- examples_llm examples_user backtester strategy_builder MCP`. XLSX는 ZIP XML 관계를 해석하고 WS 열은 고정 Git 객체를 Python AST로 파싱해 비교한다.
- 무네트워크 fixture 확인(총 16 통과): `python3 -B -m unittest discover -s tests -p test_kis_quote_check.py -v`, 같은 명령으로 `test_kis_history_check.py` 및 `test_kis_market_service.py`. 승인 없는 WS/REST 실호출·설정 변경 없음. C1–C3 명명 시험·C4–C6 채널 trace는 계획이며 이 문서 작성으로 통과 처리하지 않는다.
- 사례 대사: 인덱스의 `<a href>`·사이트맵 `<loc>`·본문 메타·원장 URL에서 `/cases/[a-z0-9-]+`만 정규화/집합 비교. 기술 글은 `/blog/`의 원장 ID `56–65`로 별도 대조. 원본 보존본은 이전 수집의 증거이며 새로 읽지 못한 목록·매체·비공개 범위를 확대하지 않는다.

## 후속 실행 증거 — 운영 활성화 아님

- **CAP-02/07 · A:** `bash ops/kis_lean_runtime.sh fixture`를 깨끗한 환경·별도 네트워크 네임스페이스에서 실행했다. 고정 Lean 이미지가 합성 63일 중 평가 43일의 종목·기준선 날짜를 정확히 일치하게 소비했고, 워밍업은 각각 20일, 모의 주문과 실주문 0. 결과 `lean-fixture-results/kis-lean-fixture-3h8ljpfs/projects/sample/backtests/Algorithm.json`과 로컬 리포트를 다시 읽었다. 이는 연결·입력·소비 검증이며 KIS 실데이터·전략 우위의 증거는 아니다. 별도로 `tests/kis_history_stdio_acceptance.py` 기본 모드에서 격리 MCP 3+2개, 조회 서비스 health 및 임의 경로 거부를 확인했다. 성공 기록은 입력 지문과 평가 건수 대조를 요구하며, 파일이 바뀌면 이전 결과를 재사용하지 않는다.
- **C1/C2 · MNF-01~06:** `python3 -B -m research.mnf_workflow`의 무주문 합성 리플레이에서 시장 허가→선택→관찰 적격→청산 조건→잔량 대사→복기 6단계를 재현했다. `tests/test_mnf_workflow.py` 13개(허가 하향 전후, 철회, 가격/위험 충돌, 무거래·잠정 자료, 동시 목표/보호, 결과 가림, 미래 가용성, 중복·재시작 포함). `700 보유 / 활성 잔량 0 / 전량 체결 아님`은 fixture 결과다. 실제 MNF 데이터·사용자 규칙 채택·채널 호출은 미검증이다.
- **CAP-04 · C3:** `tests/test_kis_market_stream.py` 8개로 필수 필드 누락, ACK와 신선도 분리, 구독 거부·재접속 세대·날짜 변경을 검증했다. 네트워크 연결 루프와 실제 WS 구독·REST 대조는 미검증이며 보호 전송 조건이 미해결이다. C4–C6과 실제 일봉 MCP 운영 노출은 아직 진행하지 않았다.

### 실제 연결 결과 — 2026-12-02 KST

- CAP-02/07: 관리자 배포 해시와 health 확인 후 운영 시세 서비스에서 실제 58개 거래일이 같은 `005930`/KOSPI 일봉을 저장했다. 확인된 데이터 ID `kis-history-40hza2nq`. 격리 연구 MCP 실행·결과 재조회 ID `r-8fc0987cd4c5e948a74d64e5e29a415b`; 관련 `~/.local/share/investment-os/lean-results/kis-lean-history-10jktp02/`의 보고서·`Algorithm.json`을 독립 대사했다. 평가 38일, 내부 모의 주문 1, 브로커 주문 0. 네트워크 격리의 내부 UID 0을 호스트 사용자 UID로 오인한 첫 MCP 실행 실패를 재현하고 수정했다. 전용 Docker가 정지된 상태에서 systemd 사용자 유닛을 기동해 같은 실제 데이터로 다시 성공 (`kis-lean-history-9pngl33k`). 단위 테스트 94개 통과.
- Telegram DM에서 `/reload-mcp` 후 13개 도구를 재발견했다. `save_krx_history_sample` → `run_history_sample` → `get_research_run` 실제 호출과 `lean-results/kis-lean-history-0rb_q5ik/`의 `Algorithm.json`·보고서를 대조했다. 데이터 `kis-history-v6izvamd`, 결과 `r-135e7415029f076443f70f81e4ecbb54`, 입력 58일/평가 38일/내부 모의 1/실주문 0. 첫 DM 일봉 호출은 상세가 숨겨진 오류로 반환됐고, 같은 서비스 응답을 점검한 뒤 DM 재시도에서 성공했다. 최초 오류의 원인은 확정되지 않았다. **이 샘플 경로만** Telegram 인수 통과; Webapp·MNF 실데이터·Cron/Heartbeat는 미검증. WebSocket live, 계좌·주문은 계속 비활성이다.

### MNF·운영 채널 후속 구현 — 2026-12-02 KST

- **MNF/Bot:** `ops/mnf_mcp.py`를 네트워크 없는 `mnf-observation` stdio로 등록했다. `get_mnf_replay`는 합성 6단계의 전체/결과 가림 버전과 근거 ID만, `observe_mnf_history`는 검증된 로컬 일봉 ID의 기간 비교만 반환한다. 실제 `kis-history-v6izvamd` 58거래일 읽기 및 두 replay 모드의 결과 ID를 직접 검증했다. 현실의 MNF 시장 허가·전략 판단은 시장 폭·거래대금·변동성 기준과 CIO 허가가 없으면 `manual_required`; 샘플 수익률로 대체하지 않는다. 기존 DM 새 도구 검증은 `/reload-mcp` 뒤, Webapp 새 도구 호출은 별도다. Webapp 루프백 제공은 확인했다.
- **C3:** `collect_public_session`의 단일 공개 종목 구독 메시지, PING/PONG, ACK 전 시세 무시, 구독 거절, 타임아웃 및 제한 재연결, 미복구 gap 보존을 구현했다. `tests/test_kis_stream_runner.py`의 주입 소켓으로 재구독과 재시도 상한·거절·휴장 무호출을 시험했다. `get_monitor_health`는 보호 전송이 설정되지 않았으므로 실제 `blocked`만 반환한다. 실전 소켓/접속키 발급·REST 결측 대조·live 수집 미연결이다.
- **C5:** 실제 Hermes Cron에서 로컬 합성 인수 작업 `ee8fd04048f7`을 1회 실행했다(실행 `6f580bed181a418d82bcd4fed6430aa3`). 허용 toolset은 `mnf-observation` 하나, delivery는 local. 저장된 세션에서 `mcp__mnf_observation__get_mnf_replay` **tool 결과**와 `8b8adb0be03b14a38dc3b1818726fbc8dfea890ee9c27cb64e02504536ef0f8d` 및 `outcome_hidden`을 확인했다. 이 빌드는 paused 상태의 `run`을 거부해, 로컬로만 전달하는 1회 일정으로 전환했다. 실행 완료 후 예정 작업 0개. 장전/장후/주말 판정 규칙은 명시 캘린더 fixture(휴장·조기 폐장·장전 지각·기발송)로만 검증하며 실제 캘린더·시장 주기 작업은 활성화하지 않았다.
- **C6:** `<mcp-venv-python> -I -B tests/mnf_heartbeat_acceptance.py r-135e7415029f076443f70f81e4ecbb54`로 로컬에서 설치된 `HeartbeatManager`와 실제 읽기 전용 `get_research_run`을 연동 검증했다. 스토리지는 시험 전용이며 due·선점 복구·중복 억제·종료 뒤 무호출을 확인했다. 반복 사용자 메시지의 무전송·실제 텔레그램 세션 가동 및 실시간 감시를 증명하지 않는다. 기본 Telegram toolset이 범용 도구를 포함하므로 운영 무인 Heartbeat는 격리 검증 전 비활성이다.
- 전체 `unittest` 102개 통과. 계좌·주문·TradingView 및 반복 시장 일정 변경 없음.

## 실운용 SDK 오프라인 요청 대조

2026-12-04 KST. Aside에서 KIS 개발자센터를 열고 KIS 문서 도구로 잔고·체결조회·현금 주문·정정취소를 찾았다. 평균 거래가나 계좌 데이터 없이 공식 예제 커밋 `f098dc73cd418042d74f3c09c8dc6b80ee50f6a0`과 SDK 요청을 대조했다. `python-kis` 2.1.6 wheel의 SHA-256은 `8d23ae452558f4ec0e8c9e4c7ad298b52f98c382b04b59144377a1c06bb65931`이다. 테스트에서 소켓 연결을 차단하고 합성 계좌를 담은 가짜 전송 객체를 사용했다. 증권사 호출은 0회다. [KIS 개발자센터](https://apiportal.koreainvestment.com/intro) · [SDK 2.1.6](https://pypi.org/project/python-kis/2.1.6/)

| 요청 | SDK 2.1.6 | KIS 공식 예제 |
| --- | --- | --- |
| 국내 현금 매수 / 매도 | `TTTC0802U` / `TTTC0801U` | `TTTC0012U` / `TTTC0011U` |
| 국내 주문 취소 | `TTTC0803U` | `TTTC0013U` |
| 최근 주문·체결 조회 | `TTTC8001R` | `TTTC0081R` |
| 잔고 조회 | `TTTC8434R` | `TTTC8434R` |

주문·취소와 거래소를 지정한 체결조회에서 SDK의 `EXCG_ID_DVSN_CD`가 비어 있었다. SDK의 `request`는 `EGW00201` 및 `EGW00123`에서 POST도 반복한다. 제출 결과가 불확실하면 먼저 대사하는 실행 원칙을 적용하려면 이 전송 경로를 그대로 사용할 수 없다. **버전 고정은 보류한다.** 후보 SDK 변경 또는 공식 REST 어댑터는 요청·응답·오류·전송 후 대사를 다시 통과해야 한다. [공식 주문](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/order_cash) · [공식 취소](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/order_rvsecncl) · [공식 체결조회](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_ccld) · [SDK 전송 구현](https://github.com/Soju06/python-kis/blob/3be3d012a4398cded24edf761351516a0d7d7083/pykis/kis.py)

격리 환경에 `python-kis==2.1.6`을 설치한 뒤 `python3 -B tests/kis_contract_probe.py`로 다시 확인한다. 불일치는 종료 코드 1과 JSON으로 확인할 수 있다. 운영 환경에는 이 SDK를 설치하지 않는다. [오프라인 검사](../tests/kis_contract_probe.py)

## 출처 번호

- [1] [KIS Developers](https://apiportal.koreainvestment.com) 및 본 문서 상단의 XLSX.
- [2] [공식 Strategy Builder 일봉 코드](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/strategy_builder/core/data_fetcher.py).
- [3] [공식 예제 인증·WS 클라이언트](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/kis_auth.py).
- [4] [공식 KRX 체결가 예제](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/ccnl_krx/ccnl_krx.py).
- [5] [공식 Backtester WebSocket 구현](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/backtester/kis_backtest/providers/kis/websocket.py).
- [6] [공식 Backtester MCP 서버](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/backtester/kis_mcp/server.py).
- [7] [공식 Backtester MCP 실행](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/backtester/kis_mcp/tools/backtest.py).
- [8] [공식 Trading MCP 호출 경계](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/MCP/Kis%20Trading%20MCP/tools/base.py).
- [9] [python-kis WS](https://github.com/Soju06/python-kis/blob/3be3d012a4398cded24edf761351516a0d7d7083/pykis/client/websocket.py) · [10] [라이선스](https://github.com/Soju06/python-kis/blob/3be3d012a4398cded24edf761351516a0d7d7083/LICENCE).
- [11] [mojito REST](https://github.com/sharebook-kr/mojito/blob/da87f1470b2b6f178138f506c30248832473c608/mojito/koreainvestment.py) · [12] [라이선스](https://github.com/sharebook-kr/mojito/blob/da87f1470b2b6f178138f506c30248832473c608/LICENSE).
- [13] [korea-investment-stock 호가](https://github.com/kenshin579/korea-investment-stock/blob/e7c8440571907c9a5c45e30c07a617f7d7635960/domestic/quote.go) · [14] [고정 저장소](https://github.com/kenshin579/korea-investment-stock/tree/e7c8440571907c9a5c45e30c07a617f7d7635960).
- [15] [AlgoLab 공개 인덱스](https://algolab.co.kr/cases) · [16] [기존 검토·출처 원장](../research/algolab-case-review.md) · [17] [버전이 특정된 Builder 분석](https://algolab.co.kr/blog/kis-strategy-builder-limits-real-order-2026).
- [18] [공식 주식 일봉](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_itemchartprice) · [19] [공식 업종 일봉](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_indexchartprice).
- [20] [공식 통합 WS 함수 예제](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_user/domestic_stock/domestic_stock_functions_ws.py).
- [21] [공식 주문·정정·취소 예제 디렉터리](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock) · [22] [공식 일별 체결조회](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_ccld).
- [23] [공식 종목 마스터 예제](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/stocks_info) · [24] [공식 KRX 현재가 예제](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_price) · [25] 상단 XLSX의 비공개 체결 통보 시트 159.
