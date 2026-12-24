from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from .strategy import MovingAverage

INITIAL = Decimal("10000")
TICK = Decimal("0.01")


@dataclass
class Replay:
    decisions: list
    orders: list
    events: list
    positions: list
    summary: dict


def simulate(bars, fee):
    if not fee.is_finite() or fee < 0:
        raise ValueError("费用必须是非负有限数")
    strategy = MovingAverage()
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
        if not i or bars[i-1].day != bar.day:
            daily = 0
        if bar.reset:
            if position:
                raise ValueError(f"{bar.day} 持仓跨公司行动，请分段回放以免错算盈亏")
            strategy = MovingAverage()
            reasons["reset"] += 1
        if pending:
            oid, side, limit = pending
            touched = bar.low <= limit if side == "BUY" else bar.high >= limit
            if touched:
                if side == "BUY":
                    cost = limit
                    cash -= limit + fee
                    position = 1
                else:
                    realized += limit - cost
                    cash += limit - fee
                    position = 0
                fees += fee
            events.append((oid, stamp, "filled" if touched else "cancelled"))
            pending = None

        target, signal = strategy.update(bar.close, position)
        reasons[signal] += 1
        action = "none"
        if target != position:
            if i + 1 == len(bars) or bars[i+1].day != bar.day:
                action = "no_next_window"
            elif daily >= 10:
                action = "daily_limit"
            elif target and cash < bar.close + fee:
                action = "cash"
            elif bar.close % TICK:
                action = "invalid_tick"
            else:
                daily += 1
                action = "BUY" if target else "SELL"
                oid = len(orders) + 1
                pending = oid, action, bar.close
                orders.append((oid, stamp, action, str(bar.close)))
                events.append((oid, stamp, "accepted"))
            reasons[action] += 1
        decisions.append((stamp, signal, target, action))
        equity = cash + position * bar.close
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak)
        positions.append((stamp, position, str(cash), str(equity)))
    summary = dict(
        bars=len(bars), first=bars[0].end.isoformat(), last=stamp, gaps=0,
        signals=reasons["cross_up"] + reasons["cross_down"],
        rejected=sum(reasons[k] for k in ("cash", "daily_limit", "invalid_tick", "no_next_window")),
        submitted=len(orders), filled=sum(e[2] == "filled" for e in events),
        open_orders=int(pending is not None), position=position, cash=str(cash),
        realized=str(realized), unrealized=str(position * (bars[-1].close - cost)),
        fees=str(fees), net=str(equity - INITIAL), max_drawdown=f"{drawdown:.6%}",
        reasons=dict(reasons),
    )
    return Replay(decisions, orders, events, positions, summary)
