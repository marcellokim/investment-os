# AlgoLab 공개 사례 52건 — Investment OS 적용 기록

검토: 2026-12-01 KST. 이 문서는 사례·공식 계약·우리 설계 판단을 분리한 연구 메모다. 실주문, 거래용 인증, 웹훅 배포, 전략 채택을 승인하거나 실행하지 않았다.

## 범위와 근거

- 공개 `/cases` 인덱스의 표기 50건, 목록의 고유 상세 URL 50개, 사이트맵의 상세 URL 50개가 같은 집합이다. 상세 페이지 50개 모두 제목·canonical URL·본문 구조를 검증했다. 아래는 전 건을 검토해 남긴 사례별 메모다. 상세 도식은 KIS+TradingView 핵심 2건만 원본 SVG까지 대조했다. 기타 첨부 매체, 비공개 실행 파일·납품 코드, 고객 계좌와 실거래 결과는 미검증이다. 이 범위는 사이트 전체 블로그, 미공개 프로젝트 또는 업체가 표시하는 누적 납품 전체가 아니다.[1][2]
- 인덱스 소개가 납품 사례 중심이라고 해도, 타임머신·미체결 승계·매매일지 등은 각 페이지가 자체 제작이라고 밝힌다. 블로그는 연결에 직접 필요한 관련 글 10건만 별도로 검토했다. 공급자 자기보고를 시장 성과나 우리 환경의 작동 증거로 바꾸지 않는다.[3][6][11]

## 원래 설계와 사례에서 확인한 것

**이전 `SYN-SWING-V1`에는 실제 연결을 검증할 근거가 없었다.** MNF 연구에서 논의한 종가와 가격 조건을 가상 숫자와 임의 시점으로 옮긴 단위 테스트다. `13/13`은 그 입력의 분기 일치이지 KIS 호환·체결·전략 우위가 아니다. 고정 시점을 실제 전략으로 채택할 이유도 없다. 별도 리플레이 구현을 후속 작업의 우선순위에서 뺀다.

**AlgoLab의 가까운 두 사례는 `Pine → 웹훅 수신/검증 → KIS Open API → 주문 상태 대조·알림`이다.** 미국주식은 계좌별 설정·호출 분리, 나스닥 선물은 시세·주문 제약과 늦거나 겹친 이벤트를 설명한다. 그림까지 보면 두 사례의 주문 전송자는 별도의 서버이며, TradingView MCP나 Hermes가 주문을 호출한 사례가 아니다.[37][40]

- 원본 도식에서 이 역할 구분을 확인했다.[75][76]
- 계좌 3개, 공개 웹 서버, 새 대시보드는 공개 사례의 구성이지 우리 요구가 아니다.[37][40]

| 우리 구성 | 역할 및 검증 경계 |
| --- | --- |
| **Hermes Agent** | 주 인터페이스 및 제어·감사 층. 기존 Telegram/Web UI에서 승인 전 시나리오 작성·근거 확인·상태 설명·예외 보고. MCP를 네이티브로 호출할 수 있지만, 도구 연결은 계좌나 주문 승인과 별개다. 장중에 모델 판단으로 주문을 내는 구성이 아니다.[66] |
| **KIS Code Assistant MCP** | 공식 API 카탈로그를 찾는 도구. 로컬에서 문서 검색만 확인했다. KIS 공식 예제의 실제 TR/상품/환경과 대조할 때 쓰되, 시세·잔고·주문 수행을 입증하지 않는다.[56][74] |
| **KIS Trading MCP / 주문 환경** | 공식 Trading MCP는 시세·잔고·주문 및 실전/모의 구분을 문서화하지만 동적 코드 다운로드/실행도 명시한다. 실제 도구 목록, 모의 키만으로 구동 가능한지, 키·네트워크·파일 권한 경계는 미검증. 승인 전 기본 Hermes 세션에 거래 권한을 주지 않는다. 주문 실행 경로는 기존 03 §7의 결정론적·격리된 KIS Open API 경계를 적용하고, Trading MCP는 지원 범위와 안전성 확인 대상이다.[70][74] |
| **TradingView MCP / Pine** | 사람 요청에 따른 표시·시각 검토가 대상. OAuth와 로컬 도구 목록/조회는 미검증. TradingView 이용약관 §3 및 §27은 제공되는 시세·알림·출력을 자동매매 또는 알고리즘 판단에 쓰는 것을 제한한다. 웹훅은 기술적으로 별개 기능일 뿐 허가의 근거가 아니다. 해당 권리가 별도로 확인되기 전 자동 주문 입력에 넣지 않는다. 승인된 규칙의 주문 판단은 사용 허가가 확인된 KIS 데이터로 별도 계산한다.[67][68][69] |

- 검토 당시 로컬 `hermes mcp list`: `kis-code` 4개 선택·활성, `tradingview` 5개 선택·비활성, KIS Trading MCP 미등록. `ops.doctor` 결과는 `kis_docs: verified`, `tradingview: awaiting_oauth`, `orders: not_implemented`였다. 선택 개수는 실제 OAuth 이후 발견한 TradingView 도구 개수가 아니다.

## 먼저 확인할 실제 계약

1. **공식 샘플의 계약과 운영을 구분한다.** AlgoLab의 Builder 분석은 과거 커밋에 대한 것이다. 검토 시점 공식 `main`(`f098dc73cd418042d74f3c09c8dc6b80ee50f6a0`)의 국내 일봉 함수는 요청 한 번 후 정렬과 `tail`만 하는 것을 정적으로 재확인했다. 함수에 연속조회가 없다는 증거이지 실제 총 반환 한도, 실전 TR 오류, 손절·익절 적용과 백그라운드 루프까지 재현했다는 뜻이 아니다. 포털/공식 샘플에서 상품과 모의·실전별 엔드포인트를 구별한다.[57][72][73]
2. **첫 통합 거래 사례는 ‘신호 여러 개’가 아니라 ‘주문 한 건의 끝까지’다.** 승인과 환경 확인을 거쳐 한 상품·한 세션에서 접수와 체결을 구분하고, 체결이 일부인 경우 취소 후 남은 주문과 보유량을 대조한다. 응답이 사라졌을 때는 실패로 단정하지 말고 주문·체결·잔고를 조회한다. 중복 이벤트와 재시작이 다시 주문을 만들지 않는지도 별도로 확인한다. 일반적인 승인·상태 불변조건이고 자산군이나 스윙 조건을 새로 정한 것이 아니다.[11][22][63]
3. **재시작과 세션 전환을 먼저 검증한다.** AlgoLab SOXX 사례의 관심사는 ETF 전략이 아니라 날짜 경계·상태 복원이다. 국내 5분봉 사례에선 API 오류로 후보가 안 나온 것과 원래 없었던 것을 분리한다. 셸이나 텔레그램이 중단되더라도 승인된 실행·위험 경계는 유지하고, 대조가 끝나기 전 신규 위험을 막는 것이 우리 판정 기준이다.[14][42][59]
4. **리플레이가 나중에 필요하면 대상부터 정한다.** AlgoLab 타임머신은 KIS 형태의 인증·시세·주문·잔고·체결통보에 기존 봇을 붙여 장애를 찾는 통합 시험이다. 실제 과거 분봉을 쓰지만 분봉 안의 틱과 호가는 합성이며, 동일 요청에 대한 실서버 전수 대조나 NXT 재현이 아니다. 우리의 다음 작업은 독자 리플레이 개발이 아니라 공식 계약 대조와 권한 있는 실제 읽기·모의 검증 설계다. 업체가 설명한 진짜 키가 든 봇 전달이나 주소 가로채기 방식은 채택하지 않는다.[6][62]
5. **복기는 거래 사실과 추정을 분리한다.** 매매일지 사례의 체결가·수량은 브로커 응답에서 오지만, 조회에 체결 시각이 없으면 분봉상의 시간을 추정한다. 추정값을 실제 체결로 기록하지 않는다. 성과 시험을 나중에 한다면 시작일 민감도와 Pine/Python의 데이터·체결 차이를 검증하되, 지금의 환경 검증과 분리한다.[12][34][60]

## 사례 전체 — 인덱스 순서

각 항목의 앞부분은 AlgoLab 공개 본문, `→` 이후는 우리 쪽 적용 또는 제외 판단이다.

- **KIS 타임머신** — 분봉·가상 시각과 KIS 형태 응답으로 기존 봇 시험. → 브로커 경계를 검사하는 참고; 가공 호가·체결을 실거래와 구분.[6]
- **BTC 추세 돌파 지표** — 과거 진입·청산과 현재 관찰 가격을 차트에 표시. → 연구 표시의 예; BTC 규칙과 주문은 제외.[7]
- **자연어 규칙표·백테스트** — 자연어를 규칙으로 바꾸고 성립하지 않거나 변환 어려운 항목을 드러냄. → Hermes 초안·검토와 실행의 구분.[8]
- **키움 조건식 성적표** — 조건 편입 시점 이후 분봉과 가격을 붙여 비교. → 최초 관측·비용을 붙이는 후보 평가; KIS 기능으로 추정 금지.[9]
- **MT5 금 주문 패널** — 손절선을 기준으로 수량 계산, 일일 손실 잠금. → 주문 전 위험과 브로커 보호 기능을 분리; MT5 동작을 KIS에 가정하지 않음.[10]
- **KIS 미체결 지정가 승계** — 장 종료 후 남은 지정가 수량을 별도 세션에 이어냄. → 상태·만료·중복 대조만 차용; 자동 승계 기본값 미채택.[11]
- **KIS 매매일지** — 체결과 분봉을 묶어 복기, 일부 시각은 추정. → 실제/추정 상태를 분리한 Hermes 보고.[12]
- **KIS 미국 ETF LOC 분할** — 주문과 다음날 체결을 대조해 회차·평단 갱신. → 접수 기준 회차 증가 금지; LOC·레버리지 전략 미채택.[13]
- **KIS 국내 5분 스크리닝** — 분봉 재요청 캐시, 데이터 실패와 기준 미달 로그 분리. → 데이터 정상 여부와 `신호 없음`을 분리.[14]
- **TradingView RSI·캔들·거래량** — 흔한 정의로 구현했더니 사람이 짚은 신호를 놓침. → 사용자 라벨과 조건 해석 대조; 표시용 유지.[15]
- **TradingView→코인선물→Telegram** — 릴레이 장애와 PC·서버 중복 실행이 주문에 영향. → 운영 UI와 실행기의 장애·중복 경계를 분리.[16]
- **멀티체인 출금** — 일회성 요청과 실제 전송 대조. → 되돌릴 수 없는 요청의 상태 검증만 참고; 출금 기능 제외.[17]
- **키움 6계좌 릴레이** — 취소 통지를 새 접수로 읽어 재주문이 반복된 사례. → 전이별 판정 테스트; 다계좌·물타기 제외.[18]
- **TradingView Pine 위험 가드** — 고객의 진입 로직과 일일 정지·최대 손실 계산을 분리. → 전략과 위험 통제를 독립시킴; Pine을 주문 통제 정본으로 쓰지 않음.[19]
- **NH WTI 선물** — 주문 전 연결 점검을 먼저 만들고 새 버전 실서버 확인을 남김. → KIS에서도 기능별 증거와 미검증 상태를 분리.[20]
- **엔진 병목 개선** — 규칙과 화면을 보존하고 주문 경로 문제를 조사. → 먼저 계측·병목 확인; NXT 모의 제약은 공식 재확인.[21]
- **KIS 미니 코스피200** — 응답이 늦은 청산을 재전송해 반대 포지션 발생. → 제출 결과 모름 상태, 진입·청산·취소 공통 대조.[22]
- **키움 REST 다종목 그리드** — 그리드 재생성 시 내부 수량 재초기화가 재매수 유발. → 설정 변경 전에 브로커 상태 보존·검증.[23]
- **키움 수동매수·자동매도** — 사람 진입, 프로그램 청산; 읽기 오류를 빈 잔고와 분리. → 최소 역할 분담과 읽기 실패 차단의 예.[24]
- **키움 미국주식 AI 뉴스 알림** — 추측한 TR이 실패했고 중복 알림을 억제. → API를 공식 계약부터 확인, 분석·알림을 주문과 분리.[25]
- **MT5 NAS100 역추세** — 계좌별 포인트 단위·스프레드·서머타임 오해. → 상품·거래소 단위를 검증하고 보류 이유를 기록.[26]
- **TradingView KRX 이평·RSI·MFI** — 동시 충족 조건이 지나치게 드물어 시각적 확인과 규칙 변경을 구분. → 조건 실효성을 테스트하고 프리셋 숫자 미채택.[27]
- **키움 3슬롯 조건검색** — 누적 체결수량을 합산하거나 조회 지연을 빈 잔고로 오인. → 누적/증분 의미, 수동 체결 귀속, 대조 완료 게이트.[28]
- **키움 순위·LS/네이버 알림** — 추정한 요청 옵션이 감지 주기를 왜곡. → 응답 성공과 요구한 시세·주기를 구분.[29]
- **키움 일봉 대량 계산** — 실제 입력 형식과 거래대금 단위/결측 때문에 결과 왜곡. → 입력 샘플·값 단위부터 검증.[30]
- **TradingView 7기능 지표** — 표시 기능과 설정이 급증해 신호 밀도·UI 수정. → 지표 추가보다 관측 가능성과 조작 부담 우선.[31]
- **바이낸스 대규모 시그널 감시** — 대량 조회와 공개 서비스 운영. → 속도 한도·알림 사례만 참고, 상시 SaaS 미도입.[32]
- **차익거래 서비스 랜딩** — 주문과 무관한 정적 소개·문의 서비스. → 프로젝트 밖, 신규 대시보드·서버 근거로 쓰지 않음.[33]
- **Pine/Python 백테스트 대조** — 여러 조건을 동시에 만족하는 결과를 찾지 못했고 엔진 결과 차이를 조사. → 가정 대조와 결과가 없다는 결론을 허용.[34]
- **키움 주도주+TradingView 웹훅** — 종목 후보가 바뀌는 동안 이벤트가 들어오는 동기화 문제. → 후보 시점·버전과 이벤트 유효시간의 필요; 공개 터널 미채택.[35]
- **키움 조건검색·뉴스** — 호출 한도를 대기열과 캐시로 관리. → 뉴스 근거를 남기되 외부 텍스트를 주문 허가로 쓰지 않음.[36]
- **TradingView→KIS 나스닥 선물** — 웹훅 검증과 독립 API 전송, 상태 대조. → 운영 책임 경계 채용; 해외선물·시세료·실계좌 시험 조건은 미채택.[37]
- **LS 뉴스→Telegram** — 뉴스 종목 매칭, 재확인, 중복 억제, 주문 없음. → Hermes 예외 브리핑의 참고.[38]
- **KIS 미국주식 프리마켓 보호** — 미국장 세션·서머타임과 주문 거래소를 구별. → 세션 계약을 확인하기 전 장외 보호나 체결을 약속하지 않음.[39]
- **TradingView→KIS 미국주식 다계좌** — 주문 중복 검사·계좌별 상태·공개 서버의 예. → 책임과 상태 조회는 참고, 5초 중복 창·무조건 재전송·다계좌·TV 자동주문은 복제하지 않음.[40]
- **IBKR 주식 그리드** — 시작 순간 주문 폭주와 가격 레벨 중복을 방지. → 기동과 재기동은 별도 검증; IBKR 로직은 범위 밖.[41]
- **KIS SOXX 3세션** — 세션 상태 저장과 재기동 시 새 진입 억제. → 거래일/세션 키와 복원 우선; 레버리지 전략 제외.[42]
- **키움 멀티슬롯·종목풀** — 같은 계좌 중복 설정이 체결 통보·반복 매수에 영향. → 한 실행 주체와 상태 귀속. 중앙 관리 웹앱 미도입.[43]
- **키움 REST 이평 크로스** — 봉 확정과 거래소별 주문 방식 구분. → 시세 시각과 주문 적용 세션을 분리, NXT 규칙은 공식 재확인.[44]
- **키움 REST PSAR·MACD** — 시간외 청산 시 다른 주문 경로가 필요했던 사례. → 세션별 지원 차이만 차용; 자동 대체 경로 미채택.[45]
- **LS KOSPI200 선물** — 증분 계산과 배치 계산 결과를 따로 맞춰 봄. → 실시간/검증 경로 간 지표 일관성의 예.[46]
- **MT4 금 마틴게일** — 강제청산 가정을 넣어 손실 한계 평가. → 모델에 빠진 강제 종료를 테스트하라는 교훈만 채용.[47]
- **TradingView 파동 다이버전스** — 사람이 긋는 선과 기계 변곡점의 정의가 달랐음. → 해석이 불명확하면 검토 단계에서 명시; 차트를 실행 근거로 쓰지 않음.[48]
- **바이낸스 RSI 선물** — 재연결 후 실제 포지션과 주문 상태 대조. → 브로커 대조 참고; 레버리지·전략 제외.[49]
- **김치프리미엄 양쪽 체결** — 한쪽만 체결되면 예정하지 않은 위험 노출. → 부분 성공을 성공/실패 이분법에 넣지 않음; 차익거래 미도입.[50]
- **업비트 다중 볼린저** — 동시 보유·종목당 노출·손실 한도를 함께 검사. → 중앙 위험 한도가 각 신호보다 우선.[51]
- **다중 거래소 입금→매도** — 주문 성공 표시의 형태가 거래소마다 달랐음. → 공급자별 응답 계약부터 확인; 크립토 연동 미도입.[52]
- **업비트/빗썸 그리드** — 시계 오차와 호가 단위로 거부가 발생. → 시각·단위 검증; 주문 전략 제외.[53]
- **14거래소 차익 스캐너** — 표시된 가격보다 수량별 호가 깊이를 봄. → 표시 가격은 실제 체결 가능성과 다름; SaaS 구조 미도입.[54]
- **MT5 추세추종 EA** — 경제 이벤트 전후와 변동성에 맞춘 조건. → 예외를 사전에 명시하는 참고; 정책·숫자 미채택.[55]

## 12월 3일 추가 사례와 적용

Aside에서 공개 인덱스와 사이트맵의 정규화된 상세 URL을 대조했다. 둘 다 52개이며 앞서 검토한 50개를 모두 포함한다. 추가 2개 상세 글을 열어 방법·한계까지 확인했다. 기존 50개의 개별 판단과 근거는 위 12월 1일 기록에 남긴다.

| 신규 사례 | 확인한 위험과 반영 |
| --- | --- |
| 호가 히트맵 [77] | 호가 밖으로 이동했거나 재연결로 관측이 끊기면 잔량이 사라진 이유를 확인할 수 없다. 체결과 취소 분류도 관측된 체결을 맞춰 본 추정이다. 기존 WS 상태의 연결·신선도·결측 구분을 유지하고, 신규 KIS 스냅샷에 조회 시각과 확정 여부를 표시했다. 호가 집계를 통해 체결이나 취소를 판정하는 기능은 생략한다. |
| TradingView 거래 목록 점검 [78] | 거래정지·가격 제한·장 구분·비용·호가 가정 때문에 성과가 달라진다. 성과가 큰 거래·연도에 대한 민감도는 서로 겹칠 수 있다. 최근 일봉과 현재 스냅샷을 분리하고, 동일 봉 안 충돌·가격 관측·체결을 구분하는 기존 검사를 유지했다. 비용·체결 민감도는 향후 검증 가설에 한해 별도 비교한다. 책정한 비용이나 보정 수치를 우리 기본값으로 사용하지 않는다. |

전체 52건 중 서로 겹치는 적용 패턴은 [기능 매트릭스](../docs/10_KIS_CAPABILITY_MATRIX.md)에 통합했다. 업체의 비공개 구현·고객 성과는 확인 범위 밖이다.

## 관련 기술 글 10건 — 별도 참고

- 두 KIS MCP의 문서/실행 구분과 공식 예제의 버전 추적.[56]
- Strategy Builder 조사: 자동 루프·청산 기본값·주문/일봉 경로는 사용 버전에서 별도 확인.[57]
- 주문 ReadTimeout: 서버 접수 여부를 모르는 상태로 취급.[58]
- 중복 실행: 인스턴스 중복과 재시작 후 같은 주문의 중복을 따로 봄.[59]
- 백테스트 시작일: 기간을 바꾼 결과와 워밍업을 비교.[60]
- 신·구 주문 TR: 포털 및 고정 커밋에 대한 재검증 후보.[61]
- 모의와 실전: 인증/경로/데이터·지원 주문의 차이.[62]
- 체결조회: 접수와 체결, 연속조회, REST 대조와 WebSocket 통보.[63]
- TradingView 연결 가이드: 기술 경로 설명, 데이터 권리 증빙은 아님.[64]
- 웹훅 전달 방법: 통신 수단의 예, 공개 터널이나 자동주문 도입 근거는 아님.[65]

## Sources

[1] https://algolab.co.kr/cases
[2] https://algolab.co.kr/sitemap.xml
[3] https://algolab.co.kr/llms.txt
[6] https://algolab.co.kr/cases/kis-autotrade-bot-time-machine-past-day-test
[7] https://algolab.co.kr/cases/tradingview-btc-trend-breakout-indicator
[8] https://algolab.co.kr/cases/strategy-lab-plain-korean-rule-backtest
[9] https://algolab.co.kr/cases/kiwoom-condition-search-scorecard
[10] https://algolab.co.kr/cases/mt5-xauusd-order-panel-risk-lot-daily-lock
[11] https://algolab.co.kr/cases/kis-unfilled-limit-order-aftermarket-carry
[12] https://algolab.co.kr/cases/kis-stock-trade-journal-auto-review
[13] https://algolab.co.kr/cases/kis-us-etf-loc-split-buy-autotrade
[14] https://algolab.co.kr/cases/kis-domestic-5min-score-screening-autotrade
[15] https://algolab.co.kr/cases/tradingview-rsi-candle-pattern-volume-signal
[16] https://algolab.co.kr/cases/tradingview-webhook-bitget-binance-futures-telegram
[17] https://algolab.co.kr/cases/multi-chain-exchange-withdrawal-bot
[18] https://algolab.co.kr/cases/kiwoom-openapi-6account-relay-buy
[19] https://algolab.co.kr/cases/tradingview-pine-strategy-risk-guard-addon
[20] https://algolab.co.kr/cases/nh-futures-wti-crude-oil-autotrade
[21] https://algolab.co.kr/cases/autotrade-engine-rewrite-bottleneck-fix
[22] https://algolab.co.kr/cases/kis-mini-kospi200-futures-3zone
[23] https://algolab.co.kr/cases/kiwoom-rest-grid-multistock
[24] https://algolab.co.kr/cases/kiwoom-rest-manual-buy-auto-sell
[25] https://algolab.co.kr/cases/kiwoom-rest-us-stock-ai-news-alert
[26] https://algolab.co.kr/cases/mt5-nas100-vwap-band-reversal
[27] https://algolab.co.kr/cases/tradingview-krx-ma-cross-rsi-mfi-signal
[28] https://algolab.co.kr/cases/kiwoom-openapi-3slot-multi-account-condition
[29] https://algolab.co.kr/cases/kiwoom-rest-ranking-news-telegram-alert
[30] https://algolab.co.kr/cases/kiwoom-openapi-daily-bar-bulk-screener
[31] https://algolab.co.kr/cases/tradingview-crypto-futures-7in1-indicator
[32] https://algolab.co.kr/cases/binance-signal-monitor-web-service
[33] https://algolab.co.kr/cases/arbitrage-landing-page-telegram-inquiry
[34] https://algolab.co.kr/cases/tradingview-pine-strategy-python-backtest
[35] https://algolab.co.kr/cases/kiwoom-leadstock-screening-webhook
[36] https://algolab.co.kr/cases/kiwoom-condition-search-news-filter
[37] https://algolab.co.kr/cases/nasdaq-futures-kis-tradingview
[38] https://algolab.co.kr/cases/ls-news-detection-telegram-alert
[39] https://algolab.co.kr/cases/kis-us-premarket-stoploss
[40] https://algolab.co.kr/cases/kis-tradingview-webhook-us-stocks
[41] https://algolab.co.kr/cases/ibkr-us-grid-trading
[42] https://algolab.co.kr/cases/kis-soxx-3session-etf
[43] https://algolab.co.kr/cases/kiwoom-multislot-server-pool
[44] https://algolab.co.kr/cases/kiwoom-rest-ma-cross
[45] https://algolab.co.kr/cases/kiwoom-rest-psar-macd-daytrade
[46] https://algolab.co.kr/cases/ls-kospi200-futures-autotrade
[47] https://algolab.co.kr/cases/mt4-xauusd-hedge-martingale
[48] https://algolab.co.kr/cases/tradingview-wave-energy-divergence
[49] https://algolab.co.kr/cases/binance-usdtm-rsi-futures-bot
[50] https://algolab.co.kr/cases/kimchi-premium-arbitrage-bot
[51] https://algolab.co.kr/cases/upbit-multi-bollinger-bot
[52] https://algolab.co.kr/cases/multi-exchange-deposit-autosell
[53] https://algolab.co.kr/cases/upbit-bithumb-grid-martingale
[54] https://algolab.co.kr/cases/kimp-scanner-web-saas
[55] https://algolab.co.kr/cases/mt5-ea-trend-following
[56] https://algolab.co.kr/blog/kis-api-claude-chatgpt-official-repo-ai-materials-2026
[57] https://algolab.co.kr/blog/kis-strategy-builder-limits-real-order-2026
[58] https://algolab.co.kr/blog/requests-readtimeout-order-retry-duplicate-2026
[59] https://algolab.co.kr/blog/algotrading-bot-duplicate-instance-lock-2026
[60] https://algolab.co.kr/blog/backtest-start-date-sensitivity-2026
[61] https://algolab.co.kr/blog/kis-api-order-tr-id-tttc0012u-new-old-2026
[62] https://algolab.co.kr/blog/kis-paper-trading-limits-2026
[63] https://algolab.co.kr/blog/kis-api-inquire-daily-ccld-order-status-2026
[64] https://algolab.co.kr/blog/tradingview-algotrading-complete-guide-2026
[65] https://algolab.co.kr/blog/tradingview-webhook-guide
[66] https://hermes-agent.nousresearch.com/docs/user-guide/features/mcp
[67] https://www.tradingview.com/policies
[68] https://www.tradingview.com/mcp/docs
[69] https://www.tradingview.com/support/solutions/43000529348-how-to-configure-webhook-alerts
[70] https://raw.githubusercontent.com/koreainvestment/open-trading-api/main/MCP/Kis%20Trading%20MCP/Readme.md
[72] https://apiportal.koreainvestment.com
[73] https://raw.githubusercontent.com/koreainvestment/open-trading-api/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/strategy_builder/core/data_fetcher.py
[74] https://github.com/koreainvestment/open-trading-api/tree/main/MCP/KIS%20Code%20Assistant%20MCP
[75] https://algolab.co.kr/cases/img/nasdaq-architecture.svg
[76] https://algolab.co.kr/cases/img/kis-tvwebhook-flow.svg

[77] https://algolab.co.kr/cases/orderbook-heatmap-big-order-filled-or-pulled
[78] https://algolab.co.kr/cases/tradingview-backtest-trade-list-reality-check
