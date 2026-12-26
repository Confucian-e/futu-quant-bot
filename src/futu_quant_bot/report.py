import json
from decimal import Decimal


def report(db, run_id, details=False, curve=False, chart=False, by_month=False,
           monte_carlo=None, seed=None, yearly=False, trades_chart=False):
    row = db.execute("SELECT config,digest,summary FROM runs WHERE run_id=?", (run_id,)).fetchone()
    if not row:
        raise ValueError("找不到该运行，请核对 run-id 和本地数据库")
    config, digest, summary = row
    cfg, s = json.loads(config), json.loads(summary)
    storage = cfg.get("storage", "full")
    if storage == "summary" and details:
        raise ValueError("summary 未保存明细，请选择 trades 或 full 重跑")
    if storage != "full" and (curve or chart or trades_chart or by_month or yearly or monte_carlo is not None):
        raise ValueError("此报告需要逐根记录，请用 --storage full 重跑")
    if monte_carlo is not None:
        from .study import bootstrap
        if "mode" in cfg:
            raise ValueError("重采样仅支持离线回放")
        bootstrap(db, run_id, cfg["initial"], monte_carlo, 42 if seed is None else seed)
        return
    if by_month or yearly:
        from .study import monthly
        if "mode" in cfg:
            raise ValueError("周期报告仅支持离线回放")
        monthly(db, run_id, cfg["initial"], yearly=yearly)
        return
    if chart or trades_chart:
        from pathlib import Path
        from .chart import render

        if "mode" in cfg:
            raise ValueError("图表仅支持离线回放")
        if trades_chart:
            from .trade_chart import render_trades
            page = render_trades(db, run_id, cfg, digest, s)
        else:
            page = render(db, run_id, cfg)
        directory = Path("data/reports")
        directory.mkdir(parents=True, exist_ok=True)
        from tempfile import NamedTemporaryFile
        with NamedTemporaryFile(mode="w", suffix=".html", prefix="replay-", dir=directory,
                                encoding="utf-8", delete=False) as output:
            output.write(page)
        print(output.name)
        return
    if curve:
        if "mode" in cfg:
            raise ValueError("权益曲线仅支持离线回放")
        peak = initial = Decimal(cfg["initial"])
        print("utc,shares,cash_usd,equity_usd,return_pct,drawdown_pct")
        for stamp, qty, cash, equity in db.execute(
                "SELECT stamp,quantity,cash,equity FROM positions WHERE run_id=? ORDER BY stamp",
                (run_id,)):
            value = Decimal(equity)
            peak = max(peak, value)
            print(f"{stamp},{qty},{cash},{value},{100*(value/initial-1):.6f},{100*(1-value/peak):.6f}")
        return
    print(f"run_id  {run_id}")
    if "mode" in cfg:
        online_report(db, run_id, cfg, details)
        return
    if "training" in cfg:
        training = cfg["training"]
        print("训练期 {start} 至 {end}  数据摘要 {digest}".format(**training))
        for candidate in training["ranking"]:
            print("训练 {strategy}  成交 {trades}  净盈亏 {net} USD".format(**candidate))
        print("按训练净盈亏最高选择，同分按输入顺序。以下为独立空仓启动的样本外结果。")
    print(f"{cfg['symbol']} {cfg['start']} 至 {cfg['end']} 美东  {cfg['strategy']}  {cfg['series']}")
    print("信号周期", cfg.get("interval", "5m"), "决策窗口", s.get("decision_bars", s["bars"]),
          "成交与估值 5m（HOLD 固定用 5m 入场）")
    print(f"数据摘要  {digest}")
    print("窗口结束 {first} 至 {last}  共 {bars} 根  缺口 {gaps}".format(**s))
    print("信号 {signals}  拒绝 {rejected}  提交 {submitted}  成交 {filled}  未结 {open_orders}".format(**s))
    print("持仓 {position} 股  现金 {cash} USD  最大回撤 {max_drawdown}".format(**s))
    print("已实现 {realized}  未实现 {unrealized}（均未扣费）  费用 {fees}  净盈亏 {net} USD".format(**s))
    if "metrics" in s:
        m = {k: v if v is not None else "N/A" for k,v in s["metrics"].items()}
        sizing = (f"入场现金比例 {cfg['allocation']}%" if cfg.get("allocation")
                  else f"固定股数 {cfg['shares']}")
        print("参数", cfg["parameters"], sizing,
              "单边滑点基点", cfg["slippage_bps"], "滑点成本 USD", s["slippage"])
        print("账户收益 {total_return}  同仓位规则首根收盘买入持有 {benchmark}  超额 {excess}  "
              "平均资金利用率 {utilization}".format(**m))
        print("闭合交易 {closed}  胜率 {win_rate}  盈亏比 {payoff}  利润因子 {profit_factor}".format(**m))
        print("{days} 个交易日  年化收益 {annual_return}  夏普 {sharpe}  "
              "索提诺 {sortino}  卡玛 {calmar}".format(**m))
        if "expectancy" in m:
            print("最长连续亏损 {longest_loss} 笔  平均闭合盈亏 {expectancy} USD  "
                  "平均持仓 {mean_holding_bars} 根  最长水下期 {underwater_bars} 根（5 分钟）".format(**m))
            print("同平均市值基准 {matched_return}  超额 {matched_excess}  "
                  "盈亏平衡总成本 {breakeven_per_fill} USD/次成交".format(**m))
        print("按 252 日年化，少于 20 日不年化。样本不足、分母为零或基准不可用显示 N/A。")
    print("决策统计", s["reasons"])
    rule = ("买入向下、卖出向上取整，零量不撮合" if cfg.get("execution") in ("limit-v2", "v3")
            else "不对齐则拒绝")
    print(f"假设价格步长 {cfg.get('tick', '0.01')} USD，{rule}。"
          f"未成交撤单 {s['submitted'] - s['filled'] - s['open_orders']}")
    model = {"touch": "触价按限价", "through": "穿透一美分按限价", "open": "按开盘价"}
    print(f"初始 {cfg['initial']} USD，空仓，每次成交固定费用 {cfg['fee']} USD。"
          f"不复权，下一根 5 分钟线{model[cfg.get('fill', 'touch')]}全部成交，忽略排队、深度和部分成交。")
    if "fill" in cfg:
        print("每股佣金", cfg["commission"], "最低佣金", cfg["minimum"],
              "平台费", cfg["platform"], "成交量上限 (%)", cfg["participation"] or "不限")

    if details:
        print("信号时间 UTC | 信号 | 目标股数 | 动作 | 参考价 | 最终状态 | 状态时间 UTC | 股数 | 成交价 | 费用 | 滑点")
        rows = db.execute("""
            SELECT d.stamp,d.signal,d.target,d.action,o.price,e.status,e.stamp,f.quantity,f.price,f.fee,f.slippage
            FROM decisions d
            LEFT JOIN orders o ON o.run_id=d.run_id AND o.stamp=d.stamp
            LEFT JOIN replay_fills f ON f.run_id=o.run_id AND f.oid=o.oid
            LEFT JOIN order_events e ON e.run_id=o.run_id AND e.oid=o.oid
                AND e.status IN ('filled','cancelled')
            WHERE d.run_id=? AND d.signal IN ('cross_up','cross_down','entry')
            ORDER BY d.stamp""", (run_id,))
        for row in rows:
            print(" | ".join("-" if field is None else str(field) for field in row))


def online_report(db, run_id, cfg, details):
    print(cfg['mode'], cfg['symbol'], cfg['strategy'], cfg.get('series','5m/RTH/NONE'), cfg['started'])
    rows = db.execute('''SELECT d.stamp,d.signal,d.target,d.action,i.price,p.quantity
        FROM decisions d JOIN inputs i USING(run_id,stamp)
        JOIN positions p USING(run_id,stamp) WHERE d.run_id=? ORDER BY d.stamp''',
        (run_id,)).fetchall()
    print("决策", len(rows), "信号", sum(r[1].startswith("cross") for r in rows))
    if rows:
        print("覆盖", rows[0][0], "至", rows[-1][0], "最近持仓", rows[-1][-1])
    if details:
        for row in rows:
            print(*row)
    if cfg["mode"] == "observe":
        print("仅观察，未提交订单，不计算模拟收益")
        return
    rejected = sum(r[3] not in ("BUY", "SELL", "none") for r in rows)
    print("风控拒绝", rejected)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='intents'").fetchone():
        print("尚无订单记录")
        return
    intents = db.execute("""SELECT tag,stamp,side,price,status,filled,average,terminal,oid
        FROM intents WHERE run_id=? ORDER BY stamp""", (run_id,)).fetchall()
    print("意图", len(intents), "已确认提交", sum(bool(r[8]) for r in intents),
          "有成交", sum(Decimal(r[5]) > 0 for r in intents),
          "未结或未知", sum(not r[7] for r in intents))
    for tag,stamp,side,price,status,qty,avg,terminal,oid in intents:
        if details or not terminal:
            print(stamp, side, price, status, "累计成交", qty, "均价", avg,
                  "订单尾号", str(oid)[-4:] if oid else "未知")
        if details:
            for event in db.execute("SELECT stamp,status,filled,average FROM updates WHERE tag=? ORDER BY rowid", (tag,)):
                print("  ", *event)
    if not rows:
        print("没有可用于估值的收盘价")
        return
    fills = db.execute("""SELECT run_id,side,filled,average FROM intents
        WHERE alias=? AND symbol=? AND stamp<=? ORDER BY stamp""",
        (cfg["account"], cfg["symbol"], rows[-1][0]))
    position = cost = realized = Decimal(0)
    for source, side, qty, avg in fills:
        qty, avg = Decimal(qty), Decimal(avg)
        if not qty:
            continue
        if side == "BUY":
            cost = (position*cost + qty*avg) / (position+qty)
            position += qty
        else:
            if source == run_id:
                realized += qty*(avg-cost)
            position -= qty
    unrealized = position*(Decimal(rows[-1][4])-cost)
    peak = drawdown = Decimal(0)
    for (value,) in db.execute("SELECT equity FROM positions WHERE run_id=? ORDER BY stamp", (run_id,)):
        if value is not None:
            value = Decimal(value)
            peak = max(peak,value)
            if peak:
                drawdown = max(drawdown,(peak-value)/peak)
    print("按已确认成交计算，持仓", position, "本次已实现", realized,
          "末次决策收盘价估值的未实现", unrealized, "USD，费用未知")
    print("可用现金与标的市值合计的采样最大回撤", f"{drawdown:.6%}" if peak else "未知")
