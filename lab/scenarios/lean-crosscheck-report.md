# QuantConnect Lean 오프라인 멀티포지션 G06 교차검증 리포트

- 생성 시각 (KST): `2026-12-31T22:42:03.454576+09:00`
- 전략: `promoted:T32+weekly_mtf` (`1R=1.5%`, 단일종목 `25%`, 오픈캡 `6R`, 왕복비용 `0.23%`)
- OOS 기간: `2025-01-23 ~ 2026-12-29` (`470`거래일, 종목 `80`개)
- Lean 이미지: `quantconnect/lean@sha256:c9390a95823029135910fe6fc94d2c7f4eb23c1d732c22f4f02d71bf17eb7f54`
- **`order_authorized: False`**

## 엔진 비교표 (벡터 시뮬레이션 vs QuantConnect Lean 이벤트 엔진)

| 항목 | 벡터 백테스트 (`oos_ablation_5y`) | QuantConnect Lean (오프라인 Docker) |
| --- | ---: | ---: |
| 상태 | `ok` | `ok` |
| 진입 거래 수 | 123 | 80 |
| 최종 자산 (KRW) | 129,497,988 | 110,215,713 |
| 누적 수익률 | +29.50% | +10.22% |
| CAGR | +14.87% | +5.35% |
| MDD | 22.55% | 25.28% |
| 일일/주간 CB | 1 / 10 | 2 / 3 |
