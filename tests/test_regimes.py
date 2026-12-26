import csv
import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from xml.etree import ElementTree

import pytest

from examples.regime_study import chart, study
from futu_quant_bot import regimes, store
from futu_quant_bot.__main__ import main
from futu_quant_bot.bars import windows
from futu_quant_bot.domain import Bar
from futu_quant_bot.replay import simulate


def daily(n):
    start = datetime(2025, 6, 2, 20, tzinfo=UTC)
    return [Bar(start+timedelta(days=i), D(100), D(150), D(50), D(100+i), D(1))
            for i in range(n)]


@pytest.mark.parametrize("last,trend", [(105,"上涨"), (95,"下跌"), (104,"横盘"), (96,"横盘")])
def test_threshold(last, trend):
    prices = [D(100)]*20 + [D(last)]
    assert regimes.classify(prices)[0] == trend+"·低波"
    prices[1] = D(120)
    assert regimes.classify(prices)[0] == trend+"·高波"


def test_label_precedes_return_and_resets():
    bars = daily(46)
    equity = [D(10000+i) for i in range(len(bars))]
    original = regimes.attribute(bars, equity, D(10000))
    assert all(r.state == regimes.WARMUP for r in original[:21])
    assert original[21].state == "上涨·低波"
    bars[21] = replace(bars[21], close=D(60))
    changed = regimes.attribute(bars, equity, D(10000))
    assert changed[:22] == original[:22]
    assert changed[22].state == "下跌·高波"
    bars[23] = replace(bars[23], reset=True)
    reset = regimes.attribute(bars, equity, D(10000))
    assert all(r.state == regimes.WARMUP for r in reset[23:44])
    assert reset[44].state == "上涨·低波"
    assert sum(v["net"] for v in regimes.summarize(reset).values()) == 45


def test_regime_report(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    times = windows(date(2025, 6, 2), date(2025, 7, 3), datetime(2025, 7, 5, tzinfo=UTC))
    bars = [Bar(t,D(100),D(101),D(99),D(100),D(1)) for t in times]
    db = store.connect()
    store.replace_bars(db, "US.AAPL", bars, times)
    run = simulate(bars, D("0.50"), name="hold")
    cfg = dict(symbol="US.AAPL", strategy="HOLD-v1", series=store.SERIES, initial="10000")
    rid = store.save_run(db, cfg, bars, run)
    args = ["report", "--run-id", rid]
    assert main(args+["--regimes"]) == 0
    assert "含预热净盈亏 -0.50" in capsys.readouterr().out
    assert main(args+["--regime-days"]) == 0
    rows = list(csv.DictReader(capsys.readouterr().out.splitlines()))
    assert rows[-1]["date_et"] == "2025-07-03" and rows[-1]["state"] == "横盘·低波"
    assert rows[0]["prior_return_20d"] == "" and D(rows[0]["pnl_usd"]) == D("-0.50")
    assert len(rows) == run.summary["metrics"]["days"]
    result = study(bars)
    assert all(g["横盘·低波"]["days"] == len(rows)-21 for g in result["strategies"].values())
    for update in (dict(mode="paper"),dict(mode="observe"),dict(storage="trades"),dict(storage="summary")):
        other = store.save_run(db, dict(cfg, **update), bars, run)
        assert main(["report", "--run-id", other, "--regimes"]) == 1
    with db:
        db.execute("UPDATE bars SET volume='9'")
    assert main(args+["--regimes"]) == 1
    assert "摘要不一致" in capsys.readouterr().out
    db.close()


def test_public_figure():
    docs = Path(__file__).resolve().parents[1]/"docs"
    data = json.loads((docs/"research/regimes.json").read_text())
    assert data["digest"] == json.loads((docs/"research/macd.json").read_text())["digest"]
    assert len(data["strategies"]) == 6
    for g in data["strategies"].values():
        assert sum(r["days"] for r in g.values()) == 999
        assert g["预热"]["days"] == 21
    assert sum(D(v["net"]) for v in data["strategies"]["macd"].values()) == D("1576.65362")
    svg = chart(data)
    ElementTree.fromstring(svg)
    assert (docs/"assets/regimes.svg").read_text() == svg
