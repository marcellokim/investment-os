# KRX 10년(`2018–2026`) v2.6 전략별 Veto 분리 · MNF 누락 전략 매트릭스 보고서

- 생성 시각 (KST): `2027-01-01T13:36:41.327377+09:00`
- 업종 백필 커버리지: 상폐 **`499/499 (100.0%)`** · 생존 `92.93%` · 전체 `94.04%` (`P06` 승격 자격: **`True`**)
- 스칼라↔벡터 패리티 검산: **`PASS`** (표본 `30`건, 불일치 `0`건)
- 평가 창: **`2018-01-02 ~ 2026-12-04`** (IS `2018–2022` → embargo `15`일 → OOS `2023–2026`, `lgbm_reg_v25` 누수 0 OOS, 왕복비용 `0.23%`)
- CIO 정책 반영: `1A` (`1.0R/3` 주력 vs `0.25R/2` 탐색), `2B` (상폐 업종 백필), `3A` (전략별 최적 하락장 게이트)
- **`order_authorized: False`**

## 1. 최종 승격 `strategy_policies` 요약

| 전략 ID | 기법 | MTF | 시장 게이트 | ML Veto | T35 과열 | 티어 / 쿼터 | 9y CAGR | MDD | Calmar | 양수연도 | OOS 거래 | OOS 평균% | ex-top2% | PF | 기대값R |
| --- | --- | :---: | --- | :---: | :---: | --- | ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: |
| `SWING_IB2_PIVOT+weekly_mtf+ks11_sma60` | `SWING_IB2_PIVOT` | ON | `ks11_sma60` | OFF | OFF | `1.00R / 3` | +7.78% | 35.69% | 0.218 | 7/9 | 259 | +1.788% | +0.707% | 1.45 | +0.413R |
| `SWING_TREND_REVERSAL+mtf+ks11_sma60+ml_veto_bot25` | `SWING_TREND_REVERSAL` | ON | `ks11_sma60` | ON | OFF | `0.25R / 2` | +23.85% | 45.98% | 0.519 | 4/9 | 2,446 | +1.065% | +0.992% | 1.30 | +0.158R |
| `T34+weekly_mtf+ks11_sma60+ml_veto_bot25` | `T34` | ON | `ks11_sma60` | ON | OFF | `0.25R / 2` | +12.24% | 44.87% | 0.273 | 6/9 | 8,109 | +0.944% | +0.898% | 1.24 | +0.154R |
| `SWING_EARNINGS_PULLBACK+ks11_regime+ml_veto_bot25+t35` | `SWING_EARNINGS_PULLBACK` | OFF | `ks11_regime` | ON | ON | `0.25R / 2` | +5.83% | 35.71% | 0.163 | 5/9 | 411 | +1.549% | +1.149% | 1.46 | +0.251R |

## 2. 다중 전략 결합 G06 1R 포트폴리오 vs `SWING_IB2_PIVOT` 단독 기준선

| 포트폴리오 | 9y 최종자산 (KRW) | 9y CAGR | 9y MDD | Calmar | 거래수 | 탐색(0.25R) | 일일/주간 CB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `SWING_IB2_PIVOT+weekly_mtf+ks11_sma60` (단독 기준 · 구 `v2.5 T32`) | 192,652,629 | +7.78% | 35.69% | 0.218 | 436 | 0 | 0 / 0 |
| **v2.6 결합 포트폴리오 (`4`전략)** | **258,953,145** | **+11.57%** | **39.84%** | **0.290** | 982 | 570 | 1 / 28 |

## 3. 전략별 최고 성과 조합 대조 (전체 후보군)

| 기법 | 대표 조합 | 통과 | OOS 거래 | IS 평균% | OOS 평균% | ex-top2% | PF | 기대값R | 9y CAGR | MDD | 양수 | 비고 |
| --- | --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | --- |
| `SWING_IB2_PIVOT` | `SWING_IB2_PIVOT+weekly_mtf+ks11_sma60` | ✅ | 259 | +1.446% | +1.788% | +0.707% | 1.45 | +0.413R | +7.78% | 35.69% | 7/9 | `PROMOTED` |
| `T32` | `T32+weekly_mtf+ks11_sma60+ml_veto_bot25` | ❌ | 33,073 | -0.097% | +0.073% | +0.063% | 1.02 | -0.009R | +0.00% | 0.00% | 4/9 | `oos_profit_factor:1.021<=1.05,is_avg_return_pct:-0.0973<=0` |
| `SWING_TREND_REVERSAL` | `SWING_TREND_REVERSAL+mtf+ks11_sma60+ml_veto_bot25` | ✅ | 2,446 | +0.402% | +1.065% | +0.992% | 1.30 | +0.158R | +23.85% | 45.98% | 4/9 | `PROMOTED` |
| `SWING_BOX_BOTTOM` | `SWING_BOX_BOTTOM+mtf+ks11_regime+ml_veto_bot25` | ❌ | 9,339 | +0.046% | +0.284% | +0.261% | 1.13 | +0.072R | +0.00% | 0.00% | 5/9 | `MDD>=55%` |
| `T34` | `T34+weekly_mtf+ks11_sma60+ml_veto_bot25` | ✅ | 8,109 | +0.245% | +0.944% | +0.898% | 1.24 | +0.154R | +12.24% | 44.87% | 6/9 | `PROMOTED` |
| `SWING_EARNINGS_PULLBACK` | `SWING_EARNINGS_PULLBACK+ks11_regime+ml_veto_bot25+t35` | ✅ | 411 | +0.686% | +1.549% | +1.149% | 1.46 | +0.251R | +5.83% | 35.71% | 5/9 | `PROMOTED` |
| `SWING_SECTOR_ROTATION` | `SWING_SECTOR_ROTATION+mtf+ks11_sma60+ml_veto_bot25` | ❌ | 1,314 | -0.172% | +0.084% | -0.056% | 1.02 | -0.018R | +0.00% | 0.00% | 4/9 | `oos_ex_top2_return_pct:-0.0560<=0,oos_profit_factor:1.023<=1.05,is_avg_return_pct:-0.1718<=0` |
| `SWING_SMA60_SUPPORT` | `SWING_SMA60_SUPPORT+mtf+ks11_sma60+ml_veto_bot25` | ❌ | 4,892 | +0.323% | +0.709% | +0.589% | 1.25 | +0.120R | +0.65% | 58.37% | 5/9 | `MDD>=55%` |
| `SWING_PBV_BREAKOUT` | `SWING_PBV_BREAKOUT+mtf+ks11_sma60+ml_veto_bot25` | ❌ | 5,090 | +0.195% | +0.595% | +0.470% | 1.16 | +0.096R | +0.00% | 0.00% | 4/9 | `MDD>=55%` |
| `SWING_VOLATILITY_BREAKOUT` | `SWING_VOLATILITY_BREAKOUT+mtf+ks11_regime+ml_veto_bot25+t35` | ❌ | 1,128 | +0.557% | -0.075% | -0.263% | 0.98 | -0.001R | +0.00% | 0.00% | 4/9 | `oos_avg_return_pct:-0.0751<=0,oos_ex_top2_return_pct:-0.2632<=0,oos_profit_factor:0.980<=1.05` |
| `SYS_TREND_120D_RS` | `SYS_TREND_120D_RS+mtf+ks11_sma60+ml_veto_bot25` | ❌ | 16,604 | -0.028% | +0.666% | +0.642% | 1.17 | +0.096R | +0.00% | 0.00% | 4/9 | `is_avg_return_pct:-0.0279<=0` |
| `SYS_MEAN_REVERSION_RSI14` | `SYS_MEAN_REVERSION_RSI14+ml_veto_bot25` | ❌ | 75,022 | +0.840% | -0.407% | -0.414% | 0.82 | -0.134R | +0.00% | 0.00% | 5/9 | `oos_avg_return_pct:-0.4072<=0,oos_ex_top2_return_pct:-0.4136<=0,oos_profit_factor:0.818<=1.05` |

## 4. 주요 Veto 절제 비교 (`SWING_IB2_PIVOT`, `T32`, `SWING_TREND_REVERSAL`)

> **감사 고지 (`T32` 재분류):** `v2.5`의 `oos_ablation_5y.py` 벡터식 `ph_prev`/`pl_prev` 버그로 인해 기존 `v2.5 T32`는 실제로는 **확장봉(`t-2`) + 2연속 인사이드바(`t-1, t`) HH/HL 확인(`SWING_IB2_PIVOT`)**이었다. v2.6에서 이를 정직하게 분리해 `T32`는 진정한 연속 `UPTREND_HH_HL`로 검증하고(`REPORT_ONLY`), 인과적·실증 우위 `SWING_IB2_PIVOT`를 별도 ID로 재등록한다.

| 전략 조합 | 9y 거래 | OOS 평균% | ex-top2% | PF | 기대값R | 9y CAGR | MDD | Calmar | 양수 | 통과 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| `SWING_IB2_PIVOT+weekly_mtf` | 785 | +1.519% | +0.671% | 1.38 | +0.319R | +0.64% | 58.38% | 0.011 | 6/9 | ❌ |
| `SWING_IB2_PIVOT+weekly_mtf+ml_veto_bot25` | 435 | +0.367% | -0.252% | 1.11 | +0.146R | +0.00% | 0.00% | 0.000 | 6/9 | ❌ |
| `SWING_IB2_PIVOT+weekly_mtf+ks11_regime` | 660 | +1.814% | +0.873% | 1.45 | +0.392R | +4.79% | 44.03% | 0.109 | 6/9 | ✅ |
| `SWING_IB2_PIVOT+weekly_mtf+ks11_regime+ml_veto_bot25` | 376 | +0.717% | +0.042% | 1.22 | +0.231R | +0.00% | 0.00% | 0.000 | 6/9 | ❌ |
| `SWING_IB2_PIVOT+weekly_mtf+ks11_sma60` | 537 | +1.788% | +0.707% | 1.45 | +0.413R | +7.78% | 35.69% | 0.218 | 7/9 | ✅ |
| `SWING_IB2_PIVOT+weekly_mtf+ks11_sma60+ml_veto_bot25` | 316 | +0.642% | -0.096% | 1.20 | +0.234R | +0.00% | 0.00% | 0.000 | 6/9 | ❌ |
| `T32+weekly_mtf` | 170,359 | -0.502% | -0.512% | 0.88 | -0.096R | +0.00% | 0.00% | 0.000 | 3/9 | ❌ |
| `T32+weekly_mtf+ml_veto_bot25` | 95,385 | -0.081% | -0.089% | 0.98 | -0.043R | +0.00% | 0.00% | 0.000 | 4/9 | ❌ |
| `T32+weekly_mtf+ks11_regime` | 146,768 | -0.431% | -0.442% | 0.90 | -0.082R | +0.00% | 0.00% | 0.000 | 3/9 | ❌ |
| `T32+weekly_mtf+ks11_regime+ml_veto_bot25` | 83,754 | -0.021% | -0.029% | 0.99 | -0.027R | +0.00% | 0.00% | 0.000 | 4/9 | ❌ |
| `T32+weekly_mtf+ks11_sma60` | 121,585 | -0.313% | -0.325% | 0.93 | -0.060R | +0.00% | 0.00% | 0.000 | 3/9 | ❌ |
| `T32+weekly_mtf+ks11_sma60+ml_veto_bot25` | 70,191 | +0.073% | +0.063% | 1.02 | -0.009R | +0.00% | 0.00% | 0.000 | 4/9 | ❌ |
| `SWING_TREND_REVERSAL+mtf` | 15,058 | +0.415% | +0.362% | 1.09 | +0.060R | +0.00% | 0.00% | 0.000 | 3/9 | ❌ |
| `SWING_TREND_REVERSAL+mtf+ml_veto_bot25` | 6,788 | +1.054% | +0.989% | 1.30 | +0.155R | -4.88% | 76.94% | -0.063 | 5/9 | ❌ |
| `SWING_TREND_REVERSAL+mtf+ks11_regime` | 12,686 | +0.497% | +0.439% | 1.11 | +0.074R | +0.00% | 0.00% | 0.000 | 3/9 | ❌ |
| `SWING_TREND_REVERSAL+mtf+ks11_regime+ml_veto_bot25` | 6,028 | +1.002% | +0.936% | 1.28 | +0.151R | +13.77% | 52.47% | 0.262 | 4/9 | ✅ |
| `SWING_TREND_REVERSAL+mtf+ks11_sma60` | 10,201 | +0.840% | +0.772% | 1.20 | +0.122R | +0.00% | 0.00% | 0.000 | 3/9 | ❌ |
| `SWING_TREND_REVERSAL+mtf+ks11_sma60+ml_veto_bot25` | 5,146 | +1.065% | +0.992% | 1.30 | +0.158R | +23.85% | 45.98% | 0.519 | 4/9 | ✅ |
