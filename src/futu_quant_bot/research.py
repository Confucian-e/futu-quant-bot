"""Offline strategy factories. All strategies consume completed closes only."""
from collections import deque
from itertools import product
from decimal import Decimal as D

from .strategy import MovingAverage

DEFAULTS = {
    "sma": dict(fast=5, slow=20),
    "ema": dict(fast=5, slow=20),
    "macd": dict(fast=12, slow=26, signal=9),
    "rsi": dict(period=14, lower=30, upper=70),
    "bollinger": dict(period=20, width=2),
    "hold": {},
}


def parameters(name, overrides):
    values = DEFAULTS[name].copy()
    for key, value in overrides.items():
        if value is None:
            continue
        if key not in values:
            raise ValueError(f"{name} 不支持 --{key}")
        if not 1 <= value <= 10000:
            raise ValueError(f"--{key} 需在 1 到 10000 之间")
        values[key] = value
    if "fast" in values and values["fast"] >= values["slow"]:
        raise ValueError("要求 fast < slow")
    if values.get("period") == 1 or values.get("signal") == 1:
        raise ValueError("period 和 signal 至少为 2")
    if name == "rsi" and not values["lower"] < values["upper"] < 100:
        raise ValueError("要求 0 < lower < upper < 100")
    return values


class Average:
    def __init__(self, period, method):
        self.window = deque()
        self.n = period
        self.method = method
        self.total = D(0)
        self.value = None

    def add(self, x):
        if self.value is not None and self.method != "sma":
            weight = D(1)/self.n if self.method == "wilder" else D(2)/(self.n+1)
            self.value += weight * (x - self.value)
        else:
            self.window.append(x)
            self.total += x
            if len(self.window) > self.n:
                self.total -= self.window.popleft()
            if len(self.window) == self.n:
                self.value = self.total / self.n
        return self.value


def spreads(name, fast, slow, signal=None):
    short, long = Average(fast, name), Average(slow, name)
    trigger = Average(signal, "ema") if signal else None

    def measure(price):
        a, b = short.add(price), long.add(price)
        if b is None:
            return None
        diff = a-b
        base = trigger.add(diff) if trigger else D(0)
        if base is not None:
            return diff-base, diff-base
    return measure


def rsi(period, lower, upper):
    gains, losses = Average(period, "wilder"), Average(period, "wilder")
    last = None

    def measure(price):
        nonlocal last
        previous, last = last, price
        if previous is None:
            return None
        gain = gains.add(max(price-previous, D(0)))
        loss = losses.add(max(previous-price, D(0)))
        if gain is not None:
            value = 100*gain/(gain+loss) if gain+loss else D(50)
            return value-lower, value-upper
    return measure


def bollinger(period, width):
    mean = Average(period, "sma")
    squares = Average(period, "sma")

    def measure(price):
        mid, second = mean.add(price), squares.add(price*price)
        if mid is not None:
            offset = width * max(D(0), second-mid*mid).sqrt()
            return price-mid+offset, price-mid-offset
    return measure


class Cross:
    def __init__(self, measure):
        self.measure = measure
        self.previous = None

    def update(self, close, position):
        prior, self.previous = self.previous, self.measure(close)
        if prior is None or self.previous is None:
            return position, "warmup"
        if prior[0] <= 0 < self.previous[0]:
            return 1, "cross_up"
        if prior[1] >= 0 > self.previous[1]:
            return 0, "cross_down"
        return position, "hold"


class BuyHold:
    def update(self, close, position):
        return (1, "hold") if position else (1, "entry")


def build(name, options):
    p = parameters(name, options)
    if name == "sma" and p == DEFAULTS["sma"]:
        return MovingAverage()
    if name == "hold":
        return BuyHold()
    if name in ("rsi", "bollinger"):
        return Cross((rsi if name == "rsi" else bollinger)(**p))
    return Cross(spreads(name, **p))


def plans(args):
    overrides = {k: getattr(args, k) for k in set().union(*DEFAULTS.values())}
    if args.macd_grid:
        if (args.compare or args.grid is not None or args.strategy not in (None, "macd")
                or any(v is not None for v in overrides.values())):
            raise ValueError("--macd-grid 不可与其他策略、参数或扫描选项混用")
        try:
            axes = [list(map(int, axis.split(","))) for axis in args.macd_grid]
        except ValueError:
            raise ValueError("MACD 三轴请分别提供逗号分隔的整数") from None
        if (any(len(a) != len(set(a)) for a in axes)
                or len(axes[0])*len(axes[1])*len(axes[2]) > 512):
            raise ValueError("MACD 各轴不能重复，组合最多 512 组")
        return [("macd", parameters("macd", dict(fast=f, slow=s, signal=t)))
                for f, s, t in product(*axes)]
    if args.compare:
        if any(v is not None for v in overrides.values()):
            raise ValueError("--compare 仅比较各策略默认参数")
        return list(DEFAULTS.items())
    name = args.strategy or "sma"
    if args.grid is None:
        return [(name, parameters(name, overrides))]
    if name not in ("sma", "ema", "macd") or args.fast is not None or args.slow is not None:
        raise ValueError("--grid 仅适用于 sma/ema/macd，不能同时指定 fast 或 slow")
    try:
        pairs = [tuple(map(int, pair.split(":"))) for pair in args.grid.split(",")]
        if not 1 <= len(pairs) <= 32 or len(set(pairs)) != len(pairs) or any(len(p) != 2 for p in pairs):
            raise ValueError
    except ValueError:
        raise ValueError("--grid 请提供最多 32 组不重复的快慢周期，例如 5:20,10:30") from None
    return [(name, parameters(name, dict(overrides, fast=f, slow=s))) for f, s in pairs]


def label(name, options):
    if name == "sma" and options == DEFAULTS["sma"]:
        return "SMA5/20-v1"
    return name.upper() + "/".join(map(str, options.values())) + "-v1"
