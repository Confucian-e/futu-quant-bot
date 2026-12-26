"""Single consumer of OpenD notifications. Only completed windows enter the strategy."""
import hashlib
import json
import logging
import signal
import socket
import time
from contextlib import ExitStack, closing
from datetime import UTC, datetime, timedelta
from queue import Empty
from threading import Event
from uuid import uuid4

from . import store
from .adapters.futu import HOST, Reader, SimGateway
from .bars import normalize
from .domain import Halt, NY, STEP, Reconnect
from .risk import TICK, action_for, limit_price
from .strategy import MovingAverage
from .sessions import bounds, day_schedule, ends, series_key

TERMINAL = {"FILLED_ALL", "CANCELLED_ALL", "CANCELLED_PART", "SUBMIT_FAILED",
            "FAILED", "DISABLED", "DELETED"}
STRATEGY = "SMA5/20-v1"


def clock():
    return datetime.now(UTC)


def recent(gateway, end):
    import exchange_calendars as xc

    day = end.astimezone(NY).date()
    calendar = xc.get_calendar("XNYS")
    sessions = calendar.schedule.loc[str(day - timedelta(days=10)):str(day)].tail(2)
    if len(sessions) != 2 or sessions.index[-1].date() != day:
        raise Halt("非交易日或日历缺失")
    expected = []
    for session in sessions.itertuples():
        expected.extend(ends(session, gateway.mode, end))
    start, stop = bounds(sessions.iloc[-1], gateway.mode)
    if not start < end < stop or expected[-1] != end:
        raise Halt("窗口不在可发单时段")
    data = gateway.history(sessions.index[0].date(), day)
    bars = normalize(data["rows"], data["resets"], expected, end)
    if [b.end for b in bars] != expected or not bars[-1].volume:
        raise Halt("行情缺口或无成交，暂停本窗口")
    return bars


def decision(bars, balance, daily, pending, tick):
    strategy = MovingAverage()
    for bar in bars:
        if bar.reset:
            strategy = MovingAverage()
        target, reason = strategy.update(bar.close, balance.position)
    limit = limit_price(bar.close, "BUY" if target else "SELL", tick)
    action = action_for(target, balance.position, balance.sellable, balance.cash,
                        limit, daily, pending=pending, tick=tick)
    return int(target), reason, action


class Observer:
    def __init__(self, db, gateway, run_id, stop):
        self.db, self.gateway, self.run_id, self.stop = db, gateway, run_id, stop

    def snapshot(self, now):
        self.gateway.verify()
        orders = self.gateway.orders()
        balance = self.gateway.balance()
        if balance.position not in (0, 1):
            raise Halt("模拟持仓非整股")
        return balance, 0, any(o["order_status"] not in TERMINAL for o in orders)

    def check_actions(self, bars):
        pass

    def poll(self, now, notified=False):
        pass

    def finish(self):
        pass

    def execute(self, bar, action, balance, tick):
        pass


def fresh(end, now):
    return 0 <= (now - end).total_seconds() <= 30


class Consumer:
    def __init__(self, session, started, now=clock):
        self.session, self.now = session, now
        self.last = started

    def push(self, key):
        # A push for the next (still forming) bar confirms the preceding boundary.
        current = datetime.fromisoformat(key).replace(tzinfo=NY).astimezone(UTC)
        end = current - STEP
        if end <= self.last or not fresh(end, self.now()):
            return
        row = day_schedule(end.astimezone(NY).date())
        if row is None:
            return
        start, stop = bounds(row, self.session.gateway.mode)
        if not start < end < stop:
            return
        self.last = end
        session = self.session
        gateway = session.gateway
        if session.stop.is_set():
            return
        bars = recent(gateway, end)
        session.check_actions(bars)
        bar = bars[-1]
        balance, count, pending = session.snapshot(self.now())
        tick = gateway.market(self.now())
        if tick != TICK:
            raise Halt("报价步长与回放配置不一致")
        target, reason, action = decision(bars, balance, count, pending, tick)
        if balance.position not in (0, 1):
            raise Halt("部分成交持仓，等待对账")
        if not fresh(end, self.now()) or session.stop.is_set() or gateway.lost.is_set():
            raise Halt("信号过期或已停止")
        stamp = end.isoformat()
        db = session.db
        digest = store.digest_bars(bars)
        with db:
            db.executemany("""INSERT OR REPLACE INTO bars
                (symbol,series,start,end,open,high,low,close,volume,reset)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ((gateway.symbol, series_key(gateway.mode), *row) for row in store.records(bars)))
            db.execute("INSERT INTO decisions VALUES(?,?,?,?,?)",
                       (session.run_id, stamp, reason, target, action))
            db.execute("INSERT INTO positions VALUES(?,?,?,?,?)",
                       (session.run_id, stamp, int(balance.position), str(balance.cash), str(balance.cash + balance.position * bar.close)))
            db.execute("INSERT INTO inputs VALUES(?,?,?,?,?)",
                       (session.run_id, stamp, digest, str(bar.close), len(bars)))
            store.save_snapshot(db, session.run_id, stamp, bars, balance, count, pending, tick)
            db.execute("UPDATE runs SET digest=? WHERE run_id=?", (digest, session.run_id))
        print(stamp, reason, "拟执行", action, "收盘", bar.close, flush=True)
        if action in ("BUY", "SELL"):
            session.execute(bar, action, balance, tick)


def listen(session, once):
    gateway = session.gateway
    gateway.heartbeat(clock())
    session.snapshot(clock())
    gateway.subscribe()
    consumer = Consumer(session, clock(), clock)
    print("已完成模拟账户检查和行情订阅，等待新的完整窗口", flush=True)
    if once:
        return
    heartbeat = 0
    previous, wall = time.monotonic(), clock()
    while not session.stop.is_set():
        try:
            kind, key = gateway.events.get(timeout=1)
        except Empty:
            kind, key = None, None
        now, mono = clock(), time.monotonic()
        if abs((now-wall).total_seconds() - (mono-previous)) > 2 or mono-previous > 30:
            raise Halt("时钟异常或进程暂停，重新预热")
        previous, wall = mono, now
        if session.stop.is_set():
            break
        if mono >= heartbeat or gateway.lost.is_set():
            gateway.heartbeat(now)
            heartbeat = mono + 10
        session.poll(now, kind == "order")
        if kind == "bar":
            consumer.push(key)


def gateway_for(stack, args, account):
    import futu as sdk

    with socket.create_connection((HOST, args.port), timeout=3):
        pass
    quote = stack.enter_context(closing(sdk.OpenQuoteContext(host=HOST, port=args.port)))
    trade = stack.enter_context(closing(sdk.OpenSecTradeContext(
        filter_trdmarket=sdk.TrdMarket.US, host=HOST, port=args.port)))
    for ctx in (quote, trade):
        ctx.set_sync_query_connect_timeout(4)
    adapter = SimGateway if args.command == "paper" and args.enable_paper_orders else Reader
    return adapter(sdk, quote, trade, account, args.symbol, args.session)


def run(args, account):
    stop = Event()
    with ExitStack() as stack:
        for sig in (signal.SIGINT, signal.SIGTERM):
            old = signal.signal(sig, lambda *_: stop.set())
            stack.callback(signal.signal, sig, old)
        previous_level = logging.root.manager.disable
        logging.disable(logging.CRITICAL)
        stack.callback(logging.disable, previous_level)
        db = stack.enter_context(closing(store.connect()))
        alias = hashlib.sha256(str(account).encode()).hexdigest()[:24]
        if args.command == "paper":
            from .orders import exclusive
            from .paper import Paper

            if not args.enable_paper_orders:
                raise Halt("缺少模拟下单开关")
            stack.enter_context(exclusive(alias, args.symbol))
        run_id = uuid4().hex
        config = dict(mode=args.command, symbol=args.symbol, strategy=STRATEGY, snapshot_version=1,
                      tick=str(TICK), max_daily=10, quantity=1, stale_seconds=30,
                      series=series_key(args.session), account=alias, started=clock().isoformat())
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS inputs(run_id,stamp,digest,price,warmup)")
            db.execute("INSERT INTO runs VALUES(?,?,?,?)", (run_id, json.dumps(config), "", "{}"))
        print("run_id", run_id, args.session, flush=True)
        for attempt in range(4):
            if stop.is_set():
                return 1
            try:
                with ExitStack() as contexts:
                    # Constructors retry indefinitely if OpenD is listening but logged out.
                    def timeout(*_):
                        raise Reconnect("OpenD 建立连接超时，请先登录")
                    previous_alarm = signal.signal(signal.SIGALRM, timeout)
                    signal.alarm(20)
                    try:
                        gateway = gateway_for(contexts, args, account)
                    finally:
                        signal.alarm(0)
                        signal.signal(signal.SIGALRM, previous_alarm)
                    if stop.is_set():
                        return 1
                    if args.command == "paper":
                        session = Paper(db, gateway, run_id, stop, alias, enabled=args.enable_paper_orders, now=clock)
                    else:
                        session = Observer(db, gateway, run_id, stop)
                    try:
                        listen(session, args.once)
                    finally:
                        session.finish()
                return 0
            except (Halt, OSError) as exc:
                print(str(exc) if isinstance(exc, Halt) else "本机 OpenD 连接失败", flush=True)
                if args.command == "paper" and not isinstance(exc, (Reconnect, OSError)):
                    return 1
                if args.once or attempt == 3 or stop.wait(10):
                    return 1
                print("重新连接并核对账户，跳过断线期间信号", flush=True)
    return 1
