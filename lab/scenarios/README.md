# 시나리오 검증 · WSL 로컬

시장·업종·종목 가설을 YAML 또는 기존 Markdown 시나리오에 기록합니다. Antigravity CLI (`agy`)에서 데이터 판본과 시나리오 버전을 지정하면 공통 실행 조건으로 비교하고, 실행 ID로 근거를 다시 읽을 수 있습니다. 파일은 [투자 정본](../../docs/02_INVESTMENT_PLAYBOOK.md)과 [인프라 정본](../../docs/03_INFRASTRUCTURE_SPEC.md)의 연구 전용 범위를 따릅니다.

일상 운용은 `python3 -m runtime.core.mnf_cli`(또는 `./operate/invest`)로 시작합니다. 장전 브리핑부터 CIO 선택지·장후 복기·주간 교정까지 [MNF 운용표](mnf-workflow.md)를 따릅니다. 아래 연구 환경은 시나리오 변환·비교와 리허설에 사용합니다.

## 5년 전종목 PIT & OOS 캘리브레이션 (v2.2, 2026-12-31 KST)

- **PIT DB 빌더**: `lab/scenarios/krx_pit_5y.py` → `.local/datasets/krx-pit-5y/pit.sqlite3` (`676 MB`, gitignored) 및 Qlib 내보내기 `.local/datasets/krx-pit-5y/qlib_csv`.
  - `daily_ohlcv` `3,210,955` rows (`2022-01-03` ~ `2026-12-29`, `1,220` 거래일) · `symbols_meta` `2,987` 종목 (상장폐지 `315`, 관리이력 `523`, 금융업 `41`)
  - `index_ohlcv` `6,201` rows (`KS11`, `KQ11`, `US500`, `IXIC`, `SOXX`) · `financials_pit` `103,547` rows (OCF 포함 `1,367`) · `corporate_events` `113` rows
  - `macro_pit` `14,809` rows / `18` 계열 (FRED 12 = `10,955` + 한국은행 ECOS 6 = `3,854`, `ECOS_M2`=`161Y005/M/BBHS00`, 오류 `0`건)
- **OOS 절제·캘리브레이션 엔진**: `lab/scenarios/oos_ablation_5y.py` → [5년 PIT 절제 리포트](krx-5y-pit-ablation-report.md) · [`runtime/analysis/calibrated_registry.json`](../../runtime/analysis/calibrated_registry.json) (`v2.2-5y-pit-2026-12-29`).
  - 단독 33기법 전원 `REPORT_ONLY`, 12개 조합 재검증 결과 **`T32+weekly_mtf`** 유일 승격 (`routing_025r_10r`: IS `227`건 `+0.809%`, OOS `153`건 `+1.681%`, `ex-top2 +0.797%`, PF `1.43`, `+0.475R`).
  - G06 1R 포트폴리오 OOS (`1억 원` 시작, 왕복 비용 `0.28%`): `1억 2,949만 원` (`+29.50%`, CAGR `+14.87%`, MDD `22.55%`, `123`건).
  - ML Ranker (`HistGradientBoostingRegressor` 폴백): OOS RankIC `+0.0991`, RankICIR `+0.7316`, 5일 Long-Short `+1.153%` (`REPORT_ONLY`).

## 합성 인수

이 WSL의 저장소 루트에서 실행합니다. 현재 환경은 `.local/scenario-venv`와 `.local/scenario-libs`에 설치됐습니다. 새 환경에는 [Python 의존성](requirements.txt), Ubuntu `libgomp1`, [기존 로컬 Lean 설치](../../docs/09_KIS_LOCAL_SETUP.md#kis-연구-앱-실행-환경)가 필요합니다.

```bash
scenario_python="$PWD/.local/scenario-venv/bin/python"
export LD_LIBRARY_PATH="$PWD/.local/scenario-libs/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
"$scenario_python" -B -m lab.scenarios fixture
"$scenario_python" -B -m lab.scenarios compare \
  47fba094b5c454fa1f4b06ed24d8e52cc9c4676e6f880473369ba56acad86790 \
  lab/scenarios/examples/batch.yaml \
  lab/scenarios/examples/trend-v1.yaml \
  lab/scenarios/examples/reversion-v1.yaml \
  lab/scenarios/examples/ridge-v1.yaml
"$scenario_python" -B -m lab.scenarios show 3295617d88fb3856d30a1e1eb0a7171dc8d5b809834ac99c7c477049a6ccef43
```

- 기존 KIS AI Extensions의 `kis-strategy-builder`·`kis-backtester`를 Antigravity CLI의 가설 작성과 검증 요청에 참고합니다. 프리셋과 지표는 기존 `kis-strategy`의 읽기 전용 도구에서 확인합니다. 공통 비교에는 [추세](examples/trend-v1.yaml), [평균회귀](examples/reversion-v1.yaml), [Qlib](examples/ridge-v1.yaml) 예시와 같은 이 저장소 YAML을 사용합니다. `.kis.yaml` 전략은 사용하려는 조건을 지원하는 피처로 옮긴 뒤 `validate <file>`로 점검합니다. [KIS AI Extensions](https://github.com/koreainvestment/kis-ai-extensions)
- 조건이나 보유 기간을 바꾸면 같은 ID의 `version`을 올리고 새 YAML로 비교합니다. 수집기와 Lean 코드는 유지됩니다. [배치 파일](examples/batch.yaml)에 기간·비교군·비용·체결·판정 기준을 고정합니다. 결과에는 비용 차감 수익률, 종가 평가 MDD, 완료 거래·개별 체결 수, 체결대금 합계 ÷ 평균 자산 기준 회전율, 결측 거래일 및 체결 예외가 들어갑니다. 미청산 포지션은 마지막 관측 종가로 평가합니다.
- Qlib 선형 Ridge 모델은 학습 표본으로만 피처를 표준화합니다. 라벨은 신호일 종가부터 이후 지정 거래일의 종가까지의 수익률입니다. 학습과 검증 구간의 끝에서 경계를 넘는 라벨을 제거합니다. 같은 날짜·종목·라벨에서 모델과 규칙의 일별 Spearman Rank IC를 구합니다. Rank IC와 순수익률이 모두 개선되고 MDD가 유지되거나 줄어야 후속 검증을 통과합니다.
- 일봉 실행은 다음 거래일 시가를 사용합니다. 기존 포지션이 보호 범위를 넘어 시가 갭을 만들면 시가로, 이후 봉 안에서 보호선에 닿으면 지정 수준으로 체결합니다. 같은 봉에 손절·익절이 모두 닿으면 손절을 적용합니다. Lean은 로컬 입력을 정규장 내 세 단계로 재생합니다. 단계의 시각은 인수용 이벤트 시각이며 실제 분봉 체결 시각은 별도 검증 대상입니다. 15:15 진입, 기업행위에 따른 보유 수량 조정, 배당 포함 총수익률은 후속 범위입니다.

## 판본과 한국 자료

기본 저장소는 Git에서 제외한 `.local/scenarios`입니다. 한국 자료는 별도 `--store .local/scenario-korean-sample`을 사용합니다. 거래일·거래소 범위·조회 시각·가용 시각·응답 해시를 보존합니다. 기준일 KRX 응답으로 상장 범위와 체결용 원가격을 정하고, 같은 날짜의 FDR 파일에서 ISIN과 일봉을 연결합니다. 대상 종목의 OHLC가 KRX와 다르면 FDR 피처 결측으로 남깁니다. pykrx 외국인합계·기관합계 순매수 거래대금은 당시 파일의 ISIN과 조회된 ISIN이 일치하는 경우만 연결합니다.

```bash
"$scenario_python" -B -m lab.scenarios --store .local/scenario-korean-sample \
  collect lab/scenarios/examples/korean-sample.json --prompt-key
"$scenario_python" -B -m lab.scenarios --store .local/scenario-korean-sample status
```

- `collect`는 공식 KRX API 인증과 pykrx의 KRX 웹 접근 권한이 있는 터미널에서 실행합니다. 별도 거래소 서비스 승인 범위를 적용합니다. FDR 일봉·비교 지수는 공개 저장소의 지정 커밋에서 읽습니다. NAVER 자동 수집에는 별도 이용권이 필요하므로 기본 경로는 FDR의 KRX 공개 캐시를 사용합니다. 캐시의 정정·수정주가 정책을 검증한 후 수정주가를 사용하려면 권한과 산식이 확인된 판본을 `import`합니다. [KRX API 이용방법](https://openapi.krx.co.kr/contents/OPP/INFO/OPPINFO003.jsp) · [KRX API 약관](https://openapi.krx.co.kr/contents/OPP/INFO/OPPINFO002.jsp) · [FDR 공개 자료](https://github.com/FinanceData/fdr_krx_data_cache) · [NAVER 자동 접근 정책](https://policy.naver.com/policy/disclaimer.html) · [pykrx 수급 API](https://github.com/sharebook-kr/pykrx)
- `strict`는 판단 시각까지 확인된 판본만 사용합니다. 최초 공개 시각이 미확인인 경우 실제 관측 상한인 조회 시각을 기록합니다. `retrospective`는 가정이 있는 회고용입니다. FDR·KRX 일봉은 다음 거래일 08:00 KST, pykrx 수급은 기준일 18:00 KST를 가정합니다. 휴장과 거래일은 입력에 명시합니다. 거래정지는 `halted`에 별도 근거를 넣고, 거래량 0과 가격·수급 결측은 따로 기록합니다. [KRX 갱신·거래 범위 FAQ](https://openapi.krx.co.kr/contents/OPP/COMM/faq/OPPCOMM004.cmd)
- 후속 수집은 새 거래일 목록과 해당 FDR 커밋으로 실행합니다. 과거 정정은 `--correction`을 붙입니다. 정정 전 해시로 이전 판본과 결과를 계속 조회할 수 있습니다. 실패 시 `status`에 마지막 검증 판본과 실패 사유가 함께 남습니다. `derive`는 Qlib가 읽은 float32 값을 원본과 비교합니다. 파생 파일을 다시 만들 때는 해당 `qlib/<bin-id>` 폴더를 별도 위치로 옮긴 뒤 `derive`를 실행합니다.
- 외부에서 받은 허용 자료는 `import <file>`로 넣습니다. JSON 최상위에는 `coverage`와 `snapshots`가 있고, 후자는 거래일을 키로 사용합니다. `coverage`에는 달력의 출처와 가격 기준이 필요합니다. 각 거래일 자료는 `day`, `kind`, `krx`, `fdr`, `pykrx`를 가지며, 원천별 필드와 해시는 [자료 계약](data.py)의 `packet`과 `validate`를 따릅니다. 규칙에 필요한 행이 누락된 실행은 보류되며 다른 실행의 결과는 남습니다.

## 재량 복기와 가짜 브로커

- [사전 양식](../study/templates/scenario.md)을 사용해 Markdown을 고정합니다. `freeze <file> <id> <version> <expires-with-offset>`는 문서의 ID·버전·해시를 보존합니다. `record <id> <version> observation <file>`과 `record <id> <version> outcome <file>`에 시각·출처·관측을 각각 기록합니다. 이벤트 JSON에는 `at`, `source`, `notes`가 필요합니다.
- `review <id> <version>`에서 동시점 관측과 사전 가설을 먼저 봅니다. `record <id> <version> blind_review <file>`을 기록한 뒤 `review <id> <version> --reveal`로 결과를 대조합니다. `journal-fixture`는 로컬 합성 사례를 준비합니다. 연구 원본과 복기 파일은 [저널 절차](../study/README.md)에 따라 Git 이력도 남깁니다.
- `rehearse`는 가짜 브로커 파일과 별도 SQLite 원장을 사용합니다. `<store>/rehearsals/sqlite/<rehearsal_id>`에 승인 범위·회수, 제출 의도·키, 브로커 주문번호·체결·취소·잔량·대사를 보존합니다. 오래된 `worker.json` 리허설은 기존 경로에서 보존됩니다.
- `--stop-after 4`로 접수 후 타임아웃에서 멈출 수 있습니다. 같은 입력으로 다시 실행하면 저장된 의도는 재전송하지 않고 브로커 상태부터 대사합니다. 체결 여부가 확인되지 않는 동안 신규 위험을 막고, 영향받은 종목의 보호에는 대사 필요를 표시합니다.
- `--backup-store`는 SQLite의 백업 API와 무결성 검사로 별도 저장소에 복원합니다. 가짜 브로커도 잠금 아래 함께 복사합니다. 다음 명령으로 복원본을 독립 프로세스에서 끝까지 확인할 수 있습니다. 실계좌는 복원한 로컬 원장과 브로커의 현재 상태를 별도로 대사해야 합니다.

```bash
rehearsal_tmp=$(mktemp -d)
python3 -B -m lab.scenarios --store "$rehearsal_tmp/source" rehearse --stop-after 4 --backup-store "$rehearsal_tmp/restored"
python3 -B -m lab.scenarios --store "$rehearsal_tmp/restored" rehearse
```

- `rehearse --fixture <json> --day <date>`는 합성 거래일·종목 역할이 일치하는 고정 MNF 계획을 참조합니다. `rehearse --day 2025-03-11`은 해당 날짜의 합성 계획이 있을 때 기본 fixture를 연결할 수 있습니다. 날짜·판본 연결은 [운용 CLI](mnf-workflow.md#cio-검토와-답변)로 조회합니다. [SDK 요청 대조](../../docs/10_KIS_CAPABILITY_MATRIX.md#실운용-sdk-오프라인-요청-대조) · [운영 계약](../../docs/03_INFRASTRUCTURE_SPEC.md#7-후속-실거래-시나리오-계약-및-보안-별도-승인-전-구현연결-보류)

## 2026-12-03 KST 인수 기록

합성 판본 `47fba094b5c454fa1f4b06ed24d8e52cc9c4676e6f880473369ba56acad86790`의 34개 평가 거래일을 같은 Lean 이미지로 실행했습니다. 배치 ID는 위 조회 예시와 같습니다. 빈 로컬 저장소에서 원본·Qlib 파일·Lean 실행을 다시 만들어 동일한 배치 JSON을 확인했습니다. 기본 회귀 환경에서 144개 중 143개가 통과했고, 그 환경에서 건너뛴 Qlib 정정 검증은 별도 환경의 시나리오 테스트 9개에 포함해 통과했습니다.

| 시나리오 | 비용 차감 수익률 | MDD | 완료 거래 | 회전율 |
| --- | ---: | ---: | ---: | ---: |
| 추세 v1 | −0.37% | 6.07% | 6 | 5.97배 |
| 평균회귀 v1 | −11.00% | 11.11% | 8 | 7.98배 |
| Qlib Ridge v1 | +1.45% | 6.11% | 8 | 7.99배 |

- 표본 외 30개 신호일의 Rank IC는 추세 0.153, Qlib 0.693이었습니다. Qlib의 MDD가 0.05%p 높아 후속 검증 판정은 미통과였습니다. 합성 결과는 제품 동작의 증거로 보관합니다.
- Lean은 익일 시가, 3월 18일 동일 봉 손절 우선, 3월 27일 손절 갭 시가 체결을 재현했습니다. Qlib은 학습·검증에서 각각 경계 라벨 5거래일을 제거했습니다. 사전 가설과 결과를 가린 복기 1건을 연결했습니다. 가짜 브로커의 청산 누적 수량은 4 → 7 → 10이었고 재시작 후 주문 1건과 잔량 0을 확인했습니다.
- **한국 자료 표본.** 19:29 KST에 2026-12-02 FDR 고정 파일로 이전 시장별 집계를 재현했습니다. 19:35 KST에는 같은 커밋의 4종목·2지수 OHLCV를 Qlib `.bin`으로 쓰고 실제 Qlib 조회로 대조했습니다. 조회된 두 시장의 ISIN은 2,771개였습니다. 실제 수정주가 및 배당 조정은 미확인입니다. [고정 FDR 원본](https://raw.githubusercontent.com/FinanceData/fdr_krx_data_cache/1b37a50f983695c2ab8039f63430a1535d0b49d4/data/listing/krx/2026-12-02.csv) · [이전 KRX 응답 인수](../study/investor-methods/mnf-input-sources.md#실데이터-인수)
- **실데이터 결합 보류.** 이 실행 환경에 공식 KRX API 키가 없었습니다. pykrx의 19:29 KST 무인증 표본은 로그인 안내와 파싱 오류를 반환했고, 수급 행은 0개였습니다. 공식 KRX 원가격·FDR·pykrx 통합 판본, 표본 외 실증 성과 및 실제 체결 대사는 미인수입니다.
