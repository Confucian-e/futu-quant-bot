import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from math import prod
from pathlib import Path
from xml.etree import ElementTree

import pytest

from futu_quant_bot import portfolio as p, walk_forward as wf
from futu_quant_bot.__main__ import main
from futu_quant_bot.domain import Bar
from futu_quant_bot.portfolio_chart import render

SYMBOLS = ["US.AAPL", "US.QQQ", p.SPY]


def history(length=74, flat=False):
    start = datetime(2025, 1, 2, 21, tzinfo=UTC)
    data = {}
    for j, s in enumerate(SYMBOLS, 1):
        data[s] = []
        for i in range(length):
            price = D(100) if flat else D(100)+D((i*j)%17)/4
            data[s].append(Bar(start+timedelta(days=i), price, price, price, price, D(10)))
    return data


def test_windows_and_continuous_ledger():
    data = history()
    cfg = p.Settings()
    r = wf.evaluate(data, SYMBOLS, cfg, 20, 10)
    walk = r["walk"]
    assert walk["skipped"] == 3
    assert len(walk["folds"]) == 3
    for i, fold in enumerate(walk["folds"]):
        assert [fold[k] for k in ("train_start","train_end","start","end")] == [
            str(data[p.SPY][j+i*10].day) for j in (21,40,41,50)]
        assert fold["selected"] == max(fold["scores"], key=lambda k:D(fold["scores"][k]["sharpe"]))
    for key, run in r["runs"].items():
        assert len(run["daily"]) == 30
        assert abs(prod(1+f["returns"][key] for f in walk["folds"])-1-run["summary"]["total"]) < D("1e-20")
        cash = cfg.initial
        for order in run["orders"]:
            cash -= order["price"]*order["filled"]+order["fee"]+order["slippage"]
            assert cash == order["cash"] >= 0
        assert cash == run["daily"][-1]["cash"]
    assert len(r["runs"]["spy"]["plans"]) == 1
    assert "每轮训练 Sharpe" in render(r)
    assert wf.evaluate(history(71), SYMBOLS, cfg, 20, 10)["runs"] == r["runs"]


def test_validation_cannot_change_past_or_current_selection():
    data = history()
    before = wf.evaluate(data, SYMBOLS, p.Settings(), 20, 10)
    for s in data:
        for i in range(51, len(data[s])):
            data[s][i] = replace(data[s][i], high=D(500), close=D(500))
    after = wf.evaluate(data, SYMBOLS, p.Settings(), 20, 10)
    a,b = (r["walk"]["folds"] for r in (before, after))
    assert a[0] == b[0]
    assert a[1]["scores"] == b[1]["scores"] and a[1]["selected"] == b[1]["selected"]
    assert a[1]["returns"] != b[1]["returns"]
    assert a[2]["scores"] != b[2]["scores"]
    assert before["risk"]["daily"][:11] == after["risk"]["daily"][:11]


def test_missing_scores_and_ties():
    cfg = p.Settings(fee=D(0), bps=D(0))
    data = history(42, flat=True)
    result = wf.evaluate(data, SYMBOLS, cfg, 20, 1)
    fold = result["walk"]["folds"][0]
    assert fold["fallback"] and fold["selected"] == "1d_70"
    data[SYMBOLS[0]][35] = replace(data[SYMBOLS[0]][35], high=D(105), close=D(105))
    fold = wf.evaluate(data, SYMBOLS, cfg, 20, 1)["walk"]["folds"][0]
    assert not fold["fallback"]
    assert fold["scores"]["1d_70"] == fold["scores"]["3d_70"]
    assert fold["selected"].startswith("1d")
    with pytest.raises(ValueError, match="训练"):
        wf.evaluate(data, SYMBOLS, cfg, 20, 2)


@pytest.mark.parametrize("options", ["19 5","20 0","20 5 --dynamic-risk","20 5 --confirm-days 2",
                                     "20 5 --sideways-weight 90"])
def test_invalid_walk_options(options):
    with pytest.raises(SystemExit) as exc:
        main(["portfolio","--symbol",",".join(SYMBOLS),"--start","2025-01-02",
              "--end","2025-06-30","--walk-forward",*options.split()])
    assert exc.value.code == 2


def test_published_walk():
    docs = Path(__file__).resolve().parents[1]/"docs"
    ElementTree.parse(docs/"assets/walk.svg")
    published = json.loads((docs/"research/walk.json").read_text())
    assert published["digests"] == json.loads((docs/"research/confirmation.json").read_text())["digests"]
    walk = published["walk"]
    assert len(walk["folds"])*walk["test"] == 693
    assert walk["warmup"]+walk["train"]+693+walk["skipped"] == 999
    for key, outcome in published["summaries"].items():
        factor = prod(1+D(f["returns"][key]) for f in walk["folds"])
        assert abs(factor-1-D(outcome["total"])) < D("1e-20")


def test_sensitivity_common_dates_and_scores(tmp_path, monkeypatch):
    from futu_quant_bot import sensitivity as s

    monkeypatch.chdir(tmp_path)
    args = dict(trains=(20, 25), tests=(5, 10))
    data = history(71)
    result = s.study(data, SYMBOLS, p.Settings(), {}, **args)
    assert result["days"] == 20 and result["start"] == str(data[p.SPY][-20].day)
    assert len(result["fixed"]) == 25 and len(result["rolling"]) == 4
    for row in result["rolling"]:
        assert row["folds"][0]["start"] == result["start"]
        assert row["folds"][-1]["end"] == result["end"]
        assert len(row["folds"])*row["test"] == 20
        assert all(f["train_end"] < f["start"] for f in row["folds"])
    assert result == s.study({k:v[5:] for k,v in data.items()}, SYMBOLS, p.Settings(), {}, **args) | {
        "source_days":71, "source_start":str(data[p.SPY][0].day)}
    page = s.export(result)
    assert page.read_text().count("<svg") == 2
    for group in ("fixed","rolling"):
        ElementTree.parse(page.with_name(group+".svg"))
    with pytest.raises(ValueError, match="共同验证区间不足"):
        s.study(history(55), SYMBOLS, p.Settings(), {}, **args)


def test_neighbor_gap_excludes_diagonals_and_missing():
    from futu_quant_bot.sensitivity import neighbors

    grid = {(0,0):dict(sharpe="1"), (1,0):dict(sharpe=".6"),
            (0,1):dict(sharpe=None), (1,1):dict(sharpe="1.2")}
    neighbors(grid, (0,1), (0,1))
    assert grid[0,0]["gap"] == D(".4")
    assert grid[1,0]["gap"] == D(".5")
    assert grid[0,1]["gap"] is None


def test_sensitivity_flat_fallback_and_conflicting_cli():
    from futu_quant_bot import sensitivity as s

    result = s.study(history(61, flat=True), SYMBOLS, p.Settings(fee=D(0), bps=D(0)),
                     {}, trains=(20,), tests=(20,))
    fold = result["rolling"][0]["folds"][0]
    assert fold["fallback"] and fold["selected"] == "1d_70"
    assert "—" in s.heatmap(result,"fixed")
    for option in ("--walk-forward 252 63", "--dynamic-risk", "--sideways-weight 90"):
        with pytest.raises(SystemExit) as exc:
            main(["portfolio","--symbol",",".join(SYMBOLS),"--start","2023-01-01",
                  "--end","2026-12-24","--sensitivity",*option.split()])
        assert exc.value.code == 2


def test_published_sensitivity_reconciles():
    from futu_quant_bot import sensitivity as s

    docs = Path(__file__).resolve().parents[1]/"docs"
    r = json.loads((docs/"research/sensitivity.json").read_text())
    assert r["digests"] == json.loads((docs/"research/walk.json").read_text())["digests"]
    assert r["days"] == 504 and len(r["original_at_63"]) == 3
    for group, size in (("fixed",25),("rolling",9)):
        assert len(r[group]) == size
        assert (docs/f"assets/sensitivity-{group}.svg").read_text() == s.heatmap(r, group)
        for row in r[group]:
            assert abs(prod(1+D(v) for v in row["blocks"])-1-D(row["total"])) < D("1e-20")
    for row in r["rolling"]:
        assert row["folds"][0]["start"] == r["start"]
        assert row["folds"][-1]["end"] == r["end"]
        assert abs(prod(1+D(f["total"]) for f in row["folds"])-1-D(row["total"])) < D("1e-20")
        for fold in row["folds"]:
            assert list(fold["scores"]) == r["policy_order"]
            assert fold["selected"] == max(fold["scores"],key=lambda k:D(fold["scores"][k]))
