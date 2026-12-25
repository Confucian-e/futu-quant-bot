"""Export the audited AAPL study to GitHub-readable files without private run IDs."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from examples.interval_report import COSTS, INTERVALS, STRATEGIES, collect, render

DOCS = Path(__file__).resolve().parents[1] / "docs"
COST_LABELS = ["零成本", "每次成交 $0.50 + 2 bp", "每次成交 $1 + 5 bp"]
NAMES = list(STRATEGIES.values())


def public_data(data):
    rows = []

    def order(row):
        return list(INTERVALS).index(row["interval"]), row["case"], NAMES.index(row["name"])

    for row in sorted(data["rows"], key=order):
        s = row["summary"]
        summary = {k: s[k] for k in ("net", "fees", "slippage", "filled", "max_drawdown", "bars")}
        summary["metrics"] = {k: s["metrics"][k] for k in (
            "total_return", "sharpe", "matched_excess", "utilization", "longest_loss",
            "underwater_bars", "days")}
        rows.append(dict(name=row["name"], interval=row["interval"], case=row["case"],
                         curve=row["curve"], summary=summary, rid=f"A{len(rows)+1:02}"))
    return dict(rows=rows, digest=data["digest"])


def percent(value):
    return float(value.rstrip("%"))


def ledger(data):
    lines = ["# AAPL · 90 组回测明细", "",
             "[研究解读](aapl.md) · [返回首页](../../README.md)", "",
             "每组独立使用 10,000 美元、固定 10 股。收益为全期账户累计收益，回撤按 5 分钟权益计算。"
             "成交按单边计数，费用与滑点均为累计美元金额。A 编号只用于对应公开报告。", "",
             f"共同的行情 SHA-256 摘要为 `{data['digest']}`。"]
    for case, label in enumerate(COST_LABELS):
        lines += ["", f"## {label}", "",
                  "| 编号 | 策略 | 周期 | 成交 | 费用 | 滑点 | 净盈亏 | 收益率 | 最大回撤 |",
                  "|---|---|---|---:|---:|---:|---:|---:|---:|"]
        for r in data["rows"]:
            if r["case"] != case:
                continue
            s = r["summary"]
            lines.append(f"| {r['rid']} | {r['name']} | {r['interval']} | {s['filled']} "
                         f"| {float(s['fees']):,.2f} | {float(s['slippage']):,.2f} "
                         f"| {float(s['net']):+,.2f} | {percent(s['metrics']['total_return']):+.2f}% "
                         f"| {percent(s['max_drawdown']):.2f}% |")
    return "\n".join(lines) + "\n"


def canvas(title, subtitle):
    return ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 494" width="960" height="494">',
            f'<title>{title}</title><desc>{subtitle}</desc>',
            '<rect width="960" height="494" fill="#102333" rx="16"/>',
            '<g font-family="Arial, PingFang SC, Microsoft YaHei, sans-serif">',
            text(34, 39, "AAPL    /    RTH     •     2023.01 — 2026.12.24", 15, "#75dfca"),
            text(34, 81, title, 28), text(926, 79, subtitle, 17, "#c3d2dc", "end")]


def text(x, y, value, size=18, color="#f4f9fc", anchor="start"):
    return (f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" '
            f'text-anchor="{anchor}">{value}</text>')


def heatmap(index, case):
    parts = canvas("策略与周期  /  累计账户收益率", COST_LABELS[case])
    for j, interval in enumerate(INTERVALS):
        parts.append(text(248+j*151, 128, interval, 18, "#b5cbd8", "middle"))
    for i, name in enumerate(NAMES):
        y = 142 + i*49
        parts.append(text(34, y+28, name, 17))
        for j, interval in enumerate(INTERVALS):
            s = index[name, interval, case]["summary"]
            v = percent(s["metrics"]["total_return"])
            # Identical diverging scale across all three panels.
            base = (36, 58, 74)
            end = (8, 126, 113) if v >= 0 else (181, 66, 42)
            t = min(abs(v)/25, 1)**0.65
            color = "#%02x%02x%02x" % tuple(round(a+(b-a)*t) for a,b in zip(base,end))
            x = 248+j*151
            parts.append(f'<rect x="{x-72}" y="{y}" width="144" height="43" rx="6" fill="{color}"/>')
            parts.append(text(x, y+29, f"{v:+.2f}%", 21, anchor="middle"))
    parts.append(text(34, 467, "初始 $10,000   ·   固定 10 股   ·   HOLD 各列为同一对照", 16, "#b5cbd8"))
    parts.append(text(926, 467, "颜色在 ±25% 饱和", 16, "#b5cbd8", "end"))
    return parts


def curves(index):
    parts = canvas("SMA 5/20  /  月末累计账户收益率", COST_LABELS[1])
    series = [("HOLD", "5m", "#e0c07a"), ("SMA", "60m", "#65e5ce"), ("SMA", "5m", "#ff9077")]
    for tick in range(-40, 31, 10):
        y = 228 - tick*4
        parts += [f'<path d="M80 {y}H794" stroke="{"#94abbc" if not tick else "#2c4558"}"/>',
                  text(67, y+5, f"{tick}%", 15, "#b5cbd8", "end")]
    for i in range(4):
        parts.append(text(80+178.5*i, 437, str(2023+i), 16, "#b5cbd8"))
    for name, interval, color in series:
        values = [0, *index[name, interval, 1]["curve"].values()]
        points = " ".join(f"{80+714*i/48:.2f},{228-4*v:.2f}" for i,v in enumerate(values))
        parts.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="3"/>')
        label = "HOLD" if name == "HOLD" else interval
        parts.append(text(808, 234-4*values[-1], f"{label}  {values[-1]:+.2f}%", 16, color))
    parts.append(text(34, 473, "起点为初始权益   ·   月末采样不显示月内波动   ·   最后一期截至 12 月 24 日", 16, "#b5cbd8"))
    return parts


def publish(data, docs):
    index = {(r["name"], r["interval"], r["case"]): r for r in data["rows"]}
    assets, research = docs/"assets", docs/"research"
    for folder in (assets, research):
        folder.mkdir(parents=True, exist_ok=True)
    charts = {f"returns-{i}": heatmap(index, i) for i in range(len(COSTS))}
    charts["sma-monthly"] = curves(index)
    for name, parts in charts.items():
        (assets/f"{name}.svg").write_text("\n".join(parts + ["</g></svg>\n"]), encoding="utf-8")
    (research/"results.md").write_text(ledger(data), encoding="utf-8")
    (research/"aapl.html").write_text(render(data).replace("运行 ID", "组合编号"), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ids", type=Path, required=True)
    args = parser.parse_args()
    with closing(sqlite3.connect("file:data/bot.sqlite3?mode=ro", uri=True)) as db:
        data = collect(db, json.loads(args.ids.read_text()))
    publish(public_data(data), DOCS)
