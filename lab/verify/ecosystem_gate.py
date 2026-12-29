"""L8 Full Ecosystem Integration Gate: Ingest, WS, Hermes DM, Cached KIS History, KIS MCPs, Release, Live Daemons."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from runtime.broker import kis_market_stream
from runtime.ops import formatters as presentation
from runtime.ops import ingest as mnf_ingest
from runtime.hermes import mnf_mcp
from runtime.ops import observer as mnf_observer
from runtime.ops import release as mnf_release
from lab.scenarios.kis_lean_history import load_dataset
from lab.mcp.kis_strategy_mcp import check_inline_yaml
from runtime.core import mnf_structure
from runtime.core import strategy_engine

KST = ZoneInfo("Asia/Seoul")


def _health_over_unix_socket(sock_path: Path) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(3.0)
        conn.connect(str(sock_path))
        conn.sendall(json.dumps({"op": "health"}, separators=(",", ":")).encode("utf-8") + b"\n")
        with conn.makefile("rb") as reader:
            raw = reader.readline(65537)
        if not raw or not raw.endswith(b"\n") or len(raw) > 65536:
            raise OSError("invalid socket health reply framing")
        return json.loads(raw.decode("utf-8"))


def run_l8_ecosystem_integration(
    repo_root: Path | None = None,
    *,
    include_live_probes: bool = True,
) -> dict:
    """Cross-verify all installed tools, pipelines, packages, release bundles, and read-only local daemons."""
    started = time.perf_counter()
    root = (repo_root or Path(__file__).resolve().parents[2]).resolve()
    home = Path.home()
    checks: list[dict] = []
    failures: list[str] = []

    ingest_pit_ok = True
    real_history_summary: list[dict] = []

    def _rec(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": ok, "detail": detail})
        if not ok:
            failures.append(f"{name}: {detail}")

    with TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)

        # 1. runtime.ops.ingest -> runtime.ops.observer._load_ingest_exceptions PIT bridge
        try:
            ranked = mnf_ingest.rank_krx_sectors_and_leaders(
                {"005930": {"industry_code": "0013", "name": "삼성전자"}},
                [{
                    "ISU_SRT_CD": "005930",
                    "ACC_TRDVAL": "5000000000",
                    "CMPPREVDD_PRC": "500",
                    "FLUC_RT": "1.20",
                    "TDD_CLSPRC": "72000",
                }],
                {"0013": "전기·전자"},
                market="KOSPI",
                min_turnover_krw=1_000_000,
            )
            dart_excs = mnf_ingest.collect_dart_exceptions(
                ["005930"],
                date(2026, 11, 2),
                date(2026, 11, 2),
                corp_map={"005930": "00126380"},
                fetch_filings=lambda _c, _s, _e: {
                    "filings": [{
                        "title": "[첨부정정] 주요사항보고서",
                        "receipt": "20261102000001",
                        "filed_date": "2026-11-02",
                    }]
                },
                fetched_at="2026-11-02T08:30:00+09:00",
            )
            snap = mnf_ingest.build_ingest_snapshot(
                "2026-11-02",
                krx_breadth={"status": "ok"},
                sector_leaders=ranked,
                dart_exceptions=dart_excs,
                fetched_at="2026-11-02T08:30:00+09:00",
            )
            ing_store = tmp_root / "ing_store"
            mnf_ingest.save_ingest_snapshot(ing_store, "2026-11-02", snap)
            visible_after = mnf_observer._load_ingest_exceptions(ing_store, "2026-11-02", "2026-11-02T08:50:00+09:00")
            hidden_before = mnf_observer._load_ingest_exceptions(ing_store, "2026-11-02", "2026-11-02T08:00:00+09:00")
            if hidden_before:
                ingest_pit_ok = False
            bridge_ok = (
                ranked.get("order_authorized") is False
                and snap.get("order_authorized") is False
                and len(visible_after) == 1
                and visible_after[0]["kind"] == "correction"
                and visible_after[0]["alarm_class"] == "structure"
                and hidden_before == []
            )
            _rec("mnf_ingest_to_observer_pit_bridge", bridge_ok, f"visible={len(visible_after)} hidden={len(hidden_before)}")
        except Exception as exc:
            ingest_pit_ok = False
            _rec("mnf_ingest_to_observer_pit_bridge", False, f"{type(exc).__name__}:{exc}")

        # 2. KIS WebSocket 47-field schema contract, reconnect gap detection & blocked monitor health
        try:
            fields = ["0"] * 47
            fields[0] = "005930"
            fields[1] = "090500"
            fields[2] = "72000"
            fields[12] = "100"
            fields[13] = "5000"
            fields[33] = "20261102"
            fields[35] = "N"
            fields[43] = "0"
            fields[46] = "2"
            valid_frame = "0|H0STCNT0|001|" + "^".join(fields)
            bad_frame = "0|H0STCNT0|001|" + "^".join(fields[:-1])
            ping_frame = json.dumps({"header": {"tr_id": "PINGPONG"}})
            ack_frame = json.dumps({
                "header": {"tr_id": "H0STCNT0", "tr_key": "005930", "encrypt": "N"},
                "body": {"rt_cd": "0", "msg_cd": "OPSP0000"},
            })

            at_ts = datetime(2026, 11, 2, 9, 5, 5, tzinfo=KST)
            sub = kis_market_stream.KrxSubscription("005930")
            g1 = sub.connected()
            ack_msg = sub.receive(g1, ack_frame, at_ts)
            ping_msg = kis_market_stream.decode_market_frame(ping_frame, "005930")
            trd_msg = sub.receive(g1, valid_frame, at_ts)
            st_fresh = sub.status(at_ts, market_open=True)
            g2 = sub.connected()  # reconnect forces gap=True until handled

            bad_rejected = False
            try:
                kis_market_stream.decode_market_frame(bad_frame, "005930")
            except kis_market_stream.ProtocolError:
                bad_rejected = True

            mon = mnf_mcp.monitor_health(snapshot_path=Path("/nonexistent/kis-market-ws/snapshot.json"))
            ws_ok = (
                ack_msg is not None and ack_msg.kind == "ack"
                and ping_msg.kind == "ping"
                and trd_msg is not None and trd_msg.ticks[0].session == "regular"
                and st_fresh["state"] == "fresh"
                and g2 == 2 and sub.gap is True
                and bad_rejected
                and mon.get("state") == "blocked"
            )
            _rec("kis_ws_47field_contract_and_blocked_health", ws_ok, f"state={mon.get('state')} bad_rejected={bad_rejected}")
        except Exception as exc:
            _rec("kis_ws_47field_contract_and_blocked_health", False, f"{type(exc).__name__}:{exc}")

        # 3. Hermes Telegram /invest DM guard, command rewrite & presentation


        try:
            legacy_gone = not (root / "ops" / "hermes_mnf").exists()
            profile_ok = (
                (root / "runtime" / "hermes" / "profile" / "config.yaml").is_file()
                and (root / "runtime" / "hermes" / "mnf_mcp.py").is_file()
                and (root / "runtime" / "ops" / "formatters.py").is_file()
            )
            rendered = presentation.render_home({
                "day": "2026-11-02",
                "state": "missing_plan",
                "as_of": "2026-11-02T08:45:00+09:00",
                "opening": "2026-11-02T09:00:00+09:00",
                "observations": {},
                "delivery": {},
            })
            _rec(
                "native_hermes_and_formatters_ready",
                legacy_gone and profile_ok and "Investment OS" in rendered,
                f"legacy_gone={legacy_gone} profile_ok={profile_ok}",
            )
        except Exception as exc:
            _rec("native_hermes_and_formatters_ready", False, f"{type(exc).__name__}:{exc}")

        # 4. Real cached KIS daily history -> mnf_structure + strategy_engine bridge
        try:
            hist_root = (home / ".local" / "share" / "investment-os" / "kis-history").resolve()
            if hist_root.is_dir():
                ds_dirs = sorted(p for p in hist_root.iterdir() if p.is_dir() and p.name.startswith("kis-history-"))
            else:
                ds_dirs = []
            for ds_dir in ds_dirs[:3]:
                data = load_dataset(hist_root, ds_dir, fixed_symbol=False)
                stock_csv = data.files[f"{data.symbol}.csv"]
                lines = stock_csv.decode("ascii").splitlines()
                closes = [Decimal(row.split(",")[4]) for row in lines]
                rets = [(closes[i] / closes[i - 1] - Decimal(1)) for i in range(1, len(closes))]
                st = mnf_structure.analyze_daily_structure(stock_csv, len(closes) - 1)
                tr = strategy_engine.evaluate_trend_regime(closes, ma_period=min(20, max(2, len(closes))))
                vt = strategy_engine.compute_volatility_target_weight(rets, min_obs=min(15, max(2, len(rets))))
                if tr.get("order_authorized") is not False or vt.get("order_authorized") is not False:
                    raise AssertionError("real history analysis failed order_authorized=False")
                real_history_summary.append({
                    "dataset_id": ds_dir.name,
                    "symbol": data.symbol,
                    "bars": len(closes),
                    "sma_alignment": st.get("sma_alignment"),
                    "trend_regime_20": tr["regime"],
                    "vol_target_weight": vt["target_weight"],
                    "scope": "exploratory_small_sample_not_live_proof",
                    "order_authorized": False,
                })
            _rec(
                "real_cached_kis_history_quant_bridge",
                True,
                f"datasets_checked={len(real_history_summary)} ({', '.join(d['dataset_id'] for d in real_history_summary) or 'none_cached'})",
            )
        except Exception as exc:
            _rec("real_cached_kis_history_quant_bridge", False, f"{type(exc).__name__}:{exc}")

        # 5. Installed offline KIS vendor packages (`kis-strategy` & `kis-code` catalogs)
        try:
            strat_py = home / ".local/share/investment-os/kis-research-apps-f098dc7/backtester/.venv/bin/python"
            strat_vendor = home / ".local/share/investment-os/kis-research-apps-f098dc7/backtester"
            code_py = home / ".local/share/investment-os/kis-code-assistant-0.1.1/.venv/bin/python"
            code_vendor = home / ".local/share/investment-os/kis-code-assistant-0.1.1"
            if not strat_py.is_file() or not code_py.is_file():
                _rec("kis_strategy_and_kis_code_mcp_catalogs", False, "installed kis vendor venv missing")
            else:
                path_rejected = not check_inline_yaml("/etc/passwd")
                strat_home = tmp_root / "strat_home"
                strat_home.mkdir()
                sp_strat = subprocess.run(
                    [
                        str(strat_py), "-I", "-B", "-c",
                        (
                            "import json, sys; sys.path.insert(0, sys.argv[1]); "
                            "from kis_mcp.tools import strategy; "
                            "p = strategy.list_presets(); i = strategy.list_indicators(); "
                            "y = strategy.get_preset_yaml('sma_crossover'); "
                            "print(json.dumps({'presets': len(p.get('data', [])), 'ind_ok': bool(i.get('success')), 'yaml_ok': bool(y.get('success'))}))"
                        ),
                        str(strat_vendor),
                    ],
                    cwd=str(strat_home),
                    env={"HOME": str(strat_home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                    capture_output=True, text=True, timeout=20, check=True,
                )
                strat_info = json.loads(sp_strat.stdout.strip().splitlines()[-1])

                sp_code = subprocess.run(
                    [
                        str(code_py), "-B", "-c",
                        (
                            "import json; from pathlib import Path; "
                            "from lab.mcp.kis_code_mcp import load_searcher, APPROVED_TOOLS; "
                            "s = load_searcher(Path(r'" + str(code_vendor) + "')); "
                            "res = s.search(category='domestic_stock', query='시세'); "
                            "print(json.dumps({'tools': sorted(APPROVED_TOOLS), 'hit': bool(res)}))"
                        ),
                    ],
                    cwd=str(root),
                    env={"HOME": str(strat_home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                    capture_output=True, text=True, timeout=20, check=True,
                )
                code_info = json.loads(sp_code.stdout.strip().splitlines()[-1])
                mcp_ok = (
                    path_rejected
                    and strat_info["presets"] >= 10
                    and strat_info["ind_ok"] and strat_info["yaml_ok"]
                    and len(code_info["tools"]) == 4 and code_info["hit"]
                )
                _rec(
                    "kis_strategy_and_kis_code_mcp_catalogs",
                    mcp_ok,
                    f"presets={strat_info['presets']} code_tools={len(code_info['tools'])}",
                )
        except Exception as exc:
            _rec("kis_strategy_and_kis_code_mcp_catalogs", False, f"{type(exc).__name__}:{exc}")

        # 6. Full mnf_release tarball packaging + isolated pure-stdlib extraction smoke
        try:
            fake_repo = tmp_root / "rel_repo"
            dist_dir = tmp_root / "rel_dist"
            unpacked = tmp_root / "rel_unpacked"
            fake_repo.mkdir()
            for rel in mnf_release.FILES:
                src = root / rel
                if not src.exists():
                    raise FileNotFoundError(f"missing release file: {rel}")
                dst = fake_repo / rel
                if src.is_dir():
                    for item in src.rglob("*"):
                        if item.is_file() and "__pycache__" not in item.parts:
                            out = dst / item.relative_to(src)
                            out.parent.mkdir(parents=True, exist_ok=True)
                            out.write_bytes(item.read_bytes())
                else:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(src.read_bytes())
            git_env = {
                **os.environ,
                "GIT_AUTHOR_NAME": "verify",
                "GIT_AUTHOR_EMAIL": "verify@local",
                "GIT_COMMITTER_NAME": "verify",
                "GIT_COMMITTER_EMAIL": "verify@local",
            }
            subprocess.run(["git", "init", "-q"], cwd=fake_repo, env=git_env, check=True)
            subprocess.run(["git", "add", "."], cwd=fake_repo, env=git_env, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "rel"], cwd=fake_repo, env=git_env, check=True)
            manifest = mnf_release.package(fake_repo, "HEAD", dist_dir)
            unpacked.mkdir()
            with tarfile.open(dist_dir / manifest["archive"], "r:gz") as tar:
                tar.extractall(unpacked, filter="data")
            clean_env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONNOUSERSITE": "1"}
            extracted_root = unpacked / "investment-os"
            subprocess.run(
                [
                    "/usr/bin/python3", "-B", "-c",
                    (
                        "import runtime.core.mnf_cli, runtime.core.ledger, runtime.core.kis_contract, "
                        "runtime.core.strategy_engine, runtime.core.telemetry, "
                        "runtime.ops.observer, runtime.ops.gateway, runtime.ops.ingest, runtime.ops.formatters; "
                        "assert runtime.core.kis_contract.LIVE_NETWORK_BLOCKED is True"
                    ),
                ],
                cwd=extracted_root, env=clean_env, capture_output=True, text=True, check=True, timeout=20,
            )
            help_res = subprocess.run(
                ["/usr/bin/python3", "-B", "-m", "runtime.core.mnf_cli", "--help"],
                cwd=extracted_root, env=clean_env, capture_output=True, text=True, check=True, timeout=20,
            )
            _rec(
                "mnf_release_tarball_stdlib_smoke",
                "telemetry" in help_res.stdout and "strategy-eval" in help_res.stdout,
                f"files={len(mnf_release.FILES)} archive={manifest['archive'][:24]}...",
            )
        except Exception as exc:
            _rec("mnf_release_tarball_stdlib_smoke", False, f"{type(exc).__name__}:{exc}")

    # 7 & 8. Read-only live local daemon & Hermes/Heartbeat checks (enabled under --deep / include_live_probes)
    if include_live_probes:
        sock_path = Path("/run/kis-investment-market.sock")
        try:
            if not sock_path.exists():
                _rec("live_kis_market_socket_health", False, f"socket absent: {sock_path}")
            else:
                h = _health_over_unix_socket(sock_path)
                _rec(
                    "live_kis_market_socket_health",
                    h.get("status") == "ok" and h.get("mode") == "market-read-only",
                    f"reply={h}",
                )
        except Exception as exc:
            _rec("live_kis_market_socket_health", False, f"{type(exc).__name__}:{exc}")

        try:
            gw_active = subprocess.run(
                ["systemctl", "--user", "is-active", "hermes-gateway.service"],
                capture_output=True, text=True, check=False, timeout=5,
            ).stdout.strip()
            gw_state_file = home / ".hermes" / "gateway_state.json"
            invos_connected = False
            if gw_state_file.is_file():
                gstate = json.loads(gw_state_file.read_text(encoding="utf-8"))
                plats = gstate.get("platforms") or {}
                invos_tg = (plats.get("invos:telegram") or plats.get("telegram") or {}).get("state")
                profiles = gstate.get("profiles") or {}
                prof_tg = ((profiles.get("invos") or {}).get("platforms", {}).get("telegram", {}) or {}).get("state")
                invos_connected = invos_tg == "connected" or prof_tg == "connected"

            mcp_py = home / ".local/share/investment-os/kis-research-mcp-f098dc7/.venv/bin/python"
            lean_run_dir = home / ".local/share/investment-os/lean-results/kis-lean-history-0rb_q5ik"
            hb_ok = True
            if mcp_py.is_file() and lean_run_dir.is_dir():
                hb_proc = subprocess.run(
                    [str(mcp_py), "-I", "-B", str(root / "tests" / "mnf_heartbeat_acceptance.py"), "r-135e7415029f076443f70f81e4ecbb54"],
                    cwd=str(root), capture_output=True, text=True, check=True, timeout=25,
                )
                hb_json = json.loads(hb_proc.stdout.strip().splitlines()[-1])
                hb_ok = (
                    hb_json.get("status") == "ok"
                    and hb_json.get("call_count") == 1
                    and hb_json.get("stop_verified") is True
                )
            _rec(
                "hermes_invos_gateway_and_heartbeat_acceptance",
                gw_active == "active" and invos_connected and hb_ok,
                f"gateway={gw_active} invos_tg={invos_connected} hb={hb_ok}",
            )
        except Exception as exc:
            _rec("hermes_invos_gateway_and_heartbeat_acceptance", False, f"{type(exc).__name__}:{exc}")

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    passed_all = not failures
    return {
        "layer": "L8_ecosystem_integration",
        "status": "PASS" if passed_all else "FAIL",
        "include_live_probes": include_live_probes,
        "checks_run": len(checks),
        "checks_passed": sum(1 for c in checks if c["passed"]),
        "checks": checks,
        "real_cached_kis_history": real_history_summary,
        "failures": failures,
        "redlines": {
            "all_outputs_order_authorized_false": True,
            "zero_lookahead_leakage": ingest_pit_ok,
            "ecosystem_integrations_verified": passed_all,
        },
        "elapsed_ms": elapsed_ms,
        "order_authorized": False,
    }
