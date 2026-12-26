import re
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

from . import bars, store
from .execution import Execution
from .replay import INITIAL, simulate
from .research import plans, label
from .risk import TICK
from .study import coverage_plan, folds, holdout
from .report import report
from .sessions import series_key


def current_time():
    return datetime.now(UTC)


def run(args, parser):
    if args.command in ("experiments", "replay") and args.batch is not None:
        if not re.fullmatch(r"[\w][\w.-]{0,63}", args.batch):
            parser.error("批次名限 1–64 个字母、数字、下划线、点和短横线，以文字、数字或下划线开始")
    if args.command == "experiments":
        from .experiments import inventory

        if args.export == "sqlite" and not args.batch:
            parser.error("归档需要指定 --batch")

        try:
            with closing(sqlite3.connect("file:data/bot.sqlite3?mode=ro", uri=True)) as db:
                db.execute("BEGIN")
                inventory(db, args.batch, args.export)
            return 0
        except (sqlite3.Error, OSError, ValueError) as exc:
            print("实验查询失败", exc)
            return 1
    if args.command == "dashboard":
        if not 1 <= args.limit <= 1000:
            parser.error("--limit 须为 1–1000")
    elif args.command == "report":
        if args.regime_source and not (args.regimes or args.regime_days):
            parser.error("--regime-source 仅适用于 --regimes 或 --regime-days")
        if args.seed is not None and args.monte_carlo is None:
            parser.error("--seed 仅用于 --monte-carlo")
        if args.monte_carlo is not None and not 100 <= args.monte_carlo <= 10000:
            parser.error("抽样次数为 100–10000")
    else:
        try:
            start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
            if start > end or str(start) != args.start or str(end) != args.end:
                raise ValueError
        except ValueError:
            parser.error("日期格式为 YYYY-MM-DD，开始日不能晚于结束日")
        if args.command == "replay":
            try:
                fee = Decimal(args.fee)
                if not fee.is_finite() or fee < 0 or fee > INITIAL:
                    raise ValueError
            except (InvalidOperation, ValueError):
                parser.error("费用必须是 0 至 10000 之间的美元金额")
            try:
                slippage = Decimal(args.slippage_bps)
                if not slippage.is_finite() or not 0 <= slippage <= 10000:
                    raise ValueError
            except (InvalidOperation, ValueError):
                parser.error("滑点须为 0 至 10000 基点")
            if args.allocation is not None and not 1 <= args.allocation <= 100:
                parser.error("仓位比例须为 1 至 100 的整数")
            if args.walk_forward and min(args.walk_forward) < 1:
                parser.error("训练和验证交易日必须为正")
            if not 1 <= args.shares <= 10000:
                parser.error("股数须为 1 至 10000")
            if args.compare and args.grid is not None:
                parser.error("--grid 不能与 --compare 同用")
            try:
                execution = Execution(args.fill, Decimal(args.commission),
                                      Decimal(args.min_commission), Decimal(args.platform_fee),
                                      Decimal(args.participation) if args.participation is not None else None)
                cases = plans(args)
                args.storage = args.storage or ("summary" if args.macd_grid else "full")
                if args.split is not None:
                    split = date.fromisoformat(args.split)
                    if str(split) != args.split or not start < split <= end:
                        raise ValueError("分界日需满足 start < split <= end，格式 YYYY-MM-DD")
            except InvalidOperation:
                parser.error("佣金、平台费与成交量比例须为数值")
            except ValueError as exc:
                parser.error(str(exc))
    try:
        if args.command == "report" and (args.audit or args.regimes or args.regime_days):
            with closing(sqlite3.connect("file:data/bot.sqlite3?mode=ro", uri=True)) as db:
                db.execute("BEGIN")
                if args.audit:
                    from .audit import audit_run
                    return audit_run(db, args.run_id)
                from . import regimes
                regimes.report(db, args.run_id, args.regime_days, args.regime_source)
                return 0
        with closing(store.connect()) as db:
            if args.command == "dashboard":
                from .dashboard import dashboard
                print(dashboard(db, args.limit))
                return 0
            if args.command == "report":
                report(db, args.run_id, args.details, args.curve, args.chart, args.monthly,
                       args.monte_carlo, args.seed, args.yearly, args.trades_chart)
                return 0
            now = current_time()
            key = series_key(args.session)
            expected = bars.windows(start, end, now, args.session)
            if args.command == "fetch":
                from .adapters.futu import download

                data = download(args.symbol, args.port, start, end, args.session)
                series = bars.normalize(data["rows"], data["resets"], expected, now)
                if not series:
                    raise ValueError("没有已收盘行情，请检查请求范围")
                gaps, detail = bars.coverage(series, expected)
                print(f"{args.symbol} {args.session} {start} 至 {end} 美东  {detail}")
                if gaps:
                    print("下载不完整，保留原缓存，请重试或缩短范围")
                    return 1
                store.replace_bars(db, args.symbol, series, expected, key)
                return 0
            if args.command == "coverage":
                series = store.load_bars(db, args.symbol, expected, key)
                return coverage_plan(args.symbol, args.session, expected, series)
            datasets = {}
            for symbol in args.symbols:
                series = store.load_bars(db, symbol, expected, key)
                gaps, detail = bars.coverage(series, expected)
                if gaps or [b.end for b in series] != expected:
                    raise ValueError(f"{symbol} 行情不完整，{detail}，请先 fetch")
                datasets[symbol] = series
            for symbol, series in datasets.items():
                if len(datasets) > 1:
                    print(f"独立回放 {symbol}")
                windows = (folds(series, *args.walk_forward) if args.walk_forward else
                           [(series, split if args.split else None)])
                for block, cutoff in windows:
                    evaluate(db, args, symbol, block, cutoff, cases, fee, slippage, key, execution)
            return 0
    except (sqlite3.Error, OSError):
        print("本地数据库读写失败，请检查 data 目录权限和磁盘空间")
    except (InvalidOperation, OverflowError):
        print("行情或金额格式异常，请核对数据")
    except ValueError as exc:
        print(exc)
    return 1



def evaluate(db, args, symbol, series, split, cases, fee, slippage, key, execution):
    settings = dict(execution=execution, interval=args.interval, session=args.session)
    selection = None
    start, end = args.start, args.end
    if split:
        test, winner, selection = holdout(series, split, cases, fee, args.shares,
                                          slippage, args.allocation, **settings)
        selection["digest"] = store.digest_bars(series[:len(series)-len(test)])
        cases, series, start, end = [winner], test, test[0].day, test[-1].day
    digest = store.digest_bars(series)
    if len(cases) > 1:
        print("样本内比较  策略 | 成交 | 净盈亏 USD | 总收益率 | 超额 | 最大回撤 | run_id")
    for index, (name, options) in enumerate(cases, 1):
        if len(cases) > 1:
            print(f"[{index}/{len(cases)}]", end=" ", flush=True)
        result = simulate(series, fee, name=name, options=options, allocation=args.allocation,
                          shares=args.shares, slippage_bps=slippage, **settings)
        config = dict(storage=args.storage, batch=args.batch, symbol=symbol, start=str(start), end=str(end), fee=str(fee),
                      initial=str(INITIAL), tick=str(TICK), execution="v3", interval=args.interval, fill=execution.model,
                      commission=args.commission, minimum=args.min_commission,
                      platform=args.platform_fee, participation=args.participation, strategy=label(name, options),
                      series=key, parameters=options, shares=args.shares if not args.allocation else None,
                      allocation=args.allocation, slippage_bps=str(slippage))
        if selection:
            config["training"] = selection
        run_id = store.save_run(db, config, series, result, digest=digest)
        if len(cases) == 1 and not args.walk_forward:
            report(db, run_id)
        else:
            s = result.summary
            m = s["metrics"]
            if args.walk_forward:
                print(f"训练 {selection['start']} 至 {selection['end']}  验证 {start} 至 {end}")
                print("策略 | 成交 | 净盈亏 USD | 总收益率 | 超额 | 最大回撤 | run_id")
            print(config["strategy"], s["filled"], s["net"], m["total_return"],
                  m["excess"] or "N/A", s["max_drawdown"], run_id, sep=" | ")
