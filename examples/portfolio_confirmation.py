"""Compare the two risk controls independently. No parameter selection."""
from datetime import date
from itertools import product

from examples.portfolio_risk import export, samples
from futu_quant_bot.portfolio import RiskPolicy, Settings, compare
from futu_quant_bot.portfolio_chart import curves


def study(data, symbols, digests, split=date(2025, 1, 1)):
    cfg = Settings()
    periods = {}
    for name, sample in samples(data, split, cfg.lookback+1):
        cases, lines = {}, {}
        for count, weight in product((1, 3), (70, 90)):
            policy = RiskPolicy(count, weight)
            report = compare(sample, symbols, cfg, dynamic=True, policy=policy)
            days = report["risk"]["daily"]
            key = f"{count}d_{weight}"
            lines[key] = report["runs"]["dynamic_equal"]
            outcomes = {}
            for method in ("dynamic_equal", "dynamic_inverse"):
                run = report["runs"][method]
                outcomes[method] = dict(**run["summary"], **run["ratios"])
            cases[key] = dict(policy=vars(policy), outcomes=outcomes,
                              waiting_days=sum(d["signal"] != d["exposure"] for d in days))
        if name == "full":
            labels = {k: f"{v['policy']['confirm_days']} 日 · {v['policy']['sideways_weight']}%"
                      for k,v in cases.items()}
            colors = dict(zip(lines, ("#485ac3", "#b45319", "#007568", "#ac2961"), strict=True))
            svg = curves(dict(runs=lines, settings=vars(cfg)), labels, colors)
        periods[name] = dict(start=days[0]["day"], end=days[-1]["day"], days=len(days), cases=cases)
    return dict(digests=digests, settings=vars(cfg), split=str(split), periods=periods), svg


if __name__ == "__main__":
    export(study, "confirmation")
