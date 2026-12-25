import json
from itertools import product
from uuid import uuid4

import pytest

from examples.interval_report import COSTS, END, INTERVALS, START, STRATEGIES, collect, render
from futu_quant_bot.research import DEFAULTS
from futu_quant_bot.store import connect


def test_matrix_audit_and_render(tmp_path):
    db = connect(tmp_path/"example.db")
    ids = []
    for interval, strategy, (fee, slip) in product(INTERVALS, STRATEGIES, COSTS):
        rid = uuid4().hex
        ids.append(rid)
        cfg = dict(symbol="US.AAPL", series="5m/RTH/NONE", start=START, end=END,
                   initial="10000", shares=10, fill="touch", execution="v3", commission="0",
                   minimum="0", platform="0", interval=interval, strategy=strategy,
                   parameters=DEFAULTS[STRATEGIES[strategy].lower()], fee=fee, slippage_bps=slip)
        s = dict(gaps=0, filled=0, fees="0", slippage="0", realized="0", unrealized="0",
                 net="0", bars=48)
        db.execute("INSERT INTO runs VALUES(?,?,?,?)", (rid,json.dumps(cfg),"same",json.dumps(s)))
        db.executemany("INSERT INTO positions VALUES(?,?,0,'10000','10000')", [
            (rid, f"{y}-{m:02d}-10T20:00:00+00:00") for y in range(2023,2027) for m in range(1,13)])
    data = collect(db, ids)
    assert len(data["rows"]) == 90 and len(data["rows"][0]["curve"]) == 48
    page = render(data)
    assert "__DATA__" not in page and "https://" not in page
    assert ids[0] in page and ids[-1] in page
    with pytest.raises(ValueError, match="重复"):
        collect(db, ids[:1]*2)
    with pytest.raises(ValueError, match="90"):
        collect(db, ids[:-1])
    db.execute("UPDATE runs SET digest='other' WHERE run_id=?", (ids[0],))
    with pytest.raises(ValueError, match="摘要"):
        collect(db, ids)
    db.execute("UPDATE runs SET config=? WHERE run_id=?", ('{"mode":"paper"}', ids[0]))
    with pytest.raises(ValueError, match="离线"):
        collect(db, ids)
    db.close()
