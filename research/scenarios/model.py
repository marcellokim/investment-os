"""Qlib daily binary data and purged linear ranking model."""

from importlib.metadata import version
import math
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from .data import FIELDS, digest
from .rules import Ineligible, MissingInput

FEATURES = (*FIELDS, "volume", "foreign_net", "institution_net")


def _instrument(code):
    if code.startswith("index:"):
        return "IDX_" + code.removeprefix("index:")
    return "KR_" + code


def _table(snapshots):
    result = {}
    covered = {code for snap in snapshots.values() for source in ("fdr", "pykrx") for code in snap[source]["rows"]}
    for day, snap in snapshots.items():
        dated = (snap["krx"]["rows"].keys() | snap["fdr"]["rows"].keys()) & covered
        for code in dated:
            fields = snap["fdr"]["rows"].get(code, {}) | snap["pykrx"]["rows"].get(code, {})
            result.setdefault(code, {})[day] = fields
    return result


def _dump(path, days, table):
    (path / "calendars").mkdir()
    (path / "instruments").mkdir()
    (path / "calendars/day.txt").write_text("\n".join(days) + "\n")
    listings = []
    for code, observations in sorted(table.items()):
        name = _instrument(code)
        indices = [i for i, day in enumerate(days) if day in observations]
        first, last = indices[0], indices[-1]
        range_start = first
        for left, right in zip(indices, indices[1:]):
            if right != left + 1:
                listings.append(f"{name}\t{days[range_start]}\t{days[left]}\n")
                range_start = right
        listings.append(f"{name}\t{days[range_start]}\t{days[last]}\n")
        directory = path / "features" / name.lower()
        directory.mkdir(parents=True)
        for feature in FEATURES:
            payload = [float(first)] + [observations.get(day, {}).get(feature, math.nan) for day in days[first:last + 1]]
            (directory / f"{feature}.day.bin").write_bytes(struct.pack(f"<{len(payload)}f", *payload))
    (path / "instruments/all.txt").write_text("".join(listings))


def materialize(root, dataset, snapshots):
    import qlib
    from qlib.data import D

    days, table = list(snapshots), _table(snapshots)
    identity = digest({"dataset": dataset, "format": 2, "qlib": version("pyqlib")})
    target = root / "qlib" / identity
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not target.exists():
        with TemporaryDirectory(dir=target.parent) as pending:
            path = Path(pending) / "data"
            path.mkdir()
            _dump(path, days, table)
            path.rename(target)
    qlib.init(provider_uri=str(target), region="cn", expression_cache=None, dataset_cache=None, kernels=1)
    code_by_name = {_instrument(code): code for code in table}
    names = [f"${field}" for field in FEATURES]
    actual = D.features(list(code_by_name), names, start_time=days[0], end_time=days[-1])
    values = {}
    for (name, day), raw in actual.iterrows():
        values[(day.date().isoformat(), code_by_name[name])] = dict(zip(FEATURES, raw.tolist(), strict=True))
    expected = {(day, code): fields for code, rows in table.items() for day, fields in rows.items()}
    for (day, code), fields in expected.items():
        for field in FEATURES:
            value = values.get((day, code), {}).get(field, math.nan)
            if field not in fields:
                if not math.isnan(value):
                    raise ValueError(f"{day} {code}: unexpected Qlib {field}")
            elif not math.isclose(value, fields[field], rel_tol=1e-7, abs_tol=1e-7):
                raise ValueError(f"{day} {code}: Qlib {field} differs from frozen source")
    return target, values


def split_indices(days, interval, boundary, horizon):
    return [i for i, day in enumerate(days) if interval[0] <= day <= interval[1] and i + horizon < boundary]


def _rows(view, strategy, indices, horizon=None, known_at=None):
    rows, skipped = [], []
    for i in indices:
        day, at = view.days[i], view.at(strategy, i)
        for code in view.candidates(strategy, i, at):
            try:
                features = view.feature_row(strategy, i, code, at)
                label = view.label(i, i + horizon, code, known_at) if horizon else None
                if horizon and label is None:
                    raise MissingInput("label unavailable at split boundary")
                rows.append((day, _instrument(code), features, label))
            except Ineligible as exc:
                skipped.append([day, code, str(exc)])
    return rows, skipped


def fit(view, strategy, evaluation):
    import numpy as np
    import pandas as pd
    from qlib.contrib.model.linear import LinearModel
    from qlib.data.dataset import DatasetH
    from qlib.data.dataset.handler import DataHandlerLP

    from .runs import rank_ic

    days = view.days
    settings = strategy["model"]
    estimator = settings.get("estimator", "ridge")
    train, valid = settings["train"], settings["valid"]
    horizon = settings["label_sessions"]
    if not days[0] <= train[0] <= train[1] < valid[0] <= valid[1] < days[evaluation[0]]:
        raise ValueError("training and validation must be covered, chronological and before the first test decision")
    valid_start = next(i for i, day in enumerate(days) if day >= valid[0])
    train_indices = split_indices(days, train, valid_start, horizon)
    valid_indices = split_indices(days, valid, evaluation[0], horizon)
    train_rows, train_skips = _rows(view, strategy, train_indices, horizon, view.at(strategy, valid_start))
    valid_rows, valid_skips = _rows(view, strategy, valid_indices, horizon, view.at(strategy, evaluation[0]))
    if len(train_rows) < 2 or len(valid_rows) < 2:
        raise MissingInput("insufficient samples after removing overlapping labels")
    names = sorted(strategy["features"])
    index = pd.MultiIndex.from_tuples([(pd.Timestamp(day), code) for day, code, _, _ in train_rows + valid_rows],
                                     names=["datetime", "instrument"])
    columns = pd.MultiIndex.from_tuples([("feature", name) for name in names] + [("label", "return")])
    data = pd.DataFrame([[*(features[name] for name in names), label]
                         for _, _, features, label in train_rows + valid_rows], index=index, columns=columns).sort_index()
    training_features = data.loc[:pd.Timestamp(days[train_indices[-1]]), "feature"]
    centers = training_features.mean()
    scales = training_features.std(ddof=0).replace(0, 1)
    data["feature"] = (data["feature"] - centers) / scales

    base_stats = {
        "estimator": estimator,
        "label_sessions": horizon,
        "train_rows": len(train_rows),
        "valid_rows": len(valid_rows),
        "train_last_label": days[train_indices[-1] + horizon],
        "valid_first": days[valid_indices[0]],
        "valid_last_label": days[valid_indices[-1] + horizon],
        "test_first_signal": days[evaluation[0]],
        "train_purged_dates": sum(train[0] <= d <= train[1] for d in days) - len(train_indices),
        "valid_purged_dates": sum(valid[0] <= d <= valid[1] for d in days) - len(valid_indices),
        "excluded_market_states": train_skips + valid_skips,
    }
    if estimator == "ridge":
        dataset = DatasetH(DataHandlerLP.from_df(data), segments={"train": tuple(train), "valid": tuple(valid)})
        model = LinearModel(estimator="ridge", alpha=settings["ridge_alpha"], include_valid=False, fit_intercept=True)
        model.fit(dataset)
        predictions = model.predict(dataset, segment="valid")
        coefficients = {name: float(value / scales[name]) for name, value in zip(names, model.coef_, strict=True)}
        intercept = float(model.intercept_ - sum(centers[name] * value for name, value in coefficients.items()))
        stats = {
            **base_stats,
            "validation_mae": float((predictions - data.loc[predictions.index, ("label", "return")]).abs().mean()),
        }
        artifact = {"estimator": "ridge", "coefficients": coefficients, "intercept": intercept}
        scorer = lambda row: float(intercept + sum(row[k] * w for k, w in coefficients.items()))
        return scorer, artifact, stats

    import lightgbm

    train_cut = pd.Timestamp(days[train_indices[-1]])
    valid_start_ts = pd.Timestamp(days[valid_indices[0]])
    train_df = data.loc[:train_cut]
    valid_df = data.loc[valid_start_ts:]
    x_train = train_df["feature"][names].to_numpy(dtype=float)
    y_train = (train_df[("label", "return")].groupby(level=0).rank(method="dense").astype(int) - 1).to_numpy()
    group_train = train_df.groupby(level=0, sort=False).size().tolist()

    params = {
        "objective": "lambdarank",
        "n_estimators": int(settings.get("n_estimators", 30)),
        "num_leaves": int(settings.get("num_leaves", 7)),
        "learning_rate": float(settings.get("learning_rate", 0.05)),
        "min_child_samples": int(settings.get("min_child_samples", 2)),
        "random_state": int(settings.get("random_state", 20261221)),
        "n_jobs": 1,
        "deterministic": True,
        "force_col_wise": True,
        "verbose": -1,
    }
    ranker = lightgbm.LGBMRanker(**params)
    ranker.fit(x_train, y_train, group=group_train)

    x_valid = valid_df["feature"][names].to_numpy(dtype=float)
    valid_preds = ranker.predict(x_valid)
    valid_labels = valid_df[("label", "return")].tolist()
    valid_dates = [idx[0] for idx in valid_df.index]
    ic_by_day: list[float] = []
    pos = 0
    for grp_sz in valid_df.groupby(level=0, sort=False).size().tolist():
        ic = rank_ic(valid_labels[pos : pos + grp_sz], valid_preds[pos : pos + grp_sz].tolist())
        if ic is not None:
            ic_by_day.append(ic)
        pos += grp_sz

    center_vec = [float(centers[n]) for n in names]
    scale_vec = [float(scales[n]) for n in names]

    def scorer(row: dict) -> float:
        vec = np.asarray(
            [[(float(row[name]) - center_vec[i]) / scale_vec[i] for i, name in enumerate(names)]],
            dtype=float,
        )
        return float(ranker.predict(vec)[0])

    artifact = {
        "estimator": "lgbm_ranker",
        "features": names,
        "feature_importances": {name: int(imp) for name, imp in zip(names, ranker.feature_importances_, strict=True)},
        "params": params,
    }
    stats = {
        **base_stats,
        "train_groups": len(group_train),
        "valid_groups": valid_df.index.get_level_values(0).nunique(),
        "validation_rank_ic": (sum(ic_by_day) / len(ic_by_day)) if ic_by_day else None,
    }
    return scorer, artifact, stats
