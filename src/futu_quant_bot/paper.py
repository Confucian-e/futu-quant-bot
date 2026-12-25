"""Simulated execution. No input can select a production trading environment."""

from .domain import Halt, NY
from .engine import Observer, clock, fresh
from .orders import Journal
from .risk import TICK, action_for, limit_price

ALLOWED = {"US.AAPL"}


class Paper(Observer):
    def __init__(self, db, gateway, run_id, stop, alias, *, enabled, now=clock):
        if enabled is not True or gateway.symbol not in ALLOWED:
            raise Halt("未授权模拟下单或标的不在白名单")
        super().__init__(db, gateway, run_id, stop)
        self.journal = Journal(db, alias, gateway.symbol, run_id)
        self.now = now
        self.started = False
        self.last_poll = None
        self.last_update = None

    def check_actions(self, bars):
        today = bars[-1].day
        if any(b.reset and b.day == today for b in bars):
            if self.journal.position() and not self.journal.daily(today):
                raise Halt("持仓跨公司行动，请人工核查")

    def snapshot(self, now):
        self.journal.reconcile(self.gateway, now, startup=not self.started)
        self.started = True
        self.last_poll = now
        intent = self.journal.outstanding()
        if intent and now >= intent.expires:
            self.cancel()
            intent = self.journal.outstanding()
        balance = self.gateway.balance()
        expected = self.journal.position()
        if balance.position != expected or not 0 <= expected <= 1:
            raise Halt(f"持仓差异，本地 {expected} 股，模拟账户 {balance.position} 股，暂停新单")
        if not intent and expected not in (0, 1):
            raise Halt("持仓非整股，请人工核查")
        return balance, self.journal.daily(now.astimezone(NY).date()), bool(intent)

    def poll(self, now, notified=False):
        intent = self.journal.outstanding()
        if notified:
            self.last_update = now
        due = intent and now >= intent.expires
        elapsed = (now - self.last_poll).total_seconds()
        if due or elapsed >= (5 if intent or self.last_update else 60):
            if not intent:
                self.snapshot(now)
            else:
                self.journal.reconcile(self.gateway, now)
            self.last_poll = now
            self.last_update = None
            if due and self.journal.outstanding():
                self.cancel()

    def execute(self, bar, action, balance, tick):
        if not self.started or action not in ("BUY", "SELL") or self.stop.is_set():
            raise Halt("未完成启动检查或已停止")
        if not fresh(bar.end, self.now()):
            raise Halt("信号过期")
        # Recheck after the decision transaction, including any pending manual orders.
        current, count, pending = self.snapshot(self.now())
        limit = limit_price(bar.close, action)
        if (current != balance or tick != TICK or
                action_for(int(action == "BUY"), current.position, current.sellable,
                           current.cash, limit, count, pending=pending, tick=tick) != action):
            raise Halt("下单前账户或风控状态变化")
        if self.gateway.market(self.now()) != tick:
            raise Halt("价格步长变化")
        if self.stop.is_set() or self.gateway.lost.is_set() or not fresh(bar.end, self.now()):
            raise Halt("停止、连接异常或信号已过期")
        intent = self.journal.reserve(bar, action)
        self.journal.record(intent, self.now(), "UNKNOWN")
        intent = self.journal.outstanding()
        if (self.gateway.connection_ids() != self.gateway.connection
                or not fresh(bar.end, self.now()) or self.gateway.lost.is_set() or self.stop.is_set()):
            self.journal.record(intent, self.now(), "SUBMIT_FAILED")
            raise Halt("最终检查未通过，未提交")
        try:
            oid = self.gateway.submit(intent.tag, action, limit)
        except Exception:
            print("提交结果未知，正在核对，禁止重发", flush=True)
        else:
            self.journal.record(intent, self.now(), "ACCEPTED", oid)
        self.journal.reconcile(self.gateway, self.now())
        self.last_poll = self.now()

    def cancel(self):
        intent = self.journal.outstanding()
        if not intent:
            return
        if not intent.oid:
            raise Halt("订单号未知，无法安全撤销")
        if intent.status not in ("CANCEL_REQUESTED", "CANCELLING_PART", "CANCELLING_ALL"):
            self.journal.record(intent, self.now(), "CANCEL_REQUESTED")
            try:
                self.gateway.cancel(intent.oid)
            except Exception:
                print("撤单响应异常，查询最终状态", flush=True)
        self.journal.reconcile(self.gateway, self.now())
        if self.journal.outstanding():
            raise Halt("撤单尚未确认，停止新单，请在富途模拟账户核查")

    def finish(self):
        if not self.journal.outstanding():
            return
        try:
            self.journal.reconcile(self.gateway, self.now())
            self.cancel()
        except Exception:
            print("仍有未解决的模拟订单，请立即核对 App 中的挂单、成交和持仓", flush=True)
            raise Halt("退出对账未通过") from None
