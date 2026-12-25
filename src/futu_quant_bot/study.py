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


def holdout(series, split, cases, fee, shares, slippage):
    boundary = next((i for i, b in enumerate(series) if b.day >= split), len(series))
    if not 0 < boundary < len(series):
        raise ValueError("分界日前后都需要完整交易日")
    training, test = series[:boundary], series[boundary:]
    scores = []
    for name, options in cases:
        run = simulate(training, fee, name=name, options=options,
                       shares=shares, slippage_bps=slippage)
        scores.append(dict(strategy=label(name, options), net=run.summary["net"],
                           trades=run.summary["filled"]))
    best = max(range(len(scores)), key=lambda i: Decimal(scores[i]["net"]))
    info = dict(start=str(training[0].day), end=str(training[-1].day),
                split=str(split), ranking=scores, criterion="max_net_first_tie")
    return test, cases[best], info


def monthly(db, run_id, initial):
    rows = db.execute("SELECT stamp,equity FROM positions WHERE run_id=? ORDER BY stamp", (run_id,))
    balance = Decimal(initial)
    print("美东月份 | 期初 USD | 期末 USD | 净盈亏 USD | 收益率 | 月内最大回撤")
    for month, group in groupby(rows, lambda r: datetime.fromisoformat(r[0]).astimezone(NY).strftime("%Y-%m")):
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
