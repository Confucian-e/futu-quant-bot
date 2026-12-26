"""Offline AAPL attribution, ETF entry filters and independent MACD controls."""
import json
import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from tempfile import mkdtemp

from examples.macd_study import history
from futu_quant_bot import regimes, store
from futu_quant_bot.replay import INITIAL, simulate
from futu_quant_bot.timeframes import aggregate

SOURCES = ("US.AAPL", "US.SPY", "US.QQQ")


def replay(series, blocked=frozenset(), strategy="macd"):
    return simulate(series, D("0.50"), name=strategy, shares=10, slippage_bps=D(2),
                    interval="60m", blocked_entries=blocked)


def metrics(run):
    s = run.summary
    return dict(net=s["net"], drawdown=s["max_drawdown"], fills=s["filled"],
                blocked=s["reasons"].get("regime_block", 0), utilization=s["metrics"]["utilization"])


def study(db, bars):
    daily = list(aggregate(bars, "1d"))
    baseline = replay(bars)
    values = {stamp: D(eq) for stamp, _, _, eq in baseline.positions}
    equity = [values[c.end.isoformat()] for c in daily]
    result = {}
    labels = {}
    for source in SOURCES:
        series = bars if source == SOURCES[0] else regimes.aligned(db, bars, source, store.SERIES)
        days = regimes.attribute(aggregate(series, "1d"), equity, INITIAL)
        labels[source] = [d.state for d in days]
        groups = regimes.summarize(days)
        if sum(g["net"] for g in groups.values()) != D(baseline.summary["net"]):
            raise ValueError("归因盈亏不平")
        blocked = {date.fromisoformat(d.date) for d in days
                   if d.change is not None and d.change <= -regimes.TREND}
        result[source] = dict(digest=store.digest_bars(series), groups=groups,
                              filtered_aapl=metrics(replay(bars, blocked)),
                              macd=metrics(baseline if source == SOURCES[0] else replay(series)),
                              hold=metrics(replay(series, strategy="hold")))
    pairs = [(s, q) for s, q in zip(labels["US.SPY"], labels["US.QQQ"], strict=True)
             if regimes.WARMUP not in (s, q)]
    return dict(sources=result, comparable=len(pairs), same=sum(a == b for a,b in pairs)), labels, daily


def timeline(labels, daily):
    colors = dict(zip(regimes.STATES, ("#83dbbc", "#007858", "#ccdbeb", "#5776ac",
                                     "#ffbe89", "#c54b26", "#eaeaea"), strict=True))
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1120 360" width="1120" height="360">',
           '<title>AAPL、SPY 和 QQQ 的逐日趋势与波动状态</title>',
           '<rect width="1120" height="360" rx="18" fill="#f4f7fa"/>',
           '<g font-family="Arial, PingFang SC, sans-serif" fill="#153348">',
           '<text x="30" y="45" font-size="25">同一交易日，三种行情视角</text>',
           '<text x="30" y="76" font-size="16">前 20 个交易日　/　涨跌幅 ±5%　/　年化波动率 25%　/　深色代表高波动</text>']
    for i, (state, color) in enumerate(colors.items()):
        x = 30 + i*155
        svg.append(f'<rect x="{x}" y="101" width="16" height="16" fill="{color}"/>')
        svg.append(f'<text x="{x+24}" y="115" font-size="16">{state}</text>')
    width = 970/len(daily)
    for j, (code, states) in enumerate(labels.items()):
        y = 157+j*52
        svg.append(f'<text x="30" y="{y+25}" font-size="19">{code[3:]}</text>')
        for state, color in colors.items():
            path = "".join(f"M{120+width*i:.3f} {y}h{width:.3f}v39h-{width:.3f}Z"
                           for i,s in enumerate(states) if s == state)
            if path:
                svg.append(f'<path shape-rendering="crispEdges" d="{path}" fill="{color}"/>')
    for i, bar in enumerate(daily):
        if not i or bar.day.year != daily[i-1].day.year:
            x = 120 + i*width
            svg.append(f'<path d="M{x} 144v164" stroke="#153348" stroke-dasharray="3 4"/>')
            svg.append(f'<text x="{x}" y="332" font-size="17">{bar.day.year}</text>')
    return "\n".join(svg+["</g></svg>\n"])


if __name__ == "__main__":
    with closing(sqlite3.connect("file:data/bot.sqlite3?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        result, labels, daily = study(db, history())
    Path("data/reports").mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(prefix="market-", dir="data/reports"))
    (folder/"market.json").write_text(json.dumps(result, default=str, ensure_ascii=False, indent=2))
    (folder/"market.svg").write_text(timeline(labels, daily))
    print(folder)
