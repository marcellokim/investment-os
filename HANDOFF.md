# Investment OS · HANDOFF (v2.1 Pre-Production Refactor Complete)

- **최종 갱신**: 2026-12-29 KST
- **정본 (변경 0줄 유지)**:
  - 투자 철학·판단·연구: [docs/02_INVESTMENT_PLAYBOOK.md](docs/02_INVESTMENT_PLAYBOOK.md)
  - 구축·보안·배포: [docs/03_INFRASTRUCTURE_SPEC.md](docs/03_INFRASTRUCTURE_SPEC.md)
- **과거 이력 아카이브 (M1–M3 상세)**: [docs/archive/HANDOFF-2026-12-milestone1-3.md](docs/archive/HANDOFF-2026-12-milestone1-3.md)

## 1. 물리 2-Plane 아키텍처
- **`runtime/`** (Hermes 실전 배포 전용, 순수 Python 3.12 stdlib + `python3-cryptography`, **`lab/` 역의존 0건 AST 강제**):
  - `runtime/core/`: 공통 프리머티브(`common.py`), 분해된 원장(`ledger/`), 오프라인 잠금 계약(`kis_contract/`), 규칙·패턴·IR·전략·CLI(`mnf_cli.py`)
  - `runtime/broker/`: 통합 KIS TLS/Fernet/PII 스크럽(`kis_transport.py`), AF_UNIX IPC(`ipc.py`), 시세/실행 데몬, 공개 WS(`kis_ws_daemon.py --until-kst 15:35`), `sync_local_daemons.sh`
  - `runtime/ops/`: 수집(`ingest.py`, KRX `sector_leaders` + ECB + OpenDART), 분해된 준비(`mnf_prep/`), 원스톱 일일 파이프라인(`daily_pipeline.py`), 포맷터(`formatters.py`), 알림(`notify.py`, `DeliveryQueue` 멱등 DM), 배포(`release.py`, `FILES=("runtime", "operate/invest")`)
  - `runtime/hermes/`: `mnf_mcp.py`(23개 읽기전용 도구), `kis_market_mcp.py`, 프로필 블루프린트(`profile/config.yaml`, `kis-exec: enabled: false`), 로컬 타이머(`systemd/invos-*.{service,timer}`, `install_user_timers.sh`)
- **`lab/`** (`agy` 개발·연구·백테스트·검증 전용, 배포 패키지 제외):
  - `lab/scenarios/`: Qlib/LEAN 데이터셋, `krx_dataset.py` v1 & v2(`KS11` 20/60SMA 국면 + 확정 ISO 주봉 20SMA MTF + `hybrid_swing`), [3년 OOS v2 리포트](lab/scenarios/krx-3y-oos-v2-2026-12-29.md)
  - `lab/verify/`: `L1–L9` 자체 검증 게이트(`security_gate.py` AST 역의존 0건 + `kis-exec: enabled: false`, `ecosystem_gate.py` 네이티브 Hermes)
  - `lab/mcp/`: `kis_code_mcp.py`, `kis_strategy_mcp.py`, `kis_research_mcp.py`
  - `lab/study/`: 투자 코퍼스·과거 사례·복기 문서
- **삭제 완료 레거시**: `ops/hermes_mnf/`, `ops/systemd/mnf-hermes.service`, `operate/mnf`, `ops/kis_market_{update,enroll}_local.sh`, `ops/kis-investment-market-prepare.{service,timer}`, `CODEX_HANDOFF.md`, `research/smoke-test.md`.

## 2. 실측 완료 상태
- **루트 데몬 전환 완료 (`2026-12-29 13:21 KST`)**: `runtime/broker/sync_local_daemons.sh` 실행 완료 (`credentials untouched`, `operator=marce uid=1000`). `kis-investment-market.service` (`market-read-only` ok) · `kis-investment-exec.service` (`account-read-only` ok, `dev_live_locked: true`, `order_authorized: false`, Gate D `balance` `50,000원`).
- **원스톱 일일 파이프라인 (`runtime/ops/daily_pipeline.py`)**: 실데이터 `pre-open` 드라이런 PASS (`sector_leaders: ok`, `KOSPI/KOSDAQ: ok`, Gate D 읽기전용 `balance: ok cash=50000`, `OpenDART: 2건`, `order_authorized: False`).
- **3년 KRX 30종목 OOS v2 재캘리브레이션** (`dataset_id: e2a9d5d3...`, 728거래일):
  - `v1` (5봉 고정): `enabled=['P08']` (`+2.3319%`, win `60.0%`)
  - `v2` (국면 + 확정 주봉 MTF + `hybrid_swing` 15봉): `enabled=['P07']` (`339`거래, `+1.4270%`, ex-top2 `+0.7264%`, `P08`은 `-4.7900%`로 반전 탈락)
- **로컬 자동화 (원격 M5/M6는 CIO 요청으로 보류)**:
  - `hermes-gateway.service` (`invos` 프로필): `runtime/` 경로 동기화, `mnf-observation` 23도구, `kis-exec: enabled: false` 잠금
  - 사용자 타이머(`systemd --user`, `Persistent=false`): `invos-pre-open.timer` (평일 `08:30 KST`), `invos-post-close.timer` (평일 `15:45 KST`), `invos-ws-intraday.timer` (평일 `08:55–15:35 KST`)
- **보안·검증**: SSH `PasswordAuthentication no`, `ingest.env`/`invos/.env` `0600`, `PII`/`CANO` 스크럽 완료, `LIVE_NETWORK_BLOCKED = True`, `kis-trading-mcp` 부재.

## 3. 다음 검증
1. 다음 거래일 평일 `08:30` / `08:55` / `15:45 KST` 자동 실행 결과 및 Telegram DM 요약 수신 확인 (주문 권한 없음).
2. 필요 시 `lab/scenarios/krx-3y-oos-v2-2026-12-29.md` 기반으로 `P07` 전용 `G06` 1R 사이징 포트폴리오 시뮬레이션 추가 검토.
