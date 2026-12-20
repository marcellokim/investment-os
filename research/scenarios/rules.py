"""Validated declarative scenarios and point-in-time feature evaluation."""

from datetime import time
from operator import eq, ge, gt, le, lt
from pathlib import Path
import re
from statistics import mean

from .data import FIELDS, MARKETS, SYMBOL, available, cutoff, numeric, session

NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
OPERATIONS = {"price", "sma", "return", "relative_strength", "volume", "average_volume",
              "foreign_net", "institution_net"}
RELATIONS = {"gt": gt, "ge": ge, "lt": lt, "le": le, "eq": eq}
RANK_CRITERIA = ["rank_ic_improves", "net_return_improves", "mdd_not_worse"]


def yaml_file(path):
    with Path(path).open("rb") as handle:
        payload = handle.read(65537)
    return yaml_payload(payload), payload


def yaml_payload(payload):
    if len(payload) > 65536:
        raise ValueError("YAML exceeds size limit")
    import yaml

    class ScenarioLoader(yaml.SafeLoader):
        def compose_node(self, parent, index):
            if self.check_event(yaml.AliasEvent):
                raise ValueError("YAML aliases are unsupported")
            return super().compose_node(parent, index)

        def construct_mapping(self, node, deep=False):
            keys = [self.construct_object(key, deep=deep) for key, _ in node.value]
            if len(keys) != len(set(keys)):
                raise ValueError("duplicate YAML key")
            return super().construct_mapping(node, deep=deep)

    return yaml.load(payload, Loader=ScenarioLoader)


def keys(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() <= set(required) | set(optional):
        raise ValueError(f"expected fields: {', '.join(sorted(required))}; optional: {', '.join(sorted(optional))}")


def integer(value, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"expected integer in [{lower}, {upper}]")
    return value


def fraction(value, *, zero=False, one=False):
    if not numeric(value) or not (0 <= value <= 1 if one else 0 <= value < 1) or (value == 0 and not zero):
        raise ValueError("invalid fraction")
    return value


def text(value):
    return isinstance(value, str) and bool(value.strip())


def _validate_feature(feature):
    keys(feature, {"op"}, {"period", "field"})
    op = feature["op"]
    if op not in OPERATIONS:
        raise ValueError(f"unsupported feature operation: {op}")
    if op in {"sma", "return", "relative_strength", "average_volume"}:
        integer(feature.get("period"), 1, 252)
    elif "period" in feature:
        raise ValueError(f"{op}: period is unsupported")
    if "field" in feature and (op not in {"price", "sma"} or feature["field"] not in FIELDS):
        raise ValueError(f"{op}: invalid price field")


def scenario(value):
    keys(value, {"schema", "id", "version", "kind", "hypothesis", "universe", "decision", "required_inputs",
                 "invalidation", "expires", "features", "signal", "entry", "exit", "risk"}, {"model"})
    if (type(value["schema"]) is not int or value["schema"] != 1 or not NAME.fullmatch(value["id"])
            or value["kind"] not in {"rule", "qlib"}):
        raise ValueError("unsupported scenario schema or identity")
    integer(value["version"], 1, 1000000)
    if not text(value["hypothesis"]) or not text(value["invalidation"]):
        raise ValueError("hypothesis and invalidation are required")
    session(value["expires"])
    universe = value["universe"]
    keys(universe, {"markets", "symbols"})
    if (not isinstance(universe["markets"], list) or not universe["markets"]
            or len(set(universe["markets"])) != len(universe["markets"]) or set(universe["markets"]) - MARKETS
            or not isinstance(universe["symbols"], list) or len(set(universe["symbols"])) != len(universe["symbols"])
            or not all(SYMBOL.fullmatch(code) for code in universe["symbols"])):
        raise ValueError("invalid universe")
    decision = value["decision"]
    keys(decision, {"session", "time"})
    clock = time.fromisoformat(decision["time"])
    if clock.tzinfo or clock.isoformat(timespec="minutes") != decision["time"] or clock.second or clock.microsecond:
        raise ValueError("decision time requires HH:MM KST")
    if not ((decision["session"] == "signal" and clock >= time(15, 30))
            or (decision["session"] == "entry" and clock < time(9))):
        raise ValueError("decision must be after signal close or before the following open")
    if (not isinstance(value["required_inputs"], list) or
            set(value["required_inputs"]) - {"krx", "fdr", "pykrx"}):
        raise ValueError("unknown required data source")
    if not isinstance(value["features"], dict) or not value["features"] or len(value["features"]) > 32:
        raise ValueError("expected 1–32 named features")
    for name, feature in value["features"].items():
        if not NAME.fullmatch(name) or name == "score":
            raise ValueError("invalid feature name")
        _validate_feature(feature)
    _validate_signal(value["signal"], value["features"].keys() | ({"score"} if value["kind"] == "qlib" else set()))
    keys(value["entry"], {"at"})
    if value["entry"]["at"] != "next_open":
        raise ValueError("daily acceptance supports next_open")
    keys(value["exit"], {"max_sessions", "stop_loss", "take_profit"})
    integer(value["exit"]["max_sessions"], 1, 252)
    for name in ("stop_loss", "take_profit"):
        if value["exit"][name] is not None:
            fraction(value["exit"][name])
    keys(value["risk"], {"max_weight"})
    fraction(value["risk"]["max_weight"], one=True)
    if value["kind"] == "qlib":
        model = value.get("model")
        if not isinstance(model, dict):
            raise ValueError("qlib scenario requires model object")
        estimator = model.get("estimator", "ridge")
        if estimator not in {"ridge", "lgbm_ranker"}:
            raise ValueError(f"unsupported qlib estimator: {estimator}")
        if estimator == "ridge":
            keys(model, {"train", "valid", "label_sessions", "ridge_alpha"}, {"estimator"})
            if not numeric(model["ridge_alpha"]) or model["ridge_alpha"] <= 0:
                raise ValueError("ridge_alpha must be positive")
        else:
            keys(
                model,
                {"train", "valid", "label_sessions", "estimator"},
                {"n_estimators", "num_leaves", "learning_rate", "min_child_samples", "random_state"},
            )
            if "n_estimators" in model:
                integer(model["n_estimators"], 5, 500)
            if "num_leaves" in model:
                integer(model["num_leaves"], 2, 63)
            if "learning_rate" in model and (not numeric(model["learning_rate"]) or not 0 < model["learning_rate"] <= 1):
                raise ValueError("learning_rate must lie in (0, 1]")
            if "min_child_samples" in model:
                integer(model["min_child_samples"], 1, 100)
            if "random_state" in model:
                integer(model["random_state"], 0, 2**31 - 1)
        for period in ("train", "valid"):
            if not isinstance(model[period], list) or len(model[period]) != 2:
                raise ValueError(f"{period} requires two dates")
            start, end = map(session, model[period])
            if start > end:
                raise ValueError(f"invalid {period} range")
        integer(model["label_sessions"], 1, 252)
    elif "model" in value:
        raise ValueError("model requires kind qlib")
    return value


def _validate_signal(signal, names):
    keys(signal, {"match", "conditions", "rank", "direction"})
    if (signal["match"] not in {"all", "any"} or not isinstance(signal["conditions"], list)
            or signal["rank"] not in names or signal["direction"] not in {"ascending", "descending"}):
        raise ValueError("invalid signal")
    for condition in signal["conditions"]:
        keys(condition, {"left", "op", "right"})
        right = condition["right"]
        if (condition["left"] not in names or condition["op"] not in RELATIONS
                or not (numeric(right) or isinstance(right, str) and right in names)):
            raise ValueError("invalid comparison")


def batch(value):
    keys(value, {"schema", "from", "through", "benchmark", "mode", "initial_cash", "costs", "fill", "evaluation"})
    if type(value["schema"]) is not int or value["schema"] != 1 or session(value["from"]) >= session(value["through"]):
        raise ValueError("invalid batch schema or dates")
    if value["benchmark"] not in MARKETS or value["mode"] not in {"strict", "retrospective"}:
        raise ValueError("invalid benchmark or information mode")
    integer(value["initial_cash"], 1, 10**12)
    keys(value["costs"], {"commission", "sell_tax", "slippage"})
    for cost in value["costs"].values():
        fraction(cost, zero=True)
    if value["fill"] != {"gap": "open", "same_bar": "stop_first"}:
        raise ValueError("expected open gap fills and stop-first collision policy")
    keys(value["evaluation"], {"baseline", "criteria", "min_rank_ic_dates"})
    evaluation = value["evaluation"]
    if not NAME.fullmatch(evaluation["baseline"]) or evaluation["criteria"] != RANK_CRITERIA:
        raise ValueError("freeze the baseline and evaluation criteria before running")
    integer(evaluation["min_rank_ic_dates"], 1, 252)
    return value


class MissingInput(ValueError):
    pass


class Ineligible(ValueError):
    pass


class FeatureView:
    def __init__(self, snapshots, config, *, values=None):
        self.snapshots = snapshots
        self.days = list(snapshots)
        self.config = config
        self.values = values
        self.index = "index:" + config["benchmark"]

    def _data(self, i, source, code, at):
        day = self.days[i]
        item = self.snapshots[day][source]
        if not available(item, at, self.config["mode"]):
            raise MissingInput(f"{day} {source}: unavailable at {at.isoformat()}")
        if code not in item["rows"]:
            raise MissingInput(f"{day} {code}: missing {source}")
        return item["rows"][code]

    def _listed(self, i, at):
        day = self.days[i]
        item = self.snapshots[day]["krx"]
        if not available(item, at, self.config["mode"]):
            raise MissingInput(f"{day} krx: unavailable at {at.isoformat()}")
        return item["rows"]

    def candidates(self, strategy, i, at):
        scope = strategy["universe"]
        return [code for code, row in self._listed(i, at).items()
                if row["market"] in scope["markets"] and (not scope["symbols"] or row["symbol"] in scope["symbols"])]

    def _field(self, i, source, code, key, at):
        if i < 0:
            raise MissingInput("insufficient dated warmup history")
        if not code.startswith("index:"):
            row = self._listed(i, at).get(code)
            if row is None or row["state"] in {"halted", "no_trade"}:
                raise Ineligible(f"{self.days[i]} {code}: {row['state'] if row else 'not listed'}")
            if row["state"] == "missing":
                raise MissingInput(f"{self.days[i]} {code}: missing KRX observation")
        row = self._data(i, source, code, at)
        if self.values is not None:
            return self.values[(self.days[i], code)][key]
        return row[key]

    def at(self, strategy, i):
        day = self.days[i + (strategy["decision"]["session"] == "entry")]
        return cutoff(day, strategy["decision"]["time"])

    def feature_row(self, strategy, i, code, at):
        if self.snapshots[self.days[i]]["krx"]["rows"][code]["state"] == "missing":
            raise MissingInput(f"{self.days[i]} {code}: missing KRX observation")
        row = self.snapshots[self.days[i]]["krx"]["rows"][code]
        if row["state"] != "traded":
            raise Ineligible(f"{self.days[i]} {code}: {row['state']}")
        for source in sorted(set(strategy["required_inputs"]) - {"krx"}):
            self._data(i, source, code, at)
        return {name: self.feature(feature, i, code, at) for name, feature in strategy["features"].items()}

    def feature(self, spec, i, code, at):
        kind = spec["op"]
        period = spec.get("period", 1)
        field = spec.get("field", "close")
        if kind in {"foreign_net", "institution_net"}:
            return self._field(i, "pykrx", code, kind, at)
        if kind in {"volume", "average_volume"}:
            return mean(self._field(j, "fdr", code, "volume", at) for j in range(i - period + 1, i + 1))
        if kind in {"price", "sma"}:
            return mean(self._field(j, "fdr", code, field, at) for j in range(i - period + 1, i + 1))
        own = self._field(i, "fdr", code, "close", at) / self._field(i - period, "fdr", code, "close", at) - 1
        if kind == "relative_strength":
            market = self._field(i, "fdr", self.index, "close", at) / self._field(i - period, "fdr", self.index, "close", at) - 1
            return own - market
        return own

    def label(self, i, end, code, at=None):
        dates = self.days
        rows = [self.snapshots[dates[j]]["fdr"] for j in (i, end)]
        if at is not None and any(not available(row, at, self.config["mode"]) for row in rows):
            return None
        if any(code not in row["rows"] for row in rows):
            return None
        return rows[1]["rows"][code]["close"] / rows[0]["rows"][code]["close"] - 1


def signal_scores(strategy, features):
    signal = strategy["signal"]
    tests = [RELATIONS[c["op"]](features[c["left"]], features[c["right"]] if isinstance(c["right"], str) else c["right"])
             for c in signal["conditions"]]
    passes = not tests or (all(tests) if signal["match"] == "all" else any(tests))
    score = features[signal["rank"]] * (1 if signal["direction"] == "descending" else -1)
    return passes, score
