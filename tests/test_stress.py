import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from random import Random
from xml.etree import ElementTree

import pytest

from futu_quant_bot import portfolio as p, stress
from futu_quant_bot.__main__ import main
from futu_quant_bot.domain import Bar


@pytest.mark.parametrize("length", [1, 3, 7])
def test_block_paths_match_daily_walk(length):
    factors = [1.15, .85, .9, 1.1, .96, 1.05, 1.02]
    cfg = stress.Simulation(40, length, 8)
    rng = Random(cfg.seed)
    actual = list(stress.paths(factors, cfg))
    assert actual == list(stress.paths(factors, cfg))
    for total, drawdown in actual:
        value = peak = 1.
        worst = 0.
        for offset in range(0, len(factors), length):
            start = rng.randrange(len(factors))
            for j in range(min(length, len(factors)-offset)):
                value *= factors[(start+j)%len(factors)]
                peak = max(peak,value)
                worst = max(worst, 1-value/peak)
        assert total == pytest.approx(value-1)
        assert drawdown == pytest.approx(worst)


def test_tail_direction_and_flat_returns(monkeypatch):
    cfg = stress.Simulation(20, 1)
    flat = stress.distribution([1.]*4, cfg)
    assert flat["above_15"] == flat["loss"] == flat["drawdown"]["p95"] == 0
    monkeypatch.setattr(stress, "paths", lambda *_: ((i/100-.1, i/100) for i in range(20)))
    result = stress.distribution([1.], cfg)
    assert result["loss"] == .5 and result["above_15"] == .2
    assert result["total"]["p5"] == result["worst_returns_mean"] == -.1
    assert result["drawdown"]["p95"] == .18
    assert result["worst_drawdowns_mean"] == .19


@pytest.mark.parametrize("month,hour", [(1,14),(7,13)])
def test_delayed_open_times_and_missing_windows(month,hour):
    start = datetime(2025,month,2,hour,35,tzinfo=UTC)
    bars = [Bar(start+i*timedelta(minutes=5), D(100+i), D(120), D(90), D(99), D(10))
            for i in range(7)]
    selected = stress.execution_windows(bars)
    assert [selected[m][bars[0].day].open for m in stress.DELAYS] == [100,101,106]
    with pytest.raises(ValueError,match="不完整"):
        stress.execution_windows(bars[:1]+bars[2:])


def test_execution_shock_preserves_first_target_and_marks_at_close():
    start = datetime(2025,1,2,21,tzinfo=UTC)
    prices = [Bar(start+timedelta(days=i), D(100), D(200), D(95), D(100), D(20)) for i in range(4)]
    data = {p.SPY:prices}
    cfg = p.Settings(lookback=2,fee=D(0),bps=D(0))
    baseline = p.simulate(data,[p.SPY],"equal",cfg)
    day = prices[-1].day
    delayed = {p.SPY:{day:replace(prices[-1],open=D(200))}}
    run = p.simulate(data,[p.SPY],"equal",cfg,execution=delayed)
    assert run["plans"] == baseline["plans"]
    assert run["orders"][0]["filled"] == 50
    assert run["daily"][0]["equity"] == 5000
    delayed[p.SPY][day] = replace(prices[-1],volume=D(0))
    assert p.simulate(data,[p.SPY],"equal",cfg,execution=delayed)["orders"][0]["status"]=="volume"


@pytest.mark.parametrize("flags", ["--paths 20","--stress --paths 19","--stress --block-days 0",
                                   "--stress --block-days 505","--stress --dynamic-risk",
                                   "--stress --walk-forward 252 63","--stress --sensitivity"])
def test_reject_invalid_stress_args(flags):
    with pytest.raises(SystemExit) as exc:
        main(["portfolio","--symbol","US.QQQ,US.SPY","--start","2023-01-01","--end","2026-12-24",
              *flags.split()])
    assert exc.value.code == 2


def test_published_stress_matches_controls():
    docs = Path(__file__).resolve().parents[1]/"docs"
    r = json.loads((docs/"research/stress.json").read_text())
    prev = json.loads((docs/"research/sensitivity.json").read_text())
    assert (r["digests"],r["start"],r["end"]) == (prev["digests"],prev["start"],prev["end"])
    assert len(r["cases"]) == 18 and r["simulation"]["paths"] == 10000
    controls = {"fixed":next(c for c in prev["fixed"] if c["confirm_days"]==1 and c["sideways_weight"]==70),
                "rolling":prev["original_at_63"]["252"]}
    for case in r["cases"]:
        if case["delay"] == 0 and case["multiplier"] == 1:
            assert all(v==controls[case["strategy"]][k] for k,v in case["summary"].items())
        sim = case["simulation"]
        assert sim["worst_returns_mean"] <= sim["total"]["p5"] <= sim["total"]["p50"]
        assert sim["worst_drawdowns_mean"] >= sim["drawdown"]["p95"] >= sim["drawdown"]["p50"]
    svg = stress.chart(r)
    ElementTree.fromstring(svg)
    assert svg == (docs/"assets/stress.svg").read_text()
