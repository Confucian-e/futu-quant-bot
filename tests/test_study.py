import json
from datetime import UTC, date, datetime
from decimal import Decimal as D

import pytest

from futu_quant_bot.__main__ import main
from futu_quant_bot.bars import windows
from futu_quant_bot.domain import Bar
from futu_quant_bot.store import connect, replace_bars
from futu_quant_bot.study import holdout, monthly

NOW = datetime(2026, 1, 3, tzinfo=UTC)
ARGS = ["--symbol", "US.AAPL", "--start", "2025-06-02", "--end", "2025-06-04"]


def fixture_bars():
    times = windows(date(2025,6,2), date(2025,6,4), NOW)
    return [Bar(t, D(100), D(110), D(90), D(100+i//78), 1) for i,t in enumerate(times)]


def test_plan_and_holdout(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("futu_quant_bot.commands.current_time", lambda: NOW)
    db = connect()
    data = fixture_bars()
    times = [b.end for b in data]
    replace_bars(db, "US.AAPL", data[78:156], times)
    assert main(["coverage", *ARGS]) == 1
    plan = capsys.readouterr().out
    assert plan.count(" fetch ") == 2 and "2025-06-03" not in plan
    assert main(["replay", *ARGS, "--compare", "--split", "2025-06-04"]) == 1
    assert not db.execute("SELECT * FROM runs").fetchall()
    replace_bars(db, "US.AAPL", data, times)
    assert main(["coverage", *ARGS]) == 0
    assert main(["replay", *ARGS, "--compare", "--split", "2025-06-04"]) == 0
    cfg, summary = db.execute("SELECT config,summary FROM runs").fetchone()
    cfg = json.loads(cfg)
    assert cfg["start"] == "2025-06-04" and cfg["training"]["end"] == "2025-06-03"
    assert cfg["strategy"] == "HOLD-v1" and json.loads(summary)["bars"] == 78
    assert db.execute("SELECT quantity FROM positions ORDER BY stamp LIMIT 1").fetchone() == (0,)
    db.close()


def test_selection_does_not_use_future():
    from dataclasses import replace
    data = fixture_bars()
    cases = [("sma", {}), ("hold", {})]
    split = date(2025,6,4)
    def choose(series):
        return holdout(series, split, cases, D(0), 1, D(0))[1:]
    assert choose(data) == choose(data[:156]+[replace(b, close=D(90)) for b in data[156:]])
    with pytest.raises(ValueError):
        choose(data[:156])


def test_monthly_ny_and_overnight(tmp_path, capsys):
    db = connect(tmp_path/"monthly.db")
    db.executemany("INSERT INTO positions VALUES('a',?,1,'0',?)", [
        ("2025-02-01T00:30:00+00:00", "110"),
        ("2025-02-03T16:30:00+00:00", "99"),
        ("2025-02-03T16:35:00+00:00", "121")])
    monthly(db, "a", "100")
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].startswith("2025-01 | 100 | 110")
    assert lines[2] == "2025-02 | 110 | 121 | 11 | 10.000000% | 10.000000%"
    db.close()


def test_dynamic_entry_and_exit():
    from dataclasses import replace
    from futu_quant_bot.replay import simulate
    data = fixture_bars()[:24]
    data[20:] = [replace(b, close=D(p)) for b,p in zip(data[20:], [101,99,99,98])]
    result = simulate(data, D("1"), allocation=50, slippage_bps=D(10))
    assert result.decisions[20][2] == 49
    assert result.positions[21][1] == 49
    assert result.positions[-1][1] == 0
    assert D(result.summary["net"]) == D("-109.8")
    small = simulate(data, D(1), allocation=1, name="hold")
    assert small.decisions[0][-1] == "cash"
    assert small.positions[21][1] == 0 and small.positions[22][1] == 1


def test_walk_forward(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("futu_quant_bot.commands.current_time", lambda: NOW)
    db = connect()
    data = fixture_bars()
    replace_bars(db, "US.AAPL", data, [b.end for b in data])
    assert main(["replay", *ARGS, "--walk-forward", "1", "1", "--compare", "--allocation", "25"]) == 0
    runs = [json.loads(c) for c, in db.execute("SELECT config FROM runs ORDER BY rowid")]
    assert len(runs) == 2
    assert runs[0]["end"] == runs[1]["training"]["start"] == "2025-06-03"
    assert all(c["training"]["end"] < c["start"] == c["end"] for c in runs)
    assert all(c["allocation"] == 25 for c in runs)
    db.close()


def test_bootstrap(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    db = connect()
    with db:
        db.execute("""INSERT INTO runs VALUES('r','{"initial":"100"}','x','{}')""")
        db.executemany("INSERT INTO positions VALUES('r',?,0,'100','100')",
                       [(f"2025-01-{i:02}T18:00:00+00:00",) for i in range(1,21)])
    args = ["report", "--run-id", "r", "--monte-carlo", "100", "--seed", "0"]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "亏损路径占比 0.00%" in out and "P95 0.0000%" in out
    assert main(args) == 0 and capsys.readouterr().out == out
    with db:
        db.execute("DELETE FROM positions WHERE rowid=1")
    assert main(args) == 1
    db.close()


def test_batch_and_dashboard(tmp_path, monkeypatch, capsys):
    from pathlib import Path
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("futu_quant_bot.commands.current_time", lambda: NOW)
    db = connect()
    data = fixture_bars()
    times = [bar.end for bar in data]
    args = ["replay", "--symbol", "US.AAPL,US.MSFT", *ARGS[2:]]
    replace_bars(db, "US.AAPL", data, times)
    assert main(args) == 1
    assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
    replace_bars(db, "US.MSFT", data, times)
    assert main(args) == 0
    assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 2
    with db:
        db.execute("""INSERT INTO runs VALUES('private','{"mode":"paper"}','','{}')""")
    capsys.readouterr()
    assert main(["dashboard"]) == 0
    page = Path(capsys.readouterr().out.strip()).read_text()
    assert "US.MSFT" in page and "US.AAPL" in page and "private" not in page
    assert "https://" not in page
    db.close()


def test_reject_overlap_even_if_each_slice_is_sorted():
    from futu_quant_bot.study import folds
    data = fixture_bars()
    mixed = data[:78] + data[156:] + data[78:156]
    with pytest.raises(ValueError, match="乱序"):
        list(folds(mixed, 1, 1))
    with pytest.raises(ValueError, match="乱序"):
        holdout(mixed, date(2025, 6, 4), [("hold", {})], D(0), 1, D(0))


def test_every_fold_isolated_from_validation_with_costs():
    from dataclasses import replace
    from futu_quant_bot.research import DEFAULTS
    from futu_quant_bot.study import folds

    cases = list(DEFAULTS.items())
    for block, split in folds(fixture_bars(), 1, 1):
        changed = [replace(b, close=D("90.005")) if b.day >= split else b for b in block]
        def train(series):
            return holdout(series, split, cases, D("0.50"), 1, D(2), 25)[1:]
        winner, info = train(block)
        assert (winner, info) == train(changed)
        assert len(info["ranking"]) == 6
        assert winner[0] == "sma"  # No trades beats the cost of entering hold.
        assert D(info["ranking"][-1]["net"]) < 0
