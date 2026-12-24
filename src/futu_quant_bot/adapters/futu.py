"""Read-only OpenD checks. Run SDK calls in a bounded child process."""

import json
import logging
import os
import socket
import subprocess
import sys
from contextlib import closing, redirect_stdout
from dataclasses import asdict, dataclass
from datetime import datetime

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
    if value in ("NONE", "CLOSED", "REST", "WAITING_OPEN", "PRE_MARKET_BEGIN",
                 "PRE_MARKET_END", "AFTER_HOURS_BEGIN", "AFTER_HOURS_END",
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


def probe(symbol, port):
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
            capture_output=True, timeout=20, check=True,
        )
        return Result(**json.loads(child.stdout))
    except subprocess.TimeoutExpired:
        return Result(error="OpenD 检查超时，请核对端口、登录状态和网关响应")
    except (OSError, subprocess.CalledProcessError, ValueError, TypeError):
        return Result(error="SDK 初始化或执行失败，请运行 uv sync --locked 并检查 SDK 日志目录权限")


class HistoryError(ValueError):
    pass


def history_pages(quote, sdk, symbol, start, end, sleep):
    key = None
    seen = set()
    rows = []
    while True:
        for attempt in range(2):
            ret, data, following = quote.request_history_kline(
                symbol, start=start, end=end, ktype=sdk.KLType.K_5M,
                autype=sdk.AuType.NONE, session=sdk.Session.RTH,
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


def download(symbol, port, start, end):
    try:
        child = subprocess.run(
            [sys.executable, "-m", __name__, symbol, str(port), str(start), str(end)],
            capture_output=True, timeout=120, check=True,
        )
        result = json.loads(child.stdout)
    except (subprocess.SubprocessError, OSError, ValueError):
        raise ValueError("历史行情下载失败或超时，请先运行 doctor 检查 OpenD") from None
    if "error" in result:
        raise ValueError(result["error"])
    return result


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
                    output = history_pages(quote, futu, symbol, *sys.argv[3:], time.sleep)
            except HistoryError as exc:
                output = {"error": str(exc)}
    print(json.dumps(output))
