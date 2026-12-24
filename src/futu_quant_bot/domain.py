from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
STEP = timedelta(minutes=5)


@dataclass(frozen=True)
class Bar:
    end: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    reset: bool = False

    @property
    def day(self):
        return self.end.astimezone(NY).date()

    def __post_init__(self):
        prices = (self.open, self.high, self.low, self.close)
        if (self.end.tzinfo != UTC or self.volume < 0
                or not all(p.is_finite() and p > 0 for p in prices)
                or not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high):
            raise ValueError("K 线价格、时间或成交量非法，请重新下载")


class Halt(Exception):
    """Safe to show the operator. Never include raw SDK messages."""


@dataclass(frozen=True)
class Balance:
    position: Decimal
    sellable: Decimal
    cash: Decimal


class Reconnect(Halt):
    """Rebuild the session before considering any further signals."""
