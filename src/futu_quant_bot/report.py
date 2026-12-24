import json


def report(db, run_id, details=False):
    row = db.execute("SELECT config,digest,summary FROM runs WHERE run_id=?", (run_id,)).fetchone()
    if not row:
        raise ValueError("找不到该运行，请核对 run-id 和本地数据库")
    config, digest, summary = row
    cfg, s = json.loads(config), json.loads(summary)
    print(f"run_id  {run_id}")
    if "mode" in cfg:
        online_report(db, run_id, cfg, details)
        return
    print(f"{cfg['symbol']} {cfg['start']} 至 {cfg['end']} 美东  {cfg['strategy']}  {cfg['series']}")
    print(f"数据摘要  {digest}")
    print("窗口结束 {first} 至 {last}  共 {bars} 根  缺口 {gaps}".format(**s))
    print("信号 {signals}  拒绝 {rejected}  提交 {submitted}  成交 {filled}  未结 {open_orders}".format(**s))
    print("持仓 {position} 股  现金 {cash} USD  最大回撤 {max_drawdown}".format(**s))
    print("已实现 {realized}  未实现 {unrealized}（均未扣费）  费用 {fees}  净盈亏 {net} USD".format(**s))
    print("决策统计", s["reasons"])
    print(f"假设价格步长 {cfg.get('tick', '0.01')} USD，不对齐则拒绝。"
          f"未触价撤单 {s['submitted'] - s['filled'] - s['open_orders']}")
    print(f"初始 {cfg['initial']} USD，空仓，每次成交费用 {cfg['fee']} USD。"
          "常规时段不复权，次根触价按限价全部成交，忽略排队、深度和部分成交，结果可能偏乐观。")

    if details:
        print("信号时间 UTC | 信号 | 目标股数 | 动作 | 限价 | 最终状态 | 状态时间 UTC")
        rows = db.execute("""
            SELECT d.stamp,d.signal,d.target,d.action,o.price,e.status,e.stamp
            FROM decisions d
            LEFT JOIN orders o ON o.run_id=d.run_id AND o.stamp=d.stamp
            LEFT JOIN order_events e ON e.run_id=o.run_id AND e.oid=o.oid
                AND e.status IN ('filled','cancelled')
            WHERE d.run_id=? AND d.signal IN ('cross_up','cross_down')
            ORDER BY d.stamp""", (run_id,))
        for row in rows:
            print(" | ".join("-" if field is None else str(field) for field in row))


def online_report(db, run_id, cfg, details):
    print(cfg['mode'], cfg['symbol'], cfg['strategy'], cfg['started'])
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
    print("仅观察，未提交订单，不计算模拟收益")
