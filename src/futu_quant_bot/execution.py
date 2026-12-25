"""Offline, all-or-none execution on one five-minute bar."""
from dataclasses import dataclass
from decimal import Decimal as D

from .risk import TICK

MODELS = ("touch", "through", "open")


@dataclass(frozen=True)
class Execution:
    model: str = "touch"
    commission: D = D(0)
    minimum: D = D(0)
    platform: D = D(0)
    participation: D | None = None

    def __post_init__(self):
        if self.model not in MODELS:
            raise ValueError("未知成交模型")
        for x in (self.commission, self.minimum, self.platform):
            if not x.is_finite() or not 0 <= x <= 10000:
                raise ValueError("佣金、最低佣金与平台费均须在 0 至 10000 美元之间")
        cap = self.participation
        if self.model == "open" and cap is not None:
            raise ValueError("开盘成交不能使用尚未发生的整根成交量上限")
        if cap is not None and (not cap.is_finite() or not 0 < cap <= 100):
            raise ValueError("成交量上限须大于 0 且不超过 100%")

    def charge(self, fixed, qty):
        return fixed + self.platform + max(self.minimum, self.commission * qty)

    def affordable(self, budget, unit, fixed):
        # Both the commission floor and the per-share tariff must fit.
        remaining = budget - fixed - self.platform
        return max(0, min(10000, int((remaining-self.minimum)/unit),
                          int(remaining/(unit+self.commission))))

    def match(self, bar, side, limit, qty):
        if not bar.volume or (self.participation is not None
                              and qty * 100 > bar.volume * self.participation):
            return None, "volume"
        if self.model == "open":
            return bar.open, None
        margin = TICK if self.model == "through" else D(0)
        reached = bar.low <= limit-margin if side == "BUY" else bar.high >= limit+margin
        return (limit, None) if reached else (None, "price")
