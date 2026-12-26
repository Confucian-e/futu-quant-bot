from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from futu_quant_bot import store
from futu_quant_bot.__main__ import main
from futu_quant_bot.adapters.futu import SimGateway
from futu_quant_bot.domain import Balance, Halt, STEP
from futu_quant_bot.orders import exclusive
from futu_quant_bot.paper import Paper
from futu_quant_bot.risk import TICK
from test_replay import series


class Fake:
    mode = "RTH"
    symbol = "US.AAPL"
    connection = (1,2)

    def __init__(self):
        self.lost = Event()
        self.rows = []
        self.history = []
        self.sent = []
        self.cancelled = []
        self.qty = D(0)
        self.cash = D(1000)
        self.drop = False
        self.unknown = False
        self.cancel_status = "CANCELLED_ALL"
        self.early = False

    def connection_ids(self):
        return self.connection

    def market(self, now):
        return TICK

    def verify(self):
        pass

    def balance(self):
        return Balance(self.qty,self.qty,self.cash)

    def orders(self,history=False,**kwargs):
        return self.history if history else self.rows

    def submit(self,tag,side,price):
        self.sent.append(tag)
        if not self.unknown:
            self.rows.append(dict(order_id=str(len(self.sent)), remark=tag, trd_side=side,
                                  order_type="NORMAL", qty=1, price=price, order_status="SUBMITTED",
                                  dealt_qty=0, dealt_avg_price=0,code=self.symbol))
        if self.early:
            self.fill()
        if self.drop:
            raise TimeoutError
        return str(len(self.sent))

    def fill(self,q="1"):
        self.qty = D(q)
        self.rows[-1].update(order_status="FILLED_ALL" if self.qty == 1 else "FILLED_PART",
                             dealt_qty=q,dealt_avg_price="100.87")

    def cancel(self,oid):
        self.cancelled.append(oid)
        if self.cancel_status == "FILLED_ALL":
            self.fill()
        elif self.cancel_status is None:
            raise TimeoutError
        else:
            self.rows[-1]["order_status"] = self.cancel_status


@pytest.fixture
def setup(tmp_path):
    db = store.connect(tmp_path/"bot.db")
    gateway = Fake()
    bar = series(101)[-1]
    now = [bar.end+timedelta(seconds=1)]
    def start(run="one"):
        return Paper(db,gateway,run,Event(),"alias",enabled=True,now=lambda:now[0])
    session = start()
    session.snapshot(now[0])
    yield session, gateway, bar, now, start
    db.close()


def buy(session, gateway, bar):
    session.execute(bar,"BUY",gateway.balance(),TICK)


def test_restart_after_lost_response(setup):
    session, g, bar, now, start = setup
    g.drop = True
    buy(session,g,bar)
    assert session.journal.position() == 0
    assert session.journal.outstanding().oid == "1"
    g.fill()
    g.history, g.rows = g.rows, []
    restarted = start("two")
    assert restarted.snapshot(now[0])[0].position == 1
    with pytest.raises(Halt):
        restarted.journal.reserve(bar,"SELL")
    assert len(g.sent) == 1


def test_unknown_blocks_new_and_never_cancels_by_guess(setup):
    session,g,bar,now,start = setup
    g.drop = g.unknown = True
    with pytest.raises(Halt):
        buy(session,g,bar)
    assert session.journal.outstanding().status == "UNKNOWN"
    with pytest.raises(Halt):
        start().snapshot(now[0])
    with pytest.raises(Halt):
        session.finish()
    assert len(g.sent) == 1 and not g.cancelled


def test_crash_after_reservation(setup):
    session,g,bar,now,start = setup
    session.journal.reserve(bar,"BUY")
    with pytest.raises(Halt):
        start().snapshot(now[0])
    assert not g.sent


def test_partial_repeated_and_late(setup):
    session,g,bar,now,_ = setup
    buy(session,g,bar)
    for qty in ("0.5","0.5","0.25","0.75"):
        g.fill(qty)
        session.journal.reconcile(g,now[0])
    assert session.journal.position() == D("0.75")
    assert session.db.execute("SELECT count(*) FROM updates WHERE status='FILLED_PART'").fetchone()[0] == 2
    g.cancel_status = "CANCELLED_PART"
    session.finish()
    assert session.journal.position() == D("0.75")
    assert session.journal.outstanding() is None


@pytest.mark.parametrize("race", [True, False])
def test_expiry_and_cancel_race(setup,race):
    session,g,bar,now,_ = setup
    buy(session,g,bar)
    if race:
        g.cancel_status = "FILLED_ALL"
    now[0] = bar.end+STEP
    session.poll(now[0])
    session.finish()
    assert g.cancelled == ["1"]
    assert session.journal.position() == int(race)
    assert not session.journal.outstanding()


def test_failed_cancel(setup):
    session,g,bar,now,_ = setup
    buy(session,g,bar)
    g.cancel_status = None
    with pytest.raises(Halt):
        session.finish()
    assert session.journal.outstanding().status == "CANCEL_REQUESTED"


def test_early_fill(setup):
    session,g,bar,now,_ = setup
    g.early = True
    buy(session,g,bar)
    assert session.journal.position() == 1
    assert session.journal.outstanding() is None
    session.finish()
    assert not g.cancelled


def test_manual_order_and_position(setup):
    session,g,bar,now,_ = setup
    g.qty = D(1)
    with pytest.raises(Halt,match="持仓差异"):
        session.snapshot(now[0])
    g.qty = D(0)
    g.rows = [dict(order_status="SUBMITTED",order_id="other")]
    with pytest.raises(Halt,match="外部"):
        buy(session,g,bar)
    session.finish()
    assert not g.sent and not g.cancelled


def test_durable_limit_and_lock(setup,tmp_path):
    session,g,bar,now,start = setup
    for i in range(10):
        intent = session.journal.reserve(replace(bar,end=bar.end+STEP*i),"BUY")
        session.journal.record(intent,now[0],"FAILED")
    journal = start("two").journal
    with pytest.raises(Halt):
        journal.reserve(replace(bar,end=bar.end+STEP*10),"BUY")
    assert journal.daily(bar.day+timedelta(days=1)) == 0
    with exclusive("alias",g.symbol,tmp_path):
        with pytest.raises(Halt):
            with exclusive("alias",g.symbol,tmp_path):
                pytest.fail("duplicate process")


@pytest.mark.parametrize("reason", ["stop","cash","late","disconnect","overflow","tick"])
def test_no_write_on_unsafe_state(setup,reason):
    session,g,bar,now,_ = setup
    if reason == "stop":
        session.stop.set()
    elif reason == "cash":
        g.cash = D(10)
    elif reason == "late":
        now[0] += timedelta(seconds=30)
    elif reason == "disconnect":
        g.connection_ids = lambda: (3,4)
    elif reason == "overflow":
        g.lost.set()
    else:
        g.market = lambda _: D("0.05")
    with pytest.raises(Halt):
        buy(session,g,bar)
    assert not g.sent


@pytest.mark.parametrize("args", [
    ["--symbol","US.AAPL"], ["--symbol","US.AAPL","--enable-paper"],
    ["--symbol","US.TSLA","--enable-paper-orders"],
])
def test_paper_cli_denies_by_default(monkeypatch,args):
    monkeypatch.setenv("FUTU_SIM_ACC_ID","123")
    monkeypatch.setenv("ENABLE_PAPER_ORDERS","true")
    with pytest.raises(SystemExit) as error:
        main(["paper",*args])
    assert error.value.code == 2


@pytest.mark.parametrize("mode", ["RTH", "ETH"])
def test_all_calls_scoped_to_simulated_account(mode):
    sdk = SimpleNamespace(
        TrdEnv=SimpleNamespace(SIMULATE="SIMULATE"), TrdSide=SimpleNamespace(BUY="BUY",SELL="SELL"),
        TimeInForce=SimpleNamespace(DAY="DAY"), Session=SimpleNamespace(RTH="RTH",ETH="ETH"),
        OrderType=SimpleNamespace(NORMAL="NORMAL"),Currency=SimpleNamespace(USD="USD"),
        ModifyOrderOp=SimpleNamespace(CANCEL="CANCEL"))
    trade = Mock()
    trade.place_order.return_value = 0,pd.DataFrame([dict(order_id="998")])
    trade.modify_order.return_value = 0,None
    trade.accinfo_query.return_value = 0,pd.DataFrame([dict(currency="USD",cash=200,frozen_cash=50)])
    trade.position_list_query.return_value = trade.order_list_query.return_value = (0,pd.DataFrame())
    trade.history_order_list_query.return_value = 0,pd.DataFrame()
    g = SimGateway(sdk,Mock(),trade,123,"US.AAPL",mode)
    assert g.balance().cash == 150
    g.orders()
    g.orders(True,"2025-06-02","2025-06-02")
    g.submit("tag","BUY",D("101"))
    g.cancel("998")
    for method in (trade.place_order,trade.modify_order,trade.accinfo_query,
                   trade.order_list_query,trade.history_order_list_query,trade.position_list_query):
        method.assert_called_once()
        assert method.call_args.kwargs["acc_id"] == 123
        assert method.call_args.kwargs["trd_env"] == "SIMULATE"
    params = trade.place_order.call_args.kwargs
    assert params["qty"] == 1 and params["session"] == mode
    assert params["fill_outside_rth"] is (mode == "ETH")
    assert params["time_in_force"] == "DAY" and params["order_type"] == "NORMAL"
    assert trade.modify_order.call_args.kwargs["modify_order_op"] == "CANCEL"
    trade.unlock_trade.assert_not_called()


def test_paper_consumer_two_sides_and_report(setup,monkeypatch,capsys):
    import json
    from futu_quant_bot import engine
    from futu_quant_bot.report import report

    session,g,bar,now,_ = setup
    db = session.db
    cfg = dict(mode="paper", symbol=g.symbol, account="alias", strategy="SMA5/20-v1", snapshot_version=1,
               started=now[0].isoformat())
    db.execute("CREATE TABLE inputs(run_id,stamp,digest,price,warmup)")
    db.execute("INSERT INTO runs VALUES(?,?,?,?)", ("one",json.dumps(cfg),"","{}"))
    bars = series(101,99,99)
    monkeypatch.setattr(engine,"recent",lambda gateway,end:[b for b in bars if b.end<=end])
    consumer = engine.Consumer(session,bar.end-STEP,lambda:now[0])
    consumer.push("2025-06-02 11:20")
    consumer.push("2025-06-02 11:20")
    assert len(g.sent) == 1 and g.rows[0]["trd_side"] == "BUY"
    g.fill()
    now[0] += STEP
    session.poll(now[0],True)
    now[0] += STEP
    consumer.push("2025-06-02 11:30")
    assert len(g.sent) == 2 and g.rows[-1]["trd_side"] == "SELL"
    g.rows[-1].update(order_status="FILLED_ALL",dealt_qty=1,dealt_avg_price=99)
    g.qty = D(0)
    session.finish()
    assert session.journal.position() == 0
    from futu_quant_bot.audit import audit_run

    assert audit_run(db, "one") == 0
    assert "买入成交 1 卖出成交 1" in capsys.readouterr().out
    report(db, "one", True)
    output = capsys.readouterr().out
    assert "本次已实现 -1.87" in output and "未结或未知 0" in output


def test_no_match_or_real_account_never_trades(monkeypatch):
    sdk = SimpleNamespace(TrdEnv=SimpleNamespace(SIMULATE="SIMULATE"),
                          TrdMarket=SimpleNamespace(US="US"),
                          SimAccType=SimpleNamespace(STOCK_AND_OPTION="STOCK_AND_OPTION"),
                          TrdAccStatus=SimpleNamespace(ACTIVE="ACTIVE"))
    trade = Mock()
    gateway = SimGateway(sdk,Mock(),trade,123,"US.AAPL")
    account = dict(acc_id=123,trd_env="SIMULATE",acc_status="ACTIVE",sim_acc_type="STOCK_AND_OPTION",
                   trdmarket_auth=["US"])
    for rows in ([],[dict(account,trd_env="REAL")],[account,account],[dict(account,acc_id=321)]):
        trade.get_acc_list.return_value = 0,pd.DataFrame(rows)
        with pytest.raises(Halt):
            gateway.verify()
    trade.place_order.assert_not_called()
    trade.modify_order.assert_not_called()


def test_stop_before_commit_and_failed_persistence(setup,monkeypatch):
    import sqlite3
    session,g,bar,_,_ = setup
    def unavailable(*args):
        raise sqlite3.OperationalError
    monkeypatch.setattr(session.journal,"reserve",unavailable)
    with pytest.raises(sqlite3.OperationalError):
        buy(session,g,bar)
    assert not g.sent


def test_ambiguous_order_identity(setup):
    session,g,bar,now,_ = setup
    intent = session.journal.reserve(bar,"BUY")
    g.submit(intent.tag,"BUY",bar.close)
    g.rows.append(dict(g.rows[0], order_id="88"))
    with pytest.raises(Halt):
        session.finish()
    assert not g.cancelled


def test_cli_dry_gateway_full_loop(monkeypatch,tmp_path,capsys):
    """Drive actual paper CLI with an injected gateway, clock and deterministic events."""
    from futu_quant_bot import engine
    from futu_quant_bot.domain import NY

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FUTU_SIM_ACC_ID","123")
    g = Fake()
    bars = series(101,102)
    end = bars[20].end
    now = [end-timedelta(seconds=5)]
    def events(timeout):
        if now[0] < end:
            now[0] = end + timedelta(seconds=1)
            return "bar",(end+STEP).astimezone(NY).strftime("%Y-%m-%d %H:%M:%S")
        from signal import raise_signal,SIGINT
        raise_signal(SIGINT)
        return "order","1"
    g.events = SimpleNamespace(get=events)
    g.heartbeat = lambda now: "MORNING"
    g.subscribe = Mock()
    monkeypatch.setattr(engine,"time",SimpleNamespace(monotonic=lambda:now[0].timestamp()))
    monkeypatch.setattr(engine,"clock",lambda:now[0])
    monkeypatch.setattr(engine,"recent",lambda gateway,end:bars[:21])
    monkeypatch.setattr(engine,"gateway_for",lambda stack,args,account:g)
    assert main(["paper","--symbol","US.AAPL","--enable-paper-orders"]) == 0
    assert len(g.sent) == 1 and g.cancelled == ["1"]
    assert "CANCELLED_ALL" in capsys.readouterr().out
    db = store.connect()
    try:
        rid = db.execute("SELECT run_id FROM runs").fetchone()[0]
    finally:
        db.close()
    assert main(["report", "--audit", "--run-id", rid]) == 0
    assert "已撤 1" in capsys.readouterr().out


def test_quote_check_delayed_or_closed():
    from datetime import datetime, UTC
    now = datetime(2025,6,2,14,0,tzinfo=UTC)
    quote, trade = Mock(), Mock()
    sdk = SimpleNamespace(RET_OK=0,UserInfoField=SimpleNamespace(QOTRIGHT=4))
    gateway = SimGateway(sdk,quote,trade,123,"US.AAPL")
    state = dict(qot_logined=True,trd_logined=True,market_us="MORNING",timestamp=now.timestamp())
    quote.get_global_state.return_value = 0,state
    quote.get_market_state.return_value = 0,pd.DataFrame([dict(code=gateway.symbol,market_state="MORNING")])
    quote.get_user_info.return_value = 0,dict(us_qot_right="LV2")
    row = dict(code=gateway.symbol,suspension=False,sec_status="NORMAL",data_date="2025-06-02",
               data_time="09:59:59.123",price_spread=0.01)
    quote.get_stock_quote.return_value = 0,pd.DataFrame([row])
    assert gateway.market(now) == TICK
    quote.get_stock_quote.return_value = 0,pd.DataFrame([dict(row,data_time="09:58:00")])
    with pytest.raises(Halt,match="延迟"):
        gateway.market(now)
    state["market_us"] = "CLOSED"
    with pytest.raises(Halt,match="时段"):
        gateway.market(now)
    state["timestamp"] -= 10
    with pytest.raises(Halt,match="时钟"):
        gateway.market(now)


@pytest.mark.parametrize("currency,usd,frozen,power,expected", [
    ("N/A", 150, 0, "N/A", 150),
    ("N/A", 150, 0, 100, 100),
    ("N/A", 0, 0, 100, 0),
    ("N/A", "N/A", 0, 100, None),
    ("N/A", 150, 10, 100, None),
    ("HKD", 150, 0, 100, None),
    ("USD", 150, 10, "N/A", 140),
])
def test_simulated_usd_cash(currency, usd, frozen, power, expected):
    sdk = SimpleNamespace(TrdEnv=SimpleNamespace(SIMULATE="SIMULATE"),
                          Currency=SimpleNamespace(USD="USD"))
    trade = Mock()
    trade.position_list_query.return_value = 0, pd.DataFrame()
    trade.accinfo_query.return_value = 0, pd.DataFrame([dict(
        currency=currency, cash=1000, frozen_cash=frozen, us_cash=usd,
        usd_net_cash_power=power)])
    gateway = SimGateway(sdk, Mock(), trade, 123, "US.AAPL")
    if expected is None:
        with pytest.raises(Halt):
            gateway.balance()
    else:
        assert gateway.balance().cash == expected


def test_subcent_limit_matches_journal_and_gateway(setup):
    from futu_quant_bot.engine import decision

    session, g, bar, now, start = setup
    g.cash = D(101)
    bars = series("101.009")
    assert decision(bars, g.balance(), 0, False, TICK)[2] == "BUY"
    buy(session, g, bars[-1])
    assert g.rows[0]["price"] == D(101)
    assert session.journal.outstanding().matches(g.rows[0])


def test_snapshot_write_failure_prevents_order(setup, monkeypatch):
    import sqlite3
    from futu_quant_bot import engine

    session, gateway, bar, now, _ = setup
    db = session.db
    db.execute("CREATE TABLE inputs(run_id,stamp,digest,price,warmup)")
    db.execute("""CREATE TRIGGER fail BEFORE INSERT ON decision_snapshots
                BEGIN SELECT RAISE(ABORT, 'snapshot failed'); END""")
    monkeypatch.setattr(engine, "recent", lambda gateway, end: series(101))
    consumer = engine.Consumer(session, bar.end-STEP, lambda: now[0])
    with pytest.raises(sqlite3.IntegrityError, match="snapshot failed"):
        consumer.push("2025-06-02 11:20")
    for table in ("decisions", "inputs", "bars", "positions", "intents"):
        assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)
    assert not gateway.sent


@pytest.mark.parametrize("filled", [True, False])
def test_paper_audit_across_database_reopen(setup, tmp_path, monkeypatch, capsys, filled):
    import json
    from futu_quant_bot import engine
    from futu_quant_bot.audit import audit_run

    session, gateway, bar, now, _ = setup
    cfg = dict(mode="paper", symbol=gateway.symbol, strategy=engine.STRATEGY,
               snapshot_version=1, series=store.SERIES, tick="0.01")
    db = session.db
    db.execute("CREATE TABLE inputs(run_id,stamp,digest,price,warmup)")
    db.execute("INSERT INTO runs VALUES(?,?,?,?)", ("one", json.dumps(cfg), "", "{}"))
    monkeypatch.setattr(engine, "recent", lambda gateway, end: series(101))
    engine.Consumer(session, bar.end-STEP, lambda: now[0]).push("2025-06-02 11:20")
    assert audit_run(db, "one") == 1
    db.close()
    if filled:
        gateway.fill()
    now[0] = bar.end + STEP
    db = store.connect(tmp_path / "bot.db")
    try:
        restarted = Paper(db, gateway, "two", Event(), "alias", enabled=True, now=lambda: now[0])
        balance, daily, pending = restarted.snapshot(now[0])
        assert (balance.position, daily, pending) == (int(filled), 1, False)
        assert len(gateway.sent) == 1 and len(gateway.cancelled) == int(not filled)
        assert audit_run(db, "one") == 0
        assert ("买入成交 1" if filled else "已撤 1") in capsys.readouterr().out

        db.execute("UPDATE intents SET side='SELL'")
        assert audit_run(db, "one") == 1
    finally:
        db.close()
