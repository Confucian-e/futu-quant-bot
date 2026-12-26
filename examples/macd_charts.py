"""Build the documentation figures from the aggregate MACD experiment."""
import argparse
import json
from decimal import Decimal
from pathlib import Path


def net(row):
    return float(Decimal(row["net"])/100)


def label(x, y, text, size=15, color="#213d51", anchor="start"):
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'text-anchor="{anchor}">{text}</text>')


def frame(height, title, subtitle):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="{height}" '
            f'viewBox="0 0 1080 {height}"><title>{title}</title>',
            f'<rect width="1080" height="{height}" fill="#f3f7f8" rx="18"/>',
            '<g font-family="Arial, PingFang SC, sans-serif">',
            label(34, 44, title, 26), label(34, 77, subtitle, 17)]


def matrix(rows):
    chart = frame(1100, "AAPL    /    60 分钟 MACD · 245 组累计账户收益率（%）",
                  "列为慢线周期，行为快线周期。各图使用相同色标，边框标出默认参数与样本内最高收益。")
    cells = {tuple(r["params"]): net(r["full"]) for r in rows}
    best = max(cells, key=cells.get)
    for k, trigger in enumerate(range(5, 14, 2)):
        x, y = 32+(k%2)*526, 122+(k//2)*330
        chart.append(label(x, y, f"信号线 {trigger}", 18))
        for j, slow in enumerate(range(20, 33, 2)):
            chart.append(label(x+71+j*65, y+29, slow, anchor="middle"))
            for i, fast in enumerate(range(6, 19, 2)):
                left, top = x+40+j*65, y+40+i*36
                if not j:
                    chart.append(label(x+22, top+23, fast, anchor="end"))
                key = fast, slow, trigger
                v = cells[key]
                t = min(max(v/21, 0), 1)
                color = "#%02x%02x%02x" % tuple(round(a+(b-a)*t) for a,b in
                                               zip((231,241,243), (0,96,92)))
                edge = "#d96321" if key == best else "#405aff" if key == (12,26,9) else "none"
                chart.append(f'<rect x="{left}" y="{top}" width="62" height="33" rx="4" '
                             f'fill="{color}" stroke="{edge}" stroke-width="3"/>')
                chart.append(label(left+31, top+23, f"{v:.1f}", 17,
                                   "white" if t>.56 else "#122d40", "middle"))
    for i, (key, name, c) in enumerate([(best, "全样本最高", "#b94c12"), ((12,26,9), "默认", "#405aff")]):
        chart.append(label(590, 865+i*53, f"{name}　{' / '.join(map(str,key))}　{cells[key]:.2f}%", 20, c))
    chart += [label(590, 987, "2023.01 — 2026.12.24   ·   固定 10 股", 18),
              label(590, 1028, "每次成交 $0.50 + 2 bp   ·   次根触价", 18)]
    return chart


def comparison(rows):
    chart = frame(530, "每轮验证 63 个交易日   /   独立账户收益率",
                  "每轮先用过去 252 个交易日选参。横轴为验证开始月份，各轮均从空仓开始。")
    keys = [("selected", "滚动选参", "#087b71"), ("default", "固定默认参数", "#4168cf"),
            ("hold", "买入持有", "#b5772b")]
    for k, (_, name, color) in enumerate(keys):
        chart.append(label(72+190*k, 122, "■  "+name, 18, color))
    extent = max(abs(net(r[key])) for r in rows for key, _, _ in keys)
    scale = max(7, int(extent)+1)
    for value in (scale, scale/2, 0, -scale/2, -scale):
        y = 310-value*162/scale
        chart.append(f'<path d="M64 {y} H1052" stroke="{"#7793a4" if value==0 else "#d5dfe4"}"/>')
        chart.append(label(54, y+5, f"{value:g}%", anchor="end"))
    for i, r in enumerate(rows):
        x = 108+90*i
        chart.append(label(x, 508, r["split"][:7], anchor="middle"))
        for k, (key, _, color) in enumerate(keys):
            v = net(r[key])
            h = 162*v/scale
            chart.append(f'<rect x="{x-29+k*20}" y="{min(310,310-h):.2f}" width="17" '
                         f'height="{abs(h):.2f}" fill="{color}"><title>{v:+.2f}%</title></rect>')
    return chart


def figures(study):
    return {name:"\n".join(chart+["</g></svg>\n"]) for name, chart in (
        ("macd-grid", matrix(study["grid"])), ("macd-folds", comparison(study["validation"])))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("study", type=Path)
    args = parser.parse_args()
    for name, content in figures(json.loads(args.study.read_text())).items():
        (Path("docs/assets") / f"{name}.svg").write_text(content, encoding="utf-8")
