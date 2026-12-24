"""US trading windows, in UTC, based on the exchange's New York calendar."""
from datetime import UTC, timedelta
from functools import lru_cache

from .domain import NY, STEP

MODES = ("RTH", "ETH")
REGULAR = frozenset(("MORNING", "AFTERNOON"))


def series_key(mode):
    if mode not in MODES:
        raise ValueError("仅支持 RTH 和 ETH")
    return f"5m/{mode}/NONE"


def bounds(row, mode):
    opening = row.open.to_pydatetime().astimezone(UTC)
    closing = row.close.to_pydatetime().astimezone(UTC)
    if mode == "RTH":
        return opening, closing
    if mode == "ETH":
        start = opening.astimezone(NY).replace(hour=4, minute=0)
        return start.astimezone(UTC), closing + timedelta(hours=4)
    raise ValueError("不支持的交易时段")


def ends(row, mode, until):
    start, close = bounds(row, mode)
    stamp = start + STEP
    while stamp <= min(until, close):
        yield stamp
        stamp += STEP


@lru_cache(maxsize=16)
def day_schedule(day):
    import exchange_calendars as xc

    schedule = xc.get_calendar("XNYS").schedule
    return schedule.loc[str(day)] if str(day) in schedule.index else None


def market_states(now, mode):
    row = day_schedule(now.astimezone(NY).date())
    if row is None:
        return frozenset()
    start, stop = bounds(row, mode)
    if not start <= now < stop:
        return frozenset()
    if now < row.open:
        return frozenset(("PRE_MARKET_BEGIN",))
    if now >= row.close:
        return frozenset(("AFTER_HOURS_BEGIN",))
    return REGULAR
