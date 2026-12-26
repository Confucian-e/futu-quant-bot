"""Compare exposure policies and rolling windows on identical trading days."""
from decimal import Decimal as D
from itertools import product
from math import lcm
from statistics import mean

from . import regimes, walk_forward
from .portfolio import SPY, RiskPolicy, simulate, validate

CONFIRM = (1, 2, 3, 4, 5)
WEIGHTS = (50, 60, 70, 80, 90)
TRAIN = (126, 252, 378)
TEST = (21, 63, 126)


def neighbors(grid, rows, columns):
    """Mean absolute Sharpe change for a single horizontal or vertical step."""
    for i, row in enumerate(rows):
        for j, col in enumerate(columns):
            cell = grid[row, col]
            adjacent = [grid[rows[a], columns[b]]["sharpe"]
                        for a,b in ((i-1,j),(i+1,j),(i,j-1),(i,j+1))
                        if 0 <= a < len(rows) and 0 <= b < len(columns)]
            scores = [D(x) for x in adjacent if x is not None]
            cell["neighbors"] = len(scores)
            cell["gap"] = (mean(abs(D(cell["sharpe"])-x) for x in scores)
                           if scores and cell["sharpe"] is not None else None)


def outcome(run, initial, block):
    daily = run["daily"]
    balances = [initial] + [d["equity"] for d in daily[block-1::block]]
    return dict(**run["summary"], **run["ratios"],
                blocks=[b/a-1 for a,b in zip(balances, balances[1:])])


def study(data, symbols, settings, digests, *, trains=TRAIN, tests=TEST):
    universe = validate(data, symbols)
    warmup = max(settings.lookback, regimes.PERIOD)+1
    block = lcm(*tests)
    count = (len(data[SPY])-warmup-max(trains))//block*block
    if count < block:
        raise ValueError(f"共同验证区间不足，至少需要 {warmup+max(trains)+block} 个交易日")
    sample = {s:data[s][-count-warmup:] for s in universe}
    days = sample[SPY][warmup:]
    policies = {f"{n}d_{w}":RiskPolicy(n,w) for n,w in product(CONFIRM, WEIGHTS)}
    fixed, rolling = {}, {}
    for key, schedule in walk_forward.schedules(sample[SPY], warmup, policies):
        policy = policies[key]
        run = simulate(sample, symbols, "equal", settings, first=warmup, schedule=schedule)
        fixed[policy.confirm_days, policy.sideways_weight] = dict(
            **vars(policy), **outcome(run, settings.initial, block))
    controls = {}
    for train, test in product(trains, tests):
        subset = {s:data[s][-count-warmup-train:] for s in universe}
        if test == 63:
            original = walk_forward.evaluate(subset, symbols, settings, train, test)
            controls[str(train)] = outcome(original["runs"]["rolling"], settings.initial, block)
        result = walk_forward.evaluate(subset, symbols, settings, train, test, policies=policies)
        run = result["runs"]["rolling"]
        if [d["day"] for d in run["daily"]] != [str(b.day) for b in days]:
            raise ValueError("滚动验证日期未对齐")
        choices = [dict(train_start=f["train_start"], train_end=f["train_end"],
                        start=f["start"], end=f["end"], selected=f["selected"],
                        fallback=f["fallback"], total=f["returns"]["rolling"],
                        scores={k:v["sharpe"] for k,v in f["scores"].items()})
                   for f in result["walk"]["folds"]]
        rolling[train,test] = dict(train=train, test=test, folds=choices,
                                   **outcome(run, settings.initial, block))
    neighbors(fixed, CONFIRM, WEIGHTS)
    neighbors(rolling, trains, tests)
    return dict(version="sensitivity-v1", symbols=sorted(symbols), settings=vars(settings),
                digests=digests, source_start=str(data[SPY][0].day), source_days=len(data[SPY]),
                warmup=warmup, days=count, start=str(days[0].day), end=str(days[-1].day),
                block=block, block_ends=[str(b.day) for b in days[block-1::block]],
                criterion=result["walk"]["criterion"], policy_order=list(policies),
                original_at_63=controls, fixed=list(fixed.values()), rolling=list(rolling.values()))


def heatmap(report, group):
    fixed = group == "fixed"
    fields = ("confirm_days", "sideways_weight") if fixed else ("train", "test")
    grid = {(v[fields[0]], v[fields[1]]):v for v in report[group]}
    rows, cols = (sorted({key[i] for key in grid}) for i in range(2))
    title = "固定规则 · 纵轴确认天数，横轴横盘仓位" if fixed else "滚动选参 · 纵轴训练天数，横轴验证天数"
    height = 114+len(rows)*46
    full = height*2+114
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1060 {full}" width="1060" height="{full}">',
             f'<title>{title}</title><rect width="100%" height="100%" rx="18" fill="#f4f7fa"/>',
             '<g font-family="Arial,PingFang SC,sans-serif" fill="#18394e" text-anchor="middle">',
             f'<text x="530" y="39" font-size="23" font-weight="bold">{title}</text>',
             f'<text x="530" y="68">{report["start"]} 至 {report["end"]}　·　{report["days"]} 个交易日　·　各图独立着色，深色表示数值较优</text>']
    panels = [("sharpe","Sharpe ↑"), ("gap","相邻 Sharpe 平均绝对差 ↓"),
              ("total","累计收益 ↑"), ("max_drawdown","最大日末回撤 ↓")]
    for index, (key, label) in enumerate(panels):
        left = 28+520*(index%2)
        top = 88+height*(index//2)
        width = 420/len(cols)
        values = [D(v[key]) for v in grid.values() if v[key] is not None]
        low, high = min(values, default=0), max(values, default=0)
        parts.append(f'<text x="{left+248}" y="{top+24}" font-size="19" font-weight="bold">{label}</text>')
        for j, col in enumerate(cols):
            parts.append(f'<text x="{left+62+(j+.5)*width}" y="{top+55}">{col}{"%" if fixed else " 日"}</text>')
        for i, row in enumerate(rows):
            y = top+68+46*i
            parts.append(f'<text x="{left+28}" y="{y+27}">{row} 日</text>')
            for j, col in enumerate(cols):
                v = grid[row,col][key]
                x = left+62+j*width
                color, ink, value = "#e2e8ef", "#17384a", "—"
                if v is not None:
                    v = D(v)
                    t = float((v-low)/(high-low)) if high != low else .5
                    if key in ("gap","max_drawdown"):
                        t = 1-t
                    palette = ("#e1f1ee","#b7e0d7","#83c8bc","#348475","#16685e","#084a45")
                    level = round(t*5)
                    color = palette[level]
                    ink = "#ffffff" if level >= 3 else "#17384a"
                    value = f"{v:.2%}" if key in ("total","max_drawdown") else f"{v:.4f}"
                parts.append(f'<rect x="{x}" y="{y}" width="{width-4}" height="42" rx="6" fill="{color}"/>')
                parts.append(f'<text x="{x+width/2-2}" y="{y+27}" fill="{ink}">{value}</text>')
    return "\n".join(parts+["</g></svg>"])


def export(report):
    import json
    from pathlib import Path
    from tempfile import mkdtemp

    sections = []
    base = Path("data/reports")
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(prefix="sensitivity-", dir=base))
    (folder/"sensitivity.json").write_text(json.dumps(report, default=str, indent=2), encoding="utf-8")
    for group in ("fixed", "rolling"):
        svg = heatmap(report, group)
        (folder/f"{group}.svg").write_text(svg, encoding="utf-8")
        headings = "".join(f"<th>{day}</th>" for day in report["block_ends"])
        rows = []
        for cell in report[group]:
            label = (f"{cell['confirm_days']} 日 / {cell['sideways_weight']}%" if group == "fixed"
                     else f"{cell['train']} / {cell['test']} 日")
            blocks = "".join(f"<td>{r:+.2%}</td>" for r in cell["blocks"])
            rows.append(f"<tr><td>{label}</td><td>{cell['fills']}</td>{blocks}</tr>")
        sections.append(f"{svg}<details><summary>成交次数与分段收益（列为区间末日）</summary>"
                        f"<table><tr><th>参数</th><th>成交</th>{headings}</tr>{''.join(rows)}</table></details>")
    page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>参数敏感性研究</title>
<style>body{max-width:1060px;margin:30px auto;padding:0 12px;font:16px/1.6 system-ui;color:#17384a}
svg{width:100%;height:auto;min-width:720px}details{margin:16px 0 36px;overflow:auto}
summary{cursor:pointer}td,th{padding:7px;text-align:right;border-bottom:1px solid #ddd}
table{width:100%;white-space:nowrap;font-variant-numeric:tabular-nums}</style>
<h1>参数敏感性与稳定性</h1>相邻差衡量上下左右移动一格时 Sharpe 的变化幅度。差值小也可能代表表现持续偏低。
<p><a href="sensitivity.json">查看训练评分和各轮选择</a></p>"""
    if report["original_at_63"]:
        sections.append("<h2>每 63 日重选参数，原 4 组与新 25 组对照</h2>"
                        "<table><tr><th>训练天数</th><th>候选数</th><th>累计收益</th><th>最大回撤</th><th>Sharpe</th></tr>")
        for cell in report["rolling"]:
            if cell["test"] != 63:
                continue
            train = cell["train"]
            for count, c in ((4, report["original_at_63"][str(train)]), (25, cell)):
                sections.append(f"<tr><td>{train}</td><td>{count}</td><td>{c['total']:+.2%}</td>"
                                f"<td>{c['max_drawdown']:.2%}</td><td>{c['sharpe'] or '—'}</td></tr>")
        sections.append("</table>")
    (folder/"index.html").write_text(page+"".join(sections)+"</html>", encoding="utf-8")
    return folder/"index.html"
