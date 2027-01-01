"""Offline validation tests for runtime/hermes/profile blueprint and sync_local installer."""

from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
import unittest
import yaml

from runtime.hermes.profile.sync_local import BLUEPRINT_DIR, sync_profile


EXPECTED_MNF_OBS_TOOLS = {
    "get_mnf_replay",
    "observe_mnf_history",
    "get_monitor_health",
    "create_mnf_screen_draft",
    "get_mnf_screen_draft",
    "get_mnf_scenario_seed",
    "survey_krx_market",
    "screen_krx_symbols",
    "size_mnf_plan",
    "draft_mnf_plan",
    "analyze_mnf_week_review",
    "check_portfolio_risk",
    "inspect_krx_orderbook",
    "record_lesson_learned",
    "propose_dev_backlog",
    "list_dev_backlog",
    "evaluate_event_gap_options",
    "compile_scenario_ir",
    "read_account_balance",
    "read_daily_fills",
    "run_pre_open_brief",
    "run_intraday_check",
    "run_post_close_review",
    "get_calibrated_analysis_registry",
    "analyze_market_regime",
    "analyze_symbol_fundamentals",
    "analyze_symbol_technicals",
    "inspect_ws_triangle",
    "inspect_symbol_card",
    "prepare_plan_card",
    "get_daily_executive_brief",
    "manage_ux_action",
}
EXPECTED_KIS_CODE_TOOLS = {
    "search_etfetn_api",
    "search_domestic_stock_api",
    "search_overseas_stock_api",
    "search_auth_api",
}
SECRET_VALUE_RE = re.compile(r"(AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z]{20,}|AQ\.[0-9A-Za-z_-]{15,})")


class HermesProfileTests(unittest.TestCase):
    def test_blueprint_files_contracts_and_no_secrets_or_hardcoded_home(self):
        for file_path in sorted(BLUEPRINT_DIR.rglob("*")):
            if file_path.is_file() and "__pycache__" not in file_path.parts:
                content = file_path.read_text(encoding="utf-8")
                self.assertNotIn("/home/marce", content, f"hardcoded home in {file_path}")
                self.assertIsNone(SECRET_VALUE_RE.search(content), f"secret-like pattern in {file_path}")

        dist = yaml.safe_load((BLUEPRINT_DIR / "distribution.yaml").read_text(encoding="utf-8"))
        self.assertEqual(dist["name"], "invos")
        env_map = {item["name"]: item for item in dist["env_requires"]}
        self.assertTrue(env_map["GOOGLE_API_KEY"]["required"])
        self.assertFalse(env_map["TELEGRAM_BOT_TOKEN"]["required"])

        soul = (BLUEPRINT_DIR / "SOUL.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(soul), 2000)
        for token in ("order_authorized: false", "KST", "사실", "출처", "확정성", "추론", "반증"):
            self.assertIn(token, soul)

        skin = yaml.safe_load((BLUEPRINT_DIR / "skins" / "invos.yaml").read_text(encoding="utf-8"))
        self.assertEqual(skin["name"], "invos")
        for key in ("colors", "branding", "spinner", "tool_prefix", "tool_emojis"):
            self.assertIn(key, skin)

        daily_skill = (BLUEPRINT_DIR / "skills" / "mnf-daily-ops" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("mnf-observation", daily_skill)
        self.assertIn("order_authorized: false", daily_skill)

        kis_skill = (BLUEPRINT_DIR / "skills" / "kis-research-toolkit" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("mnf-observation", kis_skill)
        self.assertIn("kis-trading-mcp", kis_skill)
        for tool_name in EXPECTED_MNF_OBS_TOOLS:
            self.assertIn(tool_name, kis_skill)

        cfg = yaml.safe_load((BLUEPRINT_DIR / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(cfg["model"]["provider"], "gemini")
        self.assertEqual(cfg["model"]["default"], "gemini-4-neon")
        self.assertEqual(cfg["model"]["base_url"], "https://generativelanguage.googleapis.com/v1beta")
        self.assertEqual(
            cfg["fallback_providers"],
            [
                {
                    "provider": "gemini",
                    "model": "gemini-4-hydrogen",
                    "base_url": "https://generativelanguage.googleapis.com/v1beta",
                },
                {
                    "provider": "gemini",
                    "model": "gemini-3.8-flash",
                    "base_url": "https://generativelanguage.googleapis.com/v1beta",
                },
            ],
        )
        self.assertEqual(cfg["display"]["skin"], "invos")
        self.assertIs(cfg["display"]["prompt_suggestions"], False)
        self.assertEqual(cfg["timezone"], "Asia/Seoul")
        self.assertIs(cfg["auxiliary"]["title_generation"]["model_upgrade_enabled"], False)
        self.assertIs(cfg["auxiliary"]["background_review"]["enabled"], False)
        self.assertIs(cfg["curator"]["consolidate"], False)
        self.assertEqual(cfg["auxiliary"]["compression"]["model"], "gemini-3.1-flash-lite")
        self.assertEqual(cfg["plugins"]["enabled"], ["google", "invos-ux"])
        self.assertEqual(cfg["approvals"]["unattended_mode"], "deny")
        self.assertIs(cfg["cron"]["catch_up_missed"], False)
        self.assertIs(cfg["webapp"]["enabled"], False)
        self.assertEqual(cfg["webapp"]["host"], "127.0.0.1")
        self.assertIs(cfg["gateway"]["allow_all_users"], False)
        self.assertEqual(cfg["gateway"]["unauthorized_dm_behavior"], "ignore")
        self.assertEqual(cfg["telegram"]["allowed_chats"], "")
        self.assertIs(cfg["telegram"]["extra"]["drop_pending_on_cold_boot"], True)

        mcp = cfg["mcp_servers"]
        self.assertNotIn("kis-trading-mcp", mcp)
        self.assertIs(mcp["kis-exec"]["enabled"], False)
        self.assertIs(mcp["tradingview"]["enabled"], False)

        mnf_obs = mcp["mnf-observation"]
        self.assertTrue(mnf_obs["enabled"])
        self.assertEqual(set(mnf_obs["tools"]["include"]), EXPECTED_MNF_OBS_TOOLS)
        self.assertIs(mnf_obs["tools"]["resources"], False)
        self.assertIs(mnf_obs["tools"]["prompts"], False)
        self.assertIs(mnf_obs["sampling"]["enabled"], False)

        kis_code = mcp["kis-code"]
        self.assertIs(kis_code["enabled"], False)
        self.assertEqual(set(kis_code["tools"]["include"]), EXPECTED_KIS_CODE_TOOLS)
        self.assertTrue(any("lab/mcp/kis_code_mcp.py" in str(arg) for arg in kis_code["args"]))
        self.assertIs(kis_code["tools"]["resources"], False)
        self.assertIs(kis_code["tools"]["prompts"], False)
        self.assertIs(kis_code["sampling"]["enabled"], False)

        self.assertIs(mcp["kis-strategy"]["enabled"], False)
        self.assertIs(mcp["kis-research"]["enabled"], False)

        self.assertEqual(len(mcp["kis-market"]["tools"]["include"]), 12)
        self.assertEqual(len(mcp["kis-strategy"]["tools"]["include"]), 4)
        self.assertEqual(len(mcp["kis-research"]["tools"]["include"]), 2)

    def test_sync_profile_renders_paths_and_preserves_existing_secrets_and_memory(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "user-home"
            fake_hermes = root / "hermes-home"
            fake_repo = root / "repo-dir"
            profile_dir = fake_hermes / "profiles" / "invos"
            (profile_dir / "memories").mkdir(parents=True)
            (profile_dir / "config.yaml").write_text("_config_version: 60\nmodel: {}\n", encoding="utf-8")
            (profile_dir / ".env").write_text("KEEP_SECRET=do_not_overwrite\n", encoding="utf-8")
            (profile_dir / "memories" / "USER.md").write_text("existing user note\n", encoding="utf-8")

            with self.assertRaises(ValueError):
                sync_profile(profile="../bad", hermes_root=fake_hermes, repo_root=fake_repo, user_home=fake_home)

            target = sync_profile(profile="invos", hermes_root=fake_hermes, repo_root=fake_repo, user_home=fake_home)
            self.assertEqual(target, profile_dir.resolve())

            cfg_text = (target / "config.yaml").read_text(encoding="utf-8")
            self.assertTrue(cfg_text.startswith("_config_version: 60\n"))
            self.assertNotIn("${userHome}", cfg_text)
            self.assertNotIn("${repoRoot}", cfg_text)
            self.assertIn(f"{fake_repo.resolve()}/runtime/hermes/mnf_mcp.py", cfg_text)
            self.assertIn(f"{fake_home.resolve()}/.local/share/investment-os/", cfg_text)

            self.assertEqual(stat.S_IMODE((target / "config.yaml").stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((target / ".env").stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((target / "SOUL.md").stat().st_mode), 0o600)
            self.assertEqual((target / ".env").read_text(encoding="utf-8"), "KEEP_SECRET=do_not_overwrite\n")
            self.assertEqual((target / "memories" / "USER.md").read_text(encoding="utf-8"), "existing user note\n")
            self.assertTrue((target / "skins" / "invos.yaml").is_file())
            self.assertTrue((target / "skills" / "mnf-daily-ops" / "SKILL.md").is_file())
            self.assertTrue((target / "skills" / "kis-research-toolkit" / "SKILL.md").is_file())
            self.assertTrue((target / "plugins" / "invos-ux" / "plugin.yaml").is_file())
            self.assertTrue((target / "plugins" / "invos-ux" / "__init__.py").is_file())
            paths_txt = (target / "plugins" / "invos-ux" / "paths.json").read_text(encoding="utf-8")
            self.assertNotIn("${repoRoot}", paths_txt)
            self.assertIn(str(fake_repo.resolve()), paths_txt)
