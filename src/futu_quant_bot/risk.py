"""Side-effect-free checks used by both replay and online sessions."""

from decimal import Decimal

TICK = Decimal("0.01")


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
