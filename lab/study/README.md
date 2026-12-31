# 연구 저널

- 일상 운용은 [MNF 직장인 스윙 제품 운용표](../scenarios/mnf-workflow.md)에서 거래일 계획·예외·보호 관측·장후 복기·주간 교정으로 연결한다.
- MNF 6,744편 전수 정본 명세(`2026-12-26 KST`): [AI 최적화 통합 개발 명세서](investor-methods/mnf-ai-spec.md) · [통합 기계 판독 규칙 JSON](investor-methods/mnf-ai-rules.json).
- 5년 전종목 PIT OOS 캘리브레이션 결과(`v2.2`, `T32+weekly_mtf` 승격): [5년 PIT 절제 리포트](../scenarios/krx-5y-pit-ablation-report.md).
- 데이터 원천 비교 및 전환 기준: [유료 데이터 피드 비교 (2026-12-30)](premium-data-feeds-comparison-2026-12-30.md).
- 단계 1 방법론 정제·코드 격차(G1–G15)·P0–P2 적용 청사진은 [MNF 단계 1 방법론 정제 및 설계](investor-methods/mnf-stage1-system-synthesis.md)에서 확인한다.
- 기법 검수는 [MNF 매매기법](investor-methods/mnf-trading-techniques.md)에서 시작한다. 돌파·눌림·추세의 셋업, 트리거, 보호·무효화, 반증과 글별 근거를 확인한다.
- [MNF 판정 분류와 AI 기술 검증](investor-methods/mnf-decision-capability-review.md)에서 코드·AI·CIO의 10개 분류, 기존 원장의 분류 코드, 공개 모델 평가와 로컬에서 확인한 범위를 확인한다.
- 시장이나 개별 사례를 검토할 때 [시장 기본 규칙](investor-methods/mnf-market-rules.md)에서 제도·계산·입력 상태를 먼저 확인한다. 근거를 해석할 질문은 [AI 판단 지침](investor-methods/mnf-ai-market-judgment.md)을 사용한다.
- [WSL 시나리오 검증](../scenarios/README.md)에서 불변 자료 판본, YAML 일괄 비교, 재량 복기, 가짜 브로커 리허설을 실행한다.

## 현재 사례

- [S-20250327-000270-v1 · KIS 실데이터 무주문 리허설](2025-03-27-mnf-krx/scenario-v1.md) · [관찰 2세션 복기](2025-03-27-mnf-krx/review-2026-12-03.md): 과거 수정 일봉으로 후보를 압축하고 시장 근거 부족으로 관찰만 진행한 사례.
- [R-20261130-069500 · KODEX 200 연구](2026-11-30-069500/research.md)
- [S-20261130-069500-v1 · 다음 정규장 관찰 사전 기록](2026-11-30-069500/scenario-v1.md): `draft`, 연구용, 사용자 거래 승인 없음.
- [V-20261130-069500 · 초기 검토 및 후속 복기 접수](2026-11-30-069500/review-initial.md): 초기 점검만 완료. 미래 관측이 필요한 실제 복기는 대기.
- [AlgoLab 공개 사례 50건 · 실제 연동 설계 참고](algolab-case-review.md): Hermes·KIS MCP/주문환경·TradingView의 역할과 검증 우선순위.
- [SYN-SWING-V1 · 과거 합성 단위 테스트](synthetic-swing-v1.md): 실제 연동이나 전략의 검증이 아니며 후속 설계의 우선순위에서 제외.

## 매회 같은 순서

1. 조사: 공개/허용 출처의 관측값·관측/조회 시각(KST)·URL, 해석, 반례, 모르는 점을 구분한다. 이용권한 확인 전 원시 시계열을 자동 수집·누적하지 않는다.
2. 사전 시나리오 고정: 새 사례 폴더에 [템플릿](templates/scenario.md)으로 `scenario-v1.md` 작성. 관찰 전 `git diff --check` → 파일을 명시해 `git add`/`git commit` → `git show HEAD:<경로>`. Git 시각은 로컬 기록이지 외부 공증은 아니다. 정정/조건 변경/사람의 검토 상태는 새 버전 또는 별도 기록으로 남긴다. 관찰 결과를 보고 이전 계획을 바꾸지 않는다.
3. 관찰: 동일 자산·단위·거래 세션의 확정값인지 확인한다. `정보 부족`(결측·지연·출처 충돌), `만료`(유효기간 종료), `정상/변화`를 구분한다. 시세가 없으면 정상이나 0으로 대체하지 않는다. 장중 대응은 관찰뿐.
4. 복기: [템플릿](templates/review.md)으로 `review-YYYY-MM-DD.md` 별도 기록. 사전 시나리오 ID/버전·Git 해시, 실제 관측/행동/이유/결과/배운 점을 연결. 판단 품질, 실제 결과, 장애, 운을 구분하고 거래를 하지 않았다면 실현 손익을 만들지 않는다. 사용자 미응답과 의도적 보류를 혼동하지 않는다.
5. 시간: 1~2주간 각 복기에 연구·검토·복기·도구 관리 분을 적는다. 사용자 시간은 직접 알려진 경우만. 단기 복기가 반복 필요와 검증 가치의 증거가 될 때만 자동화/백테스트를 제안한다.

두 탭에서 같은 파일을 동시에 수정하지 않는다. 바뀐 파일을 먼저 읽고, `git status --short`와 `git diff --check` 결과를 확인한 뒤 커밋한다. 감시·Cron은 아직 없음. 모든 상태에는 `research-only` 경계가 적용된다.
