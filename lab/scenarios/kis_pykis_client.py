"""Read-only `python-kis` (`pykis`) research wrapper for `lab/` analysis.

Strictly lives under `lab/` (never imported by `runtime/`). Never logs or commits
credentials, and always marks outputs `order_authorized: False`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def load_private_kis_env(env_path: Path) -> dict[str, str] | None:
    """Read KIS credentials from a private non-symlink 0600 env file (never prints values)."""
    p = Path(env_path)
    if not p.is_file() or p.is_symlink():
        return None
    try:
        if p.stat().st_mode & 0o077:
            return None
        wanted = {"KIS_APP_KEY", "KIS_APP_SECRET", "KIS_CANO", "KIS_ACNT_PRDT_CD", "KIS_ID", "KIS_VTS_APP_KEY", "KIS_VTS_APP_SECRET", "KIS_VTS_CANO"}
        out: dict[str, str] = {}
        for raw in p.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k in wanted:
                out[k] = v.strip().strip("'\"")
        return out if out else None
    except OSError:
        return None


class PyKisResearchClient:
    """Safe read-only research facade over installed `python-kis` (`pykis`)."""

    def __init__(self, *, env_path: Path | None = None, virtual: bool = True) -> None:
        self.env_path = Path(env_path) if env_path is not None else (Path.home() / ".hermes" / "profiles" / "invos" / ".env")
        self.virtual = bool(virtual)
        self._kis = None

    @staticmethod
    def package_status() -> dict[str, Any]:
        try:
            import pykis  # noqa: PLC0415

            return {
                "status": "ok",
                "installed": True,
                "version": str(getattr(pykis, "__version__", "unknown")),
                "order_authorized": False,
            }
        except ImportError as exc:
            return {
                "status": "unavailable",
                "installed": False,
                "reason": str(exc),
                "order_authorized": False,
            }

    def connect(self) -> dict[str, Any]:
        """Attempt lazy connection strictly for read-only research; fails closed if creds absent."""
        status = self.package_status()
        if not status["installed"]:
            return status
        creds = load_private_kis_env(self.env_path)
        if not creds:
            return {
                "status": "credentials_not_configured",
                "installed": True,
                "version": status["version"],
                "virtual": self.virtual,
                "order_authorized": False,
            }
        from pykis import PyKis  # noqa: PLC0415

        app_key = creds.get("KIS_VTS_APP_KEY" if self.virtual else "KIS_APP_KEY")
        app_sec = creds.get("KIS_VTS_APP_SECRET" if self.virtual else "KIS_APP_SECRET")
        cano = creds.get("KIS_VTS_CANO" if self.virtual else "KIS_CANO")
        if not (app_key and app_sec and cano):
            return {
                "status": "credentials_not_configured",
                "installed": True,
                "version": status["version"],
                "virtual": self.virtual,
                "order_authorized": False,
            }
        account = f"{cano}-{creds.get('KIS_ACNT_PRDT_CD', '01')}"
        kis_id = creds.get("KIS_ID", "")
        if self.virtual:
            self._kis = PyKis(id=kis_id, account=account, appkey=app_key, secretkey=app_sec, virtual_id=kis_id, virtual_appkey=app_key, virtual_secretkey=app_sec, keep_token=False)
        else:
            self._kis = PyKis(id=kis_id, account=account, appkey=app_key, secretkey=app_sec, keep_token=False)
        return {
            "status": "ok",
            "installed": True,
            "version": status["version"],
            "virtual": self.virtual,
            "order_authorized": False,
        }

    def fetch_quote(self, symbol: str) -> dict[str, Any]:
        if self._kis is None:
            conn = self.connect()
            if conn["status"] != "ok":
                return conn
        stock = self._kis.stock(symbol)
        q = stock.quote()
        return {
            "status": "ok",
            "symbol": symbol,
            "price_krw": int(q.price),
            "source": "python-kis",
            "virtual": self.virtual,
            "order_authorized": False,
        }
