"""Self-contained portfolio curves, allocation history and risk diagnostics."""
import json
from html import escape
from math import ceil

NAMES = {"rolling": "滚动等权", "equal": "等权", "inverse": "逆波动率", "spy": "SPY 买入持有",
         "dynamic_equal": "动态等权", "dynamic_inverse": "动态逆波动率"}
COLORS = {"rolling": "#276bb5", "equal": "#007568", "inverse": "#485ac3", "spy": "#b45319",
          "dynamic_equal": "#ac2961", "dynamic_inverse": "#634079"}


def curves(result, labels=NAMES, colors=COLORS):
    runs, initial = result["runs"], result["settings"]["initial"]
    days = next(iter(runs.values()))["daily"]
    x = lambda i: 84+856*i/max(1, len(days)-1)
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 540" width="1000" height="540">',
           '<title>组合累计收益率和日末回撤</title>',
           '<rect width="1000" height="540" rx="16" fill="#f6f9fa"/>',
           '<g font-family="Arial, PingFang SC, sans-serif" fill="#203b4c">']
    for j, key in enumerate(runs):
        label = labels[key]
        svg.append(f'<text x="{84+(175 if len(runs)>3 else 210)*j}" y="36" font-size="18" fill="{colors[key]}">━ {label}</text>')
    for field, top, height, title in [("equity", 83, 220, "累计收益率"), ("drawdown", 372, 116, "日末回撤")]:
        values = {k: [float(d[field]/initial-1 if field == "equity" else -d[field])*100
                      for d in v["daily"]] for k,v in runs.items()}
        high = ceil(max(0, max(map(max, values.values())))/5)*5
        low = min(high-5, -ceil(max(0, -min(map(min, values.values())))/5)*5)
        svg.append(f'<text x="84" y="{top-12}" font-size="16">{title}</text>')
        for t in sorted({low, high, 0, (low+high)/2}):
            yy = top + height*(high-t)/(high-low)
            if t and t not in (low, high) and abs(t)*height/(high-low)<16:
                continue
            svg.append(f'<path d="M84 {yy}H940" stroke="#cedce0"/>')
            svg.append(f'<text x="74" y="{yy+5}" text-anchor="end" font-size="14">{t:g}%</text>')
        for key, series in values.items():
            coords = " ".join(f"{x(i):.2f},{top+height*(high-v)/(high-low):.2f}" for i,v in enumerate(series))
            svg.append(f'<polyline points="{coords}" fill="none" stroke="{colors[key]}" stroke-width="2"/>')
    for i in sorted({round((len(days)-1)*j/4) for j in range(5)}):
        svg.append(f'<text x="{x(i)}" y="519" text-anchor="middle" font-size="15">{days[i]["day"]}</text>')
    return "\n".join(svg+["</g></svg>\n"])


def walk_table(walk):
    header = "".join(f"<th>{k}</th>" for k in walk["policies"])
    rows = []
    for fold in walk["folds"]:
        scores = "".join(f"<td>{s['sharpe'] or '—'}</td>" for s in fold["scores"].values())
        choice = fold["selected"] + ("（回退）" if fold["fallback"] else "")
        returns = fold["returns"]
        rows.append(f"<tr><td>{fold['train_start']} 至 {fold['train_end']}</td>{scores}"
                    f"<td>{choice}</td><td>{fold['start']} 至 {fold['end']}</td>"
                    f"<td>{returns['rolling']:+.2%}</td><td>{returns['dynamic_equal']:+.2%}</td></tr>")
    return ("<section><h2>每轮训练 Sharpe 与后续验证收益</h2>"
            "3d_90 表示 3 日确认、横盘仓位 90%。同分按列顺序，全缺失回退至 1d_70。"
            f"<table><tr><th>训练区间</th>{header}<th>选中</th><th>验证区间</th>"
            "<th>滚动等权</th><th>固定规则</th></tr>"+"".join(rows)+"</table></section>")


def render(result):
    rows, matrix = [], result["correlation"]
    periods = []
    for key, run in result["runs"].items():
        s = run["summary"]
        vol = "—" if s["annual_vol"] is None else f'{s["annual_vol"]:.2%}'
        peak = "初始资金" if s["peak_day"] == "initial" else s["peak_day"]
        recovery = s["recovery_day"] or ("期末未恢复" if s["trough_day"] else "—")
        periods.append(f"<tr><td>{NAMES[key]}</td><td>{peak or '—'}</td>"
                       f"<td>{s['trough_day'] or '—'}</td><td>{recovery}</td></tr>")
        cells = [NAMES[key], f'{s["total"]:+.2%}', f'{s["max_drawdown"]:.2%}', vol,
                 f'{s["cash_fraction"]:.2%}', s["fills"], s["reduced"], f'{s["fees"]+s["slippage"]:.2f}']
        cells.extend(run["ratios"][k] or "—" for k in ("sharpe", "sortino", "calmar"))
        rows.append("<tr>"+"".join(f"<td>{v}</td>" for v in cells)+"</tr>")
    names = "".join(f"<th>{escape(s)}</th>" for s in matrix)
    corr = []
    for symbol, row in matrix.items():
        cells = [f"<th>{escape(symbol)}</th>"]
        for value in row.values():
            if value is None:
                cells.append("<td>—</td>")
            else:
                rgb = "0,140,113" if value >= 0 else "209,100,45"
                cells.append(f'<td style="background:rgba({rgb},{abs(value)*.36})">{value:.3f}</td>')
        corr.append("<tr>"+"".join(cells)+"</tr>")
    settings = result["settings"]
    interval = "月度" if settings["frequency"] == "monthly" else "季度"
    description = (f'{interval}调仓 · 回看 {settings["lookback"]} 日 · 目标上限 {settings["cap"]:.1%} · '
                   f'初始 {settings["initial"]} USD · 每笔 {settings["fee"]} USD + {settings["bps"]} bp')
    risk = []
    detail = ""
    if "walk" in result:
        walk = result["walk"]
        description += (f"<br>训练 {walk['train']} 日 · 验证 {walk['test']} 日 · 末尾跳过 {walk['skipped']} 日"
                        " · 动态等权对照固定 1 日 / 70% · 各账户跨验证窗口连续持仓")
        risk = [f"截至 {d['as_of']}　SPY {d['state']}　滚动 {d['policy']}　目标仓位 {d['exposure']:.0%}"
                for d in result["risk"]["daily"]]
        detail = walk_table(walk)
    elif "risk" in result:
        policy = result["risk"]["policy"]
        description += (f"<br>SPY 前 20 日 · 高波立即降至 20% · 低波上涨 100%、横盘 {policy['sideways_weight']}%、下跌 40%"
                        f" · 首次直接建仓，之后连续确认 {policy['confirm_days']} 日")
        risk = [f"截至 {d['as_of']}　SPY {d['state']}　信号 {d['signal']:.0%} 连续 {d['streak']} 日　目标仓位 {d['exposure']:.0%}"
                for d in result["risk"]["daily"]]
    data = {NAMES[k]: [[d["day"],str(d["equity"]),str(d["cash"]),d["shares"]]
                       for d in r["daily"]] for k,r in result["runs"].items()}
    return (PAGE.replace("__SYMBOLS__", escape(" / ".join(result["symbols"])))
            .replace("__DESCRIPTION__", description).replace("__ROWS__", "".join(rows))
            .replace("__PERIODS__", "".join(periods)).replace("__WALK__", detail)
            .replace("__MATRIX__", "<tr><th>日收益</th>"+names+"</tr>"+"".join(corr))
            .replace("__SVG__", curves(result))
            .replace("__RISK__", json.dumps(risk, ensure_ascii=False))
            .replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("<", r"\u003c")))


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>组合研究 · __SYMBOLS__</title>
<style>
body{font:15px/1.6 system-ui;color:#17384a;background:#eef3f5;margin:28px auto;padding:0 4%;max-width:1080px}
section{background:white;padding:20px;border-radius:14px;margin:16px 0;overflow:auto}
small{letter-spacing:1px;color:#317264}h1,h2{margin:4px 0 12px}h2{font-size:20px}
table{width:100%;border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums}
td,th{text-align:right;padding:8px;border-bottom:1px solid #e0eceb}
td:first-child,th:first-child{text-align:left}svg{width:100%;height:auto;min-width:620px}
input{width:100%;accent-color:#08786b}output{display:block;white-space:pre-line;font-variant-numeric:tabular-nums}
</style>
<small>离线组合研究　/　RTH　/　USD</small><h1>__SYMBOLS__</h1>__DESCRIPTION__
<section><table><tr><th>方案<th>累计收益<th>最大回撤<th>年化波动<th>平均现金占比<th>成交<th>缩量或跳过<th>总成本<th>Sharpe<th>Sortino<th>Calmar</tr>__ROWS__</table></section>
<section>__SVG__<h2>逐日核对</h2><input aria-label="选择交易日" type="range" min="0"><output></output></section>
__WALK__<section><h2>最大回撤区间</h2><table><tr><th>方案<th>前高<th>谷底<th>首次收复前高</tr>__PERIODS__</table></section>
<section><h2>标的日收益相关性</h2><table>__MATRIX__</table>基于实际投资期的收盘到收盘收益。仅用于事后分析。</section>
前一交易日收盘锁定目标，下一交易日开盘先卖后买。整股、不复权、不含分红及现金利息。回撤只看日末，初始资金计入峰值。
<script>
const risk=__RISK__, data=__DATA__, input=document.querySelector('input'), output=document.querySelector('output');
input.max=Object.values(data)[0].length-1;input.value=input.max;
input.oninput=()=>{output.textContent=(risk.length?risk[input.value]+"\\n":"")+Object.entries(data).map(([key,rows])=>{
 const [day,nav,cash,qty]=rows[input.value];
 return day+'　'+key+'　权益 '+Number(nav).toFixed(2)+'　现金 '+Number(cash).toFixed(2)+'　'+
 (risk.length?'实际仓位 '+((1-cash/nav)*100).toFixed(1)+'%　':'')+
 Object.entries(qty).map(([s,q])=>s+' × '+q).join('　')
}).join('\\n')};input.oninput()
</script></html>"""
