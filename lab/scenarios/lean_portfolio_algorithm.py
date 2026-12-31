"""QuantConnect Lean event-driven multi-position G06 portfolio cross-check algorithm.

Installed into the network-isolated pinned `quantconnect/lean` Docker container by
`lab/scenarios/lean_portfolio_crosscheck.py`.
Implements canonical G06 rules:
- Initial equity: 100,000,000 KRW
- Risk per trade: 1R = 1.5% of equity, single-symbol cap = 25%, max open risk = 6R
- Round-trip cost: 0.23% (`slippage=0.0005` each side + `commission=0.00015` + `sell_tax=0.0010`)
- `hybrid_swing` exit: intraday initial stop `max(low_5d, entry*0.93)` + `>=0.5R` close-confirmed
  10-bar low trailing stop, `max_hold=15` trading days
- Daily `-3R` & weekly `-6R` circuit breakers
"""

from AlgorithmImports import *
from NodaTime import DateTimeZoneProviders
from datetime import datetime
import json
import math


class PortfolioClock(PythonData):
    def GetSource(self, config, date, isLiveMode):
        name = date.strftime("%Y%m%d")
        return SubscriptionDataSource(f"/Algorithm/clock/{name}.csv", SubscriptionTransportMedium.LocalFile)

    def Reader(self, config, line, date, isLiveMode):
        when, phase = line.strip().split(",")
        item = PortfolioClock()
        item.Symbol = config.Symbol
        item.Time = datetime.fromisoformat(when)
        item.EndTime = item.Time
        item.Value = 1
        item.Phase = phase
        return item


class FixedCostFill(EquityFillModel):
    def __init__(self, one_way_cost):
        self.one_way_cost = one_way_cost
        self.price = None

    def MarketFill(self, asset, order):
        fill = super().MarketFill(asset, order)
        if fill.Status == OrderStatus.Filled and self.price is not None:
            px = float(self.price)
            fill.FillPrice = px
            fill.OrderFee = OrderFee(CashAmount(round(px * abs(float(order.Quantity)) * self.one_way_cost, 2), "KRW"))
        return fill


class Algorithm(QCAlgorithm):
    def Initialize(self):
        with open("/Algorithm/input.json", encoding="utf-8") as fh:
            self.plan = json.load(fh)
        seoul = DateTimeZoneProviders.Tzdb["Asia/Seoul"]
        self.SetTimeZone(seoul)
        self.SetStartDate(*map(int, self.plan["days"][0].split("-")))
        self.SetEndDate(*map(int, self.plan["days"][-1].split("-")))
        self.SetAccountCurrency("KRW", self.plan["initial_cash"])
        self.Settings.FreePortfolioValuePercentage = 0
        self.clock = self.AddData(PortfolioClock, "IOSPCLOCK", Resolution.Minute, seoul, False, 1).Symbol
        self.one_way = float(self.plan["round_trip_cost"]) / 2.0
        self._equities = {}
        self._fills_by_code = {}
        for code in self.plan["symbols"]:
            sec = self.AddEquity(code, Resolution.Minute, "krx", False, 1)
            sec.SetDataNormalizationMode(DataNormalizationMode.Raw)
            sec.SetFeeModel(ConstantFeeModel(0))
            fm = FixedCostFill(self.one_way)
            self._fills_by_code[code] = fm
            sec.SetFillModel(fm)
            self._equities[code] = sec
        self.open_pos = {}  # code -> dict
        self.equity = []
        self.fills = []
        self.daily_cb_hits = 0
        self.weekly_cb_hits = 0
        self.cur_month = ""
        self.weekly_pnl = 0.0
        self.day_pnl = 0.0
        self.day_to_idx = {d: i for i, d in enumerate(self.plan["days"])}
        self.low_hist = {code: [] for code in self.plan["symbols"]}

    def _trade(self, code, qty, px, reason):
        sec = self._equities[code]
        self._fills_by_code[code].price = px
        ticket = self.MarketOrder(sec.Symbol, int(qty), False, reason)
        return float(ticket.AverageFillPrice)

    def OnOrderEvent(self, event):
        if event.Status == OrderStatus.Filled:
            order = self.Transactions.GetOrderById(event.OrderId)
            self.fills.append({
                "day": self.Time.strftime("%Y-%m-%d"),
                "symbol": event.Symbol.Value,
                "reason": order.Tag,
                "qty": int(event.FillQuantity),
                "price": float(event.FillPrice),
                "fee": float(event.OrderFee.Value.Amount),
            })

    def OnData(self, data):
        if not data.ContainsKey(self.clock):
            return
        phase = data[self.clock].Phase
        day = self.Time.strftime("%Y-%m-%d")
        idx = self.day_to_idx[day]
        bars = self.plan["bars"].get(day, {})

        if phase == "open":
            ym = day[:7]
            if ym != self.cur_month:
                self.cur_month = ym
                self.weekly_pnl = 0.0
            self.day_pnl = 0.0
            # Check gap-down intraday initial stop at open
            for code in list(self.open_pos.keys()):
                bar = bars.get(code)
                if not bar:
                    continue
                pos = self.open_pos[code]
                if bar["open"] <= pos["stop0"]:
                    self._close_pos(code, bar["open"], "gap_stop", day)

            eq = float(self.Portfolio.TotalPortfolioValue)
            r_budget = eq * 0.015
            if self.weekly_pnl <= -6.0 * r_budget:
                self.weekly_cb_hits += 1
                return
            open_r = sum(p["actual_risk"] for p in self.open_pos.values())
            for sig in self.plan["signals"].get(day, []):
                code = sig["symbol"]
                if code in self.open_pos:
                    continue
                bar = bars.get(code)
                if not bar or bar["open"] <= 0:
                    continue
                entry = float(bar["open"])
                stop0 = max(float(sig["low5"]), entry * 0.93)
                stop0 = min(stop0, entry * 0.99)
                risk_ps = entry - stop0
                if risk_ps <= 0:
                    continue
                if open_r + r_budget > 6.0 * r_budget:
                    break
                risk_frac = max(risk_ps / entry, 0.01)
                notional = min(r_budget / risk_frac, eq * 0.25, float(self.Portfolio.Cash) * 0.98)
                qty = int(math.floor(notional / entry))
                if qty <= 0:
                    continue
                fill_px = self._trade(code, qty, entry, "next_open")
                act_risk = qty * risk_ps
                self.open_pos[code] = {
                    "qty": qty,
                    "entry": fill_px,
                    "stop0": stop0,
                    "trail_stop": stop0,
                    "trail_on": False,
                    "risk_ps": risk_ps,
                    "actual_risk": act_risk,
                    "entry_idx": idx,
                }
                open_r += act_risk

        elif phase == "range":
            for code in list(self.open_pos.keys()):
                bar = bars.get(code)
                if not bar:
                    continue
                pos = self.open_pos[code]
                if bar["low"] <= pos["stop0"]:
                    self._close_pos(code, min(bar["open"], pos["stop0"]), "init_stop", day)

        elif phase == "close":
            for code, bar in bars.items():
                if bar and code in self.low_hist:
                    self.low_hist[code].append(float(bar["low"]))
                    if len(self.low_hist[code]) > 10:
                        self.low_hist[code] = self.low_hist[code][-10:]
            for code in list(self.open_pos.keys()):
                bar = bars.get(code)
                if not bar:
                    continue
                pos = self.open_pos[code]
                cl = float(bar["close"])
                if pos["trail_on"] and cl <= pos["trail_stop"]:
                    self._close_pos(code, cl, "trail_stop", day)
                elif idx - pos["entry_idx"] + 1 >= int(self.plan["max_hold"]):
                    self._close_pos(code, cl, "max_hold", day)
                else:
                    if not pos["trail_on"] and (cl - pos["entry"]) >= 0.5 * pos["risk_ps"]:
                        pos["trail_on"] = True
                    if pos["trail_on"] and self.low_hist[code]:
                        pos["trail_stop"] = max(pos["trail_stop"], min(self.low_hist[code]))
            eq = float(self.Portfolio.TotalPortfolioValue)
            if self.day_pnl <= -3.0 * (eq * 0.015):
                self.daily_cb_hits += 1
            self.equity.append([day, eq])

    def _close_pos(self, code, px, reason, day):
        pos = self.open_pos.pop(code)
        fill_px = self._trade(code, -pos["qty"], px, reason)
        pnl = (fill_px - pos["entry"]) * pos["qty"] - (fill_px + pos["entry"]) * pos["qty"] * self.one_way
        self.day_pnl += pnl
        self.weekly_pnl += pnl

    def OnEndOfAlgorithm(self):
        with open("/Results/portfolio_crosscheck.json", "w", encoding="utf-8") as fh:
            json.dump({
                "equity": self.equity,
                "fills": self.fills,
                "daily_cb_hits": self.daily_cb_hits,
                "weekly_cb_hits": self.weekly_cb_hits,
                "open_positions_remaining": len(self.open_pos),
            }, fh, allow_nan=False)
