import json
from datetime import UTC, datetime
from decimal import Decimal as D

import pytest

from futu_quant_bot.__main__ import main
from futu_quant_bot.domain import Bar, STEP
from futu_quant_bot.metrics import performance
from futu_quant_bot.replay import simulate
from futu_quant_bot.research import DEFAULTS, build
from futu_quant_bot.store import connect, replace_bars


def bars(prices):
    t = datetime(2025, 6, 2, 13, 35, tzinfo=UTC)
    return [Bar(t+i*STEP, D(p), D(120), D(80), D(p), 1) for i,p in enumerate(prices)]


@pytest.mark.parametrize("name,params,prices", [
    ("sma", dict(fast=2, slow=3), [100]*3+[101, 97]),
    ("ema", dict(fast=2, slow=3), [100]*3+[101, 97]),
    ("macd", dict(fast=2, slow=3, signal=2), [100]*4+[101, 97]),
    ("rsi", dict(period=2), [102, 101, 100, 104, 99]),
    ("bollinger", dict(period=3, width=1), [100, 100, 95, 105, 98]),
])
def test_crossings(name, params, prices):
    strategy = build(name, params)
    signals = [strategy.update(D(x), 0)[1] for x in prices]
    assert signals == ["warmup"]*(len(prices)-2)+["cross_up", "cross_down"]


def test_costs_and_lot():
    data = bars([100]*20+[101, 99, 99, 98])
    result = simulate(data, D(".25"), shares=10, slippage_bps=D(10))
    s = result.summary
    assert result.positions[20][1] == 0 and result.positions[21][1] == 10
    assert result.decisions[20][2] == 10
    assert D(s["realized"]) == -20 and D(s["slippage"]) == 2
    assert D(s["net"]) == D("-22.5")
    m = s["metrics"]
    assert m["total_return"] == "-0.225000%"
    assert m["benchmark"] == "-0.212500%" and m["excess"] == "-0.012500%"
    assert m["closed"] == 1 and m["win_rate"] == "0.000000%"
    assert m["annual_return"] is None
    denied = simulate(bars([100]*5), D(".01"), name="hold", shares=100)
    assert denied.summary["filled"] == 0
    assert denied.summary["metrics"]["benchmark"] is None


def test_metrics():
    days = [D(10100), D(10000)]*10
    m = performance(D(10000), days, D(".01"), list(map(D, [10, 20, -5, 0])), D(".5"), None)
    assert m["annual_return"] == "0.000000%" and m["calmar"] == "0.0000"
    assert m["payoff"] == "3.0000" and m["profit_factor"] == "6.0000"
    assert m["win_rate"] == "50.000000%"
    assert m["sharpe"] == "0.0770" and m["sortino"] == "0.1122"
    flat = performance(D(10000), [D(10000)]*20, D(0), [], D(0), None)
    assert all(flat[k] is None for k in ("sharpe", "sortino", "calmar", "win_rate"))


ARGS = ["replay", "--symbol", "US.AAPL", "--start", "2025-06-02", "--end", "2025-06-02"]


@pytest.mark.parametrize("extra", [
    "--fast 20", "--grid 2:3,2:3", "--grid 5:2", "--compare --fast 2",
    "--strategy rsi --lower 80", "--strategy hold --period 2", "--shares 0",
    "--slippage-bps NaN", "--strategy ema --signal 3", "--compare --grid 2:3",
])
def test_invalid_args(extra):
    with pytest.raises(SystemExit) as error:
        main(ARGS+extra.split())
    assert error.value.code == 2


@pytest.mark.parametrize("cmd", ["paper", "observe"])
def test_offline_only(cmd, monkeypatch):
    monkeypatch.setenv("FUTU_SIM_ACC_ID", "123")
    flags = ["--enable-paper-orders"] if cmd == "paper" else []
    with pytest.raises(SystemExit) as error:
        main([cmd, "--symbol", "US.AAPL", *flags, "--shares", "10"])
    assert error.value.code == 2


def test_compare_grid_and_curve(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("futu_quant_bot.commands.current_time",
                        lambda: datetime(2025, 7, 1, tzinfo=UTC))
    data = bars([100]*20+[101, 99]+[100]*56)
    db = connect()
    replace_bars(db, "US.AAPL", data, [b.end for b in data])
    for _ in range(2):
        assert main(ARGS+["--compare", "--shares", "5"]) == 0
    rows = db.execute("SELECT config, digest, summary FROM runs ORDER BY rowid").fetchall()
    assert len(rows) == 2*len(DEFAULTS) and rows[:6] == rows[6:]
    assert len({r[1] for r in rows}) == 1
    assert main(ARGS+["--strategy", "ema", "--grid", "3:6,4:8"]) == 0
    rid, cfg = db.execute("SELECT run_id,config FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
    assert json.loads(cfg)["parameters"] == {"fast":4, "slow":8}
    capsys.readouterr()
    assert main(["report", "--run-id", rid, "--curve"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 79 and lines[0].startswith("utc,shares")
    assert main(["report", "--run-id", rid]) == 0
    assert "年化收益 N/A" in capsys.readouterr().out
    db.close()


def test_offline_chart(tmp_path, monkeypatch, capsys):
    from pathlib import Path
    from futu_quant_bot.store import save_run

    monkeypatch.chdir(tmp_path)
    data = bars([100, 99, 98])
    db = connect()
    cfg = dict(initial="10000", strategy="<bad>", symbol="US.AAPL", series="5m/RTH/NONE")
    rid = save_run(db, cfg, data, simulate(data, D(0), name="hold"))
    assert main(["report", "--run-id", rid, "--chart"]) == 0
    page = Path(capsys.readouterr().out.strip()).read_text()
    assert "&lt;bad&gt;" in page and "<bad>" not in page
    assert '["2025-06-02 09:45", 1, 9998.0, 0.02]' in page
    assert "https://" not in page and "__POINTS__" not in page
    with db:
        db.execute("UPDATE runs SET config=?", (json.dumps(dict(mode="paper")),))
    assert main(["report", "--run-id", rid, "--chart"]) == 1
    db.close()


@pytest.mark.parametrize("name", DEFAULTS)
def test_causal_decisions_and_cost_reconciliation(name):
    prices = [100 + ((i * 7) % 17 - 8) for i in range(78)]
    def run(values):
        return simulate(bars(values), D(".5"), name=name, allocation=25, slippage_bps=D(2))
    original = run(prices)
    altered = run(prices[:55] + [81]*23)
    assert original.decisions[:55] == altered.decisions[:55]
    assert original.positions[:55] == altered.positions[:55]
    filled = {oid for oid, _, status in original.events if status == "filled"}
    orders = {stamp: (oid, D(limit)) for oid, stamp, _, limit in original.orders}
    turnover = D(0)
    for i, (_, qty, _, _) in enumerate(original.positions):
        previous = original.positions[i-1][1] if i else 0
        if previous != qty:
            assert i > 0
            oid, limit = orders[original.positions[i-1][0]]
            assert oid in filled
            turnover += abs(qty - previous) * limit
    s = original.summary
    assert D(s["slippage"]) == turnover * D(".0002")
    assert D(s["fees"]) == len(filled) * D(".5")
    assert D(s["net"]) == D(s["realized"]) + D(s["unrealized"]) - D(s["fees"]) - D(s["slippage"])


def test_duration_exposure_and_breakeven():
    run = simulate(bars([100, 90, 110]), D(1), name="hold", shares=3)
    m = run.summary["metrics"]
    # 600 dollar-bars of exposure / 300 dollar-bars per share = 2 shares.
    assert m["matched_return"] == "0.190000%"
    assert m["matched_excess"] == "0.100000%"
    assert m["breakeven_per_fill"] == "30.0000"
    assert m["underwater_bars"] == 1
    assert m["mean_holding_bars"] is None and m["expectancy"] is None
    loss = simulate(bars([100]*20+[101, 99, 99, 98]), D(1)).summary["metrics"]
    assert loss["mean_holding_bars"] == "2.0000"
    assert loss["expectancy"] == "-4.0000" and loss["longest_loss"] == 1
    assert loss["breakeven_per_fill"] is None


def test_loss_streak_resets_on_flat():
    m = performance(D(100), [D(100)], D(0), list(map(D, [-3,-2,0,-1,1])), D(0), None)
    assert m["longest_loss"] == 2 and m["expectancy"] == "-1.0000"


def test_yearly_uses_new_york_and_carries_balance(tmp_path, capsys):
    from futu_quant_bot.study import monthly
    db = connect(tmp_path/"year.db")
    db.executemany("INSERT INTO positions VALUES('r',?,0,'0',?)", [
        ("2025-01-01T00:15:00+00:00", "110"), ("2025-01-02T17:00:00+00:00", "99")])
    monthly(db, "r", "100", yearly=True)
    assert capsys.readouterr().out.splitlines()[-1] == "2025 | 110 | 99 | -11 | -10.000000% | 10.000000%"
    db.close()
