"""Lagged single-symbol trend and volatility, for offline attribution only."""
import csv
import json
import sys
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal as D
from itertools import pairwise
from statistics import stdev

from . import store
from .timeframes import aggregate

PERIOD = 20
TREND = D("0.05")
VOL = D("0.25")
WARMUP = "预热"
STATES = tuple(f"{t}·{v}" for t in ("上涨", "横盘", "下跌") for v in ("低波", "高波")) + (WARMUP,)


@dataclass(frozen=True)
class Day:
    date: str
    state: str
    change: D | None
    volatility: D | None
    pnl: D
    equity: D


def classify(closes):
    if len(closes) < PERIOD+1:
        return WARMUP, None, None
    prices = list(closes)[-PERIOD-1:]
    change = prices[-1]/prices[0]-1
    vol = stdev(b/a-1 for a, b in pairwise(prices)) * D(252).sqrt()
    trend = "上涨" if change >= TREND else "下跌" if change <= -TREND else "横盘"
    return trend + ("·高波" if vol >= VOL else "·低波"), change, vol


def attribute(candles, equity, initial):
    history = deque(maxlen=PERIOD+1)
    previous = initial
    result = []
    for candle, value in zip(candles, equity, strict=True):
        if candle.reset:
            history.clear()
        # Freeze the label before consuming this session's close.
        state, change, vol = classify(history)
        result.append(Day(str(candle.day), state, change, vol, value-previous, value))
        history.append(candle.close)
        previous = value
    return result


def summarize(days):
    result = {}
    for state in STATES:
        values = [d.pnl for d in days if d.state == state]
        net = sum(values, D(0))
        result[state] = dict(days=len(values), net=net, mean=net/len(values) if values else None,
                             positive=sum(x > 0 for x in values))
    return result


def load(db, rid):
    row = db.execute("SELECT config,digest,summary FROM runs WHERE run_id=?", (rid,)).fetchone()
    if not row:
        raise ValueError("找不到运行")
    cfg, digest, summary = json.loads(row[0]), row[1], json.loads(row[2])
    if "mode" in cfg or cfg.get("storage", "full") != "full":
        raise ValueError("状态归因仅支持 full 离线回放")
    bounds = [datetime.fromisoformat(summary[k]) for k in ("first", "last")]
    bars = store.load_bars(db, cfg["symbol"], bounds, cfg["series"])
    if not bars or store.digest_bars(bars) != digest:
        raise ValueError("行情缺失或与回放摘要不一致")
    candles = aggregate(bars, "1d", cfg["series"].split("/")[1])
    positions = db.execute("SELECT stamp,equity FROM positions WHERE run_id=? ORDER BY stamp", (rid,))
    equity = {}
    for bar, (stamp, value) in zip(bars, positions, strict=True):
        if bar.end.isoformat() != stamp:
            raise ValueError("回放权益时间不匹配")
        equity[bar.day] = D(value)
    days = attribute(candles, equity.values(), D(cfg["initial"]))
    if sum(d.pnl for d in days) != D(summary["net"]):
        raise ValueError("状态盈亏与回放报告不一致")
    return cfg, days


def report(db, rid, daily=False):
    cfg, days = load(db, rid)
    if daily:
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(["date_et", "state", "prior_return_20d", "prior_vol_annual", "pnl_usd", "equity_usd"])
        for d in days:
            writer.writerow([d.date, d.state, d.change, d.volatility, d.pnl, d.equity])
        return
    print(cfg["symbol"], cfg["series"], cfg["strategy"], cfg.get("interval", "5m"),
          days[0].date, "至", days[-1].date)
    print(f"单标的 · 前 {PERIOD} 日涨跌 ±{TREND:.0%} · 高波动 ≥ {VOL:.0%} 年化 · 金额 USD")
    print("状态 | 天数 | 正收益天数 | 净盈亏 | 日均盈亏")
    for state, s in summarize(days).items():
        mean = f"{s['mean']:+.2f}" if s["days"] else "N/A"
        print(state, s["days"], s["positive"], f"{s['net']:+.2f}", mean, sep=" | ")
    print(f"合计 {len(days)} 日，含预热净盈亏 {sum(d.pnl for d in days):+.2f} USD")
