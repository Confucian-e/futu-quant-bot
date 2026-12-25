"""Crash-safe journal for a single simulated account and symbol."""
import fcntl
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from .adapters.futu import number
from .domain import Halt, NY, STEP
from .risk import limit_price
from .engine import STRATEGY, TERMINAL

ACTIVE = {"UNSUBMITTED", "WAITING_SUBMIT", "SUBMITTING", "SUBMITTED",
          "FILLED_PART", "CANCELLING_ALL", "CANCELLING_PART"}


@contextmanager
def exclusive(alias, symbol, folder=Path("data")):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{alias}-{symbol}.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Halt("该模拟账户与标的已有 paper 进程") from None
        yield


@dataclass(frozen=True)
class Intent:
    tag: str
    stamp: str
    side: str
    price: str
    oid: str | None
    status: str
    filled: str
    average: str

    @property
    def expires(self):
        return datetime.fromisoformat(self.stamp) + STEP

    def matches(self, row):
        oid = row["order_id"]
        if not isinstance(oid, str) or oid in ("", "N/A", "0"):
            return False
        if self.oid and self.oid != oid:
            return False
        if row.get("remark") != self.tag:
            if not self.oid or row.get("remark") not in ("", None, "N/A"):
                return False
        return (row["trd_side"] == self.side and number(row["qty"]) == 1
                and number(row["price"]) == Decimal(self.price)
                and row["order_type"] == "NORMAL")


class Journal:
    def __init__(self, db, alias, symbol, run_id):
        self.db, self.alias, self.symbol, self.run_id = db, alias, symbol, run_id
        db.executescript("""
        CREATE TABLE IF NOT EXISTS intents(
            tag TEXT PRIMARY KEY, alias TEXT, symbol TEXT, strategy TEXT, stamp TEXT,
            day TEXT, run_id TEXT, side TEXT, price TEXT, oid TEXT,
            status TEXT, filled TEXT, average TEXT, terminal INTEGER,
            UNIQUE(alias,symbol,strategy,stamp), UNIQUE(alias,oid));
        CREATE TABLE IF NOT EXISTS updates(
            tag TEXT, stamp TEXT, status TEXT, filled TEXT, average TEXT, oid TEXT);
        """)

    def outstanding(self):
        rows = self.db.execute("""SELECT tag,stamp,side,price,oid,status,filled,average
            FROM intents WHERE alias=? AND symbol=? AND terminal=0""",
            (self.alias, self.symbol)).fetchall()
        if len(rows) > 1:
            raise Halt("本地有多笔未结订单，请人工核查")
        return Intent(*rows[0]) if rows else None

    def position(self):
        rows = self.db.execute("SELECT side,filled FROM intents WHERE alias=? AND symbol=?",
                               (self.alias, self.symbol))
        return sum((Decimal(q) if side == "BUY" else -Decimal(q) for side,q in rows), Decimal(0))

    def daily(self, day):
        return self.db.execute("SELECT count(*) FROM intents WHERE alias=? AND day=?",
                               (self.alias, str(day))).fetchone()[0]

    def reserve(self, bar, side):
        tag = "fq-" + uuid4().hex
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.outstanding() or self.daily(bar.day) >= 10:
                raise Halt("已有挂单或达到当日上限")
            inserted = self.db.execute("""INSERT INTO intents VALUES(
                ?,?,?,?,?,?,?,?,?,NULL,'PREPARED','0','0',0)
                ON CONFLICT(alias,symbol,strategy,stamp) DO NOTHING""",
                (tag, self.alias, self.symbol, STRATEGY, bar.end.isoformat(),
                 str(bar.day), self.run_id, side, str(limit_price(bar.close, side))))
            if not inserted.rowcount:
                raise Halt("本窗口已有订单意图，禁止重复提交")
        return self.outstanding()

    def record(self, intent, now, status, oid=None, filled=None, average=None):
        qty = Decimal(intent.filled) if filled is None else filled
        avg = Decimal(intent.average) if average is None else average
        oid = oid or intent.oid
        if qty < Decimal(intent.filled):
            return
        if (status, oid, qty, avg) == (intent.status, intent.oid, Decimal(intent.filled),
                                       Decimal(intent.average)):
            return
        with self.db:
            result = self.db.execute("""UPDATE intents SET status=?, oid=?, filled=?, average=?,
                terminal=? WHERE tag=? AND terminal=0 AND status=? AND filled=?""",
                (status, oid, str(qty), str(avg), int(status in TERMINAL), intent.tag,
                 intent.status, intent.filled))
            if result.rowcount != 1:
                raise Halt("订单状态发生冲突，请核查")
            self.db.execute("INSERT INTO updates VALUES(?,?,?,?,?,?)",
                            (intent.tag, now.isoformat(), status, str(qty), str(avg), oid))
        print(now.isoformat(), status, "累计成交", qty, "均价", avg, flush=True)

    def reconcile(self, gateway, now, startup=False):
        gateway.verify()
        intent = self.outstanding()
        today = now.astimezone(NY).date()
        rows = gateway.orders()
        live = [r for r in rows if r["order_status"] not in TERMINAL]
        if any(not intent or not intent.matches(row) for row in live) or len(live) > 1:
            raise Halt("发现外部挂单或身份不明的订单，暂停且不撤销外部订单")
        if not intent:
            if startup:
                rows = rows + gateway.orders(history=True, start=today, end=today)
            for row in rows:
                if row["order_status"] not in TERMINAL:
                    raise Halt("发现未核实的历史挂单")
                if str(row.get("remark", "")).startswith("fq-"):
                    prior = self.db.execute("""SELECT oid,filled FROM intents
                        WHERE tag=? AND alias=? AND symbol=? AND terminal=1""",
                        (row["remark"], self.alias, self.symbol)).fetchone()
                    if (not prior or prior[0] != row["order_id"]
                            or Decimal(prior[1]) != number(row["dealt_qty"])):
                        raise Halt("模拟订单历史与本地记录不一致，请人工核查")
            return
        candidates = [r for r in rows if intent.matches(r)]
        if startup or not candidates or not intent.oid:
            day = datetime.fromisoformat(intent.stamp).astimezone(NY).date()
            history = gateway.orders(history=True, start=day, end=day)
            candidates.extend(r for r in history if intent.matches(r))
        if len({r["order_id"] for r in candidates}) != 1:
            raise Halt("提交结果未知或身份不唯一，请核对模拟订单，禁止重发")
        # A late, smaller cumulative quantity must never undo a fill.
        row = max(candidates, key=lambda r: (number(r["dealt_qty"]), r["order_status"] in TERMINAL))
        status = row["order_status"]
        qty = number(row["dealt_qty"])
        avg = number(row["dealt_avg_price"]) if qty else Decimal(0)
        if (status not in ACTIVE | TERMINAL or not 0 <= qty <= 1 or (qty and avg <= 0)
                or (status == "FILLED_ALL") != (qty == 1)
                or (status in ("FILLED_PART", "CANCELLED_PART") and not 0 < qty < 1)
                or (status in TERMINAL - {"FILLED_ALL", "CANCELLED_PART"} and qty)):
            raise Halt("模拟订单状态或累计成交异常")
        if intent.status == "CANCEL_REQUESTED" and status not in TERMINAL:
            status = "CANCEL_REQUESTED"
        self.record(intent, now, status, row["order_id"], qty, avg)
