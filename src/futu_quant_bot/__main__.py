import argparse
import os
import re
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from .adapters.futu import HOST, probe
from .sessions import MODES


def account_id(parser):
    """Read only the account setting. Never execute or export .env contents."""
    key = "FUTU_SIM_ACC_ID"
    value = os.getenv(key)
    if value is None:
        try:
            lines = Path(".env").read_text(encoding="utf-8-sig").splitlines()
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError):
            parser.error("无法读取当前目录的 .env，请检查权限和编码")
        for line in lines:
            name, _, raw = line.strip().removeprefix("export ").partition("=")
            if name.strip() != key:
                continue
            if value is not None:
                parser.error(".env 中 FUTU_SIM_ACC_ID 重复")
            value = raw.partition("#")[0].strip()
            if len(value) >= 2 and value[0] in ("'", '"') and value[0] == value[-1]:
                value = value[1:-1]
    if value is not None and (not re.fullmatch("[1-9][0-9]{0,19}", value) or int(value) >= 2**64):
        parser.error("请在环境变量或 .env 中设置有效的 FUTU_SIM_ACC_ID")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(prog="futu_quant_bot")
    commands = parser.add_subparsers(dest="command")
    doctor = commands.add_parser(
        "doctor", help="只读检查本机 OpenD", allow_abbrev=False
    )
    doctor.add_argument("--symbol", required=True, help="美股代码，例如 US.AAPL")
    doctor.add_argument("--port", type=int, default=11111, help="OpenD 端口，默认 11111")
    for name, help_text in (("fetch", "下载历史行情"), ("replay", "离线回放"),
                            ("coverage", "离线检查历史缓存和缺口")):
        sub = commands.add_parser(name, help=help_text, allow_abbrev=False)
        sub.add_argument("--symbol", required=True)
        sub.add_argument("--start", required=True)
        sub.add_argument("--end", required=True)
        if name == "fetch":
            sub.add_argument("--port", type=int, default=11111)
        elif name == "replay":
            sub.add_argument("--storage", choices=("full", "trades", "summary"), help="三轴扫描默认 summary，其他回放默认 full")
            sub.add_argument("--batch", help="离线实验分组")
            sub.add_argument("--macd-grid", nargs=3, metavar=("FAST", "SLOW", "SIGNAL"),
                             help="三列逗号分隔的 MACD 周期，最多 512 组")
            validation = sub.add_mutually_exclusive_group()
            validation.add_argument("--walk-forward", type=int, nargs=2, metavar=("TRAIN", "TEST"),
                                    help="按交易日滚动训练并验证")
            validation.add_argument("--split", help="样本外首日 YYYY-MM-DD，按训练净盈亏选择策略")
            from .research import DEFAULTS

            select = sub.add_mutually_exclusive_group()
            select.add_argument("--strategy", choices=DEFAULTS, help="默认 sma")
            select.add_argument("--compare", action="store_true", help="比较全部默认策略")
            for key in sorted(set().union(*DEFAULTS.values())):
                sub.add_argument("--"+key, type=int)
            sub.add_argument("--grid", help="快慢周期扫描，例如 5:20,10:30")
            sizing = sub.add_mutually_exclusive_group()
            sizing.add_argument("--allocation", type=int, help="每次入场分配现金百分比，整数 1–100")
            sizing.add_argument("--shares", type=int, default=1, help="固定整股数")
            sub.add_argument("--slippage-bps", default="0", help="单边滑点成本（基点）")
            from .timeframes import INTERVALS
            sub.add_argument("--interval", choices=INTERVALS, default="5m", help="离线信号周期")
            from .execution import MODELS
            sub.add_argument("--fill", choices=MODELS, default="touch")
            sub.add_argument("--commission", default="0", help="每股佣金 USD")
            sub.add_argument("--min-commission", default="0", help="每笔最低佣金 USD")
            sub.add_argument("--platform-fee", default="0", help="每笔平台费 USD")
            sub.add_argument("--participation", help="单笔最多占成交窗口总量的百分比")
            sub.add_argument("--fee", default="0", help="每次成交费用（美元）")
    portfolio = commands.add_parser("portfolio", help="共享现金的离线组合与 SPY 基准", allow_abbrev=False)
    portfolio.add_argument("--symbol", required=True, help="逗号分隔 2–20 个美股标的")
    portfolio.add_argument("--start", required=True)
    portfolio.add_argument("--end", required=True)
    portfolio.add_argument("--initial", default="10000")
    portfolio.add_argument("--fee", default="0.50")
    portfolio.add_argument("--slippage-bps", default="2")
    portfolio.add_argument("--lookback", type=int, default=20)
    portfolio.add_argument("--max-weight", default="100", help="单标的目标权重上限（百分比）")
    portfolio.add_argument("--confirm-days", type=int, help="动态仓位连续确认交易日数，默认 1")
    portfolio.add_argument("--sideways-weight", type=int, help="横盘目标仓位百分比，默认 70")
    portfolio.add_argument("--stress", action="store_true", help="成本、成交延迟及区块重采样压力测试")
    portfolio.add_argument("--paths", type=int, help="每种情景模拟路径数，默认 10000")
    portfolio.add_argument("--block-days", type=int, help="连续交易日区块长度，默认 21")
    portfolio.add_argument("--seed", type=int, help="重采样种子，默认 42")
    portfolio.add_argument("--sensitivity", action="store_true", help="比较动态等权参数和滚动窗口，生成稳定性热力图")
    portfolio.add_argument("--walk-forward", type=int, nargs=2, metavar=("TRAIN", "TEST"),
                           help="滚动选择动态等权参数，按交易日指定训练与验证期")
    portfolio.add_argument("--dynamic-risk", action="store_true", help="同时比较按 SPY 前 20 日状态控制总仓位的方案")
    portfolio.add_argument("--rebalance", choices=("monthly","quarterly"), default="monthly")
    experiments = commands.add_parser("experiments", help="离线实验统计与汇总导出", allow_abbrev=False)
    experiments.add_argument("--batch")
    experiments.add_argument("--export", choices=("csv", "json", "sqlite"))
    dashboard = commands.add_parser("dashboard", help="生成本地离线回测看板", allow_abbrev=False)
    dashboard.add_argument("--limit", type=int, default=100)
    report = commands.add_parser("report", help="查看离线报告", allow_abbrev=False)
    report.add_argument("--run-id", required=True)
    output = report.add_mutually_exclusive_group()
    output.add_argument("--monte-carlo", type=int, metavar="N", help="日收益重采样次数")
    report.add_argument("--seed", type=int, help="重采样种子，默认 42")
    output.add_argument("--yearly", action="store_true", help="按美东年份汇总权益变化")
    output.add_argument("--monthly", action="store_true", help="按美东月份汇总权益变化")
    output.add_argument("--chart", action="store_true", help="生成本地交互式权益和回撤图")
    output.add_argument("--trades-chart", action="store_true", help="离线 K 线与交易复盘")
    report.add_argument("--regime-source", choices=("US.SPY","US.QQQ"),
                        help="以指定 ETF 的前期行情标记交易日，默认使用回放标的")
    output.add_argument("--regimes", action="store_true", help="按前期趋势与波动分组核对盈亏")
    output.add_argument("--regime-days", action="store_true", help="导出逐日状态和盈亏 CSV")
    output.add_argument("--audit", action="store_true", help="只读核对在线决策快照、缓存和模拟订单")
    output.add_argument("--curve", action="store_true", help="输出逐根权益曲线 CSV")
    output.add_argument("--details", action="store_true", help="列出信号、拒绝和订单结果")
    observe = commands.add_parser("observe", help="只读观察模拟账户", allow_abbrev=False)
    observe.add_argument("--symbol", required=True)
    observe.add_argument("--port", type=int, default=11111)
    observe.add_argument("--once", action="store_true", help="检查账户和订阅后退出")
    paper = commands.add_parser("paper", help="仅限模拟账户，允许策略提交和撤销模拟订单",
                                allow_abbrev=False)
    paper.add_argument("--symbol", required=True, choices=["US.AAPL"])
    paper.add_argument("--port", type=int, default=11111)
    paper.add_argument("--enable-paper-orders", required=True, action="store_true")
    paper.set_defaults(once=False)
    for name in ("fetch", "replay", "coverage", "observe", "paper"):
        commands.choices[name].add_argument(
            "--session", choices=MODES, type=str.upper, default="RTH",
            help="RTH 仅常规时段（默认），ETH 含盘前、盘中、盘后，不含夜盘")
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    if hasattr(args, "port") and not 1 <= args.port <= 65535:
        parser.error("端口范围为 1–65535")
    if args.command in ("replay", "portfolio"):
        args.symbols = args.symbol.split(",")
        if len(set(args.symbols)) != len(args.symbols) or len(args.symbols) > 20:
            parser.error("最多 20 个不重复的标的")
    if hasattr(args, "symbol") and any(
            not re.fullmatch(r"US\.[A-Z]{1,6}(?:[.-][A-Z])?", item)
            for item in getattr(args, "symbols", [args.symbol])):
        parser.error("请使用美股代码，例如 US.AAPL")
    if args.command == "portfolio":
        from .portfolio import run
        return run(args, parser)
    if args.command in ("observe", "paper"):
        account = account_id(parser)
        if account is None:
            parser.error("请在本机设置有效的 FUTU_SIM_ACC_ID")
        from .engine import run
        from .domain import Halt

        try:
            return run(args, int(account))
        except Halt as exc:
            print(exc)
        except Exception as exc:
            print(f"在线检查失败（{type(exc).__name__}），请核对网关、数据和本地数据库")
        return 1
    if args.command != "doctor":
        from .commands import run

        return run(args, parser)
    target = account_id(doctor)
    try:
        print(f"SDK futu-api {version('futu-api')}")
    except PackageNotFoundError:
        print("缺少 futu-api，请运行 uv sync --locked")
        return 1
    result = probe(args.symbol, args.port, target)
    print(f"OpenD {HOST}:{args.port}  {result.gateway}")
    print(f"行情登录  {result.quote_login}    交易登录  {result.trade_login}")
    print(f"美股时段  {result.market}")
    print(f"美股行情权限  {result.rights}    实时订阅未验证")
    snapshot = f"{result.timestamp} 美东" if result.timestamp else result.snapshot_error
    print(f"{args.symbol} 快照时间  {snapshot}")
    scope = "指定 ID" if target else "未指定 ID，统计全部候选"
    count = result.matches if result.matches is not None else "未知"
    print(f"可用美股模拟账户匹配数  {count}（{scope}）")
    print("paper  不可进入（doctor 只读，尚未验证订阅、持仓和订单）")

    if result.error:
        print(result.error)
        return 1
    issues = []
    if result.quote_login != "已登录" or result.trade_login != "已登录":
        issues.append("请检查 OpenD 行情和交易服务器登录状态")
    if result.quote_login == "已登录":
        if result.rights in ("未知", "NO", "BMP") or result.timestamp is None:
            issues.append("请核对标的及美股 OpenAPI 行情权限，NO 无权限，BMP 不支持订阅")
        if result.market == "未知":
            issues.append("美股时段未知，请检查网关状态后重试")
    if result.trade_login == "已登录":
        if result.matches is None:
            issues.append("账户查询失败，请检查 OpenD 交易连接及 SDK 版本")
        elif result.matches == 0:
            issues.append("无匹配账户，请检查美股股票模拟账户状态和 FUTU_SIM_ACC_ID")
        elif result.matches > 1:
            issues.append("匹配多个账户，请用 FUTU_SIM_ACC_ID 指定唯一账户")
    for issue in issues:
        print(issue)
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
