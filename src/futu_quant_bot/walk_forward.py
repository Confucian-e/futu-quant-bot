"""Rolling policy selection and one continuous out-of-sample equity path."""
from decimal import Decimal as D
from itertools import product

from . import regimes
from .portfolio import SPY, RiskPolicy, risk_schedule, simulate, validate, correlations
from .study import folds

POLICIES = {f"{n}d_{w}": RiskPolicy(n, w) for n, w in product((1, 3), (70, 90))}


def schedules(calendar, warmup, policies):
    # Classification is identical across policies. Keep the cache local to this slice.
    states = {i: regimes.classify([b.close for b in calendar[i-regimes.PERIOD-1:i]])
              for i in range(warmup, len(calendar))}
    for key, policy in policies.items():
        yield key, risk_schedule(calendar, warmup, policy, states=states)


def select(training, symbols, settings, warmup, policies=POLICIES):
    scores = {}
    for key, signals in schedules(training[SPY], warmup, policies):
        run = simulate(training, symbols, "equal", settings, first=warmup, schedule=signals)
        scores[key] = dict(sharpe=run["ratios"]["sharpe"], total=run["summary"]["total"],
                           max_drawdown=run["summary"]["max_drawdown"], fills=run["summary"]["fills"])
    ranked = [k for k, score in scores.items() if score["sharpe"] is not None]
    winner = max(ranked, key=lambda k: D(scores[k]["sharpe"])) if ranked else "1d_70"
    return dict(selected=winner, fallback=not ranked, scores=scores)


def evaluate(data, symbols, settings, train, test, *, policies=POLICIES):
    universe = validate(data, symbols)
    if train < 20 or test < 1:
        raise ValueError("训练至少 20 个交易日，验证至少 1 个交易日")
    warmup = max(settings.lookback, regimes.PERIOD) + 1
    calendar = data[SPY]
    records = []
    for j, (window, split) in enumerate(folds(calendar[warmup:], train, test)):
        offset = j*test
        # Slice before ranking. No validation prices enter the training engine.
        training = {s: data[s][offset:offset+warmup+train] for s in universe}
        choice = select(training, symbols, settings, warmup, policies)
        records.append(dict(train_start=str(window[0].day), train_end=str(window[train-1].day),
                            start=str(split), end=str(window[-1].day), **choice))

    count = len(records)*test
    sample = {s: data[s][train:train+warmup+count] for s in universe}
    # Track each policy's causal confirmation state even when it is not selected.
    signals = dict(schedules(sample[SPY], warmup, policies))
    active = {}
    for i in range(warmup, warmup+count):
        key = records[(i-warmup)//test]["selected"]
        active[i] = dict(signals[key][i], policy=key)
    runs = {}
    for key, method, schedule in (("rolling", "equal", active),
                                  ("dynamic_equal", "equal", signals["1d_70"]),
                                  ("equal", "equal", None), ("spy", "spy", None)):
        run = simulate(sample, symbols, method, settings, first=warmup, schedule=schedule)
        runs[key] = run
        opening = settings.initial
        for i, record in enumerate(records, 1):
            closing = run["daily"][i*test-1]["equity"]
            record.setdefault("returns", {})[key] = closing/opening-1
            opening = closing
    walk = dict(train=train, test=test, warmup=warmup, skipped=len(calendar)-warmup-train-count,
                criterion="max_sharpe_4dp_first_tie", policies={k:vars(v) for k,v in policies.items()},
                folds=records)
    return dict(symbols=sorted(symbols), settings=vars(settings), runs=runs,
                correlation=correlations(sample, universe, warmup), walk=walk,
                risk=dict(source=SPY, period=regimes.PERIOD, trend=regimes.TREND,
                          vol=regimes.VOL, daily=list(active.values())))


def public_summary(result):
    return dict(symbols=result["symbols"], settings=result["settings"], digests=result["digests"],
                walk=result["walk"], summaries={k:dict(**v["summary"], **v["ratios"])
                                                for k,v in result["runs"].items()})
