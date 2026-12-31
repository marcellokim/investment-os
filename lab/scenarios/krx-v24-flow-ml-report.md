# KRX v2.4 수급(`investor_flow_pit`) · LightGBM 4.7.0 ML Ranker OOS 실증 보고서

- 생성 시각 (KST): `2026-12-31T22:41:05.572484+09:00`
- 수급 DB: `investor_flow_pit` (`300`종목, `326,004`행, `2022-01-01 ~ 2026-12-29`)
- ML 모델: `lgbm_ranker_v24` (`552,194`행 점수 적재, 피처 `30`개 = OHLCV 22 + OpenDART PIT 4 + 수급 4)
- OOS 지표: RankIC `+0.0000` · RankICIR `+0.3546` · Top 10% 5일 순수익 `+1.180%` · Bottom 10% `-0.742%` · L/S 스프레드 **`+1.922%`**
- 기간 분할: **IS** `<= 2024-12-30` → embargo `15`일 → **OOS** `2025-01-23 ~ 2026-12-29`
- **`order_authorized: False`**

> [!WARNING]
> **생존편향(Survivorship Bias) 주의:** `investor_flow_pit`는 현재 거래 중인 시총·유동성 상위 300종목 기준(`2022-01~2026-12`)으로 적재되었습니다. 따라서 수급 결합 전략(`SWING_TREND_REVERSAL+mtf+ks11+flow_buy5d`)은 상폐 종목 수급 백필 또는 실전 모의투자(VTS) 전진 검증 완료 전까지 **`CANDIDATE_FLOW_CAVEAT / REPORT_ONLY`**로 유지합니다. 생존편향 없는 전체 PIT 유니버스 승격 전략은 `T32+weekly_mtf`(`routing_025r_10r`)만 유지합니다.

## 1. 단일변수·수급·ML 결합 Ablation 및 G06 1R 포트폴리오 비교

| 전략 | IS 거래 | IS 평균% | OOS 거래 | OOS 승률 | OOS 평균% | ex-top2% | PF | 기대값(R) | G06 최종자산(KRW) | CAGR | MDD | G06 거래 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `T32+weekly_mtf` | 265 | +0.808% | 153 | 28.8% | +1.681% | +0.797% | 1.43 | +0.475R | 129,497,988 | +14.87% | 22.55% | 123 |
| `T32+weekly_mtf+flow_buy5d` | 23 | +1.422% | 20 | 30.0% | +3.658% | -1.517% | 2.07 | +0.367R | 115,238,612 | +7.90% | 7.91% | 20 |
| `SWING_TREND_REVERSAL+mtf+ks11` | 3,425 | -0.900% | 2,939 | 32.7% | +1.877% | +1.777% | 1.44 | +0.286R | 480,924,397 | +132.12% | 19.85% | 221 |
| `SWING_TREND_REVERSAL+mtf+ks11+flow_buy5d` | 637 | +0.762% | 709 | 40.6% | +3.893% | +3.614% | 2.03 | +0.590R | 259,607,533 | +66.78% | 29.46% | 174 |
| `LGBM_TOP10` | 0 | +0.000% | 53,932 | 22.7% | +1.342% | +1.333% | 1.35 | +0.299R | 374,632,043 | +103.03% | 30.84% | 257 |
| `LGBM_TOP10+flow_buy5d` | 0 | +0.000% | 26,270 | 25.3% | +1.568% | +1.550% | 1.38 | +0.289R | 328,214,272 | +89.12% | 29.19% | 240 |

## 2. `lgbm_ranker_v24` 상위 Gain 피처

| 순위 | 피처 | Gain |
| ---: | --- | ---: |
| 1 | `inst_5d_to` | 1,737.3 |
| 2 | `vol_std20` | 1,153.4 |
| 3 | `foreign_5d_to` | 877.0 |
| 4 | `pbr_log` | 792.5 |
| 5 | `op_margin_pct` | 621.5 |
| 6 | `close_hi250_r` | 605.5 |
| 7 | `close_sma60_r` | 592.0 |
| 8 | `rev_yoy_pct` | 588.9 |
| 9 | `roc_60` | 566.3 |
| 10 | `foreign_20d_to` | 553.7 |

## 3. 승격 권위 요약

- `T32+weekly_mtf`: **`routing_025r_10r`** 유지 (전체 PIT 생존편향 제거 유니버스 통과)
- `SWING_TREND_REVERSAL+mtf+ks11+flow_buy5d`: **`CANDIDATE_FLOW_CAVEAT / REPORT_ONLY`** (상위 300 생존편향 한계 명시)
- `LGBM_TOP10+flow_buy5d`: **`RANKING_OVERLAY_V24 / REPORT_ONLY`** (일간 스캐너 정렬·배지 보조)
