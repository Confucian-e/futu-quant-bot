from dataclasses import replace
from datetime import date
from decimal import Decimal as D
import json

import pytest

from futu_quant_bot.__main__ import main
from futu_quant_bot.bars import windows
from futu_quant_bot.domain import Bar, STEP
from futu_quant_bot.replay import simulate
from futu_quant_bot.store import connect, replace_bars
from futu_quant_bot.timeframes import aggregate
from test_study import fixture_bars, NOW, ARGS


def fixed(start, end, session="RTH"):
    return [Bar(t, D(100), D(110), D(90), D(100), 1)
            for t in windows(date.fromisoformat(start), date.fromisoformat(end), NOW, session)]


@pytest.mark.parametrize("interval,count", [("5m",78),("15m",26),("30m",13),("60m",7),("1d",1)])
def test_complete_session_ohlcv_and_partial_hour(interval, count):
    data = fixture_bars()[:78]
    data[0] = replace(data[0], reset=True, low=D(85), high=D(115), open=D(99))
    result = list(aggregate(data, interval))
    assert len(result) == count and result[-1].end == data[-1].end
    assert sum(b.volume for b in result) == 78
    assert result[0].open == 99 and result[0].low == 85 and result[0].high == 115
    assert sum(b.reset for b in result) == 1
    if interval == "60m":
        assert result[-1].volume == 6


def test_half_day_dst_and_incomplete_day():
    data = fixed("2025-07-03","2025-07-03")
    assert [b.volume for b in aggregate(data,"60m")] == [12,12,12,6]
    with pytest.raises(ValueError, match="完整"):
        list(aggregate(data[:-1],"1d"))
    eth = fixed("2025-07-03","2025-07-03","ETH")
    assert next(aggregate(eth,"1d","ETH")).volume == 156
    march = fixed("2025-03-07","2025-03-10")
    assert [b.end.hour for b in aggregate(march,"1d")] == [21,20]


def test_daily_signal_waits_for_next_session_and_resets():
    data = fixed("2025-06-02","2025-06-05")
    data[233] = replace(data[233], close=D(105))
    def run():
        return simulate(data, D(0), interval="1d", options=dict(fast=1, slow=2))
    result = run()
    assert len(result.decisions) == 4 and result.decisions[2][1] == "cross_up"
    assert result.positions[233][1] == 0 and result.positions[234][1] == 1
    assert result.events[0][1] == (data[234].end-STEP).isoformat()
    data[234] = replace(data[234], reset=True)
    assert not run().orders


def test_intraday_execution_and_no_lookahead():
    data = fixture_bars()[:78]
    data[8] = replace(data[8], close=D(105))
    def run():
        return simulate(data, D(0), interval="15m", options=dict(fast=1,slow=2))
    first = run()
    assert first.positions[8][1] == 0 and first.positions[9][1] == 1
    data[9:] = [replace(b, close=D(109), low=D(106), open=D(107)) for b in data[9:]]
    assert run().decisions[:3] == first.decisions[:3]
    assert run().positions[9][1] == 0


def test_interval_in_training_validation_and_dashboard(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    db = connect()
    data = fixture_bars()
    replace_bars(db, "US.AAPL", data, [b.end for b in data])
    assert main(["replay",*ARGS,"--interval","1d","--strategy","sma","--split","2025-06-04",
                 "--fast","1","--slow","2","--fill","through"]) == 0
    config,summary = db.execute("SELECT config,summary FROM runs").fetchone()
    assert json.loads(config)["training"]["ranking"][0]["trades"] == 0
    assert json.loads(summary)["decision_bars"] == 1
    capsys.readouterr()
    assert main(["dashboard"]) == 0
    from pathlib import Path
    page = Path(capsys.readouterr().out.strip()).read_text()
    assert "<td>1d</td><td>through</td>" in page
    db.close()
