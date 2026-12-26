"""Local OpenD adapter. Only SimGateway exposes simulated order operations."""

import json
import logging
import os
import socket
import subprocess
import sys
from contextlib import closing, redirect_stdout
from dataclasses import asdict, dataclass
from datetime import datetime

# Online sessions import the SDK only after CLI checks.
from decimal import Decimal, InvalidOperation
from queue import Full, Queue
from threading import Event

from ..sessions import MODES, REGULAR, market_states
from ..domain import Balance, Halt, NY, Reconnect


HOST = "127.0.0.1"


@dataclass
class Result:
    gateway: str = "未知"
    quote_login: str = "未知"
    trade_login: str = "未知"
    market: str = "未知"
    rights: str = "未知"
    timestamp: str | None = None
    snapshot_error: str = "未知"
    matches: int | None = None
    error: str = ""


def login(value):
    if value in (True, "1"):
        return "已登录"
    if value in (False, "0"):
        return "未登录"
    return "未知"


def session(value):
    if value in ("MORNING", "AFTERNOON"):
        return f"常规交易中 ({value})"
    if value == "PRE_MARKET_BEGIN":
        return "盘前 (PRE_MARKET_BEGIN)"
    if value == "AFTER_HOURS_BEGIN":
        return "盘后 (AFTER_HOURS_BEGIN)"
    if value in ("NONE", "CLOSED", "REST", "WAITING_OPEN",
                 "PRE_MARKET_END", "AFTER_HOURS_END",
                 "NIGHT_OPEN", "NIGHT_END"):
        return f"常规时段休市 ({value})"
    return "未知"


def snapshot_time(quote, symbol, sdk):
    ret, data = quote.get_market_snapshot([symbol])
    if ret != sdk.RET_OK:
        message = str(data).lower()
        if any(word in message for word in ("权限", "權限", "permission", "authority")):
            return None, "无快照权限"
        return None, "快照查询失败"
    rows = data.to_dict("records")
    if len(rows) != 1 or rows[0]["code"] != symbol:
        return None, "快照标的不匹配"
    stamp = datetime.strptime(rows[0]["update_time"], "%Y-%m-%d %H:%M:%S")
    return stamp.isoformat(sep=" "), ""


def account_count(sdk, port, target):
    with closing(sdk.OpenSecTradeContext(
        filter_trdmarket=sdk.TrdMarket.US, host=HOST, port=port
    )) as trade:
        ret, data = trade.get_acc_list()
        if ret != sdk.RET_OK:
            return None
        return matches(sdk, data, target)


def matches(sdk, data, target):
    return sum(
            1 for row in data.to_dict("records")
            if row["trd_env"] == sdk.TrdEnv.SIMULATE
            and row["sim_acc_type"] == sdk.SimAccType.STOCK_AND_OPTION
            and row["acc_status"] == sdk.TrdAccStatus.ACTIVE
            and sdk.TrdMarket.US in row["trdmarket_auth"]
            and str(row["acc_id"]).isdecimal() and int(row["acc_id"]) > 0
            and (target is None or str(row["acc_id"]) == target)
        )


def inspect_gateway(sdk, symbol, port, target):
    result = Result()
    # Never surface raw SDK errors or account data.
    try:
        with closing(sdk.OpenQuoteContext(host=HOST, port=port)) as quote:
            result.gateway = "已连接"
            ret, state = quote.get_global_state()
            if ret != sdk.RET_OK:
                result.error = "全局状态查询失败，请检查 OpenD 登录与版本"
                return result
            result.quote_login = login(state.get("qot_logined"))
            result.trade_login = login(state.get("trd_logined"))
            result.market = session(state.get("market_us"))
            if result.quote_login == "已登录":
                try:
                    ret, info = quote.get_user_info(info_field=[sdk.UserInfoField.QOTRIGHT])
                    if ret == sdk.RET_OK and info.get("us_qot_right") in (
                        "NO", "BMP", "LV1", "LV2", "LV3", "SF"
                    ):
                        result.rights = info["us_qot_right"]
                except Exception:
                    result.rights = "未知"
                try:
                    result.timestamp, result.snapshot_error = snapshot_time(quote, symbol, sdk)
                except Exception:
                    result.snapshot_error = "快照查询或时间解析失败"
    except Exception:
        result.error = "行情连接或状态查询失败，请检查 OpenD 端口、登录与版本"
    if result.trade_login == "已登录":
        try:
            result.matches = account_count(sdk, port, target)
        except Exception:
            result.matches = None
    return result


def probe(symbol, port, target=None):
    try:
        with socket.create_connection((HOST, port), timeout=2):
            pass
    except ConnectionRefusedError:
        return Result(gateway="端口未监听", error="请启动并登录 OpenD，或用 --port 指定正确端口")
    except OSError:
        return Result(gateway="无法连接", error="请检查本机网络权限及 OpenD 端口")

    # SDK constructors can retry indefinitely, including after the TCP check.
    try:
        child = subprocess.run(
            [sys.executable, "-m", __name__, symbol, str(port)],
            env=dict(os.environ, FUTU_SIM_ACC_ID=target) if target is not None else None,
            capture_output=True, timeout=20, check=True,
        )
        return Result(**json.loads(child.stdout))
    except subprocess.TimeoutExpired:
        return Result(error="OpenD 检查超时，请核对端口、登录状态和网关响应")
    except (OSError, subprocess.CalledProcessError, ValueError, TypeError):
        return Result(error="SDK 初始化或执行失败，请运行 uv sync --locked 并检查 SDK 日志目录权限")


class HistoryError(ValueError):
    pass


def sdk_session(sdk, mode):
    if mode not in MODES:
        raise Halt("不支持的交易时段")
    return sdk.Session.ETH if mode == "ETH" else sdk.Session.RTH


def history_pages(quote, sdk, symbol, start, end, sleep, mode="RTH"):
    key = None
    seen = set()
    rows = []
    while True:
        for attempt in range(2):
            ret, data, following = quote.request_history_kline(
                symbol, start=start, end=end, ktype=sdk.KLType.K_5M,
                autype=sdk.AuType.NONE, session=sdk_session(sdk, mode),
                max_count=1000, page_req_key=key,
            )
            if ret == sdk.RET_OK:
                break
            if attempt or not any(x in str(data).lower() for x in ("频", "頻", "frequen", "rate limit")):
                raise HistoryError("历史行情请求失败，请核对标的、历史额度、权限和日期")
            sleep(31)
        for item in data.to_dict("records"):
            if item["code"] != symbol:
                raise HistoryError("历史行情标的不匹配")
            rows.append([item[k] for k in ("time_key", "open", "high", "low", "close", "volume")])
        if following is None:
            break
        if following in seen:
            raise HistoryError("历史行情分页游标重复，请稍后重试")
        seen.add(following)
        key = following
    if not rows:
        raise HistoryError("未返回历史行情，请检查日期和权限")
    ret, actions = quote.get_rehab(symbol)
    if ret != sdk.RET_OK:
        raise HistoryError("公司行动查询失败，请稍后重试")
    changes = ["split_ratio", "per_share_div_ratio", "per_share_trans_ratio",
               "allotment_ratio", "spin_off_ratio"]
    resets = actions.loc[actions[changes].fillna(0).ne(0).any(axis=1), "ex_div_date"]
    return {"rows": rows, "resets": resets.tolist()}


def download(symbol, port, start, end, mode="RTH"):
    try:
        child = subprocess.run(
            [sys.executable, "-m", __name__, symbol, str(port), str(start), str(end), mode],
            capture_output=True, timeout=120, check=True,
        )
        result = json.loads(child.stdout)
    except (subprocess.SubprocessError, OSError, ValueError):
        raise ValueError("历史行情下载失败或超时，请先运行 doctor 检查 OpenD") from None
    if "error" in result:
        raise ValueError(result["error"])
    return result


def checked(response, label):
    ret, data = response
    if ret != 0:
        raise Halt(f"{label}失败，请核对 OpenD 连接、权限与限频")
    return data


def number(value):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise Halt("账户或行情数值未知") from None
    if not result.is_finite():
        raise Halt("账户或行情数值未知")
    return result


class Reader:
    def __init__(self, sdk, quote, trade, account, symbol, mode="RTH"):
        self.mode = mode
        self.sdk, self.quote, self._trade = sdk, quote, trade
        self.account, self.symbol = account, symbol
        self.events = Queue(maxsize=256)
        self.lost = Event()
        self.connection = self.connection_ids()

    def connection_ids(self):
        return self.quote.get_sync_conn_id(), self._trade.get_sync_conn_id()

    @property
    def scope(self):
        return dict(trd_env=self.sdk.TrdEnv.SIMULATE, acc_id=self.account)

    def verify(self):
        accounts = checked(self._trade.get_acc_list(), "账户校验")
        if matches(self.sdk, accounts, str(self.account)) != 1:
            raise Halt("指定账户未唯一匹配可用美股股票模拟账户，请检查 FUTU_SIM_ACC_ID")

    def emit(self, event):
        try:
            self.events.put_nowait(event)
        except Full:
            self.lost.set()

    def subscribe(self):
        sdk = self.sdk
        owner = self

        class Bars(sdk.CurKlineHandlerBase):
            def on_recv_rsp(self, rsp):
                ret, data = super().on_recv_rsp(rsp)
                if ret != sdk.RET_OK:
                    owner.lost.set()
                else:
                    for row in data.itertuples():
                        if row.code == owner.symbol and row.k_type == sdk.KLType.K_5M:
                            owner.emit(("bar", row.time_key))
                return ret, data

        if self.quote.set_handler(Bars()) != sdk.RET_OK:
            raise Halt("无法注册行情回调")
        types = [sdk.SubType.K_5M, sdk.SubType.QUOTE]
        if self.mode == "ETH":
            types.append(sdk.SubType.TICKER)
        checked(self.quote.subscribe([self.symbol], types, session=sdk_session(sdk, self.mode)),
                f"订阅美股 {self.mode} 行情")

    def heartbeat(self, now):
        ret, state = self.quote.get_global_state()
        if ret != self.sdk.RET_OK:
            raise Reconnect("网关状态查询失败")
        if (login(state.get("qot_logined")) != "已登录"
                or login(state.get("trd_logined")) != "已登录"
                or self.connection_ids() != self.connection or not all(self.connection)
                or self.lost.is_set()):
            raise Reconnect("连接变化、未登录或队列异常，暂停并重新预热")
        if abs(number(state.get("timestamp")) - Decimal(str(now.timestamp()))) > 5:
            raise Halt("本机与网关时钟偏差过大")
        return state.get("market_us")

    def market(self, now):
        states = market_states(now, self.mode)
        if self.heartbeat(now) not in states:
            raise Halt(f"美股不在所选 {self.mode} 交易时段或状态与日历不符")
        market = checked(self.quote.get_market_state([self.symbol]), "标的市场状态")
        if (len(market) != 1 or market.iloc[0].code != self.symbol
                or market.iloc[0].market_state not in states):
            raise Halt("无法确认标的处于所选交易时段")
        rights = checked(self.quote.get_user_info(
            info_field=[self.sdk.UserInfoField.QOTRIGHT]), "行情权限")
        if rights.get("us_qot_right") not in ("LV1", "LV2", "LV3"):
            raise Halt("无法确认美股实时行情权限")
        frame = checked(self.quote.get_stock_quote([self.symbol]), "最新报价")
        if len(frame) != 1:
            raise Halt("报价缺失")
        row = frame.iloc[0]
        if row.code != self.symbol or row.suspension or row.sec_status != "NORMAL":
            raise Halt("标的状态异常")
        if states == REGULAR:
            stamp = datetime.fromisoformat(f"{row.data_date}T{row.data_time}").replace(tzinfo=NY)
        else:
            # During extended trading the regular quote timestamp can be yesterday's close.
            ticks = checked(self.quote.get_rt_ticker(self.symbol, num=1), "盘前盘后逐笔")
            if len(ticks) != 1 or ticks.iloc[0].code != self.symbol or number(ticks.iloc[0].price) <= 0:
                raise Halt("盘前盘后逐笔数据缺失")
            stamp = datetime.fromisoformat(ticks.iloc[0].time).replace(tzinfo=NY)
        if market_states(stamp, self.mode) != states:
            raise Halt("行情时间不属于当前交易时段")
        if not -2 <= (now - stamp).total_seconds() <= 30:
            raise Halt("报价延迟或时间异常")
        return number(row.price_spread)

    def history(self, start, end):
        # An online check must not sleep through the execution window on rate limit.
        def pause(_):
            raise Halt("行情请求限频，暂停新单")
        try:
            return history_pages(self.quote, self.sdk, self.symbol, str(start), str(end), pause, self.mode)
        except HistoryError as exc:
            raise Halt(str(exc)) from None

    def balance(self):
        pos = checked(self._trade.position_list_query(
            code=self.symbol, refresh_cache=True, **self.scope), "模拟持仓")
        qty = sellable = Decimal(0)
        if len(pos):
            row = pos.iloc[0]
            if len(pos) != 1 or row.code != self.symbol or row.position_side != "LONG":
                raise Halt("存在未知方向或多条持仓")
            qty, sellable = number(row.qty), number(row.can_sell_qty)
        if not 0 <= sellable <= qty <= 1:
            raise Halt("持仓或可卖数量越界")
        funds = checked(self._trade.accinfo_query(
            currency=self.sdk.Currency.USD, refresh_cache=True, **self.scope), "模拟资金")
        if len(funds) != 1:
            raise Halt("模拟资金未知")
        row = funds.iloc[0]
        frozen = number(row.frozen_cash)
        if frozen < 0:
            raise Halt("冻结资金异常")
        if row.currency == "N/A" and frozen == 0:
            # Some simulated accounts omit the aggregate currency. Only the
            # per-currency USD balance is unambiguous when no funds are frozen.
            cash = number(row.get("us_cash"))
        elif row.currency == self.sdk.Currency.USD:
            cash = number(row.cash)
            if str(row.get("us_cash")) not in ("N/A", "None", "nan"):
                cash = min(cash, number(row.us_cash))
            cash -= frozen
        else:
            raise Halt("无法确认美元资金或冻结金额的币种")
        if str(row.get("usd_net_cash_power")) not in ("N/A", "None", "nan"):
            cash = min(cash, number(row.usd_net_cash_power))
        return Balance(qty, sellable, cash)

    def orders(self, history=False, start=None, end=None):
        if history:
            response = self._trade.history_order_list_query(
                code=self.symbol, start=str(start), end=str(end), **self.scope)
        else:
            response = self._trade.order_list_query(
                code=self.symbol, refresh_cache=True, **self.scope)
        rows = checked(response, "模拟订单查询").to_dict("records")
        if any(row["code"] != self.symbol for row in rows):
            raise Halt("订单查询标的不匹配")
        return rows


class SimGateway(Reader):
    """Only built by the explicitly enabled paper command."""

    def subscribe(self):
        sdk = self.sdk
        owner = self

        class Orders(sdk.TradeOrderHandlerBase):
            def on_recv_rsp(self, rsp):
                ret, data = super().on_recv_rsp(rsp)
                if ret != sdk.RET_OK:
                    owner.lost.set()
                else:
                    # Pushes lack acc_id. Treat them as hints, never as account proof.
                    for row in data.itertuples():
                        if row.trd_env == sdk.TrdEnv.SIMULATE and row.code == owner.symbol:
                            owner.emit(("order", str(row.order_id)))
                return ret, data

        if self._trade.set_handler(Orders()) != sdk.RET_OK:
            raise Halt("无法注册模拟订单回调")
        super().subscribe()

    def submit(self, tag, side, price):
        sdk = self.sdk
        if side not in ("BUY", "SELL") or not price.is_finite() or price <= 0:
            raise Halt("委托方向或价格非法")
        table = checked(self._trade.place_order(
            code=self.symbol, trd_side=sdk.TrdSide.BUY if side == "BUY" else sdk.TrdSide.SELL,
            qty=1, price=float(price), order_type=sdk.OrderType.NORMAL, adjust_limit=0,
            time_in_force=sdk.TimeInForce.DAY, session=sdk_session(sdk, self.mode),
            fill_outside_rth=self.mode == "ETH", remark=tag, **self.scope), "模拟提交，结果待核实")
        if len(table) != 1:
            raise Halt("模拟订单返回不唯一")
        oid = table.iloc[0].order_id
        if not isinstance(oid, str) or not oid or oid in ("N/A", "0"):
            raise Halt("未收到有效订单号")
        return oid

    def cancel(self, oid):
        checked(self._trade.modify_order(
            modify_order_op=self.sdk.ModifyOrderOp.CANCEL, order_id=oid,
            qty=0, price=0, **self.scope), "撤销模拟订单")


if __name__ == "__main__":
    import time

    logging.disable(logging.CRITICAL)
    with redirect_stdout(sys.stderr):
        import futu

        symbol, port = sys.argv[1], int(sys.argv[2])
        if len(sys.argv) == 3:
            output = asdict(inspect_gateway(futu, symbol, port, os.getenv("FUTU_SIM_ACC_ID")))
        else:
            try:
                with closing(futu.OpenQuoteContext(host=HOST, port=port)) as quote:
                    output = history_pages(quote, futu, symbol, *sys.argv[3:5], time.sleep, sys.argv[5])
            except HistoryError as exc:
                output = {"error": str(exc)}
    print(json.dumps(output))
