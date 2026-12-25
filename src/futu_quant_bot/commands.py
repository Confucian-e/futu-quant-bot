import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

from . import bars, store
from .replay import INITIAL, simulate
from .research import plans, label
from .risk import TICK
from .study import coverage_plan, holdout
from .report import report
from .sessions import series_key


def current_time():
    return datetime.now(UTC)


def run(args, parser):
    if args.command != "report":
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
            if not 1 <= args.shares <= 10000:
                parser.error("股数须为 1 至 10000")
            if args.compare and args.grid is not None:
                parser.error("--grid 不能与 --compare 同用")
            try:
                cases = plans(args)
                if args.split is not None:
                    split = date.fromisoformat(args.split)
                    if str(split) != args.split or not start < split <= end:
                        raise ValueError("分界日需满足 start < split <= end，格式 YYYY-MM-DD")
            except ValueError as exc:
                parser.error(str(exc))
    try:
        with closing(store.connect()) as db:
            if args.command == "report":
                report(db, args.run_id, args.details, args.curve, args.chart, args.monthly)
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
            series = store.load_bars(db, args.symbol, expected, key)
            if args.command == "coverage":
                return coverage_plan(args.symbol, args.session, expected, series)
            gaps, detail = bars.coverage(series, expected)
            if gaps or [b.end for b in series] != expected:
                raise ValueError(f"行情不完整，{detail}，请先 fetch")
            selection = None
            if args.split is not None:
                test, winner, selection = holdout(series, split, cases, fee, args.shares, slippage)
                selection["digest"] = store.digest_bars(series[:len(series)-len(test)])
                cases, series, start = [winner], test, test[0].day
            digest = store.digest_bars(series)
            if len(cases) > 1:
                print("样本内比较  策略 | 成交 | 净盈亏 USD | 总收益率 | 超额 | 最大回撤 | run_id")
            for name, options in cases:
                result = simulate(series, fee, name=name, options=options,
                                  shares=args.shares, slippage_bps=slippage)
                config = dict(symbol=args.symbol, start=str(start), end=str(end), fee=str(fee),
                              initial=str(INITIAL), tick=str(TICK), strategy=label(name, options),
                              series=key, parameters=options, shares=args.shares,
                              slippage_bps=str(slippage))
                if selection:
                    config["training"] = selection
                run_id = store.save_run(db, config, series, result, digest=digest)
                if len(cases) == 1:
                    report(db, run_id)
                else:
                    s = result.summary
                    m = s["metrics"]
                    print(config["strategy"], s["filled"], s["net"], m["total_return"],
                          m["excess"] or "N/A", s["max_drawdown"], run_id, sep=" | ")
            return 0
    except (sqlite3.Error, OSError):
        print("本地数据库读写失败，请检查 data 目录权限和磁盘空间")
    except (InvalidOperation, OverflowError):
        print("行情或金额格式异常，请核对数据")
    except ValueError as exc:
        print(exc)
    return 1
