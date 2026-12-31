"""Mobile 2-panel dark candlestick chart PNG renderer (pure-stdlib host).

Delegates rich Korean rendering (Malgun Gothic + matplotlib) to
`.local/scenario-venv/bin/python` when available; falls back to a minimal valid
stdlib PNG when matplotlib is absent (e.g., stripped CI).
Never authorizes orders (`order_authorized: False`).
"""

from __future__ import annotations

import json
from pathlib import Path
import struct
import subprocess
from typing import Any
import zlib

from runtime.analysis.daily_scanner import compute_structural_levels
from runtime.analysis.pit_reader import DEFAULT_PIT_DB, latest_trading_day, open_readonly
from runtime.ops.ux_state import resolve_symbol

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_VENV_PYTHON = REPO_ROOT / ".local" / "scenario-venv" / "bin" / "python"

_FONT_CANDIDATES = (
    "/mnt/c/Windows/Fonts/malgun.ttf",
    "/mnt/c/Windows/Fonts/malgunbd.ttf",
    str(Path.home() / ".local" / "share" / "fonts" / "NanumGothic.ttf"),
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)

_RENDER_SCRIPT = r"""
import json, os, sys
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import Rectangle

payload = json.loads(sys.stdin.read())
out_path = Path(payload["output_path"])
bars = payload["bars"]
levels = payload.get("levels") or {}
badges = payload.get("badges") or {}
title = payload.get("title") or payload.get("symbol", "")
subtitle = payload.get("subtitle") or ""
watermark = payload.get("watermark") or "Investment OS · 연구용 차트 (주문 권한 없음)"
font_path = payload.get("font_path") or ""

if font_path and Path(font_path).is_file():
    font_manager.fontManager.addfont(font_path)
    fp = font_manager.FontProperties(fname=font_path)
    plt.rcParams["font.family"] = fp.get_name()
    font_used = f"{fp.get_name()} ({font_path})"
else:
    font_used = plt.rcParams.get("font.family", ["DejaVu Sans"])[0]
plt.rcParams["axes.unicode_minus"] = False

BG = "#0F1D1B"
PANEL = "#132623"
GRID = "#1F3A35"
TXT = "#E6F4EF"
DIM = "#8FAEA5"
UP = "#F43F5E"     # Korean candle up (red)
DOWN = "#38BDF8"   # Korean candle down (blue)
SMA5 = "#FBBF24"
SMA20 = "#4ECDC4"
SMA60 = "#A78BFA"

fig = plt.figure(figsize=(8.0, 6.133), dpi=150, facecolor=BG)
gs = fig.add_gridspec(2, 1, height_ratios=[72, 28], hspace=0.08, left=0.08, right=0.84, top=0.84, bottom=0.11)
ax_p = fig.add_subplot(gs[0], facecolor=PANEL)
ax_v = fig.add_subplot(gs[1], sharex=ax_p, facecolor=PANEL)

for ax in (ax_p, ax_v):
    ax.grid(color=GRID, linestyle="-", linewidth=0.6, alpha=0.8)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color("#2E6F5E")
    ax.tick_params(colors=DIM, labelsize=8)

n = len(bars)
xs = list(range(n))
opens = [float(b["open"]) for b in bars]
highs = [float(b["high"]) for b in bars]
lows = [float(b["low"]) for b in bars]
closes = [float(b["close"]) for b in bars]
vols = [float(b.get("volume") or 0) for b in bars]
days = [str(b["day"])[5:] for b in bars]

# 12-bin Volume-at-Price (PBV) profile on left
p_min, p_max = min(lows), max(highs)
if p_max > p_min:
    bins = 12
    step = (p_max - p_min) / bins
    pbv = [0.0] * bins
    for b in bars:
        idx = int((float(b["close"]) - p_min) / step)
        idx = max(0, min(bins - 1, idx))
        pbv[idx] += float(b.get("volume") or 0)
    max_pbv = max(pbv) or 1.0
    width_max = max(3.0, n * 0.22)
    for i, val in enumerate(pbv):
        w = (val / max_pbv) * width_max
        ax_p.add_patch(Rectangle((-0.5, p_min + i * step), w, step * 0.88,
                                 facecolor="#4ECDC4", alpha=0.14, edgecolor="none", zorder=1))

# Candlesticks
for i in xs:
    color = UP if closes[i] >= opens[i] else DOWN
    ax_p.plot([i, i], [lows[i], highs[i]], color=color, linewidth=1.0, zorder=3)
    body_low = min(opens[i], closes[i])
    body_h = max(abs(closes[i] - opens[i]), (p_max - p_min) * 0.004 if p_max > p_min else 1.0)
    ax_p.add_patch(Rectangle((i - 0.30, body_low), 0.60, body_h, facecolor=color, edgecolor=color, linewidth=0.5, zorder=4))
    ax_v.bar(i, vols[i], width=0.62, color=color, alpha=0.65, zorder=3)

# Moving averages
def sma(arr, win):
    out = [None] * len(arr)
    for i in range(win - 1, len(arr)):
        out[i] = sum(arr[i - win + 1 : i + 1]) / win
    return out

for win, col, lbl in ((5, SMA5, "5선"), (20, SMA20, "20선"), (60, SMA60, "60선")):
    vals = sma(closes, win)
    vx = [i for i, v in enumerate(vals) if v is not None]
    vy = [v for v in vals if v is not None]
    if len(vx) >= 2:
        ax_p.plot(vx, vy, color=col, linewidth=1.25, alpha=0.92, label=lbl, zorder=5)

v20 = sma(vols, 20)
vx2 = [i for i, v in enumerate(v20) if v is not None]
vy2 = [v for v in v20 if v is not None]
if len(vx2) >= 2:
    ax_v.plot(vx2, vy2, color=SMA20, linestyle="--", linewidth=1.0, alpha=0.85, zorder=4)

# Structural level lines with right-hand labels
cur_px = float(levels.get("current_price_krw") or closes[-1])
level_specs = [
    ("entry_cap_krw", "진입상한", "#38BDF8"),
    ("protect_stop_krw", "구조손절", "#F43F5E"),
    ("target_1_krw", "1차목표", "#34D399"),
]
y_lo, y_hi = p_min, p_max
for key, lbl, col in level_specs:
    val = levels.get(key)
    if val is None:
        continue
    fv = float(val)
    if fv <= 0:
        continue
    y_lo = min(y_lo, fv)
    y_hi = max(y_hi, fv)
    pct = (fv / cur_px - 1.0) * 100.0 if cur_px > 0 else 0.0
    ax_p.axhline(fv, color=col, linestyle="--", linewidth=1.05, alpha=0.9, zorder=6)
    ax_p.text(n + 0.4, fv, f"{lbl}\n{int(round(fv)):,} ({pct:+.1f}%)",
              color=col, fontsize=7.0, va="center", ha="left",
              bbox=dict(boxstyle="round,pad=0.22", facecolor=BG, edgecolor=col, linewidth=0.7, alpha=0.92))

pad = (y_hi - y_lo) * 0.08 if y_hi > y_lo else cur_px * 0.05
ax_p.set_ylim(y_lo - pad, y_hi + pad)
ax_p.set_xlim(-0.8, n - 0.2)
ax_p.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda x, _p: f"{int(round(x)):,}"))
ax_v.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda x, _p: f"{x/10000:.0f}만" if x >= 10000 else f"{int(x)}"))

step_x = max(1, n // 6)
ticks = list(range(0, n, step_x))
if ticks[-1] != n - 1:
    ticks.append(n - 1)
ax_v.set_xticks(ticks)
ax_v.set_xticklabels([days[i] for i in ticks], fontsize=7.5, color=DIM)
plt.setp(ax_p.get_xticklabels(), visible=False)
ax_p.legend(loc="upper left", fontsize=7.5, frameon=False, labelcolor=TXT, ncol=3)

# Header & badges
fig.text(0.08, 0.935, title, color=TXT, fontsize=13.5, fontweight="bold", va="center")
if subtitle:
    fig.text(0.08, 0.89, subtitle, color=DIM, fontsize=9.0, va="center")

badge_items = []
if badges.get("mtf"):
    badge_items.append((f"주봉: {badges['mtf']}", "#34D399" if "상승" in badges["mtf"] else "#F59E0B"))
if badges.get("fundamental"):
    badge_items.append((f"재무: {badges['fundamental']}", "#34D399" if "통과" in badges["fundamental"] else "#F43F5E"))
bx = 0.84
for btxt, bcol in reversed(badge_items):
    fig.text(bx, 0.925, btxt, color=TXT, fontsize=8.0, ha="right", va="center",
             bbox=dict(boxstyle="round,pad=0.35", facecolor="#17332F", edgecolor=bcol, linewidth=1.1))
    bx -= 0.165

fig.text(0.08, 0.03, watermark, color="#6B8A82", fontsize=7.8, va="center")

out_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
fig.savefig(out_path, facecolor=BG)
plt.close(fig)
print(json.dumps({"ok": True, "font_used": font_used, "size_bytes": out_path.stat().st_size}))
"""


def _write_fallback_png(output_path: Path, width: int = 320, height: int = 180) -> None:
    """Write a minimal valid solid dark PNG using pure stdlib (no matplotlib)."""
    bg_rgb = bytes((0x0F, 0x1D, 0x1B))
    raw = b"".join(b"\x00" + bg_rgb * width for _ in range(height))

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b"")
    output_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    output_path.write_bytes(png)


def _find_korean_font() -> str:
    for cand in _FONT_CANDIDATES:
        if Path(cand).is_file():
            return cand
    return ""


def _load_recent_bars(symbol: str, cutoff_day: str | None, db_path: Path | None, limit: int = 60) -> tuple[list[dict[str, Any]], str]:
    db = Path(db_path) if db_path is not None else DEFAULT_PIT_DB
    conn = open_readonly(db)
    if conn is None:
        return [], ""
    try:
        eff_day = latest_trading_day(conn, on_or_before=cutoff_day) if cutoff_day else latest_trading_day(conn)
        if not eff_day:
            return [], ""
        rows = conn.execute(
            """SELECT day, open, high, low, close, volume
               FROM daily_ohlcv
               WHERE symbol = ? AND day <= ?
               ORDER BY day DESC LIMIT ?""",
            (symbol, eff_day, int(limit)),
        ).fetchall()
        return [dict(r) for r in reversed(rows)], eff_day
    finally:
        conn.close()


def render_symbol_chart_png(
    symbol: str,
    output_path: Path,
    *,
    cutoff_day: str | None = None,
    pit_db_path: Path | None = None,
    levels: dict[str, Any] | None = None,
    badges: dict[str, str] | None = None,
    quote_override: dict[str, Any] | None = None,
    venv_python: Path | None = None,
) -> dict[str, Any]:
    """Render a 2-panel dark Korean candlestick chart PNG for mobile Telegram viewing."""
    out = Path(output_path)
    meta = resolve_symbol(symbol, db_path=pit_db_path)
    code = meta["symbol"] if meta else str(symbol).strip()
    name = meta["name"] if meta else code

    bars, eff_day = _load_recent_bars(code, cutoff_day, pit_db_path, limit=60)
    if quote_override and bars:
        q_px = quote_override.get("price_krw")
        if q_px and float(q_px) > 0:
            last = dict(bars[-1])
            q_val = float(q_px)
            last["close"] = q_val
            last["high"] = max(float(last.get("high") or q_val), q_val)
            last["low"] = min(float(last.get("low") or q_val), q_val)
            if quote_override.get("volume"):
                last["volume"] = float(quote_override["volume"])
            bars[-1] = last

    if not bars:
        _write_fallback_png(out)
        return {
            "status": "fallback",
            "reason": "no_bars",
            "path": str(out),
            "symbol": code,
            "font_used": "none",
            "bars_count": 0,
            "order_authorized": False,
        }

    last_close = float(bars[-1]["close"])
    prev_close = float(bars[-2]["close"]) if len(bars) >= 2 and float(bars[-2]["close"] or 0) > 0 else last_close
    chg_pct = (last_close / prev_close - 1.0) * 100.0 if prev_close > 0 else 0.0
    if quote_override and quote_override.get("change_pct") is not None:
        try:
            chg_pct = float(quote_override["change_pct"])
        except (ValueError, TypeError):
            pass

    eff_levels = dict(levels) if levels else compute_structural_levels(bars, last_close)
    title = f"{name} ({code}) · {int(round(last_close)):,}원 ({chg_pct:+.2f}%)"
    subtitle = f"최근 {len(bars)}거래일 · 기준일 {eff_day or '최신'} KST"
    watermark = f"Investment OS · 연구용 차트 (주문 권한 없음) · {eff_day or ''} KST"

    py_bin = Path(venv_python) if venv_python is not None else DEFAULT_VENV_PYTHON
    font_path = _find_korean_font()

    if py_bin.is_file():
        payload = {
            "output_path": str(out),
            "symbol": code,
            "title": title,
            "subtitle": subtitle,
            "watermark": watermark,
            "bars": bars,
            "levels": eff_levels,
            "badges": dict(badges or {}),
            "font_path": font_path,
        }
        try:
            proc = subprocess.run(
                [str(py_bin), "-c", _RENDER_SCRIPT],
                input=json.dumps(payload, ensure_ascii=False),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode == 0 and out.is_file() and out.stat().st_size > 0:
                info = json.loads(proc.stdout.strip().splitlines()[-1])
                return {
                    "status": "ok",
                    "path": str(out),
                    "symbol": code,
                    "name": name,
                    "font_used": info.get("font_used", font_path),
                    "size_bytes": info.get("size_bytes", out.stat().st_size),
                    "bars_count": len(bars),
                    "cutoff_day": eff_day,
                    "levels": eff_levels,
                    "order_authorized": False,
                }
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass

    _write_fallback_png(out)
    return {
        "status": "fallback",
        "reason": "matplotlib_unavailable",
        "path": str(out),
        "symbol": code,
        "name": name,
        "font_used": "none",
        "size_bytes": out.stat().st_size,
        "bars_count": len(bars),
        "cutoff_day": eff_day,
        "levels": eff_levels,
        "order_authorized": False,
    }
