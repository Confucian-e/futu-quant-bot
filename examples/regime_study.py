"""Compare the six M8 baselines on identical lagged AAPL state labels."""
import json
from decimal import Decimal as D
from pathlib import Path
from tempfile import mkdtemp

from examples.macd_study import history
from futu_quant_bot import regimes, store
from futu_quant_bot.replay import INITIAL, simulate
from futu_quant_bot.research import DEFAULTS
from futu_quant_bot.timeframes import aggregate


def study(bars):
    candles = list(aggregate(bars, "1d"))
    strategies = {}
    for name in DEFAULTS:
        run = simulate(bars, D("0.50"), name=name, shares=10, slippage_bps=D(2), interval="60m")
        equity = {stamp: D(value) for stamp, _, _, value in run.positions}
        days = regimes.attribute(candles, [equity[c.end.isoformat()] for c in candles], INITIAL)
        groups = regimes.summarize(days)
        if sum(g["net"] for g in groups.values()) != D(run.summary["net"]):
            raise ValueError("分组盈亏与回放不一致")
        for state, group in groups.items():
            values = [d.pnl for d in days if d.state == state]
            group["best_day"] = max(values, default=None)
            group["worst_day"] = min(values, default=None)
        strategies[name] = groups
    return dict(digest=store.digest_bars(bars), strategies=strategies)


def chart(data):
    groups = data["strategies"]
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 520" width="960" height="520">',
           '<title>AAPL 各状态的日均账户盈亏</title>',
           '<rect width="960" height="520" rx="18" fill="#112839"/>',
           '<g font-family="Arial, PingFang SC, sans-serif" fill="#f1fafc">',
           '<text x="32" y="48" font-size="26">AAPL　/　不同状态下的日均账户盈亏（美元）</text>',
           '<text x="32" y="83" fill="#b3cad8" font-size="17">前 20 日涨跌幅 ±5%　·　年化波动率 25%　·　60 分钟信号　·　固定 10 股</text>']
    for j, name in enumerate(groups):
        svg.append(f'<text x="{244+j*124}" y="130" font-size="16" text-anchor="middle">{name.upper()}</text>')
    for i, state in enumerate(regimes.STATES[:-1]):
        y = 147+i*52
        n = groups["hold"][state]["days"]
        svg.append(f'<text x="30" y="{y+29}" font-size="17">{state}  {n} 天</text>')
        for j, values in enumerate(groups.values()):
            mean = values[state]["mean"]
            x = 244+j*124
            v = float(mean) if mean is not None else 0
            color = "#00977f" if v > 0 else "#cd563c"
            alpha = .15+.6*min(abs(v)/10, 1)
            label = "—" if mean is None else f"{v:+.2f}"
            svg += [f'<rect x="{x-58}" y="{y}" width="116" height="45" rx="6" fill="{color}" opacity="{alpha:.3f}"/>',
                    f'<text x="{x}" y="{y+30}" text-anchor="middle" font-size="21">{label}</text>']
    svg.append('<text x="32" y="494" font-size="16" fill="#b3cad8">不含预热期　·　计入空仓日、隔夜和交易成本　·　青色为正，橙色为负，绝对值 10 美元时颜色饱和</text></g></svg>')
    return "\n".join(svg)+"\n"


if __name__ == "__main__":
    data = study(history())
    Path("data/reports").mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(prefix="regimes-", dir="data/reports"))
    (folder/"regimes.json").write_text(json.dumps(data, ensure_ascii=False, default=str, indent=2))
    (folder/"regimes.svg").write_text(chart(data))
    print(folder)
