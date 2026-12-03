"""Credential-free integration check of the installed KIS Lean runner.

Run with the dedicated Backtester Python, Docker socket, and a clean HOME.
Creates a fresh workspace; neither real market data nor a strategy is used.
"""

import argparse
from datetime import date
from importlib import import_module
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

IMAGE = "quantconnect/lean@sha256:c9390a95823029135910fe6fc94d2c7f4eb23c1d732c22f4f02d71bf17eb7f54"

ALGORITHM = '''
from AlgorithmImports import *
from datetime import datetime

class SmokeBars(PythonData):
    def GetSource(self, config, date, isLive):
        return SubscriptionDataSource("/Data/equity/krx/daily/smokekrx.csv", SubscriptionTransportMedium.LocalFile, FileFormat.Csv)

    def Reader(self, config, line, date, isLive):
        day, _, _, _, close, _ = line.split(",")
        bar = SmokeBars()
        bar.Symbol = config.Symbol
        bar.Time = datetime.strptime(day, "%Y%m%d")
        bar.Value = float(close)
        return bar

class Algorithm(QCAlgorithm):
    def Initialize(self):
        self.SetStartDate(2024, 1, 1)
        self.SetEndDate(2024, 1, 8)
        self.SetCash(100000)
        self.SetBenchmark(lambda time: 1.0)
        self.smoke = self.AddData(SmokeBars, "SMOKEKRX", Resolution.Daily, TimeZones.NewYork, False).Symbol
        self.closes = []

    def OnData(self, data):
        if data.ContainsKey(self.smoke):
            self.closes.append(int(data[self.smoke].Value))

    def OnEndOfAlgorithm(self):
        if self.closes != [102, 104, 103, 105]:
            raise RuntimeError(f"Unexpected fixture closes: {self.closes}")
        self.SetRuntimeStatistic("SmokeCloses", ",".join(map(str, self.closes)))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backtester", type=Path)
    parser.add_argument("results_root", type=Path)
    args = parser.parse_args()
    vendor = args.backtester.resolve(strict=True)
    sys.path.insert(0, str(vendor))

    pd = import_module("pandas")
    executor = import_module("kis_backtest.lean.executor")
    converter = import_module("kis_backtest.lean.data_converter").DataConverter
    manager = import_module("kis_backtest.lean.project_manager").LeanProjectManager

    if executor.LEAN_IMAGE != IMAGE or not os.environ.get("DOCKER_HOST", "").startswith("unix://"):
        sys.exit("Use the pinned runner with the dedicated Unix socket")
    subprocess.run(["docker", "image", "inspect", IMAGE], stdout=subprocess.DEVNULL,
                   check=True, timeout=10)
    args.results_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(prefix="kis-lean-smoke-", dir=args.results_root.resolve()))
    print(f"workspace={workspace}", flush=True)
    for rel in ("market-hours/market-hours-database.json", "symbol-properties/symbol-properties-database.csv"):
        target = workspace / "data" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(vendor / ".lean-workspace" / "data" / rel, target)
    manager.set_workspace(str(workspace))
    project = manager.create_project("smoke", ["SMOKEKRX"], "2024-01-01", "2024-01-08", 100000)
    closes = [102, 104, 103, 105]
    frame = pd.DataFrame({
        "date": [date(2024, 1, day) for day in (2, 3, 4, 5)],
        "open": [102] * 4, "high": [106] * 4, "low": [100] * 4,
        "close": closes, "volume": [1000] * 4,
    })
    if not converter.export({"SMOKEKRX": frame}, str(project.data_dir)):
        sys.exit("KIS CSV conversion failed")
    project.main_py.write_text(ALGORITHM, encoding="utf-8")
    run = executor.LeanExecutor.run(project, timeout=120)
    result = run.load_result()
    observed = result.get("runtimeStatistics", {}).get("SmokeCloses")
    if not run.success or observed != ",".join(map(str, closes)) or result.get("orders"):
        sys.exit(f"Lean result verification failed: fixture closes={observed!r}")
    print(json.dumps({"status": "ok", "fixture_closes": observed, "orders": 0,
                      "result": str(run.result_json), "seconds": run.duration_seconds}))


if __name__ == "__main__":
    main()
