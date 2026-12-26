from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from threading import Event
from unittest.mock import Mock

import pytest

from futu_quant_bot import engine, store
from futu_quant_bot.__main__ import main
from futu_quant_bot.adapters.futu import Reader
from futu_quant_bot.domain import Balance, Halt, STEP
from futu_quant_bot.replay import simulate
from futu_quant_bot.risk import action_for
from test_replay import series

ZERO = Balance(D(0), D(0), D(10000))


@pytest.fixture
def feed(tmp_path, monkeypatch):
    bars = series(101, 102)
    db = store.connect(tmp_path/"bot.db")
    db.execute("CREATE TABLE inputs(run_id,stamp,digest,price,warmup)")
    gateway = Mock(lost=Event(), mode="RTH", symbol="US.AAPL")
    gateway.orders.return_value = []
    gateway.balance.return_value = ZERO
    gateway.market.return_value = D("0.01")
    observer = engine.Observer(db, gateway, "observe", Event())
    monkeypatch.setattr(engine, "recent", lambda g, end: [b for b in bars if b.end <= end])
    end = bars[20].end
    yield engine.Consumer(observer, end-STEP, lambda: end+timedelta(seconds=2)), bars
    db.close()


def test_observe_matches_replay_and_ignores_duplicates(feed):
    consumer, bars = feed
    for key in ("11:15", "11:20", "11:25", "11:25", "11:20", "11:30"):
        consumer.push("2025-06-02 " + key)
    db = consumer.session.db
    assert db.execute("SELECT stamp,signal,target,action FROM decisions").fetchall() == [
        simulate(bars, D(0)).decisions[20]]
    assert not hasattr(Reader, "submit") and not hasattr(Reader, "cancel")
    assert db.execute("SELECT count(*) FROM orders").fetchone()[0] == 0


def test_no_catchup(feed):
    consumer,bars = feed
    end = bars[20].end
    consumer.now = lambda: end + timedelta(seconds=31)
    consumer.push("2025-06-02 11:20")
    engine.Consumer(consumer.session, end, lambda: end).push("2025-06-02 11:20")
    consumer.session.stop.set()
    consumer.now = lambda: end
    consumer.push("2025-06-02 11:20")
    assert not consumer.session.gateway.orders.called


def test_queue_overflow(feed):
    consumer,_ = feed
    consumer.session.gateway.lost.set()
    with pytest.raises(Halt):
        consumer.push("2025-06-02 11:20")
    assert not consumer.session.db.execute("SELECT * FROM decisions").fetchall()


def test_missing_account(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FUTU_SIM_ACC_ID", raising=False)
    with pytest.raises(SystemExit) as exc:
        main(["observe", "--symbol", "US.AAPL"])
    assert exc.value.code == 2


def test_online_calendar_and_fractional_volume(tmp_path):
    from futu_quant_bot.bars import windows
    from futu_quant_bot.domain import NY

    end = datetime(2025,7,3,16,55,tzinfo=UTC)
    previous = end.date()-timedelta(days=1)
    times = windows(previous,end.date(),end+STEP)
    rows = [[t.astimezone(NY).strftime("%Y-%m-%d %H:%M:%S"),100,101,99,100,1.234567]
            for t in times]
    g = Mock(mode="RTH")
    g.history.return_value = dict(rows=rows,resets=[])
    bars = engine.recent(g,end)
    assert bars[-1].volume == D("1.234567")
    db = store.connect(tmp_path/"bars.db")
    store.replace_bars(db,"US.AAPL",bars,times[:-1])
    assert store.load_bars(db,"US.AAPL",times[:-1]) == bars
    db.close()
    with pytest.raises(Halt):
        engine.recent(g,end+STEP)
    rows.pop(10)
    with pytest.raises(Halt):
        engine.recent(g,end)


def test_limits():
    assert action_for(1,0,0,D(99),D(100),0) == "cash"
    assert action_for(0,1,0,D(99),D(100),0) == "sellable"
    assert action_for(1,0,0,D(100),D(100),0,pending=True) == "pending"
    for target in (-1, 2, 0.5):
        assert action_for(target,0,0,D(100),D(100),0) == "quantity"
