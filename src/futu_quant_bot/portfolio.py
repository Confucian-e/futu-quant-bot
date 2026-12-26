"""Offline long-only portfolios. Orders use prior closes and settle against one cash ledger."""
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal as D, InvalidOperation
from itertools import pairwise
from pathlib import Path
from statistics import correlation, stdev
from tempfile import mkdtemp

from . import bars, metrics, regimes, store
from .timeframes import aggregate

SPY = "US.SPY"
METHODS = ("equal", "inverse", "spy")


@dataclass(frozen=True)
class Settings:
    initial: D = D("10000")
    fee: D = D("0.50")
    bps: D = D("2")
    cap: D = D("1")
    lookback: int = 20
    frequency: str = "monthly"

    def __post_init__(self):
        if (not all(v.is_finite() for v in (self.initial, self.fee, self.bps, self.cap))
                or not 0 < self.initial <= 10**10 or not 0 <= self.fee < self.initial
                or not 0 <= self.bps < 10000 or not 0 < self.cap <= 1
                or not 2 <= self.lookback <= 252 or self.frequency not in ("monthly", "quarterly")):
            raise ValueError("检查资金、费用、滑点、目标权重上限和回看期（2–252 日）")


def returns(prices):
    return [b.close/a.close-1 for a, b in pairwise(prices)]


def weights(history, cap, inverse):
    # Freeze capped names, then redistribute only among the remaining names.
    if cap*len(history) < 1:
        raise ValueError("权重上限过低，无法分配 100% 目标权重")
    scores = {}
    for name, window in history.items():
        vol = stdev(returns(window)) if inverse else D(1)
        if not vol:
            raise ValueError(f"{name} 历史波动率为零，无法计算逆波动率")
        scores[name] = 1/vol
    result = {}
    while scores:
        budget = 1-sum(result.values())
        total = sum(scores.values())
        proposal = {s: budget*v/total for s, v in scores.items()}
        limited = [s for s, w in proposal.items() if w > cap]
        if not limited:
            result.update(proposal)
            break
        for s in limited:
            result[s] = cap
            del scores[s]
    return result


def rebalance(cash, held, target, opening, settings):
    """Sell before buying. Reduce unaffordable buys in sorted symbol order."""
    events = []
    rate = settings.bps/10000
    for symbol in sorted(held, key=lambda s: (target[s] > held[s], s)):
        delta = target[symbol]-held[symbol]
        if not delta:
            continue
        bar = opening[symbol]
        price = bar.open
        qty = delta
        if not bar.volume:
            qty = 0
        elif delta > 0:
            affordable = max(0, int((cash-settings.fee)/(price*(1+rate))))
            qty = min(delta, affordable)
        elif cash-delta*price*(1-rate) < settings.fee:
            qty = 0
        commission = settings.fee if qty else D(0)
        slippage = abs(qty)*price*rate
        cash -= qty*price + commission + slippage
        held[symbol] += qty
        if cash < 0 or held[symbol] < 0:
            raise ValueError("调仓后余额或持仓异常")
        events.append(dict(symbol=symbol, requested=delta, filled=qty, price=price,
                           fee=commission, slippage=slippage, cash=cash,
                           status="filled" if qty == delta else "cash" if bar.volume else "volume"))
    return cash, events


@dataclass(frozen=True)
class RiskPolicy:
    confirm_days: int = 1
    sideways_weight: int = 70

    def __post_init__(self):
        if not 1 <= self.confirm_days <= 20 or not 40 < self.sideways_weight < 100:
            raise ValueError("确认天数需为 1–20，横盘仓位需介于下跌和上涨档之间（41–99）")


def risk_schedule(calendar, first, policy=RiskPolicy(), *, states=None):
    """The opening budget uses only closes available at the preceding close."""
    if first < regimes.PERIOD + 1:
        raise ValueError("SPY 状态预热不足")
    schedule = {}
    active = previous = None
    streak = 0
    for i in range(first, len(calendar)):
        window = calendar[i-regimes.PERIOD-1:i]
        if states is None:
            state, change, vol = regimes.classify([b.close for b in window])
        else:
            state, change, vol = states[i]
        trend, volatility = state.split("·")
        signal = D(".2") if volatility == "高波" else {
            "上涨": D(1), "横盘": D(policy.sideways_weight)/100, "下跌": D(".4")
        }[trend]
        streak = streak+1 if signal == previous else 1
        previous = signal
        # Open at the first known budget. Never delay a high-volatility cut.
        if active is None or volatility == "高波" or streak >= policy.confirm_days:
            active = signal
        schedule[i] = dict(as_of=str(window[-1].day), day=str(calendar[i].day),
                           state=state, change=change, volatility=vol, signal=signal, streak=streak, exposure=active)
    return schedule


def simulate(data, symbols, method, cfg, *, first=None, schedule=None, execution=None):
    names = [SPY] if method == "spy" else sorted(symbols)
    held = dict.fromkeys(names, 0)
    cash = peak = cfg.initial
    drawdown = turnover = fees = impact = D(0)
    daily, events, plans = [], [], []
    period = None
    peak_day = trough = recovery = worst_peak = None
    calendar = data[SPY]
    last_exposure = None
    for i in range(first if first is not None else cfg.lookback+1, len(calendar)):
        day = calendar[i].day
        month = day.year, (day.month-1)//(3 if cfg.frequency == "quarterly" else 1)
        exposure = schedule[i]["exposure"] if schedule is not None else D(1)
        scheduled = period is None or (method != "spy" and period != month)
        if scheduled:
            period = month
            history = {s: data[s][i-cfg.lookback-1:i] for s in names}
            base = {SPY: D(1)} if method == "spy" else weights(history, cfg.cap, method == "inverse")
        if scheduled or exposure != last_exposure:
            last_exposure = exposure
            w = {s: base[s]*exposure for s in names}
            previous = {s: data[s][i-1].close for s in names}
            nav = cash + sum(held[s]*previous[s] for s in names)
            target = {s: int(nav*w[s]/previous[s]) for s in names}
            plans.append(dict(as_of=str(calendar[i-1].day), day=str(day), weights=w, target=target))
            if schedule is not None:
                plans[-1].update(reason="scheduled" if scheduled else "risk", base=base,
                                 exposure=exposure, state=schedule[i]["state"])
            opening = {s: data[s][i] if execution is None else execution[s][day] for s in names}
            cash, changes = rebalance(cash, held, target, opening, cfg)
            for item in changes:
                fees += item["fee"]
                impact += item["slippage"]
                turnover += abs(item["filled"])*item["price"]
                events.append(dict(day=str(day), **item))
        equity = cash + sum(held[s]*data[s][i].close for s in names)
        if equity <= 0:
            raise ValueError("账户权益已耗尽，无法计算风险指标")
        if equity >= peak:
            if trough and recovery is None:
                recovery = str(day)
            peak, peak_day = equity, str(day)
        dd = 1-equity/peak
        if dd > drawdown:
            drawdown, worst_peak, trough, recovery = dd, peak_day or "initial", str(day), None
        daily.append(dict(day=str(day), cash=cash, shares=held.copy(), equity=equity, drawdown=dd))
    if not daily:
        raise ValueError("回放区间不足，至少需要回看期再加两个交易日")
    path = [cfg.initial] + [d["equity"] for d in daily]
    changes = [b/a-1 for a, b in pairwise(path)]
    summary = dict(net=path[-1]-cfg.initial, total=path[-1]/cfg.initial-1, max_drawdown=drawdown,
                   annual_vol=stdev(changes)*D(252).sqrt() if len(changes) >= 20 else None,
                   peak_day=worst_peak, trough_day=trough, recovery_day=recovery,
                   fees=fees, slippage=impact, turnover_usd=turnover,
                   fills=sum(bool(e["filled"]) for e in events),
                   reduced=sum(e["filled"] != e["requested"] for e in events),
                   cash_fraction=sum(d["cash"]/d["equity"] for d in daily)/len(daily))
    return dict(summary=summary, ratios=metrics.risk_ratios(cfg.initial, path[1:], drawdown),
                daily=daily, orders=events, plans=plans)


def validate(data, symbols):
    if len(symbols) < 2 or len(set(symbols)) != len(symbols):
        raise ValueError("组合至少需要两个不同的标的")
    universe = sorted(set(symbols) | {SPY})
    dates = [b.end for b in data[SPY]]
    if any(a.day >= b.day for a, b in pairwise(data[SPY])):
        raise ValueError("交易日重复或乱序")
    for s in universe:
        if [b.end for b in data[s]] != dates:
            raise ValueError(f"{s} 与基准日期未对齐")
    return universe


def correlations(data, universe, first):
    # Ex-post diagnostics only. Include the first invested day's overnight change.
    daily = {s: list(map(float, returns(data[s][first-1:]))) for s in universe}
    variable = {s for s in universe if len(set(daily[s])) > 1}
    matrix = {s: {t: correlation(daily[s], daily[t]) if s in variable and t in variable else None
                  for t in universe} for s in universe}
    return matrix


def compare(data, symbols, settings, *, dynamic=False, policy=None):
    universe = validate(data, symbols)
    first = max(settings.lookback, regimes.PERIOD if dynamic else 0) + 1
    runs = {m: simulate(data, symbols, m, settings, first=first) for m in METHODS}
    extra = {}
    if policy is not None and not dynamic:
        raise ValueError("动态仓位参数需要 --dynamic-risk")
    if dynamic:
        policy = policy or RiskPolicy()
        schedule = risk_schedule(data[SPY], first, policy)
        extra["risk"] = dict(source=SPY, period=regimes.PERIOD, trend=regimes.TREND,
                             vol=regimes.VOL, policy=vars(policy), daily=list(schedule.values()))
        for method in ("equal", "inverse"):
            runs["dynamic_"+method] = simulate(data, symbols, method, settings,
                                                first=first, schedule=schedule)
    matrix = correlations(data, universe, first)
    return dict(symbols=sorted(symbols), settings=vars(settings), runs=runs, correlation=matrix, **extra)


def load(db, symbols, start, end, now, *, delayed=None):
    expected = bars.windows(start, end, now)
    data, digests = {}, {}
    for symbol in sorted(set(symbols) | {SPY}):
        values = store.load_bars(db, symbol, expected)
        if [b.end for b in values] != expected:
            raise ValueError(f"{symbol} RTH 行情不完整，请执行 coverage 并补齐缓存")
        if any(b.reset for b in values):
            raise ValueError(f"{symbol} 含公司行动，请分段研究")
        if delayed is not None:
            from .stress import execution_windows
            delayed[symbol] = execution_windows(values)
        digests[symbol] = store.digest_bars(values)
        data[symbol] = list(aggregate(values, "1d"))
        # Preserve first-window volume for the open-fill eligibility check.
        first = {}
        for b in values:
            first.setdefault(b.day, b)
        data[symbol] = [replace(b, volume=first[b.day].volume) for b in data[symbol]]
    return data, digests


def run(args, parser):
    from .portfolio_chart import render

    if args.stress:
        if (args.walk_forward or args.sensitivity or args.dynamic_risk or
                args.confirm_days is not None or args.sideways_weight is not None):
            parser.error("--stress 使用固定对照方案，不能同时指定其他实验或风险参数")
        from .stress import study as stress_study, export as stress_export, Simulation
        try:
            simulation = Simulation(**{k:v for k,v in vars(args).items()
                                       if k in ("paths", "block_days", "seed") and v is not None})
        except ValueError as exc:
            parser.error(str(exc))
    elif any(x is not None for x in (args.paths, args.block_days, args.seed)):
        parser.error("--paths、--block-days、--seed 需要 --stress")
    if args.sensitivity and (args.walk_forward or args.dynamic_risk or args.confirm_days is not None
                             or args.sideways_weight is not None):
        parser.error("--sensitivity 使用预设参数网格，不能同时指定滚动窗口或手动风险策略")
    if args.walk_forward:
        if args.dynamic_risk or args.confirm_days is not None or args.sideways_weight is not None:
            parser.error("--walk-forward 使用固定候选集，不能同时指定手动动态仓位参数")
        if args.walk_forward[0] < 20 or args.walk_forward[1] < 1:
            parser.error("训练至少 20 个交易日，验证至少 1 个交易日")
    if not args.dynamic_risk and (args.confirm_days is not None or args.sideways_weight is not None):
        parser.error("确认天数和横盘仓位需要 --dynamic-risk")
    try:
        policy = RiskPolicy(args.confirm_days if args.confirm_days is not None else 1,
                            args.sideways_weight if args.sideways_weight is not None else 70)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        settings = Settings(D(args.initial), D(args.fee), D(args.slippage_bps),
                            D(args.max_weight)/100, args.lookback, args.rebalance)
        start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
        if start > end or len(args.symbols) < 2 or settings.cap*len(args.symbols) < 1:
            parser.error("日期、组合标的数量或权重上限无效")
    except (ValueError, InvalidOperation, OverflowError):
        parser.error("请检查日期、资金、费用、滑点、最大权重百分比及回看期")
    try:
        with closing(sqlite3.connect("file:data/bot.sqlite3?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            delayed = {} if args.stress else None
            data, digests = load(db, args.symbols, start, end, datetime.now(UTC), delayed=delayed)
        if args.stress:
            result = stress_study(data, args.symbols, settings, digests, delayed, simulation)
            print(f"压力测试 {result['start']} 至 {result['end']}，每组 {simulation.paths} 条路径")
            print(stress_export(result))
            return 0
        if args.sensitivity:
            from .sensitivity import study, export
            result = study(data, args.symbols, settings, digests)
            print(f"共同验证 {result['start']} 至 {result['end']}，共 {result['days']} 个交易日")
            print(export(result))
            return 0
        if args.walk_forward:
            from .walk_forward import evaluate, public_summary
            result = evaluate(data, args.symbols, settings, *args.walk_forward)
            version = "portfolio-walk-v1"
        else:
            result = compare(data, args.symbols, settings, dynamic=args.dynamic_risk,
                             policy=policy if args.dynamic_risk else None)
            version = "portfolio-risk-v2" if args.dynamic_risk else "portfolio-v1"
        result.update(digests=digests, start=args.start, end=args.end, version=version)
        page = render(result)
        Path("data/reports").mkdir(parents=True, exist_ok=True)
        folder = Path(mkdtemp(prefix="portfolio-", dir="data/reports"))
        (folder/"portfolio.json").write_text(json.dumps(result, default=str, indent=2), encoding="utf-8")
        (folder/"index.html").write_text(page, encoding="utf-8")
        if args.walk_forward:
            from .portfolio_chart import curves
            summary = json.dumps(public_summary(result), default=str, indent=2)
            (folder/"walk.json").write_text(summary, encoding="utf-8")
            (folder/"walk.svg").write_text(curves(result), encoding="utf-8")
            for row in result["walk"]["folds"]:
                print(f"验证 {row['start']} 至 {row['end']}  {row['selected']}  {row['returns']['rolling']:+.2%}")
        for name, r in result["runs"].items():
            s = r["summary"]
            print(f"{name}  收益 {s['total']:.2%}  最大回撤 {s['max_drawdown']:.2%}  成交 {s['fills']}")
        print(folder/"index.html")
        return 0
    except (OSError, sqlite3.Error, ValueError, ArithmeticError) as exc:
        print("离线组合回放失败", exc)
        return 1
