from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from .domain import STEP
from .execution import Execution
from .timeframes import aggregate
from .risk import action_for, limit_price
from .research import build
from .metrics import performance, percent, ratio

INITIAL = Decimal("10000")


@dataclass
class Replay:
    decisions: list
    orders: list
    events: list
    positions: list
    summary: dict
    fills: list


def simulate(bars, fee, *, name="sma", options=None, shares=1, slippage_bps=Decimal(0), allocation=None,
             execution=Execution(), interval="5m", session="RTH", blocked_entries=frozenset()):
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
        return execution.affordable(cash * allocation / 100, price*(1+rate), fee)

    def buy_and_hold(qty):
        first = bars[0].close * qty
        debit = first * (1+rate) + execution.charge(fee, qty)
        if qty and debit <= INITIAL and not any(b.reset for b in bars[1:]):
            return (bars[-1].close*qty - debit)/INITIAL

    market_sum = price_sum = Decimal(0)
    underwater = longest = holding_steps = 0

    # HOLD has no indicator. Keep its entry identical across comparisons.
    signals = None
    if interval != "5m":
        candles = {b.end: b for b in aggregate(bars, interval, session)}
        if name != "hold":
            signals = candles
    deferred = None
    strategy = build(name, options or {})
    cash = peak = INITIAL
    cost = realized = fees = drawdown = Decimal(0)
    position = daily = 0
    decisions, orders, events, positions = [], [], [], []
    fills = []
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
            if deferred:
                reasons["reset_cancel"] += 1
                deferred = None
            strategy = build(name, options or {})
            reasons["reset"] += 1
        if deferred:
            # A daily signal becomes a new DAY order at the next session open.
            signal_stamp, side, limit, lot = deferred
            daily += 1
            oid = len(orders) + 1
            orders.append((oid, signal_stamp, side, str(limit)))
            events.append((oid, (bar.end-STEP).isoformat(), "accepted"))
            pending = oid, side, limit, lot
            deferred = None
        if pending:
            oid, side, limit, lot = pending
            price, why = execution.match(bar, side, limit, lot)
            charge = execution.charge(fee, lot)
            if price is not None and side == "BUY" and price*lot*(1+rate)+charge > cash:
                price, why = None, "cash"
            if price is None:
                reasons["cancel_" + why] += 1
            else:
                amount = price * lot
                impact = amount * rate
                fills.append((oid, lot, str(price), str(charge), str(impact)))
                slippage += impact
                if side == "BUY":
                    entered = i
                    cost = price
                    entry_cost = charge + impact
                    cash -= amount + entry_cost
                    position = lot
                else:
                    gain = (price-cost)*lot
                    holding_steps += i - entered
                    realized += gain
                    trades.append(gain - entry_cost - charge - impact)
                    cash += amount - charge - impact
                    position = 0
                fees += charge
            events.append((oid, stamp, "filled" if price is not None else "cancelled"))
            pending = None

        candle = bar if signals is None else signals.get(bar.end)
        if candle is not None:
            held = int(position > 0)
            target, signal = strategy.update(candle.close, held)
            reasons[signal] += 1
            # Keep shared risk checks binary. Reserve the rest of the lot in cash.
            limit = limit_price(bar.close, "SELL" if held else "BUY")
            lot = position or (size(cash, limit) if limit else 0)
            reserve = (lot-1)*limit + execution.charge(fee, lot) + lot*limit*rate
            overnight = interval == "1d" and name != "hold"
            available = i+1 < len(bars) and (overnight or bars[i+1].day == bar.day)
            action = action_for(target, held, held, cash, limit, 0 if overnight else daily,
                                next_window=available,
                                fee=reserve)
            if not bar.volume and target != held:
                action = "no_volume"
            if action == "BUY" and not lot:
                action = "cash"
            if action == "BUY" and bar.day in blocked_entries:
                action = "regime_block"
            target *= lot
            if overnight and action in ("BUY", "SELL"):
                deferred = stamp, action, limit, lot
            elif action in ("BUY", "SELL"):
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
        price_sum += bar.close
        market_sum += position * bar.close
        underwater = underwater + 1 if equity < peak else 0
        longest = max(longest, underwater)
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak)
        positions.append((stamp, position, str(cash), str(equity)))
    # Full-period comparisons are computed only after every trading decision.
    benchmark = buy_and_hold(size(INITIAL, bars[0].close))
    matched = buy_and_hold(market_sum / price_sum)
    gross = equity - INITIAL + fees + slippage
    summary = dict(
        bars=len(bars), decision_bars=len(decisions), first=bars[0].end.isoformat(), last=stamp, gaps=0,
        signals=reasons["entry"] + reasons["cross_up"] + reasons["cross_down"],
        rejected=sum(reasons[k] for k in ("cash", "daily_limit", "invalid_tick", "no_next_window", "no_volume", "regime_block")),
        submitted=len(orders), filled=sum(e[2] == "filled" for e in events),
        open_orders=int(pending is not None), position=position, cash=str(cash),
        realized=str(realized), unrealized=str(position * (bars[-1].close - cost)),
        fees=str(fees), slippage=str(slippage), net=str(equity - INITIAL), max_drawdown=f"{drawdown:.6%}",
        reasons=dict(reasons),
        metrics=performance(INITIAL, list(days.values()), drawdown, trades,
                            exposure/len(bars), benchmark),
    )
    summary["metrics"].update(
        underwater_bars=longest, mean_holding_bars=ratio(holding_steps, len(trades)),
        matched_return=percent(matched),
        matched_excess=percent((equity-INITIAL)/INITIAL-matched) if matched is not None else None,
        breakeven_per_fill=ratio(gross, len(fills)) if gross >= 0 else None,
    )
    return Replay(decisions, orders, events, positions, summary, fills)
