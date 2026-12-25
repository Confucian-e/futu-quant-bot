from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from .domain import STEP
from .risk import action_for, limit_price
from .research import build
from .metrics import performance

INITIAL = Decimal("10000")


@dataclass
class Replay:
    decisions: list
    orders: list
    events: list
    positions: list
    summary: dict


def simulate(bars, fee, *, name="sma", options=None, shares=1, slippage_bps=Decimal(0), allocation=None):
    if not fee.is_finite() or fee < 0:
        raise ValueError("费用必须是非负有限数")
    if not bars:
        raise ValueError("回放需要至少一根 K 线")
    if type(shares) is not int or not 1 <= shares <= 10000:
        raise ValueError("股数需为 1 到 10000 的整数")
    if not slippage_bps.is_finite() or not 0 <= slippage_bps <= 10000:
        raise ValueError("滑点需在 0 至 10000 基点之间")
    rate = slippage_bps / 10000
    slippage = exposure = Decimal(0)
    days, trades = {}, []
    if allocation is not None and not 1 <= allocation <= 100:
        raise ValueError("仓位比例应在 1 至 100 之间")

    def size(cash, price):
        if allocation is None:
            return shares
        budget = cash * allocation / 100 - fee
        return max(0, min(10000, int(budget / (price*(1+rate)))))

    benchmark_qty = size(INITIAL, bars[0].close)
    first = bars[0].close * benchmark_qty
    benchmark = None
    if benchmark_qty and first * (1+rate) + fee <= INITIAL and not any(b.reset for b in bars[1:]):
        benchmark = (bars[-1].close*benchmark_qty - first - first*rate - fee)/INITIAL

    strategy = build(name, options or {})
    cash = peak = INITIAL
    cost = realized = fees = drawdown = Decimal(0)
    position = daily = 0
    decisions, orders, events, positions = [], [], [], []
    pending = None
    reasons = Counter()
    for i, bar in enumerate(bars):
        stamp = bar.end.isoformat()
        if i and bar.end <= bars[i-1].end:
            raise ValueError("回放数据重复或乱序")
        if i and bars[i-1].day == bar.day and bar.end - bars[i-1].end != STEP:
            raise ValueError("日内回放窗口不连续")
        if not i or bars[i-1].day != bar.day:
            daily = 0
        if bar.reset:
            if position or pending:
                raise ValueError(f"{bar.day} 持仓跨公司行动，请分段回放以免错算盈亏")
            strategy = build(name, options or {})
            reasons["reset"] += 1
        if pending:
            oid, side, limit, lot = pending
            touched = bar.low <= limit if side == "BUY" else bar.high >= limit
            touched = touched and bar.volume > 0
            if touched:
                amount = limit * lot
                impact = amount * rate
                slippage += impact
                if side == "BUY":
                    cost = limit
                    entry_cost = fee + impact
                    cash -= amount + entry_cost
                    position = lot
                else:
                    gain = (limit-cost)*lot
                    realized += gain
                    trades.append(gain - entry_cost - fee - impact)
                    cash += amount - fee - impact
                    position = 0
                fees += fee
            events.append((oid, stamp, "filled" if touched else "cancelled"))
            pending = None

        held = int(position > 0)
        target, signal = strategy.update(bar.close, held)
        reasons[signal] += 1
        # Keep shared risk checks binary. Reserve the rest of the lot in cash.
        limit = limit_price(bar.close, "SELL" if held else "BUY")
        lot = position or (size(cash, limit) if limit else 0)
        reserve = (lot-1)*limit + fee + lot*limit*rate
        action = action_for(target, held, held, cash, limit, daily,
                            next_window=i+1 < len(bars) and bars[i+1].day == bar.day,
                            fee=reserve)
        if not bar.volume and target != held:
            action = "no_volume"
        if action == "BUY" and not lot:
            action = "cash"
        target *= lot
        if action in ("BUY", "SELL"):
            daily += 1
            oid = len(orders) + 1
            pending = oid, action, limit, lot
            orders.append((oid, stamp, action, str(limit)))
            events.append((oid, stamp, "accepted"))
        if action != "none":
            reasons[action] += 1
        decisions.append((stamp, signal, target, action))
        equity = cash + position * bar.close
        days[bar.day] = equity
        if equity > 0:
            exposure += position * bar.close / equity
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak)
        positions.append((stamp, position, str(cash), str(equity)))
    summary = dict(
        bars=len(bars), first=bars[0].end.isoformat(), last=stamp, gaps=0,
        signals=reasons["entry"] + reasons["cross_up"] + reasons["cross_down"],
        rejected=sum(reasons[k] for k in ("cash", "daily_limit", "invalid_tick", "no_next_window", "no_volume")),
        submitted=len(orders), filled=sum(e[2] == "filled" for e in events),
        open_orders=int(pending is not None), position=position, cash=str(cash),
        realized=str(realized), unrealized=str(position * (bars[-1].close - cost)),
        fees=str(fees), slippage=str(slippage), net=str(equity - INITIAL), max_drawdown=f"{drawdown:.6%}",
        reasons=dict(reasons),
        metrics=performance(INITIAL, list(days.values()), drawdown, trades,
                            exposure/len(bars), benchmark),
    )
    return Replay(decisions, orders, events, positions, summary)
