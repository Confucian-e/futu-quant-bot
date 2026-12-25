import json
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from futu_quant_bot.__main__ import main
from futu_quant_bot.adapters import futu
from futu_quant_bot.bars import coverage, normalize, windows
from futu_quant_bot.domain import Bar, STEP, NY
from futu_quant_bot.replay import simulate
from futu_quant_bot.store import connect, load_bars, replace_bars

FIRST = datetime(2025, 6, 2, 13, 35, tzinfo=UTC)
NOW = datetime(2025, 12, 1, tzinfo=UTC)


def series(*tail):
    prices = [100] * 20 + list(tail)
    return [Bar(FIRST + STEP * i, D(p), D(110), D(90), D(p), 1)
            for i, p in enumerate(prices)]


def test_next_window_only_and_fees():
    bars = series(101, 99, 99, 98)
    result = simulate(bars, D("0.25"))
    assert result.decisions[20][1:] == ("cross_up", 1, "BUY")
    assert result.positions[20][1] == 0
    assert result.events[1] == (1, bars[21].end.isoformat(), "filled")
    assert result.positions[21][1] == 1
    assert result.orders[1][2:] == ("SELL", "99")
    assert result.summary["realized"] == "-2"
    assert result.summary["net"] == "-2.50"
    assert result.summary["fees"] == "0.50"
    assert simulate(bars, D("0.25")) == result


def test_untouched_buy_cancelled_no_late_fill():
    bars = series(101, 103, 98)
    bars[21] = replace(bars[21], low=D(102))
    result = simulate(bars, D(0))
    assert result.events[-1] == (1, bars[21].end.isoformat(), "cancelled")
    assert result.summary["position"] == result.summary["filled"] == 0


def test_untouched_sell_keeps_position():
    bars = series(101, 99, 99, 98)
    bars[-1] = replace(bars[-1], high=D(98))
    result = simulate(bars, D(0))
    assert result.events[-1][-1] == "cancelled"
    assert result.summary["unrealized"] == "-3"


def test_session_boundary_and_action_reset():
    bars = series(101, 102)
    bars[-1] = replace(bars[-1], end=FIRST.replace(day=3))
    assert simulate(bars, D(0)).decisions[20][-1] == "no_next_window"
    bars[20] = replace(bars[20], reset=True)
    assert simulate(bars, D(0)).decisions[20][1] == "warmup"
    bars = series(101, 102, 103)
    bars[-1] = replace(bars[-1], reset=True, end=FIRST.replace(day=3))
    with pytest.raises(ValueError, match="公司行动"):
        simulate(bars, D(0))


def test_rejections_and_daily_reset():
    assert simulate(series("101.005", 102), D(0)).orders[0][-1] == "101.000"
    assert simulate(series(101, 102), D(9999)).decisions[20][-1] == "cash"
    bars = series(*([101, 99] * 18))
    bars[40:] = [replace(b, end=FIRST.replace(day=3) + STEP*i)
                 for i,b in enumerate(bars[40:])]
    result = simulate(bars, D(0))
    assert result.summary["reasons"]["daily_limit"] > 0
    assert len(result.orders) == 20


def test_calendar():
    march = windows(date(2025,3,7), date(2025,3,10), NOW)
    assert len(march) == 156
    assert march[0].hour == 14 and march[78].hour == 13
    july = windows(date(2025,7,3), date(2025,7,4), NOW)
    assert len(july) == 42 and july[-1].hour == 17
    with pytest.raises(ValueError, match="未收市"):
        windows(FIRST.date(), FIRST.date(), FIRST)
    with pytest.raises(ValueError, match="没有"):
        windows(date(2025,7,4), date(2025,7,4), NOW)


def test_window_validation_and_cache(tmp_path):
    rows = [["2025-06-02 09:35:00",100,102,99,101,50],
            ["2025-06-02 09:40:00",100,102,99,100,10]]
    expected = [FIRST, FIRST+STEP]
    bars = normalize(rows[::-1]+rows, ["2025-06-02"], expected, NOW)
    assert len(bars) == 2 and bars[0].reset and not bars[1].reset
    assert len(normalize(rows, [], expected, FIRST)) == 1
    assert coverage(bars[:1],expected)[0] == 1
    with pytest.raises(ValueError, match="冲突"):
        normalize(rows + [[*rows[0][:-1], 40]], [], expected, NOW)
    with pytest.raises(ValueError, match="非法"):
        normalize([[rows[0][0],100,98,99,101,50]], [], expected, NOW)
    db = connect(tmp_path/"test.db")
    for _ in range(2):
        replace_bars(db, "US.AAPL", bars, expected)
    assert load_bars(db,"US.AAPL",expected) == bars
    db.close()


def test_pagination_and_rate_limit():
    quote = Mock()
    sdk = SimpleNamespace(RET_OK=0, KLType=SimpleNamespace(K_5M="5m"),
                          AuType=SimpleNamespace(NONE="none"), Session=SimpleNamespace(RTH="rth"))
    page = pd.DataFrame([dict(code="US.AAPL", time_key="2025-06-02 09:35:00",
                              open=100, high=100, low=100, close=100, volume=1)])
    quote.request_history_kline.side_effect = [
        (-1, "请求频率过高", None), (0, page, b"next"), (0, page, None)]
    quote.get_rehab.return_value = 0, pd.DataFrame([dict(
        ex_div_date="2025-06-02", split_ratio=2, per_share_div_ratio=0,
        per_share_trans_ratio=0, allotment_ratio=0, spin_off_ratio=0)])
    sleep = Mock()
    data = futu.history_pages(quote,sdk,"US.AAPL","2025-06-02","2025-06-02",sleep)
    sleep.assert_called_once_with(31)
    assert quote.request_history_kline.call_args.kwargs["page_req_key"] == b"next"
    assert len(data["rows"]) == 2 and data["resets"] == ["2025-06-02"]


def test_offline_end_to_end(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("futu_quant_bot.commands.current_time", lambda: NOW)
    args = ["--symbol","US.AAPL","--start","2025-06-02","--end","2025-06-02"]
    assert main(["replay",*args]) == 1
    rows = [[b.end.astimezone(NY).strftime("%Y-%m-%d %H:%M:%S"),100,110,90,str(b.close),1]
            for b in series(101,99,*([100]*56))]
    monkeypatch.setattr(futu, "download", lambda *a: dict(rows=rows, resets=[]))
    assert main(["fetch",*args]) == 0
    rows.pop()
    assert main(["fetch",*args]) == 1
    monkeypatch.delattr(futu,"download")
    for _ in range(2):
        assert main(["replay",*args]) == 0
    db = connect()
    a,b = db.execute("SELECT run_id,digest,summary FROM runs")
    assert a[0] != b[0] and a[1:] == b[1:]
    # The 101 also leaves the slow window at bar 41, causing a third crossing.
    assert json.loads(a[2])["filled"] == 3
    assert db.execute("SELECT side FROM orders WHERE run_id=? ORDER BY oid", (a[0],)).fetchall() == [
        ("BUY",), ("SELL",), ("BUY",)]
    for table in ("decisions","orders","order_events","positions"):
        def trace(run):
            return [r[1:] for r in db.execute(f"SELECT * FROM {table} WHERE run_id=? ORDER BY rowid",(run,))]
        assert trace(a[0]) == trace(b[0])
    db.close()
    capsys.readouterr()
    assert main(["report","--run-id",a[0],"--details"]) == 0
    output = capsys.readouterr().out
    assert a[1] in output and output.count("| filled |") == 3
    assert main(["report","--run-id","missing"]) == 1


def test_subcent_limits_drive_sizing_fills_and_costs():
    bars = series("100.009", "99.001", "99.001", 98)
    result = simulate(bars, D(0), allocation=100)
    assert result.positions[21][1] == 100
    assert D(result.orders[1][-1]) == D("99.01")
    assert D(result.summary["net"]) == -99
    bars[21] = replace(bars[21], open=D(101), close=D(101), low=D("100.001"))
    assert simulate(bars, D(0)).summary["filled"] == 0


def test_no_fills_without_volume_or_across_missing_window():
    bars = series(101, 102, 103)
    bars[21] = replace(bars[21], volume=0)
    assert simulate(bars, D(0)).summary["filled"] == 0
    assert simulate(bars[21:], D(0), name="hold").decisions[0][-1] == "no_volume"
    with pytest.raises(ValueError, match="不连续"):
        simulate(bars[:21]+bars[22:], D(0))
