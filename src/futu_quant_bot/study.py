"""Historical coverage, chronological holdout selection and monthly attribution."""
from datetime import datetime
from decimal import Decimal
from itertools import groupby

from .domain import NY
from .replay import simulate
from .research import label


def coverage_plan(symbol, session, expected, data):
    actual = {b.end for b in data}
    days = {}
    for stamp in expected:
        day = stamp.astimezone(NY).date()
        days[day] = days.get(day, 0) + int(stamp not in actual)
    print(f"{symbol} {session}  交易日 {len(days)}  预期 {len(expected)} 根  缺失 {sum(days.values())} 根")
    extra = actual.difference(expected)
    if extra:
        raise ValueError(f"发现 {len(extra)} 根非预期行情，请核对缓存")
    # Separate complete days so suggested downloads never replace them.
    for (month, missing), group in groupby(days, lambda d: (d.strftime("%Y-%m"), bool(days[d]))):
        dates = list(group)
        if missing:
            print(f"{month} 缺 {sum(days[d] for d in dates)} 根")
            print(f"uv run python -m futu_quant_bot fetch --symbol {symbol} --session {session} "
                  f"--start {dates[0]} --end {dates[-1]}")
    return int(any(days.values()))


def _check_order(series):
    # Check the entire timeline before slicing. Each slice can be internally
    # ordered even when adjacent folds overlap or a date belongs to both sets.
    if any(series[i].end <= series[i-1].end for i in range(1, len(series))):
        raise ValueError("样本时间重复或乱序，无法隔离训练和验证")


def holdout(series, split, cases, fee, shares, slippage, allocation=None, **simulation):
    _check_order(series)
    boundary = next((i for i, b in enumerate(series) if b.day >= split), len(series))
    if not 0 < boundary < len(series):
        raise ValueError("分界日前后都需要完整交易日")
    training, test = series[:boundary], series[boundary:]
    scores = []
    for name, options in cases:
        run = simulate(training, fee, name=name, options=options,
                       shares=shares, slippage_bps=slippage, allocation=allocation, **simulation)
        scores.append(dict(strategy=label(name, options), net=run.summary["net"],
                           trades=run.summary["filled"]))
    best = max(range(len(scores)), key=lambda i: Decimal(scores[i]["net"]))
    info = dict(start=str(training[0].day), end=str(training[-1].day),
                split=str(split), ranking=scores, criterion="max_net_first_tie")
    return test, cases[best], info


def monthly(db, run_id, initial, *, yearly=False):
    rows = db.execute("SELECT stamp,equity FROM positions WHERE run_id=? ORDER BY stamp", (run_id,))
    balance = Decimal(initial)
    period = "%Y" if yearly else "%Y-%m"
    print("美东年份" if yearly else "美东月份", "| 期初 USD | 期末 USD | 净盈亏 USD | 收益率 | 期内最大回撤")
    for month, group in groupby(rows, lambda r: datetime.fromisoformat(r[0]).astimezone(NY).strftime(period)):
        opening = peak = balance
        worst = Decimal(0)
        for _, equity in group:
            balance = Decimal(equity)
            peak = max(peak, balance)
            if peak > 0:
                worst = max(worst, (peak-balance)/peak)
        change = balance-opening
        rate = f"{change/opening:.6%}" if opening > 0 else "N/A"
        print(month, opening, balance, change, rate, f"{worst:.6%}", sep=" | ")


def folds(series, train, test):
    """Slide by test sessions. Only yield complete, disjoint validation periods."""
    _check_order(series)
    starts = [i for i, bar in enumerate(series) if not i or bar.day != series[i-1].day]
    count = len(starts)
    if train < 1 or test < 1 or train + test > count:
        raise ValueError(f"训练和验证均须为正且总长度不超过 {count} 个交易日")
    starts.append(len(series))
    for i in range(train, count-test+1, test):
        yield series[starts[i-train]:starts[i+test]], series[starts[i]].day
    if (count-train) % test:
        print(f"末尾 {(count-train) % test} 个交易日不足一个验证窗口，已跳过")


def bootstrap(db, run_id, initial, paths, seed):
    """IID resampling of marked daily returns over the original horizon."""
    from random import Random

    closes = {}
    for stamp, equity in db.execute(
            "SELECT stamp,equity FROM positions WHERE run_id=? ORDER BY stamp", (run_id,)):
        closes[datetime.fromisoformat(stamp).astimezone(NY).date()] = Decimal(equity)
    values = [Decimal(initial), *closes.values()]
    if len(closes) < 20 or min(values) <= 0:
        raise ValueError("重采样需要至少 20 个交易日且每日权益为正")
    factors = [float(b/a) for a, b in zip(values, values[1:])]
    rng = Random(seed)
    outcomes, losses = [], []
    for _ in range(paths):
        wealth = peak = 1.0
        drawdown = 0.0
        for _ in factors:
            wealth *= rng.choice(factors)
            peak = max(peak, wealth)
            drawdown = max(drawdown, 1-wealth/peak)
        outcomes.append(wealth-1)
        losses.append(drawdown)
    outcomes.sort()
    losses.sort()
    def quantile(items, pct):
        return items[(paths*pct+99)//100-1]
    print(f"日收益独立有放回抽样 · {len(closes)} 日 · {paths} 条路径 · 种子 {seed}")
    print("期末收益率", *(f"P{p} {quantile(outcomes,p):.4%}" for p in (5,50,95)))
    print(f"日末最大回撤 P95 {quantile(losses,95):.4%}  亏损路径占比 "
          f"{sum(v < 0 for v in outcomes)/paths:.2%}")
    print("忽略收益的时间相关性和日内波动，仅供压力测试。")
