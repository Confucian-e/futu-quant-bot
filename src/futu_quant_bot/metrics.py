"""Performance on marked account equity and net closed trades."""
from decimal import Decimal as D
from statistics import mean, stdev


def percent(x):
    return f"{x:.6%}" if x is not None else None


def ratio(x, y):
    return f"{x/y:.4f}" if y else None


def risk_ratios(initial, days, drawdown):
    total = days[-1]/initial - 1
    annual = sharpe = sortino = calmar = None
    if len(days) >= 20 and min(days) > 0:
        returns = [end/start-1 for start, end in zip([initial]+days, days)]
        annual = (1+total)**(D(252)/len(days))-1
        downside = mean(min(D(0), r)**2 for r in returns).sqrt()
        scaled = mean(returns)*D(252).sqrt()
        sharpe = ratio(scaled, stdev(returns))
        sortino = ratio(scaled, downside)
        calmar = ratio(annual, drawdown)
    return dict(annual_return=percent(annual), sharpe=sharpe, sortino=sortino, calmar=calmar)


def performance(initial, days, drawdown, trades, exposure, benchmark):
    total = days[-1]/initial - 1
    streak = longest_loss = 0
    for pnl in trades:
        streak = streak + 1 if pnl < 0 else 0
        longest_loss = max(longest_loss, streak)
    wins = [v for v in trades if v > 0]
    losses = [-v for v in trades if v < 0]
    return dict(
        days=len(days), total_return=percent(total), **risk_ratios(initial, days, drawdown),
        utilization=percent(exposure),
        longest_loss=longest_loss, expectancy=ratio(sum(trades, D(0)), len(trades)),
        closed=len(trades), win_rate=percent(D(len(wins))/len(trades) if trades else None),
        payoff=ratio(mean(wins), mean(losses)) if wins and losses else None,
        profit_factor=ratio(sum(wins, D(0)), sum(losses)),
        benchmark=percent(benchmark), excess=percent(total-benchmark) if benchmark is not None else None,
    )
