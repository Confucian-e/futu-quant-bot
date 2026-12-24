from datetime import UTC, datetime
from decimal import Decimal

from .domain import NY, Bar
from .sessions import bounds, ends


def windows(start, end, now, mode="RTH"):
    import exchange_calendars as xc

    calendar = xc.get_calendar("XNYS")
    if start < calendar.first_session.date() or end > calendar.last_session.date():
        raise ValueError("日期超出本地交易日历范围")
    schedule = calendar.schedule.loc[str(start):str(end)]
    if end > now.astimezone(NY).date():
        raise ValueError("结束日不能晚于美东今天，请缩短日期范围")
    expected = []
    for row in schedule.itertuples():
        if bounds(row, mode)[1] > now:
            raise ValueError("区间含未收市的交易日，请等收市后再试或缩短日期范围")
        expected.extend(ends(row, mode, now))
    if not expected:
        raise ValueError("区间内没有已收盘的 K 线，请检查日期")
    return expected


def normalize(rows, resets, expected, now):
    allowed = set(expected)
    first = {}
    for stamp in expected:
        first.setdefault(stamp.astimezone(NY).date(), stamp)
    unique = {}
    for row in rows:
        stamp = datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S").replace(tzinfo=NY)
        end = stamp.astimezone(UTC)
        if end > now:
            continue
        if end not in allowed:
            raise ValueError(f"非预期 K 线窗口 {stamp}，请检查数据源和时区")
        volume = Decimal(str(row[5]))
        if not volume.is_finite() or volume < 0:
            raise ValueError("成交量非法")
        bar = Bar(end, *(Decimal(str(x)) for x in row[1:5]), volume,
                  stamp.date().isoformat() in resets and end == first[stamp.date()])
        if unique.setdefault(end, bar) != bar:
            raise ValueError(f"重复窗口数据冲突 {stamp}，请重新下载")
    return [unique[t] for t in sorted(unique)]


def coverage(bars, expected):
    missing = sorted(set(expected).difference(b.end for b in bars))
    detail = f"，首个缺口 {missing[0].astimezone(NY)}" if missing else ""
    return len(missing), f"{len(bars)}/{len(expected)} 根，缺口 {len(missing)}{detail}"
