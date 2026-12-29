"""Run the scenario research algorithm in the existing isolated Lean runtime."""

from datetime import date
import json
from pathlib import Path
import re
import shutil
import sys
from zipfile import ZIP_DEFLATED, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from lab.scenarios.kis_lean_history import IMAGE, VENUE_METADATA, _check_runtime

PHASES = (("09:01", "open"), ("15:28", "range"), ("15:29", "close"))
ALGORITHM = Path(__file__).resolve().parent


def _minute(price):
    return [price] * 4


def _write_data(project, data, plan):
    clock = project / "clock"
    clock.mkdir()
    for day in plan["days"]:
        stamp = day.replace("-", "")
        (clock / f"{stamp}.csv").write_text("".join(f"{day}T{time}:00,{name}\n" for time, name in PHASES))
        for code, row in plan["bars"][day].items():
            if row["state"] != "traded":
                continue
            bar = row["bar"]
            steps = [_minute(bar["open"]), [bar[n] for n in ("open", "high", "low", "close")], _minute(bar["close"])]
            lines = []
            for (time, _), prices in zip(PHASES, steps, strict=True):
                hour, minute = map(int, time.split(":"))
                millis = (hour * 60 + minute - 1) * 60000
                values = [millis, *(round(price * 10000) for price in prices), 1]
                lines.append(",".join(map(str, values)) + "\n")
            lean_code = code.lower()
            folder = data / "equity" / "krx" / "minute" / lean_code
            folder.mkdir(parents=True, exist_ok=True)
            with ZipFile(folder / f"{stamp}_trade.zip", "w", ZIP_DEFLATED) as archive:
                archive.writestr(f"{stamp}_{lean_code}_minute_trade.csv", "".join(lines))


def run(backtester, workspace):
    executor_file = _check_runtime(backtester)
    sys.path.insert(0, str(backtester))
    from kis_backtest.lean import executor
    from kis_backtest.lean.project_manager import LeanProjectManager

    if Path(executor.__file__).resolve() != executor_file or executor.LEAN_IMAGE != IMAGE:
        raise ValueError("unexpected Lean runtime")
    plan = json.loads((workspace / "input.json").read_bytes())
    days, symbols = plan["days"], plan["symbols"]
    if (not days or sorted(set(days)) != days
            or any(date.fromisoformat(day).isoformat() != day for day in days)
            or any(not re.fullmatch(r"[0-9][0-9A-Z]{5}", code) for code in symbols)
            or len(set(symbols)) != len(symbols) or set(plan["bars"]) != set(days)
            or any(set(rows) - set(symbols) for rows in plan["bars"].values())):
        raise ValueError("invalid Lean scenario sessions or short codes")
    for rel in VENUE_METADATA:
        target = workspace / "data" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(backtester / ".lean-workspace/data" / rel, target)
    hours_path = workspace / "data" / VENUE_METADATA[0]
    hours = json.loads(hours_path.read_bytes())
    # The installed venue files serve the vendor custom daily-data type.
    # This algorithm subscribes to Lean equity TradeBars explicitly.
    regular = [{"start": "09:00:00", "end": "15:30:00", "state": "market"}]
    hours["entries"]["Equity-krx-[*]"] = {
        "dataTimeZone": "Asia/Seoul", "exchangeTimeZone": "Asia/Seoul",
        **dict.fromkeys(("monday", "tuesday", "wednesday", "thursday", "friday"), regular),
        "saturday": [], "sunday": [],
    }
    hours_path.write_text(json.dumps(hours))
    properties = workspace / "data" / VENUE_METADATA[1]
    with properties.open("a") as handle:
        handle.write("\nkrx,[*],equity,,KRW,1,1,1,,1,1,1\n")
    LeanProjectManager.set_workspace(str(workspace))
    project = LeanProjectManager.create_project("scenario", plan["symbols"], plan["days"][0],
                                                plan["days"][-1], plan["initial_cash"])
    shutil.copyfile(ALGORITHM / "lean_algorithm.py", project.main_py)
    shutil.copyfile(ALGORITHM.parents[1] / "runtime" / "core" / "fills.py", project.project_dir / "fills.py")
    shutil.copyfile(workspace / "input.json", project.project_dir / "input.json")
    _write_data(project.project_dir, workspace / "data", plan)
    executor.LeanExecutor.run(project, timeout=120)
    result = json.loads((project.output_dir / "scenario.json").read_bytes())
    engine = json.loads((project.output_dir / "Algorithm.json").read_bytes())
    expected = [[day, name] for day in plan["days"] for _, name in PHASES]
    if result.get("phases") != expected or [day for day, _ in result.get("equity", [])] != plan["days"]:
        raise ValueError("Lean did not consume every declared session and phase")
    if len(engine.get("orders", {})) != len(result["fills"]):
        raise ValueError("Lean order ledger and fills differ")
    return result


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()), allow_nan=False))
