"""Side-effect-free checks used by both replay and online sessions."""

from decimal import Decimal

TICK = Decimal("0.01")


def limit_price(close, side, tick=TICK):
    """Keep the limit no worse than the unrounded signal close."""
    if side not in ("BUY", "SELL") or not tick.is_finite() or tick <= 0:
        raise ValueError("非法方向或价格步长")
    remainder = close % tick
    if not remainder:
        return close
    return close - remainder + (tick if side == "SELL" else 0)


def action_for(target, position, sellable, cash, price, daily, *, pending=False,
               next_window=True, fee=Decimal(0), tick=TICK):
    if target not in (0, 1) or position not in (0, 1):
        return "quantity"
    if target == position:
        return "none"
    if pending:
        return "pending"
    if not next_window:
        return "no_next_window"
    if daily >= 10:
        return "daily_limit"
    if not price.is_finite() or price <= 0 or tick <= 0 or price % tick:
        return "invalid_tick"
    if target and (not cash.is_finite() or cash < price + fee):
        return "cash"
    if not target and sellable < 1:
        return "sellable"
    return "BUY" if target else "SELL"
