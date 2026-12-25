from dataclasses import replace
from decimal import Decimal as D
import json

import pytest

from futu_quant_bot.__main__ import main
from futu_quant_bot.execution import Execution
from futu_quant_bot.replay import simulate
from futu_quant_bot.store import connect, replace_bars
from test_research import ARGS, bars


def test_through_and_volume_boundaries():
    model = Execution("through", participation=D(10))
    bar = replace(bars([100])[0], volume=D(100), low=D("99.99"), high=D("100.01"))
    for side in ("BUY", "SELL"):
        assert model.match(bar, side, D(100), 10) == (D(100), None)
        assert model.match(bar, side, D(100), 11) == (None, "volume")
        touch = replace(bar, low=D(100), high=D(100))
        assert model.match(touch, side, D(100), 10) == (None, "price")
        assert Execution().match(touch, side, D(100), 10) == (D(100), None)


def test_open_gap_preserves_quantity_and_rechecks_cash():
    data = bars([100, 105, 106])
    model = Execution("open")
    run = simulate(data, D(0), name="hold", execution=model, shares=10)
    assert run.fills[0][2] == "105" and D(run.summary["net"]) == 10
    run = simulate(data, D(0), name="hold", execution=model, allocation=100)
    assert run.events[1][-1] == "cancelled"
    assert run.summary["reasons"]["cancel_cash"] == 2


def test_commission_floor_and_dynamic_budget():
    model = Execution(commission=D(".1"), minimum=D(2), platform=D(1))
    assert model.charge(D(1), 10) == 4
    assert model.charge(D(1), 30) == 5
    run = simulate(bars([100, 100]), D(1), name="hold", execution=model, allocation=100)
    assert run.positions[-1][1] == 99
    assert D(run.summary["fees"]) == D("11.9")
    assert run.summary["metrics"]["benchmark"] == "-0.119000%"


@pytest.mark.parametrize("flags", ["--commission -1", "--platform-fee abc", "--min-commission NaN",
                                   "--participation 101", "--participation 1 --fill open"])
def test_invalid_execution(flags):
    with pytest.raises(SystemExit):
        main(ARGS+flags.split())


def test_saved_fill_details(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    db = connect()
    data = bars([100]+[105]*77)
    replace_bars(db, "US.AAPL", data, [b.end for b in data])
    assert main(ARGS+"--strategy hold --fill open --shares 10 --commission 0.10".split()) == 0
    rid, cfg = db.execute("SELECT run_id,config FROM runs").fetchone()
    assert json.loads(cfg)["fill"] == "open"
    assert main(["report", "--run-id", rid, "--details"]) == 0
    assert "10 | 105 | 1.00 | 0" in capsys.readouterr().out
    db.close()
