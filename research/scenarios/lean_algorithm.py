"""Installed into the network-isolated Lean project by ops/scenario_lean.py."""

from AlgorithmImports import *
from NodaTime import DateTimeZoneProviders
from datetime import datetime
import json
import math
import sys

sys.path.insert(0, "/Algorithm")
from fills import protection


class ScenarioClock(PythonData):
    def GetSource(self, config, date, isLiveMode):
        name = date.strftime("%Y%m%d")
        return SubscriptionDataSource(f"/Algorithm/clock/{name}.csv", SubscriptionTransportMedium.LocalFile)

    def Reader(self, config, line, date, isLiveMode):
        when, phase = line.strip().split(",")
        item = ScenarioClock()
        item.Symbol = config.Symbol
        item.Time = datetime.fromisoformat(when)
        item.EndTime = item.Time
        item.Value = 1
        item.Phase = phase
        return item


class ScenarioFill(EquityFillModel):
    def __init__(self, costs):
        self.costs = costs
        self.price = None

    def MarketFill(self, asset, order):
        fill = super().MarketFill(asset, order)
        if fill.Status == OrderStatus.Filled:
            buy = order.Quantity > 0
            price = round(self.price * (1 + self.costs["slippage"] * (1 if buy else -1)), 6)
            rate = self.costs["commission"] + (0 if buy else self.costs["sell_tax"])
            fill.FillPrice = price
            fill.OrderFee = OrderFee(CashAmount(round(price * abs(float(order.Quantity)) * rate, 6), "KRW"))
        return fill


class Algorithm(QCAlgorithm):
    def Initialize(self):
        with open("/Algorithm/input.json", encoding="utf-8") as handle:
            self.plan = json.load(handle)
        seoul = DateTimeZoneProviders.Tzdb["Asia/Seoul"]
        self.SetTimeZone(seoul)
        self.SetStartDate(*map(int, self.plan["days"][0].split("-")))
        self.SetEndDate(*map(int, self.plan["days"][-1].split("-")))
        self.SetAccountCurrency("KRW", self.plan["initial_cash"])
        self.Settings.FreePortfolioValuePercentage = 0
        self.clock = self.AddData(ScenarioClock, "IOSCLOCK", Resolution.Minute, seoul, False, 1).Symbol
        self._equities = {}
        self._fills_by_code = {}
        for code in self.plan["symbols"]:
            security = self.AddEquity(code, Resolution.Minute, "krx", False, 1)
            security.SetDataNormalizationMode(DataNormalizationMode.Raw)
            security.SetFeeModel(ConstantFeeModel(0))
            self._fills_by_code[code] = ScenarioFill(self.plan["costs"])
            security.SetFillModel(self._fills_by_code[code])
            self._equities[code] = security
        self.position = None
        self.equity = []
        self.fills = []
        self.exceptions = []
        self.daily_phases = []

    def _trade(self, code, quantity, price, reason):
        security = self._equities[code]
        # Lean's Python wrapper obscures the original model instance.
        self._fills_by_code[code].price = price
        ticket = self.MarketOrder(security.Symbol, quantity, False, reason)
        if ticket.Status != OrderStatus.Filled:
            raise RuntimeError(f"unexpected Lean order status: {ticket.Status} ({reason}, {code})")
        return float(ticket.AverageFillPrice)

    def OnOrderEvent(self, event):
        if event.Status == OrderStatus.Filled:
            order = self.Transactions.GetOrderById(event.OrderId)
            self.fills.append({"day": self.Time.strftime("%Y-%m-%d"), "symbol": event.Symbol.Value,
                               "reason": order.Tag, "quantity": int(event.FillQuantity),
                               "price": float(event.FillPrice), "fee": float(event.OrderFee.Value.Amount)})

    def OnData(self, data):
        if not data.ContainsKey(self.clock):
            return
        clock = data[self.clock]
        day = self.Time.strftime("%Y-%m-%d")
        phase = clock.Phase
        self.daily_phases.append([day, phase])
        rows = self.plan["bars"][day]
        if phase == "open":
            self._open(data, day, rows)
        elif phase == "range":
            self._protect(data, day, rows, opening=False)
        elif phase == "close":
            self._close(data, day, rows)

    def _bar(self, data, rows, code, field):
        row = rows.get(code)
        if row is None or row["state"] != "traded":
            return None
        security = self._equities[code]
        if not data.Bars.ContainsKey(security.Symbol):
            raise RuntimeError(f"Lean trade bar absent: {code}, {self.Time}")
        actual = data.Bars[security.Symbol]
        if field == "range" and any(abs(float(getattr(actual, name.title())) - row["bar"][name]) > .0001
                                    for name in ("open", "high", "low", "close")):
            raise RuntimeError(f"Lean OHLC differs from frozen KRX bar: {code}, {self.Time}")
        if field != "range" and abs(float(actual.Close) - row["bar"][field]) > .0001:
            raise RuntimeError(f"Lean phase price differs from frozen KRX bar: {code}, {self.Time}")
        return row["bar"]

    def _open(self, data, day, rows):
        occupied = self.position is not None
        self._protect(data, day, rows, opening=True)
        code = self.plan["signals"].get(day)
        if occupied or code is None:
            return
        bar = self._bar(data, rows, code, "open")
        if bar is None:
            state = rows.get(code, {}).get("state", "not_listed")
            self.exceptions.append([day, code, state, "entry_skipped"])
            if state == "missing":
                raise RuntimeError(f"{day} {code}: missing entry OHLC")
            return
        costs = self.plan["costs"]
        price = bar["open"] * (1 + costs["slippage"])
        budget = min(float(self.Portfolio.Cash), float(self.Portfolio.TotalPortfolioValue) * self.plan["max_weight"])
        qty = math.floor(budget / (price * (1 + costs["commission"])))
        if qty:
            fill = self._trade(code, qty, bar["open"], "next_open")
            self.position = (code, qty, fill, self.plan["days"].index(day))

    def _protect(self, data, day, rows, *, opening):
        if self.position is None:
            return
        code, qty, entry, _ = self.position
        bar = self._bar(data, rows, code, "open" if opening else "range")
        if bar is None:
            return
        exit_signal = protection(bar, entry, self.plan["exit"], opening=opening)
        if exit_signal:
            self._trade(code, -qty, *exit_signal)
            self.position = None

    def _close(self, data, day, rows):
        if self.position:
            code, qty, _, start = self.position
            bar = self._bar(data, rows, code, "close")
            if bar is None:
                state = rows.get(code, {}).get("state", "not_listed")
                self.exceptions.append([day, code, state, "position_unpriced"])
                if state in {"missing", "not_listed"}:
                    raise RuntimeError(f"{day} {code}: held instrument has no validated execution bar")
            elif self.plan["days"].index(day) - start + 1 >= self.plan["exit"]["max_sessions"]:
                self._trade(code, -qty, bar["close"], "time_exit")
                self.position = None
        self.equity.append([day, float(self.Portfolio.TotalPortfolioValue)])

    def OnEndOfAlgorithm(self):
        with open("/Results/scenario.json", "w", encoding="utf-8") as handle:
            json.dump({"phases": self.daily_phases, "equity": self.equity, "fills": self.fills,
                       "exceptions": self.exceptions, "open_position": self.position}, handle, allow_nan=False)
