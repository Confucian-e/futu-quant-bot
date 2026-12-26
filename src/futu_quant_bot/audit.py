"""Append-only decision evidence. Audit never contacts a gateway or updates the cache."""
import hashlib
import json
import zlib
from datetime import datetime
from decimal import Decimal

from . import store
from .domain import Balance, Bar
from .engine import STRATEGY, decision


def restore(row):
    payload, checksum = row
    if hashlib.sha256(payload).hexdigest() != checksum:
        raise ValueError("快照校验失败")
    data = json.loads(zlib.decompress(payload))
    bars = [Bar(datetime.fromisoformat(end), Decimal(o), Decimal(h), Decimal(l),
                Decimal(c), Decimal(v), bool(reset))
            for _, end, o, h, l, c, v, reset in data["bars"]]
    balance = Balance(*(Decimal(data[k]) for k in ("position", "sellable", "cash")))
    return bars, balance, data["daily"], data["pending"], Decimal(data["tick"])


def cache_status(db, symbol, series, bars):
    actual = store.load_bars(db, symbol, [bars[0].end, bars[-1].end], series)
    if actual == bars:
        return "一致" if list(store.records(actual)) == list(store.records(bars)) else "仅数值格式不同"
    left, right = ({b.end: b for b in group} for group in (bars, actual))
    for end in sorted(left.keys() | right.keys()):
        if end not in left or end not in right:
            return f"{end.isoformat()} " + ("缺失" if end not in right else "新增")
        for field in ("open", "high", "low", "close", "volume", "reset"):
            a, b = getattr(left[end], field), getattr(right[end], field)
            if a != b:
                return f"{end.isoformat()} {field} {a} → {b}"
    return "顺序异常"


def audit_run(db, run_id):
    row = db.execute("SELECT config FROM runs WHERE run_id=?", (run_id,)).fetchone()
    if not row:
        raise ValueError("找不到运行")
    cfg = json.loads(row[0])
    if cfg.get("mode") not in ("observe", "paper") or cfg["strategy"] != STRATEGY:
        raise ValueError("仅支持在线 SMA 5/20 决策审计")
    version = cfg.get("snapshot_version")
    if version not in (None, 1):
        raise ValueError("未知快照版本")
    symbol, series = cfg["symbol"], cfg.get("series", store.SERIES)
    rows = db.execute("""SELECT d.stamp,d.target,d.signal,d.action,i.digest,i.warmup,i.price,
                                p.quantity,p.cash
        FROM decisions d LEFT JOIN inputs i USING(run_id,stamp)
        LEFT JOIN positions p USING(run_id,stamp)
        WHERE d.run_id=? ORDER BY d.stamp""", (run_id,)).fetchall()
    tables = ["decisions", "positions", "inputs"]
    if version == 1:
        tables.append("decision_snapshots")
    for table in tables:
        count = db.execute(f"SELECT COUNT(*) FROM {table} WHERE run_id=?", (run_id,)).fetchone()[0]
        if count != len(rows):
            raise ValueError(f"{table} 与决策记录数不符")
    passed = signals = 0
    for stamp, target, reason, action, digest, n, price, qty, cash in rows:
        if not n or qty is None or cash is None:
            print(stamp, "缺少决策输入或持仓")
            continue
        if version is None:
            ends = db.execute("""SELECT end FROM bars WHERE symbol=? AND series=? AND end<=?
                ORDER BY end DESC LIMIT ?""", (symbol, series, stamp, n)).fetchall()
            if not ends:
                print(stamp, "旧记录无缓存")
                continue
            expected = [datetime.fromisoformat(ends[-1][0]), datetime.fromisoformat(stamp)]
            bars = store.load_bars(db, symbol, expected, series)
            exact = len(bars) == n and store.digest_bars(bars) == digest
            check = decision(bars, Balance(qty, qty, Decimal(cash)), 0, False, Decimal(cfg["tick"]))
            same = check[:2] == (target, reason)
            signals += same
            print(stamp, "旧记录", "摘要一致" if exact else "摘要不符",
                  "缓存重算信号一致" if same else "缓存重算信号不符", "原风控输入不完整")
            continue
        snapshot = db.execute("SELECT payload,checksum FROM decision_snapshots WHERE run_id=? AND stamp=?",
                              (run_id, stamp)).fetchone()
        if not snapshot:
            print(stamp, "缺少快照")
            continue
        bars, balance, daily, pending, tick = restore(snapshot)
        if (len(bars) != n or bars[-1].end.isoformat() != stamp or store.digest_bars(bars) != digest
                or str(bars[-1].close) != price or balance.position != qty or balance.cash != Decimal(cash)):
            print(stamp, "快照与原始记录不符")
            continue
        check = decision(bars, balance, daily, pending, tick)
        signals += check[:2] == (target, reason)
        same = check == (target, reason, action)
        status = cache_status(db, symbol, series, bars)
        passed += same and status in ("一致", "仅数值格式不同")
        print(stamp, "决策一致" if same else "决策不符", "缓存", status)
    print(f"信号与目标一致 {signals}/{len(rows)}，完整核验 {passed}/{len(rows)}")
    unresolved = unmatched = 0
    if cfg["mode"] == "paper":
        orders = db.execute("""SELECT stamp,side,status,filled,terminal FROM intents
                               WHERE run_id=?""", (run_id,)).fetchall()
        expected = {(r[0], r[3]) for r in rows if r[3] in ("BUY", "SELL")}
        actual = {(stamp, side) for stamp, side, *_ in orders}
        unmatched = len(expected ^ actual) + len(orders) - len(actual)
        unresolved = sum(not r[4] for r in orders)
        buys = sum(r[1] == "BUY" and Decimal(r[3]) > 0 for r in orders)
        sells = sum(r[1] == "SELL" and Decimal(r[3]) > 0 for r in orders)
        cancelled = sum(r[2] in ("CANCELLED_ALL", "CANCELLED_PART") for r in orders)
        print("模拟意图", len(orders), "买入成交", buys, "卖出成交", sells,
              "已撤", cancelled, "未结", unresolved, "动作与意图未配对", unmatched,
              "仍需 App 核对及重启验证")
    return int(not rows or passed != len(rows) or unresolved > 0 or unmatched > 0)
