import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

from futu_quant_bot import portfolio as p, store
from futu_quant_bot.__main__ import main
from futu_quant_bot.bars import windows
from futu_quant_bot.domain import Bar

A, B = "US.AAPL", "US.QQQ"
NAMES = [A, B, p.SPY]


def series(prices):
    start = datetime(2025, 1, 27, 21, tzinfo=UTC)
    return [Bar(start+timedelta(days=i), D(x), D(x), D(x), D(x), D(1))
            for i,x in enumerate(prices)]


def fixture_data():
    return {A:series([100,101,100,105,100,120,125]), B:series([80,90,84,92,75,91,90]),
            p.SPY:series([50,51,49,53,55,51,50])}


def test_inverse_cap_and_constant_prices():
    data = fixture_data()
    weights = p.weights(data, D(".40"), True)
    assert abs(sum(weights.values())-1) < D("1e-20")
    assert max(weights.values()) <= D(".4")
    assert weights[B] < weights[p.SPY]
    with pytest.raises(ValueError, match="过低"):
        p.weights(data, D(".30"), True)
    with pytest.raises(ValueError, match="波动率为零"):
        p.weights({A:series([10]*4)}, D(1), True)


def test_shared_settlement_cash_costs_and_liquidity():
    held = {A:0, B:10}
    opening = {A:series([10])[0], B:series([10])[0]}
    settings = p.Settings(fee=D(1), bps=D(10))
    cash, events = p.rebalance(D(0), held, {A:10,B:0}, opening, settings)
    assert [e["symbol"] for e in events] == [B,A]
    assert [e["filled"] for e in events] == [-10,9]
    assert cash == D("7.81") and held == {A:9,B:0}
    assert events[1]["status"] == "cash"
    opening[B] = replace(opening[B],volume=D(0))
    cash, events = p.rebalance(cash, held, {A:9,B:1}, opening, settings)
    assert events[0]["status"] == "volume" and cash == D("7.81")


def test_same_start_no_future_reconciliation():
    cfg = p.Settings(lookback=2)
    data = fixture_data()
    r = p.compare(data, NAMES, cfg)
    assert r == p.compare(data, list(reversed(NAMES)), cfg)
    for method, run in r["runs"].items():
        assert run["daily"][0]["day"] == "2025-01-30"
        assert [x["day"] for x in run["plans"]] == (["2025-01-30"] if method=="spy" else
                                                    ["2025-01-30","2025-02-01"])
        cash = cfg.initial
        for event in run["orders"]:
            cash -= event["price"]*event["filled"]+event["fee"]+event["slippage"]
            assert cash == event["cash"] >= 0
        for i, day in enumerate(run["daily"],3):
            assert day["equity"] == day["cash"] + sum(q*data[s][i].close for s,q in day["shares"].items())
            assert min(day["shares"].values()) >= 0
        assert run["summary"]["net"] == run["daily"][-1]["equity"]-cfg.initial
    data[A][3] = replace(data[A][3],close=D(999),high=D(999))
    later = p.compare(data, NAMES, cfg)
    for key, run in r["runs"].items():
        assert run["plans"][0] == later["runs"][key]["plans"][0]
        assert run["daily"][0]["shares"] == later["runs"][key]["daily"][0]["shares"]
    data[B].pop()
    with pytest.raises(ValueError, match="对齐"):
        p.compare(data, NAMES, cfg)


def test_quarterly_and_drawdown():
    data = fixture_data()
    cfg = p.Settings(lookback=2,frequency="quarterly",fee=D(0),bps=D(0))
    result = p.compare(data,[A,B],cfg)
    assert len(result["runs"]["equal"]["plans"]) == 1
    assert len(result["runs"]["spy"]["orders"]) == 1
    assert result["runs"]["spy"]["summary"]["max_drawdown"] == D(1)-D(9436)/D(10376)
    assert result["runs"]["equal"]["summary"]["annual_vol"] is None
    with pytest.raises(ValueError, match="区间不足"):
        p.compare(data,NAMES,p.Settings())


ARGS = ["portfolio","--symbol",",".join(NAMES),"--start","2025-06-02","--end","2025-07-03"]


@pytest.mark.parametrize("extra", ["--fee NaN","--initial 0","--max-weight 30","--lookback 1",
                                    "--symbol US.AAPL","--symbol US.AAPL,US.AAPL","--enable-paper-orders"])
def test_invalid(extra):
    with pytest.raises(SystemExit) as exc:
        main(ARGS+extra.split())
    assert exc.value.code == 2


def test_cli_read_only_and_alignment(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    db = store.connect()
    times = windows(date(2025,6,2), date(2025,7,3), datetime(2025,7,5,tzinfo=UTC))
    for j, code in enumerate(NAMES):
        data = []
        for stamp in times:
            price = D(90+stamp.day*(j+1))
            data.append(Bar(stamp,price,price,price,price,D(2)))
        store.replace_bars(db,code,data,times)
    db.close()
    path = Path("data/bot.sqlite3")
    before = path.read_bytes()
    assert main(ARGS) == 0
    assert path.read_bytes() == before
    page = Path(capsys.readouterr().out.splitlines()[-1])
    assert "https://" not in page.read_text()
    report = json.loads(page.with_name("portfolio.json").read_text())
    assert report["runs"]["spy"]["daily"][-1]["day"] == "2025-07-03"
    assert len(report["digests"]) == 3
    assert main(ARGS+["--dynamic-risk"]) == 0
    page = Path(capsys.readouterr().out.splitlines()[-1])
    assert "动态等权" in page.read_text()
    dynamic = json.loads(page.with_name("portfolio.json").read_text())
    assert dynamic["runs"]["spy"] == report["runs"]["spy"]
    assert dynamic["risk"]["source"] == p.SPY
    assert path.read_bytes() == before
    db = store.connect()
    with db:
        db.execute("UPDATE bars SET reset=1 WHERE symbol=? AND end=?",(A,times[0].isoformat()))
    assert main(ARGS) == 1
    assert "公司行动" in capsys.readouterr().out
    with db:
        db.execute("DELETE FROM bars WHERE symbol=? AND end=?",(A,times[0].isoformat()))
    assert main(ARGS) == 1
    assert "不完整" in capsys.readouterr().out
    db.close()


def test_drawdown_recovery_and_initial_peak():
    cfg = p.Settings(lookback=2, fee=D(0), bps=D(0))
    data = {p.SPY:series([100,100,100,100,80,90,100,99])}
    s = p.simulate(data, [A,B], "spy", cfg)["summary"]
    assert s["max_drawdown"] == D(".2")
    assert (s["peak_day"], s["trough_day"], s["recovery_day"]) == (
        "2025-01-30", "2025-01-31", "2025-02-02")
    data[p.SPY][3] = replace(data[p.SPY][3], low=D(70), close=D(70))
    s = p.simulate(data, [A,B], "spy", cfg)["summary"]
    assert s["peak_day"] == "initial" and s["max_drawdown"] == D(".3")


def test_published_study():
    from xml.etree import ElementTree
    from examples.portfolio_study import study

    docs = Path(__file__).resolve().parents[1]/"docs"
    published = json.loads((docs/"research/portfolio.json").read_text())
    market = json.loads((docs/"research/market.json").read_text())
    assert published["digests"] == {k:v["digest"] for k,v in market["sources"].items()}
    assert published["days"] == 978
    ElementTree.parse(docs/"assets/portfolio.svg")
    generated, chart = study({s:series([100+((i*j)%11) for i in range(85)])
                              for j,s in enumerate(NAMES,1)},NAMES,{})
    ElementTree.fromstring(chart)
    for sample in (generated,published):
        scenarios = sample["scenarios"]
        assert len(scenarios) == 4
        for case in scenarios:
            assert case["summaries"]["spy"] == scenarios[0]["summaries"]["spy"]
            for entry in case["summaries"].values():
                assert D(entry["net"]) == D(entry["total"])*10000
        for i in (0,2):
            assert scenarios[i]["summaries"]["equal"] == scenarios[i+1]["summaries"]["equal"]


@pytest.mark.parametrize("prices,expected", [
    ([100]*20+[105], "1"), ([100]*21, ".7"), ([100]*20+[95], ".4"),
    ([100]*20+[120], ".2"), ([100]*20+[80], ".2"),
])
def test_spy_budget_boundaries_and_high_vol_priority(prices, expected):
    calendar = series(prices+[101])
    signal = p.risk_schedule(calendar, 21)[21]
    assert signal["as_of"] == str(calendar[20].day)
    assert signal["exposure"] == D(expected)


def test_risk_switch_is_lagged_and_preserves_base_weights():
    data = {s:series([100+(i*j)%7 for i in range(25)]) for j,s in enumerate([A,B],1)}
    data[p.SPY] = series([100]*22+[120,120,120])
    cfg = p.Settings(lookback=5, frequency="quarterly", cap=D(".6"))
    result = p.compare(data, [A,B], cfg, dynamic=True)
    assert {r["daily"][0]["day"] for r in result["runs"].values()} == {str(data[A][21].day)}
    for method in ("equal", "inverse"):
        run = result["runs"]["dynamic_"+method]
        initial, switch = run["plans"]
        assert initial["exposure"] == D(".7")
        assert switch["reason"] == "risk" and switch["day"] == str(data[A][23].day)
        assert switch["base"] == initial["base"]
        assert max(switch["weights"].values()) <= D(".12")
        assert abs(sum(switch["weights"].values())-D(".2")) < D("1e-20")
        assert all(d["cash"] >= 0 for d in run["daily"])
        assert len(result["runs"][method]["plans"]) == 1
    data[p.SPY][22] = replace(data[p.SPY][22], close=D(100), low=D(100))
    changed = p.compare(data, [A,B], cfg, dynamic=True)
    assert changed["risk"]["daily"][:2] == result["risk"]["daily"][:2]
    assert changed["risk"]["daily"][2] != result["risk"]["daily"][2]


def test_risk_study_split_and_frozen_controls():
    from examples.portfolio_risk import study
    from xml.etree import ElementTree

    data = {s:series([100+((i*j)%11) for i in range(85)]) for j,s in enumerate(NAMES,1)}
    generated, svg = study(data, NAMES, {}, data[A][55].day)
    ElementTree.fromstring(svg)
    assert generated["periods"]["late"]["start"] == str(data[A][55].day)
    docs = Path(__file__).resolve().parents[1]/"docs"
    published = json.loads((docs/"research/risk.json").read_text())
    baseline = json.loads((docs/"research/portfolio.json").read_text())
    assert published["digests"] == baseline["digests"]
    for method in p.METHODS:
        assert published["periods"]["full"]["summaries"][method] == baseline["scenarios"][0]["summaries"][method]
    for sample in (generated, published):
        periods = sample["periods"]
        assert periods["full"]["days"] == periods["early"]["days"] + periods["late"]["days"]
        for period in periods.values():
            assert sum(period["budgets"].values()) == period["days"]


@pytest.mark.parametrize("extra", [
    "--confirm-days 3", "--sideways-weight 90", "--dynamic-risk --confirm-days 0",
    "--dynamic-risk --confirm-days 21", "--dynamic-risk --sideways-weight 40",
    "--dynamic-risk --sideways-weight 100",
])
def test_policy_cli_rejects_invalid_options(extra):
    with pytest.raises(SystemExit) as exc:
        main(ARGS+extra.split())
    assert exc.value.code == 2


def test_confirmation_resets_and_high_vol_bypasses_wait(monkeypatch):
    states = ["横盘·低波", "上涨·低波", "上涨·低波", "下跌·低波",
              "上涨·低波", "上涨·低波", "上涨·低波", "上涨·高波",
              "横盘·低波", "横盘·低波", "横盘·低波"]
    def classify(prices):
        return states[int(prices[-1])-120], D(0), D(0)

    monkeypatch.setattr(p.regimes, "classify", classify)
    calendar = series(range(100,132))
    policy = p.RiskPolicy(3, 90)
    schedule = p.risk_schedule(calendar, 21, policy)
    assert [d["exposure"]*100 for d in schedule.values()] == [90]*6+[100]+[20]*3+[90]
    assert [d["streak"] for d in schedule.values()] == [1,1,2,1,1,2,3,1,1,2,3]
    assert p.risk_schedule(calendar[:27], 21, policy) == {i:schedule[i] for i in range(21,27)}
    assert all(d["signal"] == d["exposure"] for d in p.risk_schedule(calendar,21).values())


def test_ratios_short_flat_and_one_year():
    ratios = p.metrics.risk_ratios
    assert all(v is None for v in ratios(D(1), [D(1)]*19, D(0)).values())
    assert ratios(D(1), [D(1)]*20, D(0))["sharpe"] is None
    result = ratios(D(100), [D(90), D(110)]*126, D(2)/11)
    assert result["calmar"] == "0.5500"
    assert result["annual_return"] == "10.000000%"
    assert D(result["sortino"]) > D(result["sharpe"]) > 0


def test_confirmation_study_matches_previous_baselines():
    from examples.portfolio_confirmation import study
    from xml.etree import ElementTree

    data = {s:series([100+((i*j)%11) for i in range(85)]) for j,s in enumerate(NAMES,1)}
    generated, svg = study(data, NAMES, {}, data[A][55].day)
    ElementTree.fromstring(svg)
    docs = Path(__file__).resolve().parents[1]/"docs"
    published = json.loads((docs/"research/confirmation.json").read_text())
    previous = json.loads((docs/"research/risk.json").read_text())
    assert published["digests"] == previous["digests"]
    for name, period in published["periods"].items():
        for method, outcome in period["cases"]["1d_70"]["outcomes"].items():
            prior = previous["periods"][name]["summaries"][method]
            assert prior == {k:outcome[k] for k in prior}
    for sample in (generated, published):
        for period in sample["periods"].values():
            cases = period["cases"]
            assert set(cases) == {"1d_70","3d_70","1d_90","3d_90"}
            assert cases["1d_70"]["waiting_days"] == cases["1d_90"]["waiting_days"] == 0
            assert cases["3d_70"]["waiting_days"] == cases["3d_90"]["waiting_days"]
