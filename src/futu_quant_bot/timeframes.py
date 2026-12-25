"""Aggregate complete exchange sessions without crossing a session boundary."""
from datetime import timedelta
from itertools import groupby

from .bars import windows
from .domain import Bar

INTERVALS = {"5m": 1, "15m": 3, "30m": 6, "60m": 12, "1d": None}


def aggregate(series, interval, session="RTH"):
    if interval not in INTERVALS or not series:
        raise ValueError("信号周期或行情非法")
    # The CLI already checks coverage. Direct callers must not promote a
    # truncated session into a completed daily candle either.
    expected = windows(series[0].day, series[-1].day,
                       series[-1].end + timedelta(days=1), session)
    if [b.end for b in series] != expected:
        raise ValueError("聚合要求完整、连续且有序的交易日")
    for _, group in groupby(series, key=lambda b: b.day):
        day = list(group)
        if any(b.reset for b in day[1:]):
            raise ValueError("公司行动必须标记在交易日首根")
        width = INTERVALS[interval] or len(day)
        for i in range(0, len(day), width):
            chunk = day[i:i+width]
            yield Bar(chunk[-1].end, chunk[0].open, max(b.high for b in chunk),
                      min(b.low for b in chunk), chunk[-1].close,
                      sum(b.volume for b in chunk), chunk[0].reset)
