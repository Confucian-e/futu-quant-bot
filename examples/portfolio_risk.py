"""Frozen SPY risk policy, with an independent restart at the 2025 boundary."""
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from tempfile import mkdtemp

from futu_quant_bot.portfolio import SPY, Settings, compare, load, simulate
from futu_quant_bot.portfolio_chart import curves


def study(data, symbols, digests, split=date(2025, 1, 1)):
    cfg = Settings()
    first = cfg.lookback + 1
    cut = sum(bar.day < split for bar in data[SPY])
    if not first < cut < len(data[SPY]):
        raise ValueError("分段前后均需有可投资日期")
    periods = {}
    for name, start, end in (("full", 0, None), ("early", 0, cut), ("late", cut-first, None)):
        sample = {s: bars[start:end] for s, bars in data.items()}
        result = compare(sample, symbols, cfg, dynamic=True)
        if name == "full":
            svg = curves(result)
        days = result["risk"]["daily"]
        summaries = {k: v["summary"] for k, v in result["runs"].items()}
        fixed = {i: dict(exposure=D(".7"), state="固定") for i in range(first, len(sample[SPY]))}
        summaries["fixed70"] = simulate(sample, symbols, "equal", cfg, schedule=fixed)["summary"]
        periods[name] = dict(start=days[0]["day"], end=days[-1]["day"], days=len(days),
                             budgets=Counter(str(d["exposure"]) for d in days), summaries=summaries)
    return dict(digests=digests, settings=vars(cfg), split=str(split), periods=periods), svg


if __name__ == "__main__":
    symbols = ["US.AAPL", "US.QQQ", SPY]
    with closing(sqlite3.connect("file:data/bot.sqlite3?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        data, digests = load(db, symbols, date(2023,1,1), date(2026,12,24), datetime.now(UTC))
    summary, svg = study(data, symbols, digests)
    Path("data/reports").mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(prefix="risk-", dir="data/reports"))
    (folder/"risk.json").write_text(json.dumps(summary, default=str, indent=2), encoding="utf-8")
    (folder/"risk.svg").write_text(svg, encoding="utf-8")
    print(folder)
