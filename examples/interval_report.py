"""Reproduce the AAPL interval study or render a saved list of offline run IDs."""
import argparse
from contextlib import closing
from decimal import Decimal as D
import json
import re
from pathlib import Path
from tempfile import mkdtemp

from futu_quant_bot import store
from futu_quant_bot.__main__ import main
from futu_quant_bot.research import DEFAULTS, label
from futu_quant_bot.timeframes import INTERVALS

COSTS = [("0", "0"), ("0.50", "2"), ("1", "5")]
START, END = "2023-01-01", "2026-12-24"
STRATEGIES = {label(name, opts): name.upper() for name, opts in DEFAULTS.items()}


def run(db):
    ids = []
    for interval in INTERVALS:
        for fee, slip in COSTS:
            last = db.execute("SELECT coalesce(max(rowid),0) FROM runs").fetchone()[0]
            args = ["replay", "--symbol", "US.AAPL", "--start", START, "--end", END,
                    "--shares", "10", "--compare", "--interval", interval,
                    "--fee", fee, "--slippage-bps", slip]
            if main(args):
                raise ValueError("回放失败，请检查本地缓存")
            rows = db.execute("SELECT run_id FROM runs WHERE rowid>? ORDER BY rowid", (last,))
            ids.extend(rid for rid, in rows)
    return ids


def collect(db, ids):
    cells, digests = {}, set()
    for rid in ids:
        if not isinstance(rid, str) or not re.fullmatch("[0-9a-f]{32}", rid):
            raise ValueError("非法运行 ID")
        row = db.execute("SELECT config,summary,digest FROM runs WHERE run_id=?", (rid,)).fetchone()
        if not row:
            raise ValueError("运行不存在")
        cfg, s = map(json.loads, row[:2])
        digests.add(row[2])
        required = dict(symbol="US.AAPL", series="5m/RTH/NONE", start=START, end=END,
                        initial="10000", shares=10, allocation=None, fill="touch", execution="v3",
                        participation=None, commission="0", minimum="0", platform="0")
        if ("mode" in cfg or "training" in cfg or
                any(cfg.get(k) != v for k, v in required.items())):
            raise ValueError("仅接受相同设置的离线比较运行")
        strategy = STRATEGIES[cfg["strategy"]]
        interval = cfg["interval"]
        case = COSTS.index((cfg["fee"], cfg["slippage_bps"]))
        key = strategy, interval, case
        if interval not in INTERVALS or key in cells or cfg["parameters"] != DEFAULTS[strategy.lower()]:
            raise ValueError("周期、参数或重复记录异常")
        count = 0
        fees = slip = D(0)
        for qty, price, fee, impact in db.execute(
                "SELECT quantity,price,fee,slippage FROM replay_fills WHERE run_id=?", (rid,)):
            count += 1
            fees += D(fee)
            slip += D(impact)
            if qty != 10 or D(fee) != D(cfg["fee"]) or D(impact) != qty*D(price)*D(cfg["slippage_bps"])/10000:
                raise ValueError("逐笔成交成本不符")
        net = D(s["net"])
        if (s["gaps"] or count != s["filled"] or fees != D(s["fees"]) or slip != D(s["slippage"])
                or D(s["realized"])+D(s["unrealized"])-fees-slip != net):
            raise ValueError("成交与净盈亏不符")
        # RTH ends on the same UTC and NY calendar date.
        months = {}
        n = 0
        for stamp, equity in db.execute(
                "SELECT stamp,equity FROM positions WHERE run_id=? ORDER BY stamp", (rid,)):
            months[stamp[:7]] = equity
            n += 1
        if not n or n != s["bars"] or D(equity)-10000 != net:
            raise ValueError("权益记录异常")
        if set(months) != {f"{y}-{m:02d}" for y in range(2023, 2027) for m in range(1, 13)}:
            raise ValueError("回放月份不完整")
        cells[key] = dict(name=strategy, interval=interval, case=case, rid=rid, summary=s,
                          curve={month: float(D(value)/100-100) for month,value in months.items()})
    if len(cells) != 90 or len(digests) != 1:
        raise ValueError("需要同一行情摘要的 90 个不同组合")
    return dict(rows=list(cells.values()), digest=digests.pop())


def render(data):
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    return template.replace("__DATA__", json.dumps(data, allow_nan=False).replace("<", r"\u003c"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ids", type=Path, help="复用已保存的 90 个运行 ID")
    args = parser.parse_args()
    with closing(store.connect()) as db:
        ids = json.loads(args.ids.read_text()) if args.ids else run(db)
        data = collect(db, ids)
    Path("data/reports").mkdir(exist_ok=True)
    folder = Path(mkdtemp(prefix="interval-", dir="data/reports"))
    (folder/"ids.json").write_text(json.dumps(ids))
    (folder/"index.html").write_text(render(data), encoding="utf-8")
    print((folder/"index.html").resolve())
