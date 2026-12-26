"""Fixed AAPL experiment. Read the local cache, never connect to OpenD."""
import argparse
import json
import sqlite3
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal as D
from itertools import product
from pathlib import Path
from tempfile import mkdtemp

from futu_quant_bot import bars, store
from futu_quant_bot.execution import Execution
from futu_quant_bot.replay import simulate
from futu_quant_bot.study import folds

GRID = list(product(range(6, 19, 2), range(20, 33, 2), range(5, 14, 2)))
DEFAULT = (12, 26, 9)
TRAIN, TEST = 252, 63


def history():
    expected = bars.windows(date(2023, 1, 1), date(2026, 12, 24), datetime.now(UTC))
    with closing(sqlite3.connect("file:data/bot.sqlite3?mode=ro", uri=True)) as db:
        series = store.load_bars(db, "US.AAPL", expected)
    if [b.end for b in series] != expected:
        raise ValueError("需要完整的 AAPL RTH 缓存")
    return series


def evaluate(series, params, model="touch", fee="0.50", slip=2):
    options = dict(zip(("fast", "slow", "signal"), params)) if params else {}
    s = simulate(series, D(fee), name="macd" if params else "hold", options=options,
                 shares=10, slippage_bps=D(slip), interval="60m",
                 execution=Execution(model)).summary
    return dict(net=s["net"], fills=s["filled"], drawdown=s["max_drawdown"],
                sharpe=s["metrics"]["sharpe"], days=s["metrics"]["days"])


def partitions(series):
    for block, boundary in folds(series, TRAIN, TEST):
        i = next(i for i, b in enumerate(block) if b.day == boundary)
        yield block[:i], block[i:]


def initialize(digest):
    global data, training
    data = history()
    if store.digest_bars(data) != digest:
        raise ValueError("缓存已变更")
    training = [train for train, _ in partitions(data)]


def candidate(params):
    return dict(params=params, full=evaluate(data, params),
                train=[evaluate(t, params)["net"] for t in training])


def validate(rows, train, test, i):
    best = max(rows, key=lambda r: D(r["train"][i]))
    return dict(start=str(train[0].day), end=str(train[-1].day), split=str(test[0].day),
                stop=str(test[-1].day), train_digest=store.digest_bars(train),
                test_digest=store.digest_bars(test), params=best["params"], train=best["train"][i],
                selected=evaluate(test, best["params"]), default=evaluate(test, DEFAULT),
                hold=evaluate(test, None))


def run(jobs):
    series = history()
    digest = store.digest_bars(series)
    Path("data/reports").mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(prefix="macd-", dir="data/reports"))
    print(folder, digest, flush=True)
    rows = []
    with ProcessPoolExecutor(jobs, initializer=initialize, initargs=(digest,)) as pool:
        for row in pool.map(candidate, GRID):
            rows.append(row)
            print(f"{len(rows)}/{len(GRID)}", row["params"], flush=True)
    results = [validate(rows, a, b, i) for i, (a, b) in enumerate(partitions(series))]
    stress = [dict(model=m, fee=f, slip=s, **evaluate(series, DEFAULT, m, f, s))
              for m in ("touch", "through", "open") for f, s in (("0", 0), ("0.50", 2), ("1", 5))]
    report = dict(digest=digest, grid=rows, validation=results, stress=stress,
                  hold=evaluate(series, None))
    (folder/"study.json").write_text(json.dumps(report, indent=2))
    print(folder/"study.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", type=int, default=4, choices=range(1, 9))
    run(parser.parse_args().jobs)
