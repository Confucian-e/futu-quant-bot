import csv
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from futu_quant_bot.__main__ import main
from futu_quant_bot.store import connect, replace_bars
from test_research import ARGS, bars


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = bars([100]*20 + [101, 99, 99, 98] + [100]*54)
    db = connect()
    replace_bars(db, "US.AAPL", data, [b.end for b in data])
    yield db
    db.close()


def test_storage_equivalence_and_inventory(library, capsys):
    db = library
    summaries = []
    for mode in ("full", "trades", "summary"):
        assert main(ARGS + ["--storage", mode, "--batch", "smoke"]) == 0
        rid, summary = db.execute("SELECT run_id,summary FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
        summaries.append(summary)
        def count(table):
            return db.execute(f"SELECT count(*) FROM {table} WHERE run_id=?", (rid,)).fetchone()[0]
        assert count("positions") == (78 if mode == "full" else 0)
        for table in ("orders", "replay_fills", "order_events", "decisions"):
            assert bool(count(table)) == (mode != "summary")
        assert main(["report", "--run-id", rid, "--details"]) == int(mode == "summary")
        if mode != "full":
            for flag in ("--monthly", "--yearly", "--chart", "--curve", "--trades-chart"):
                assert main(["report", "--run-id", rid, flag]) == 1
    assert len(set(summaries)) == 1
    db.execute("INSERT INTO runs VALUES('private', ?, '', '{}')",
               (json.dumps(dict(mode="paper", account="secret", batch="smoke")),))
    db.commit()
    for fmt in ("csv", "json"):
        capsys.readouterr()
        assert main(["experiments", "--batch", "smoke", "--export", fmt]) == 0
        output = capsys.readouterr().out
        assert "重复配置与行情 2" in output
        path = Path(output.splitlines()[-1])
        assert "secret" not in path.read_text()
        with path.open() as f:
            records = list(csv.DictReader(f)) if fmt == "csv" else json.load(f)
        assert len(records) == 3 and records[2]["duplicate_of"] == records[0]["run_id"]

    assert main(["experiments", "--batch", "smoke", "--export", "sqlite"]) == 0
    with closing(sqlite3.connect(capsys.readouterr().out.splitlines()[-1])) as archive:
        assert archive.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 3
        assert archive.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 78
        assert not archive.execute("SELECT * FROM bars").fetchall()
    assert db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 4


def test_macd_grid(library):
    assert main(ARGS + ["--macd-grid", "6,8", "20,22", "5,7"]) == 0
    assert library.execute("SELECT COUNT(DISTINCT config) FROM runs").fetchone()[0] == 8
    assert not library.execute("SELECT * FROM positions").fetchall()


@pytest.mark.parametrize("args", ["--macd-grid 5,5 20 9", "--macd-grid 5 4 9",
                                  "--macd-grid 5 20 9 --compare", "--batch =bad",
                                  "--macd-grid 5 20 9 --strategy ema", "--macd-grid 5 x 9"])
def test_invalid_batch(args):
    with pytest.raises(SystemExit) as exc:
        main(ARGS + args.split())
    assert exc.value.code == 2


def test_trade_viewer(library, capsys):
    assert main(ARGS + ["--fee", "0.25"]) == 0
    rid = library.execute("SELECT run_id FROM runs").fetchone()[0]
    args = ["report", "--run-id", rid, "--trades-chart"]
    capsys.readouterr()
    assert main(args) == 0
    page = Path(capsys.readouterr().out.strip()).read_text()
    assert "https://" not in page and "本笔净盈亏 -2.50" in page
    assert page.index("信号 BUY") < page.index("成交 BUY")
    with library:
        library.execute("UPDATE bars SET volume='2'")
    assert main(args) == 1
    assert "摘要不符" in capsys.readouterr().out
    with library:
        library.execute("UPDATE runs SET config=?", (json.dumps(dict(mode="observe")),))
    assert main(args) == 1


def test_published_macd_study():
    from decimal import Decimal
    from xml.etree import ElementTree

    from examples.macd_charts import figures
    from examples.macd_study import GRID, TRAIN, TEST

    docs = Path(__file__).resolve().parents[1] / "docs"
    study = json.loads((docs/"research/macd.json").read_text())
    assert study["digest"] in (docs/"research/results.md").read_text()
    assert [tuple(c["params"]) for c in study["grid"]] == GRID
    assert len(GRID) == 245 and len(study["validation"]) == 11
    assert len(study["stress"]) == 9
    assert all(c["full"]["days"] == 999 for c in study["grid"])
    baseline = next(r for r in study["grid"] if r["params"] == [12, 26, 9])
    assert all(baseline["full"][key] == study["stress"][1][key] for key in baseline["full"])
    assert TRAIN == 252
    for i, fold in enumerate(study["validation"]):
        winner = max(study["grid"], key=lambda c: Decimal(c["train"][i]))
        assert fold["params"] == winner["params"]
        assert fold["train"] == winner["train"][i]
        assert fold["end"] < fold["split"]
        if i:
            assert study["validation"][i-1]["stop"] < fold["split"]
        assert all(fold[k]["days"] == TEST for k in ("selected", "default", "hold"))
    for name, content in figures(study).items():
        ElementTree.fromstring(content)
        assert (docs/f"assets/{name}.svg").read_text() == content


def test_grid_matches_research_and_enforces_limit(library):
    from examples.macd_study import GRID
    grid = ["6,8,10,12,14,16,18", "20,22,24,26,28,30,32", "5,7,9,11,13"]
    assert main(ARGS + ["--macd-grid", *grid]) == 0
    configs = library.execute("SELECT config FROM runs ORDER BY rowid")
    assert [tuple(json.loads(raw)["parameters"].values()) for raw, in configs] == GRID
    with pytest.raises(SystemExit):
        main(ARGS + ["--macd-grid", *grid[:2], "2,3,4,5,6,7,8,9,10,11,12"])


def test_trade_chart_keyboard_payload_and_cancellation(library, capsys):
    from dataclasses import replace
    from decimal import Decimal
    data = bars([100]*20 + [101] + [102]*57)
    data[21] = replace(data[21], low=Decimal(102), open=Decimal(102))
    replace_bars(library, "US.AAPL", data, [b.end for b in data])
    assert main(ARGS) == 0
    rid = library.execute("SELECT run_id FROM runs").fetchone()[0]
    capsys.readouterr()
    assert main(["report", "--run-id", rid, "--trades-chart"]) == 0
    page = Path(capsys.readouterr().out.strip()).read_text()
    rows, _ = json.JSONDecoder().raw_decode(page.split("const rows=")[1])
    assert "信号 BUY" in rows[20][-1][-1]
    assert rows[21][-1] == ["撤销 BUY"]
    assert all(row[5] == 0 for row in rows)
