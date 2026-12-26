import csv
import json
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from xml.etree import ElementTree

import pytest

from examples.market_study import SOURCES, study, timeline
from futu_quant_bot import regimes, store
from futu_quant_bot.__main__ import main
from futu_quant_bot.bars import windows
from futu_quant_bot.domain import Bar
from futu_quant_bot.replay import simulate
from test_regimes import daily
from test_replay import series


def test_lagged_wilder_windows_and_reset():
    prices = [replace(b, open=b.close, high=b.close+1, low=b.close-1) for b in daily(40)]
    equity = [D(10000)]*40
    days = regimes.attribute(prices, equity, equity[0])
    assert days[14].atr is None and days[15].atr == 2
    assert days[27].adx is None and days[28].adx == 100
    prices[29] = replace(prices[29], open=D(10), high=D(11), low=D(9), close=D(10))
    changed = regimes.attribute(prices, equity, equity[0])
    assert changed[:30] == days[:30]
    assert changed[30].atr > 2 and changed[30].adx < 100
    prices[30] = replace(prices[30], reset=True)
    reset = regimes.attribute(prices, equity, equity[0])
    assert reset[30].atr is reset[30].adx is None
    assert regimes.attribute(daily(31), equity[:31], equity[0])[-1].adx == 0


@pytest.fixture
def market(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    times = windows(date(2025, 5, 1), date(2025, 7, 3), datetime(2025, 7, 5, tzinfo=UTC))
    bars = [Bar(t,D(100),D(101),D(99),D(100),D(1)) for t in times]
    with closing(store.connect()) as db:
        store.replace_bars(db, "US.AAPL", bars, times)
        for ticker, sign in [("US.SPY", 1), ("US.QQQ", -1)]:
            data = []
            for b in bars:
                x = D(100 + sign*(b.day-bars[0].day).days)
                data.append(replace(b, open=x, close=x, high=x+1, low=x-1))
            store.replace_bars(db, ticker, data, times)
        cfg = dict(symbol="US.AAPL", strategy="HOLD-v1", series=store.SERIES, initial="10000")
        run = simulate(bars, D("0.50"), name="hold")
        yield db, bars, store.save_run(db, cfg, bars, run)


@pytest.mark.parametrize("source,trend", [("US.SPY","上涨"), ("US.QQQ","下跌")])
def test_source_changes_labels_only(market, capsys, source, trend):
    db, bars, rid = market
    args = ["report", "--run-id", rid, "--regime-source", source]
    assert main(args+["--regime-days"]) == 0
    rows = list(csv.DictReader(capsys.readouterr().out.splitlines()))
    assert rows[-1]["state"].startswith(trend) and rows[-1]["date_et"] == "2025-07-03"
    assert rows[-1]["regime_source"] == source and rows[-1]["symbol"] == "US.AAPL"
    assert D(rows[-1]["prior_adx14"]) == 100
    assert [D(r["pnl_usd"]) for r in rows] == [d.pnl for d in regimes.load(db,rid)[1]]
    assert main(args+["--regimes"]) == 0
    with db:
        db.execute("DELETE FROM bars WHERE symbol=? AND end=?", (source,bars[42].end.isoformat()))
    assert main(args+["--regimes"]) == 1
    assert "窗口不匹配" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(args+["--monthly"])


def test_filter_only_blocks_new_entries():
    prices = series(101,99,99,98)
    denied = {prices[0].day}
    result = simulate(prices,D(0),blocked_entries=denied)
    assert not result.orders and result.summary["reasons"]["regime_block"] == 1
    later = [replace(b,end=b.end.replace(day=3)) for b in prices[22:]]
    result = simulate(prices[:22]+later,D(0),blocked_entries={later[0].day})
    assert [o[2] for o in result.orders] == ["BUY", "SELL"]
    assert result.summary["filled"] == 2


def test_market_comparison(market):
    db, bars, _ = market
    result, labels, daily_bars = study(db, bars)
    assert result["same"] == 0 and result["comparable"] == len(daily_bars)-21
    ElementTree.fromstring(timeline(labels, daily_bars))
    docs = Path(__file__).resolve().parents[1]/"docs"
    published = json.loads((docs/"research/market.json").read_text())
    assert list(published["sources"]) == list(SOURCES)
    original = json.loads((docs/"research/regimes.json").read_text())
    assert published["sources"]["US.AAPL"]["digest"] == original["digest"]
    for item in published["sources"].values():
        assert sum(g["days"] for g in item["groups"].values()) == 999
        assert sum(D(g["net"]) for g in item["groups"].values()) == D("1576.65362")
    ElementTree.parse(docs/"assets/market.svg")
