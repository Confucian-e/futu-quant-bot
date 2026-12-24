from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from futu_quant_bot import store
from futu_quant_bot.__main__ import main
from futu_quant_bot.adapters.futu import Reader
from futu_quant_bot.bars import normalize, windows
from futu_quant_bot.domain import Halt, NY, STEP
from futu_quant_bot.sessions import market_states, series_key

NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize("day,first_hour,last_hour,count", [
    (date(2025, 3, 7), 9, 1, 192),
    (date(2025, 3, 10), 8, 0, 192),
    (date(2025, 7, 3), 8, 21, 156),
    (date(2025, 12, 24), 9, 22, 156),
])
def test_extended_calendar(day, first_hour, last_hour, count):
    times = windows(day, day, NOW, "ETH")
    assert len(times) == count
    assert times[0].hour == first_hour and times[0].minute == 5
    assert times[-1].hour == last_hour and times[-1].minute == 0
    assert all(t.astimezone(NY).date() == day for t in times)
    with pytest.raises(ValueError, match="未收市"):
        windows(day, day, times[-1]-STEP, "ETH")


@pytest.mark.parametrize("stamp, expected", [
    ("2025-07-03 03:59", None), ("2025-07-03 04:00", "PRE_MARKET_BEGIN"),
    ("2025-07-03 09:30", "MORNING"), ("2025-07-03 13:00", "AFTER_HOURS_BEGIN"),
    ("2025-07-03 17:00", None), ("2025-07-04 10:00", None),
    ("2025-07-07 16:00", "AFTER_HOURS_BEGIN"), ("2025-07-07 20:00", None),
])
def test_market_boundaries(stamp, expected):
    now = datetime.fromisoformat(stamp).replace(tzinfo=NY)
    states = market_states(now, "ETH")
    if expected:
        assert expected in states
    else:
        assert not states
    assert bool(market_states(now, "RTH")) == (expected == "MORNING")


def test_cache_and_reset_are_isolated(tmp_path):
    day = date(2025, 7, 3)
    db = store.connect(tmp_path/"cache.db")
    for mode, price in [("RTH", 100), ("ETH", 101)]:
        times = windows(day, day, NOW, mode)
        rows = [[t.astimezone(NY).strftime("%Y-%m-%d %H:%M:%S"), price, price, price, price, 1]
                for t in times]
        bars = normalize(rows, [str(day)], times, NOW)
        assert bars[0].reset and sum(b.reset for b in bars) == 1
        store.replace_bars(db, "US.AAPL", bars, times, series_key(mode))
    for mode, price in [("RTH", 100), ("ETH", 101)]:
        times = windows(day, day, NOW, mode)
        bars = store.load_bars(db, "US.AAPL", times, series_key(mode))
        assert len(bars) == len(times) and all(b.close == price for b in bars)
    db.close()


@pytest.mark.parametrize("hour,state", [(8, "PRE_MARKET_BEGIN"), (18, "AFTER_HOURS_BEGIN")])
def test_outside_regular_hours_requires_recent_ticker(hour, state):
    sdk = SimpleNamespace(RET_OK=0, UserInfoField=SimpleNamespace(QOTRIGHT=4))
    quote = Mock()
    reader = Reader(sdk, quote, Mock(), 123, "US.AAPL", "ETH")
    now = datetime(2025, 6, 2, hour, 20, tzinfo=NY)
    quote.get_global_state.return_value = 0, dict(
        qot_logined=True, trd_logined=True, timestamp=now.timestamp(), market_us=state)
    quote.get_market_state.return_value = 0, pd.DataFrame([dict(code=reader.symbol, market_state=state)])
    quote.get_user_info.return_value = 0, dict(us_qot_right="LV2")
    quote.get_stock_quote.return_value = 0, pd.DataFrame([dict(
        code=reader.symbol, suspension=False, sec_status="NORMAL", price_spread=0.01,
        data_date="2025-05-30", data_time="16:00:00")])
    for age in [0, 31]:
        tick = (now-timedelta(seconds=age)).strftime("%Y-%m-%d %H:%M:%S.%f")
        quote.get_rt_ticker.return_value = 0, pd.DataFrame([dict(code=reader.symbol, time=tick, price=100)])
        if age:
            with pytest.raises(Halt, match="延迟"):
                reader.market(now)
        else:
            assert reader.market(now) == Decimal("0.01")
    reader.mode = "RTH"
    with pytest.raises(Halt, match="交易时段"):
        reader.market(now)


@pytest.mark.parametrize("mode", ["ALL", "OVERNIGHT"])
def test_no_night(mode):
    with pytest.raises(SystemExit) as exc:
        main(["observe", "--symbol", "US.AAPL", "--session", mode])
    assert exc.value.code == 2


@pytest.mark.parametrize("stamp,mode,accepted", [
    ("2025-07-03 04:05", "ETH", True),
    ("2025-07-03 04:05", "RTH", False),
    ("2025-07-03 09:30", "ETH", True),
    ("2025-07-03 13:00", "ETH", True),
    ("2025-07-03 13:00", "RTH", False),
    ("2025-07-03 16:55", "ETH", True),
    ("2025-07-03 17:00", "ETH", False),
    ("2025-07-03 20:05", "ETH", False),
])
def test_online_window_confirmation(tmp_path, stamp, mode, accepted):
    from threading import Event
    from futu_quant_bot.domain import Balance
    from futu_quant_bot.engine import Consumer, Observer

    end = datetime.fromisoformat(stamp).replace(tzinfo=NY).astimezone(UTC)
    day = end.astimezone(NY).date()
    times = windows(day - timedelta(days=1), day, NOW, mode)
    rows = [[t.astimezone(NY).strftime("%Y-%m-%d %H:%M:%S"),100,100,100,100,1]
            for t in times if t <= end]
    gateway = Mock(mode=mode, symbol="US.AAPL", lost=Event())
    gateway.history.return_value = dict(rows=rows,resets=[])
    gateway.balance.return_value = Balance(Decimal(0), Decimal(0), Decimal(1000))
    gateway.orders.return_value = []
    gateway.market.return_value = Decimal("0.01")
    db = store.connect(tmp_path/"bot.db")
    db.execute("CREATE TABLE inputs(run_id,stamp,digest,price,warmup)")
    observer = Observer(db, gateway, "example", Event())
    consumer = Consumer(observer, end-STEP, lambda: end+timedelta(seconds=1))
    for _ in range(2):
        consumer.push((end+STEP).astimezone(NY).strftime("%Y-%m-%d %H:%M:%S"))
    assert db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == int(accepted)
    if accepted:
        assert db.execute("SELECT DISTINCT series FROM bars").fetchall() == [(series_key(mode),)]
    else:
        gateway.history.assert_not_called()
    db.close()
