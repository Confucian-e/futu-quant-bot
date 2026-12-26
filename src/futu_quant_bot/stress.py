"""Offline cost and execution shocks, followed by circular block resampling."""
import json
from dataclasses import dataclass, replace
from itertools import groupby, pairwise, product
from pathlib import Path
from random import Random
from statistics import mean
from tempfile import mkdtemp

from . import regimes, walk_forward
from .domain import NY, STEP
from .portfolio import SPY, risk_schedule, simulate, validate

DELAYS = (0, 5, 30)
MULTIPLIERS = (1, 2, 5)
TRAIN, TEST, DAYS = 252, 63, 504


@dataclass(frozen=True)
class Simulation:
    paths: int = 10000
    block_days: int = 21
    seed: int = 42

    def __post_init__(self):
        if not 20 <= self.paths <= 50000 or not 1 <= self.block_days <= DAYS:
            raise ValueError("路径数须为 20–50000，区块长度须为 1–504 个交易日")


def execution_windows(bars):
    windows = {delay:{} for delay in DELAYS}
    for day, group in groupby(bars, key=lambda b:b.day):
        for bar in group:
            start = (bar.end-STEP).astimezone(NY)
            delay = start.hour*60+start.minute-570
            if delay in windows:
                windows[delay][day] = bar
            if delay >= max(DELAYS):
                break
        if any(day not in windows[d] for d in DELAYS):
            raise ValueError(f"{day} 成交窗口不完整")
    return windows


def block_stats(factors, length):
    """End, high, low and worst internal drawdown from each circular start."""
    result = []
    for i in range(len(factors)):
        value = high = low = 1.
        worst = 0.
        for j in range(length):
            value *= factors[(i+j) % len(factors)]
            high = max(high, value)
            low = min(low, value)
            worst = max(worst, 1-value/high)
        result.append((value, high, low, worst))
    return result


def paths(factors, config):
    if not 1 <= config.block_days <= len(factors) or min(factors) <= 0:
        raise ValueError("区块长度或净值序列无效")
    rng = Random(config.seed)
    n = len(factors)
    full, tail = divmod(n, config.block_days)
    blocks = [block_stats(factors, config.block_days)] * full
    if tail:
        blocks.append(block_stats(factors, tail))
    for _ in range(config.paths):
        value = peak = 1.
        worst = 0.
        for block in blocks:
            end, high, low, internal = block[rng.randrange(n)]
            # A peak preceding this block may dominate the within-block peak.
            worst = max(worst, internal, 1-value*low/peak)
            peak = max(peak, value*high)
            value *= end
        yield value-1, worst


def distribution(factors, config):
    returns, drawdowns = map(sorted, zip(*paths(factors, config)))
    n = config.paths
    tail = (n+19)//20
    def quantiles(values):
        return {f"p{p}":values[(n*p+99)//100-1] for p in (5, 50, 95)}
    return dict(total=quantiles(returns), drawdown=quantiles(drawdowns),
                worst_returns_mean=mean(returns[:tail]), worst_drawdowns_mean=mean(drawdowns[-tail:]),
                loss=sum(r < 0 for r in returns)/n, above_15=sum(d > .15 for d in drawdowns)/n)


def study(data, symbols, settings, digests, delayed, config):
    universe = validate(data, symbols)
    warmup = max(settings.lookback, regimes.PERIOD)+1
    needed = warmup+TRAIN+DAYS
    if len(data[SPY]) < needed:
        raise ValueError(f"压力测试至少需要 {needed} 个交易日")
    subset = {s:data[s][-needed:] for s in universe}
    baseline = walk_forward.evaluate(subset, symbols, settings, TRAIN, TEST)
    sample = {s:subset[s][TRAIN:] for s in universe}
    schedules = {"fixed":risk_schedule(sample[SPY], warmup),
                 "rolling":dict(enumerate(baseline["risk"]["daily"], warmup))}
    cases = []
    for name, multiplier, delay in product(schedules, MULTIPLIERS, DELAYS):
        cfg = replace(settings, fee=settings.fee*multiplier, bps=settings.bps*multiplier)
        execution = {s:delayed[s][delay] for s in symbols}
        run = simulate(sample, symbols, "equal", cfg, first=warmup,
                       schedule=schedules[name], execution=execution)
        if multiplier == 1 and delay == 0:
            key = "dynamic_equal" if name == "fixed" else "rolling"
            if run != baseline["runs"][key]:
                raise ValueError("基准情景与原始组合回放不一致")
        equity = [cfg.initial]+[d["equity"] for d in run["daily"]]
        factors = [float(b/a) for a,b in pairwise(equity)]
        cases.append(dict(strategy=name, multiplier=multiplier, delay=delay,
                          summary=run["summary"], ratios=run["ratios"],
                          simulation=distribution(factors, config)))
    return dict(version="stress-v1", symbols=sorted(symbols), settings=vars(settings),
                digests=digests, start=str(sample[SPY][warmup].day), end=str(sample[SPY][-1].day),
                days=DAYS, simulation=vars(config), train=TRAIN, test=TEST,
                selected=[f["selected"] for f in baseline["walk"]["folds"]], cases=cases)


LABELS = {"fixed":"固定规则", "rolling":"滚动选参"}


def chart(report):
    """Intervals use one common scale per metric across all scenarios."""
    rows = report["cases"]
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1060" height="870" viewBox="0 0 1060 870">',
             '<title>重采样路径的累计收益和最大回撤分布</title>',
             '<rect width="1060" height="870" rx="18" fill="#f5f8fb"/>',
             '<g font-family="Arial,PingFang SC,sans-serif" fill="#16364b" font-size="15">',
             '<text x="34" y="40" font-size="23" font-weight="bold">压力测试  /  区块重采样</text>',
             f'<text x="34" y="69">{report["start"]} 至 {report["end"]}　·　每组 {report["simulation"]["paths"]:,} 条路径　·　区块 {report["simulation"]["block_days"]} 日</text>',
             '<text x="34" y="102">成本 × 倍数　/　延迟</text>']
    for j, (field, label, color) in enumerate((("total","累计收益","#08776d"),
                                              ("drawdown","最大日末回撤","#ac5421"))):
        left = 230+j*410
        intervals = [c["simulation"][field] for c in rows]
        lo = min(0, min(v["p5"] for v in intervals))
        hi = max(.01, max(v["p95"] for v in intervals))
        def x(value):
            return left+300*(value-lo)/(hi-lo)
        parts.append(f'<text x="{left+150}" y="102" text-anchor="middle" font-weight="bold">{label}</text>')
        for value in sorted({lo, 0, hi}):
            parts.append(f'<path d="M{x(value)} 140V810" stroke="#ccd8df" stroke-dasharray="4 4"/>')
            parts.append(f'<text x="{x(value)}" y="128" text-anchor="middle">{value:.1%}</text>')
        for i, v in enumerate(intervals):
            y = 178+34*i+(42 if i>=9 else 0)
            if j == 0:
                c = rows[i]
                if i in (0,9):
                    parts.append(f'<text x="34" y="{y-25}" font-weight="bold">{LABELS[c["strategy"]]}</text>')
                parts.append(f'<text x="34" y="{y+5}">{c["multiplier"]}×　/　{c["delay"]} 分钟</text>')
            parts.append(f'<path d="M{x(v["p5"])} {y}H{x(v["p95"])}" stroke="{color}" stroke-width="7" stroke-opacity=".35"/>')
            parts.append(f'<circle cx="{x(v["p50"])}" cy="{y}" r="5" fill="{color}"/>')
            value = v["p5" if j == 0 else "p95"]
            parts.append(f'<text x="{left+378}" y="{y+5}" text-anchor="end" fill="{color}">{value:.2%}</text>')
    parts.append('<text x="34" y="846">横线为 P5 至 P95，圆点为中位数。数字分别为收益 P5 与回撤 P95。模拟频率只描述这批历史样本。</text>')
    return "\n".join(parts+["</g></svg>"])


def export(report):
    base = Path("data/reports")
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(prefix="stress-", dir=base))
    svg = chart(report)
    (folder/"stress.svg").write_text(svg, encoding="utf-8")
    (folder/"stress.json").write_text(json.dumps(report, default=str, indent=2), encoding="utf-8")
    rows = []
    for c in report["cases"]:
        s, sim = c["summary"], c["simulation"]
        rows.append(f"<tr><td>{LABELS[c['strategy']]}</td><td>{c['multiplier']}×</td><td>{c['delay']} 分</td>"
                    f"<td>{s['total']:+.2%}</td><td>{s['max_drawdown']:.2%}</td><td>{s['fills']}</td>"
                    f"<td>{sim['loss']:.2%}</td><td>{sim['above_15']:.2%}</td>"
                    f"<td>{sim['worst_returns_mean']:.2%}</td><td>{sim['worst_drawdowns_mean']:.2%}</td></tr>")
    page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>组合压力测试</title>
<style>body{max-width:1060px;margin:24px auto;padding:0 12px;font:15px/1.65 system-ui;color:#16364b}
svg{width:100%;height:auto;min-width:740px}section{overflow:auto}table{width:100%;white-space:nowrap}
td,th{text-align:right;border-bottom:1px solid #dde7ec;padding:6px;font-variant-numeric:tabular-nums}
tr:hover{background:#e9f5f4}</style><section>"""
    page += svg+"""</section><h2>历史回放与模拟尾部风险</h2>
固定规则为 1 日确认、横盘 70%。滚动方案按 252 日训练、63 日验证，沿用基准成本的四候选选参结果。
后四列为模拟统计，末两列分别对收益最低和回撤最大的 5% 路径取均值。
<section><table><tr><th>方案<th>成本<th>延迟<th>历史收益<th>历史回撤<th>成交<th>期末亏损占比<th>回撤超 15%<th>尾部收益<th>尾部回撤</tr>"""
    page += "".join(rows)+'</table></section><a href="stress.json">查看汇总数据</a></html>'
    (folder/"index.html").write_text(page, encoding="utf-8")
    return folder/"index.html"
