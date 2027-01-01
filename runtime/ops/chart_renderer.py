"""Free open-source 3-panel dark PNG chart + TradingView Apache-2.0 Lightweight Charts HTML renderer.

Pure-stdlib host: delegates rich Korean rendering (Malgun Gothic + matplotlib) to
`.local/scenario-venv/bin/python` when available; falls back to a minimal valid
stdlib PNG when matplotlib is absent (e.g., stripped CI).

Panels (PNG):
1. Korean candles + 5/20/60/120 SMA + 12-bin PBV + entry/stop/target + ML/flow badges
2. Volume + 20-day average + climax highlight
3. Foreign/Institution 20d cumulative net buy (억 원) when `investor_flow_pit` has >= 5 rows,
   otherwise RSI(14) with 70/30 bands.

Never authorizes orders (`order_authorized: False`).
"""

from __future__ import annotations

import html as _html
import json
from pathlib import Path
import struct
import subprocess
from typing import Any
import zlib

from runtime.analysis.daily_scanner import compute_structural_levels
from runtime.analysis.pit_reader import (
    DEFAULT_PIT_DB,
    latest_trading_day,
    load_investor_flow_as_of,
    load_ml_score_as_of,
    open_readonly,
)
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
import json, sys
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import Rectangle

payload = json.loads(sys.stdin.read())
out_path = Path(payload["output_path"])
bars_full = payload["bars"]
display_n = int(payload.get("display_bars") or len(bars_full))
bars = bars_full[-display_n:] if len(bars_full) > display_n else bars_full
offset = len(bars_full) - len(bars)
flows = payload.get("flows") or []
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
SMA120 = "#FB923C"

fig = plt.figure(figsize=(8.0, 7.2), dpi=150, facecolor=BG)
gs = fig.add_gridspec(3, 1, height_ratios=[56, 18, 26], hspace=0.10, left=0.09, right=0.83, top=0.81, bottom=0.09)
ax_p = fig.add_subplot(gs[0], facecolor=PANEL)
ax_v = fig.add_subplot(gs[1], sharex=ax_p, facecolor=PANEL)
ax_f = fig.add_subplot(gs[2], sharex=ax_p, facecolor=PANEL)

for ax in (ax_p, ax_v, ax_f):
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

# Panel 1: 12-bin PBV profile + candlesticks + SMA 5/20/60/120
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

def sma(arr, win):
    out = [None] * len(arr)
    for i in range(win - 1, len(arr)):
        out[i] = sum(arr[i - win + 1 : i + 1]) / win
    return out

v20 = sma(vols, 20)

for i in xs:
    color = UP if closes[i] >= opens[i] else DOWN
    ax_p.plot([i, i], [lows[i], highs[i]], color=color, linewidth=1.0, zorder=3)
    body_low = min(opens[i], closes[i])
    body_h = max(abs(closes[i] - opens[i]), (p_max - p_min) * 0.004 if p_max > p_min else 1.0)
    ax_p.add_patch(Rectangle((i - 0.30, body_low), 0.60, body_h, facecolor=color, edgecolor=color, linewidth=0.5, zorder=4))
    is_climax = (v20[i] is not None and v20[i] > 0 and vols[i] >= v20[i] * 2.8)
    ax_v.bar(i, vols[i], width=0.62, color=("#FACC15" if is_climax else color), alpha=(0.95 if is_climax else 0.65), zorder=3)

full_closes = [float(b["close"]) for b in bars_full]
for win, col, lbl in ((5, SMA5, "5선"), (20, SMA20, "20선"), (60, SMA60, "60선"), (120, SMA120, "120선")):
    vals_full = sma(full_closes, win)
    vals = vals_full[offset:]
    vx = [i for i, v in enumerate(vals) if v is not None]
    vy = [v for v in vals if v is not None]
    if len(vx) >= 2:
        ax_p.plot(vx, vy, color=col, linewidth=1.2, alpha=0.92, label=lbl, zorder=5)

vx2 = [i for i, v in enumerate(v20) if v is not None]
vy2 = [v for v in v20 if v is not None]
if len(vx2) >= 2:
    ax_v.plot(vx2, vy2, color=SMA20, linestyle="--", linewidth=1.0, alpha=0.85, zorder=4)
ax_v.set_ylabel("거래량", color=DIM, fontsize=8)

# Horizontal levels
level_specs = (
    ("entry_cap_krw", "진입상한", "#38BDF8", "--"),
    ("protect_stop_krw", "구조손절", "#F43F5E", "--"),
    ("target_1_krw", "1차목표", "#34D399", "-."),
)
all_y = [p_min, p_max]
for key, label, col, ls in level_specs:
    val = levels.get(key)
    if val is not None and float(val) > 0:
        fv = float(val)
        all_y.append(fv)
        ax_p.axhline(fv, color=col, linestyle=ls, linewidth=1.15, alpha=0.9, zorder=6)
        ax_p.text(n - 0.25, fv, f" {label} {int(round(fv)):,}", color=col, fontsize=7.5,
                  va="center", ha="left", fontweight="bold", clip_on=False)

y_lo, y_hi = min(all_y), max(all_y)
pad = max((y_hi - y_lo) * 0.08, y_hi * 0.01)
ax_p.set_ylim(y_lo - pad, y_hi + pad)
ax_p.set_xlim(-0.8, n - 0.2)
ax_p.yaxis.set_major_formatter(plt.FuncFormatter(lambda y, _: f"{int(round(y)):,}"))
ax_v.yaxis.set_major_formatter(plt.FuncFormatter(lambda y, _: f"{y/1e6:.1f}M" if y >= 1e6 else f"{int(y):,}"))

# Panel 3: Foreign/Inst 20d cumulative net buy (억 원) OR RSI(14) fallback
flow_map = {str(r["day"]): r for r in flows if isinstance(r, dict) and r.get("day")}
matched_flows = [flow_map.get(str(b["day"])) for b in bars]
flow_count = sum(1 for r in matched_flows if r is not None)
if flow_count >= 5:
    panel3_mode = "investor_flow"
    fcum, icum = [], []
    fs, ins = 0.0, 0.0
    for r in matched_flows:
        if r is not None:
            fs += float(r.get("foreign_net_krw") or 0) / 1e8
            ins += float(r.get("inst_net_krw") or 0) / 1e8
        fcum.append(fs)
        icum.append(ins)
    ax_f.axhline(0, color="#335C52", linewidth=0.8, linestyle="-")
    ax_f.plot(xs, fcum, color=SMA20, linewidth=1.6, label="외국인 누적(억)")
    ax_f.plot(xs, icum, color=SMA5, linewidth=1.6, label="기관 누적(억)")
    ax_f.fill_between(xs, 0, fcum, color=SMA20, alpha=0.10)
    ax_f.set_ylabel("누적수급(억)", color=DIM, fontsize=8)
    ax_f.legend(loc="upper left", frameon=False, fontsize=7.5, labelcolor=TXT, ncol=2)
else:
    panel3_mode = "rsi14"
    period = 14
    rsi_x, rsi_y = [], []
    if len(closes) > period:
        gains = [max(0.0, closes[i] - closes[i - 1]) for i in range(1, len(closes))]
        losses = [max(0.0, closes[i - 1] - closes[i]) for i in range(1, len(closes))]
        avg_g = sum(gains[:period]) / period
        avg_l = sum(losses[:period]) / period
        for i in range(period, len(closes)):
            if i > period:
                avg_g = (avg_g * (period - 1) + gains[i - 1]) / period
                avg_l = (avg_l * (period - 1) + losses[i - 1]) / period
            rs = (avg_g / avg_l) if avg_l > 1e-12 else 100.0
            rsi_val = 100.0 - (100.0 / (1.0 + rs)) if avg_l > 1e-12 else 100.0
            rsi_x.append(i)
            rsi_y.append(rsi_val)
    ax_f.axhline(70, color=UP, linestyle="--", linewidth=0.8, alpha=0.7)
    ax_f.axhline(30, color=DOWN, linestyle="--", linewidth=0.8, alpha=0.7)
    if rsi_x:
        ax_f.plot(rsi_x, rsi_y, color="#A78BFA", linewidth=1.5, label="RSI(14)")
    ax_f.set_ylim(0, 100)
    ax_f.set_ylabel("RSI(14)", color=DIM, fontsize=8)
    ax_f.legend(loc="upper left", frameon=False, fontsize=7.5, labelcolor=TXT)

plt.setp(ax_p.get_xticklabels(), visible=False)
plt.setp(ax_v.get_xticklabels(), visible=False)
tick_step = max(1, n // 6)
tick_pos = list(range(0, n, tick_step))
if (n - 1) not in tick_pos:
    tick_pos.append(n - 1)
ax_f.set_xticks(tick_pos)
ax_f.set_xticklabels([days[i] for i in tick_pos], color=DIM, fontsize=8)

ax_p.legend(loc="upper left", frameon=False, fontsize=7.5, labelcolor=TXT, ncol=4)
fig.text(0.09, 0.960, title, color=TXT, fontsize=13.5, fontweight="bold", va="top")
if subtitle:
    fig.text(0.09, 0.916, subtitle, color=DIM, fontsize=9.2, va="top")

badge_parts = []
if badges.get("mtf"):
    badge_parts.append(f"추세: {badges['mtf']}")
if badges.get("fundamental"):
    badge_parts.append(f"재무: {badges['fundamental']}")
if badges.get("ml"):
    badge_parts.append(str(badges["ml"]))
if badges.get("flow"):
    badge_parts.append(str(badges["flow"]))
if badge_parts:
    fig.text(0.09, 0.872, "  |  ".join(badge_parts), color="#4ECDC4", fontsize=7.9,
             ha="left", va="top", bbox=dict(boxstyle="round,pad=0.32", facecolor="#132623", edgecolor="#2E6F5E", lw=0.9))

fig.text(0.09, 0.022, f"{watermark} · 패널3: {'외국인·기관 누적순매수' if panel3_mode == 'investor_flow' else 'RSI(14)'}", color="#5D7D75", fontsize=8)
out_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
fig.savefig(str(out_path), dpi=150, facecolor=BG)
plt.close(fig)
print(json.dumps({"status": "ok", "font_used": font_used, "panel3_mode": panel3_mode, "bytes": out_path.stat().st_size}))
"""


def _find_korean_font() -> str:
    for cand in _FONT_CANDIDATES:
        if Path(cand).is_file():
            return cand
    return ""


def _write_fallback_png(output_path: Path, width: int = 120, height: int = 80) -> None:
    """Write a minimal valid solid dark PNG using pure Python stdlib (no third-party libs)."""
    bg_rgb = (0x0F, 0x1D, 0x1B)
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        line_rgb = (0x4E, 0xCD, 0xC4) if y in (height // 3, (2 * height) // 3) else bg_rgb
        raw.extend(line_rgb * width)

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw))) + _chunk(b"IEND", b"")
    output_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    output_path.write_bytes(png)


def _load_symbol_chart_bundle(
    symbol: str,
    *,
    cutoff_day: str | None = None,
    pit_db_path: Path | None = None,
    bars_limit: int = 60,
    levels: dict[str, Any] | None = None,
    quote_override: dict[str, Any] | None = None,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]], dict[str, Any] | None, dict[str, Any], str]:
    db = Path(pit_db_path) if pit_db_path is not None else DEFAULT_PIT_DB
    resolved = resolve_symbol(symbol, db_path=db)
    sym = resolved["symbol"] if resolved else str(symbol).strip()
    name = resolved["name"] if resolved else sym

    bars: list[dict[str, Any]] = []
    flows: list[dict[str, Any]] = []
    ml_row: dict[str, Any] | None = None
    eff_day = cutoff_day or ""
    conn = open_readonly(db)
    if conn is not None:
        try:
            eff_day = latest_trading_day(conn, on_or_before=cutoff_day) if cutoff_day else (latest_trading_day(conn) or "")
            if eff_day:
                rows = conn.execute(
                    """SELECT day, open, high, low, close, volume
                       FROM daily_ohlcv
                       WHERE symbol = ? AND day <= ? AND state = 'traded' AND close IS NOT NULL AND close > 0
                       ORDER BY day DESC
                       LIMIT ?""",
                    (sym, eff_day, max(180, int(bars_limit) + 120)),
                ).fetchall()
                bars = [dict(r) for r in reversed(rows)]
                flows = load_investor_flow_as_of(conn, sym, eff_day, lookback=max(20, int(bars_limit)))
                ml_row = load_ml_score_as_of(conn, sym, eff_day)
        finally:
            conn.close()

    if isinstance(quote_override, dict) and quote_override.get("price_krw") and bars:
        q_px = float(quote_override["price_krw"])
        last_b = dict(bars[-1])
        last_b["close"] = q_px
        last_b["high"] = max(float(last_b["high"]), q_px)
        last_b["low"] = min(float(last_b["low"]), q_px)
        bars[-1] = last_b

    eff_levels = levels if isinstance(levels, dict) and levels else compute_structural_levels(bars)
    return name, bars, flows, ml_row, eff_levels, eff_day


def render_symbol_chart_png(
    symbol: str,
    output_path: Path,
    *,
    cutoff_day: str | None = None,
    pit_db_path: Path | None = None,
    bars_limit: int = 60,
    levels: dict[str, Any] | None = None,
    badges: dict[str, str] | None = None,
    quote_override: dict[str, Any] | None = None,
    venv_python: Path | None = None,
) -> dict[str, Any]:
    """Render a 3-panel dark Korean candlestick + PBV + (investor flow | RSI) PNG."""
    out = Path(output_path).resolve()
    name, bars, flows, ml_row, eff_levels, eff_day = _load_symbol_chart_bundle(
        symbol, cutoff_day=cutoff_day, pit_db_path=pit_db_path,
        bars_limit=bars_limit, levels=levels, quote_override=quote_override,
    )
    resolved_sym = resolve_symbol(symbol, db_path=pit_db_path)
    sym = resolved_sym["symbol"] if resolved_sym else str(symbol).strip()
    if len(bars) < 5:
        _write_fallback_png(out)
        return {"status": "fallback_insufficient_bars", "path": str(out), "symbol": sym, "order_authorized": False}

    eff_badges = dict(badges or {})
    if ml_row and not eff_badges.get("ml"):
        pct = float(ml_row["percentile"])
        if ml_row.get("overheated_warn") or pct <= 25.0:
            eff_badges["ml"] = f"ML하위{max(1, int(round(pct)))}% 폭락주의"
        else:
            eff_badges["ml"] = f"ML상위{max(1, int(round(100.0 - pct)))}%"
    if flows and not eff_badges.get("flow"):
        f5 = sum(int(r.get("foreign_net_krw") or 0) for r in flows[-5:]) / 1e8
        i5 = sum(int(r.get("inst_net_krw") or 0) for r in flows[-5:]) / 1e8
        eff_badges["flow"] = f"외인{f5:+.0f}억/기관{i5:+.0f}억"

    disp_bars = bars[-int(bars_limit):] if len(bars) > int(bars_limit) else bars
    last_close = float(disp_bars[-1]["close"])
    prev_close = float(disp_bars[-2]["close"]) if len(disp_bars) >= 2 and float(disp_bars[-2]["close"]) > 0 else last_close
    chg_pct = ((last_close / prev_close) - 1.0) * 100.0 if prev_close > 0 else 0.0
    title = f"{name} ({sym})  {int(round(last_close)):,}원 ({chg_pct:+.2f}%)"
    subtitle = f"기준일 {eff_day} · 최근 {len(disp_bars)}거래일 캔들 · 12구간 매물대(PBV) · 5/20/60/120선"

    py_bin = Path(venv_python) if venv_python is not None else DEFAULT_VENV_PYTHON
    if not py_bin.is_file():
        _write_fallback_png(out)
        return {"status": "fallback_no_venv", "path": str(out), "symbol": sym, "order_authorized": False}

    payload = {
        "output_path": str(out),
        "symbol": sym,
        "title": title,
        "subtitle": subtitle,
        "bars": bars,
        "display_bars": int(bars_limit),
        "flows": flows,
        "levels": eff_levels,
        "badges": eff_badges,
        "font_path": _find_korean_font(),
    }
    try:
        proc = subprocess.run(
            [str(py_bin), "-c", _RENDER_SCRIPT],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        if proc.returncode == 0 and out.is_file() and out.stat().st_size > 1000:
            meta = json.loads(proc.stdout.strip().splitlines()[-1])
            return {
                "status": "ok",
                "path": str(out),
                "symbol": sym,
                "name": name,
                "cutoff_day": eff_day,
                "font_used": meta.get("font_used", ""),
                "panel3_mode": meta.get("panel3_mode", "rsi14"),
                "bytes": meta.get("bytes", out.stat().st_size),
                "order_authorized": False,
            }
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass

    _write_fallback_png(out)
    return {"status": "fallback_render_error", "path": str(out), "symbol": sym, "order_authorized": False}


def render_interactive_chart_html(
    symbol: str,
    output_path: Path,
    *,
    cutoff_day: str | None = None,
    pit_db_path: Path | None = None,
    bars_limit: int = 120,
    levels: dict[str, Any] | None = None,
    quote_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate free interactive dark HTML chart using TradingView Apache-2.0 Lightweight Charts."""
    out = Path(output_path).resolve()
    name, bars, flows, ml_row, eff_levels, eff_day = _load_symbol_chart_bundle(
        symbol, cutoff_day=cutoff_day, pit_db_path=pit_db_path,
        bars_limit=bars_limit, levels=levels, quote_override=quote_override,
    )
    resolved = resolve_symbol(symbol, db_path=pit_db_path)
    sym = resolved["symbol"] if resolved else str(symbol).strip()
    if not bars:
        return {"status": "no_bars", "symbol": sym, "order_authorized": False}

    candles = [
        {"time": str(b["day"]), "open": float(b["open"]), "high": float(b["high"]), "low": float(b["low"]), "close": float(b["close"])}
        for b in bars
    ]
    vols = [
        {
            "time": str(b["day"]),
            "value": float(b.get("volume") or 0),
            "color": "rgba(244,63,94,0.5)" if float(b["close"]) >= float(b["open"]) else "rgba(56,189,248,0.5)",
        }
        for b in bars
    ]

    def _sma_series(win: int) -> list[dict[str, Any]]:
        out_s: list[dict[str, Any]] = []
        closes = [float(b["close"]) for b in bars]
        for i in range(win - 1, len(bars)):
            out_s.append({"time": str(bars[i]["day"]), "value": round(sum(closes[i - win + 1 : i + 1]) / win, 2)})
        return out_s

    ml_txt = ""
    if ml_row:
        pct = float(ml_row["percentile"])
        ml_txt = f" · ML {'하위' if pct <= 20 else '상위'} {int(round(pct if pct <= 20 else 100 - pct))}%"

    html_doc = f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>{_html.escape(name)}({sym}) · Investment OS 차트</title>
<style>
  body {{ margin:0; background:#0F1D1B; color:#E6F4EF; font-family:-apple-system,BlinkMacSystemFont,'Malgun Gothic',sans-serif; }}
  header {{ padding:12px 16px; border-bottom:1px solid #1F3A35; display:flex; justify-content:space-between; flex-wrap:wrap; gap:8px; }}
  .badge {{ font-size:12px; color:#4ECDC4; background:#132623; border:1px solid #2E6F5E; padding:4px 10px; border-radius:8px; }}
  #chart {{ width:100%; height:72vh; min-height:420px; }}
  footer {{ padding:8px 16px; font-size:12px; color:#8FAEA5; border-top:1px solid #1F3A35; }}
</style>
<script src="https://unpkg.com/lightweight-charts@4.2.0/dist/lightweight-charts.standalone.production.js"></script>
</head>
<body>
<header>
  <div><strong>{_html.escape(name)} ({sym})</strong> · 기준일 {_html.escape(eff_day)}{_html.escape(ml_txt)}</div>
  <div class="badge">TradingView Lightweight Charts (Apache-2.0 · 무료) · order_authorized: false</div>
</header>
<div id="chart"></div>
<footer>수급 표본 {len(flows)}일 · 진입상한 {eff_levels.get('entry_cap_krw', '-')} · 구조손절 {eff_levels.get('protect_stop_krw', '-')} · 1차목표 {eff_levels.get('target_1_krw', '-')}</footer>
<script>
const candles = {json.dumps(candles)};
const vols = {json.dumps(vols)};
const sma20 = {json.dumps(_sma_series(20))};
const sma60 = {json.dumps(_sma_series(60))};
const levels = {json.dumps(eff_levels)};
const el = document.getElementById('chart');
if (window.LightweightCharts) {{
  const chart = LightweightCharts.createChart(el, {{
    layout: {{ background: {{ color: '#0F1D1B' }}, textColor: '#E6F4EF' }},
    grid: {{ vertLines: {{ color: '#1F3A35' }}, horzLines: {{ color: '#1F3A35' }} }},
    crosshair: {{ mode: LightweightCharts.CrosshairMode.Normal }},
    rightPriceScale: {{ borderColor: '#2E6F5E' }},
    timeScale: {{ borderColor: '#2E6F5E' }},
  }});
  const cs = chart.addCandlestickSeries({{
    upColor: '#F43F5E', downColor: '#38BDF8', borderVisible: false,
    wickUpColor: '#F43F5E', wickDownColor: '#38BDF8',
  }});
  cs.setData(candles);
  const vs = chart.addHistogramSeries({{ priceFormat: {{ type: 'volume' }}, priceScaleId: '' }});
  vs.priceScale().applyOptions({{ scaleMargins: {{ top: 0.80, bottom: 0 }} }});
  vs.setData(vols);
  const l20 = chart.addLineSeries({{ color: '#4ECDC4', lineWidth: 1.5 }});
  l20.setData(sma20);
  const l60 = chart.addLineSeries({{ color: '#A78BFA', lineWidth: 1.5 }});
  l60.setData(sma60);
  [['entry_cap_krw','진입상한','#38BDF8'],['protect_stop_krw','구조손절','#F43F5E'],['target_1_krw','1차목표','#34D399']].forEach(([k,t,c]) => {{
    if (levels[k] > 0) cs.createPriceLine({{ price: levels[k], color: c, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: t }});
  }});
  chart.timeScale().fitContent();
  window.addEventListener('resize', () => chart.applyOptions({{ width: el.clientWidth, height: el.clientHeight }}));
}} else {{
  el.innerHTML = '<div style="padding:24px;color:#8FAEA5">오프라인 환경입니다. 텔레그램 3패널 PNG 차트를 확인하세요. (봉 ' + candles.length + '개)</div>';
}}
</script>
</body>
</html>
"""
    out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    out.write_text(html_doc, encoding="utf-8")
    return {
        "status": "ok",
        "path": str(out),
        "symbol": sym,
        "name": name,
        "bars": len(bars),
        "flows": len(flows),
        "order_authorized": False,
    }
