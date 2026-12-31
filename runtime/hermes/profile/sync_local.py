"""Render and install the version-controlled Hermes profile blueprint safely."""

from __future__ import annotations

import argparse
from pathlib import Path
import re


BLUEPRINT_DIR = Path(__file__).resolve().parent
DEFAULT_REPO_ROOT = BLUEPRINT_DIR.parents[2]
CONFIG_VERSION_RE = re.compile(r"^_config_version:\s*[0-9]+\s*$", re.MULTILINE)
DEFAULT_USER_MD = (
    "- 운용·관리 오버헤드를 최소화하면서 가용성과 복구 가능성을 우선한다.\n"
    "- 한국어로 결론 먼저, 짧고 직접적으로 보고하며 사실·시각(KST)·출처·확정성을 구분한다.\n"
    "- Stage-1 건별 승인 원칙을 지키며 승인 없는 주문·계좌조회·외부발송·원격배포를 하지 않는다.\n"
)


def _write_private(path: Path, text: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)


def render_config(template: str, *, user_home: Path, repo_root: Path, existing_config: str = "") -> str:
    """Substitute tracked path placeholders and preserve an existing schema version line."""
    rendered = template.replace("${userHome}", str(user_home)).replace("${repoRoot}", str(repo_root))
    match = CONFIG_VERSION_RE.search(existing_config) if existing_config else None
    if match and not CONFIG_VERSION_RE.search(rendered):
        rendered = f"{match.group(0)}\n\n{rendered}"
    return rendered


def sync_profile(
    *,
    profile: str = "invos",
    hermes_root: Path | None = None,
    repo_root: Path | None = None,
    user_home: Path | None = None,
) -> Path:
    """Sync tracked blueprint files into a Hermes profile without touching runtime secrets or state."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", profile):
        raise ValueError(f"invalid profile name: {profile!r}")
    resolved_home = (user_home or Path.home()).resolve()
    resolved_hermes = (hermes_root or (resolved_home / ".hermes")).resolve()
    resolved_repo = (repo_root or DEFAULT_REPO_ROOT).resolve()
    target = resolved_hermes / "profiles" / profile
    target.mkdir(parents=True, exist_ok=True)

    config_dst = target / "config.yaml"
    existing_cfg = config_dst.read_text(encoding="utf-8") if config_dst.is_file() else ""
    cfg_tpl = (BLUEPRINT_DIR / "config.yaml").read_text(encoding="utf-8")
    _write_private(
        config_dst,
        render_config(cfg_tpl, user_home=resolved_home, repo_root=resolved_repo, existing_config=existing_cfg),
        0o600,
    )

    _write_private(target / "SOUL.md", (BLUEPRINT_DIR / "SOUL.md").read_text(encoding="utf-8"), 0o600)
    _write_private(
        target / "skins" / "invos.yaml",
        (BLUEPRINT_DIR / "skins" / "invos.yaml").read_text(encoding="utf-8"),
        0o644,
    )

    for skill_dir in sorted((BLUEPRINT_DIR / "skills").iterdir()):
        skill_file = skill_dir / "SKILL.md"
        if skill_dir.is_dir() and skill_file.is_file():
            _write_private(target / "skills" / skill_dir.name / "SKILL.md", skill_file.read_text(encoding="utf-8"), 0o644)

    plugins_src = BLUEPRINT_DIR / "plugins"
    if plugins_src.is_dir():
        for plugin_dir in sorted(plugins_src.iterdir()):
            if not plugin_dir.is_dir() or plugin_dir.name == "__pycache__":
                continue
            for item in sorted(plugin_dir.rglob("*")):
                if not item.is_file() or "__pycache__" in item.parts:
                    continue
                rel = item.relative_to(plugin_dir)
                content = item.read_text(encoding="utf-8")
                if item.suffix in {".json", ".yaml", ".yml"}:
                    content = content.replace("${userHome}", str(resolved_home)).replace("${repoRoot}", str(resolved_repo))
                _write_private(target / "plugins" / plugin_dir.name / rel, content, 0o644)

    env_path = target / ".env"
    if not env_path.exists():
        _write_private(env_path, "", 0o600)
    else:
        env_path.chmod(0o600)

    user_md = target / "memories" / "USER.md"
    if not user_md.exists():
        _write_private(user_md, DEFAULT_USER_MD, 0o600)

    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="invos")
    parser.add_argument("--hermes-root", type=Path, default=None)
    parser.add_argument("--repo-root", type=Path, default=None)
    parser.add_argument("--user-home", type=Path, default=None)
    args = parser.parse_args(argv)
    target = sync_profile(
        profile=args.profile,
        hermes_root=args.hermes_root,
        repo_root=args.repo_root,
        user_home=args.user_home,
    )
    print(f"synced {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
