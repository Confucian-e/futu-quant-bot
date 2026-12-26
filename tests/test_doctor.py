import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from futu_quant_bot import __main__ as cli
from futu_quant_bot.adapters import futu


def table(*rows):
    return SimpleNamespace(to_dict=lambda orient: list(rows))


ACCOUNT = dict(acc_id=123456789, trd_env="SIMULATE", sim_acc_type="STOCK_AND_OPTION",
               acc_status="ACTIVE", trdmarket_auth=["US"])
ARGS = ["doctor", "--symbol", "US.AAPL"]


@pytest.fixture
def sdk(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FUTU_SIM_ACC_ID", raising=False)
    quote = Mock(spec_set=["get_global_state", "get_user_info", "get_market_snapshot", "close"])
    quote.get_global_state.return_value = 0, dict(
        market_us="CLOSED", qot_logined=True, trd_logined=True
    )
    quote.get_user_info.return_value = 0, {"us_qot_right": "LV1"}
    quote.get_market_snapshot.return_value = 0, table(
        dict(code="US.AAPL", update_time="2025-06-02 16:00:00")
    )
    trade = Mock(spec_set=["get_acc_list", "close", "place_order", "modify_order", "unlock_trade"])
    trade.get_acc_list.return_value = 0, table(ACCOUNT, dict(ACCOUNT, trd_env="REAL"))
    fake = SimpleNamespace(
        RET_OK=0, OpenQuoteContext=Mock(return_value=quote),
        OpenSecTradeContext=Mock(return_value=trade),
        TrdMarket=SimpleNamespace(US="US"), TrdEnv=SimpleNamespace(SIMULATE="SIMULATE"),
        UserInfoField=SimpleNamespace(QOTRIGHT=4),
        SimAccType=SimpleNamespace(STOCK_AND_OPTION="STOCK_AND_OPTION"),
        TrdAccStatus=SimpleNamespace(ACTIVE="ACTIVE"),
    )

    def inspect(symbol, port, target):
        return futu.inspect_gateway(fake, symbol, port, target)

    monkeypatch.setattr(cli, "probe", inspect)
    yield fake, quote, trade
    trade.place_order.assert_not_called()
    trade.modify_order.assert_not_called()
    trade.unlock_trade.assert_not_called()
    if fake.OpenQuoteContext.called:
        quote.close.assert_called_once()
    if fake.OpenSecTradeContext.called:
        trade.close.assert_called_once()


@pytest.mark.parametrize("market, expected, status", [
    ("CLOSED", "休市", 0), ("MORNING", "常规交易中", 0), ("N/A", "时段未知", 1)
])
def test_session(sdk, capsys, market, expected, status):
    fake, quote, trade = sdk
    quote.get_global_state.return_value[1]["market_us"] = market
    assert cli.main(ARGS + ["--port", "12345"]) == status
    fake.OpenSecTradeContext.assert_called_once_with(
        filter_trdmarket="US", host="127.0.0.1", port=12345
    )
    quote.get_user_info.assert_called_once_with(info_field=[4])
    quote.get_market_snapshot.assert_called_once_with(["US.AAPL"])
    out = capsys.readouterr().out
    assert expected in out and "实时订阅未验证" in out and "不可进入" in out
    assert "2025-06-02 16:00:00 美东" in out and "123456789" not in out


@pytest.mark.parametrize("rows,target,count", [
    ([], None, 0), ([dict(ACCOUNT, trd_env="REAL")], "123456789", 0),
    ([dict(ACCOUNT, acc_status="DISABLED")], None, 0),
    ([dict(ACCOUNT, sim_acc_type="STOCK")], None, 0),
    ([dict(ACCOUNT, trdmarket_auth=["HK"])], None, 0),
    ([ACCOUNT], "999999999", 0), ([ACCOUNT, ACCOUNT], "123456789", 2),
    ([ACCOUNT, dict(ACCOUNT, acc_id=999999999)], None, 2),
    ([ACCOUNT, dict(ACCOUNT, acc_id=999999999)], "999999999", 1),
])
def test_accounts(sdk, capsys, monkeypatch, rows, target, count):
    if target:
        monkeypatch.setenv("FUTU_SIM_ACC_ID", target)
    sdk[2].get_acc_list.return_value = 0, table(*rows)
    assert cli.main(ARGS) == int(count != 1)
    out = capsys.readouterr().out
    assert f"匹配数  {count}" in out
    assert "123456789" not in out and "999999999" not in out


@pytest.mark.parametrize("right", ["NO", "BMP", "N/A"])
def test_snapshot_alone_insufficient(sdk, right):
    sdk[1].get_user_info.return_value = 0, {"us_qot_right": right}
    assert cli.main(ARGS) == 1


def test_independent_failures(sdk, capsys):
    sdk[1].get_market_snapshot.return_value = -1, "No permission 123456789"
    sdk[2].get_acc_list.side_effect = RuntimeError("123456789")
    assert cli.main(ARGS) == 1
    out = capsys.readouterr().out
    assert "无快照权限" in out and "账户查询失败" in out and "123456789" not in out


def test_logged_out(sdk, capsys):
    fake, quote, trade = sdk
    quote.get_global_state.return_value = 0, dict(qot_logined="0", trd_logined=False)
    assert cli.main(ARGS) == 1
    assert "未登录" in capsys.readouterr().out
    quote.get_market_snapshot.assert_not_called()
    fake.OpenSecTradeContext.assert_not_called()


@pytest.mark.parametrize("args", [["paper"], ["doctor"], ARGS + ["--port", "65536"],
                                  ["doctor", "--symbol", "HK.00700"]])
def test_args(sdk, args):
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2
    sdk[0].OpenQuoteContext.assert_not_called()


def test_help(sdk):
    assert cli.main([]) == 0
    sdk[0].OpenQuoteContext.assert_not_called()


def test_unreachable(monkeypatch, capsys):
    monkeypatch.setattr(futu.socket, "create_connection", Mock(side_effect=ConnectionRefusedError))
    assert cli.main(ARGS) == 1
    assert "端口未监听" in capsys.readouterr().out


def test_timeout(monkeypatch, capsys):
    from contextlib import nullcontext

    monkeypatch.setattr(futu.socket, "create_connection", Mock(return_value=nullcontext()))
    monkeypatch.setattr(futu.subprocess, "run", Mock(side_effect=futu.subprocess.TimeoutExpired([], 20)))
    assert cli.main(ARGS) == 1
    assert "超时" in capsys.readouterr().out


def test_dotenv_account(sdk, tmp_path, capsys):
    (tmp_path / ".env").write_text('FUTU_SIM_ACC_ID="123456789" # local\nOTHER=ignored')
    sdk[2].get_acc_list.return_value = 0, table(ACCOUNT, dict(ACCOUNT, acc_id=999999999))
    assert cli.main(ARGS) == 0
    out = capsys.readouterr().out
    assert "（指定 ID）" in out and "123456789" not in out
    assert "FUTU_SIM_ACC_ID" not in os.environ


def test_env_overrides_file(sdk, tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("FUTU_SIM_ACC_ID=999999999")
    monkeypatch.setenv("FUTU_SIM_ACC_ID", "123456789")
    assert cli.main(ARGS) == 0


@pytest.mark.parametrize("value", ["invalid", "123\nFUTU_SIM_ACC_ID=456", ""])
def test_invalid_dotenv_stops_before_gateway(sdk, tmp_path, value):
    (tmp_path / ".env").write_text("FUTU_SIM_ACC_ID=" + value)
    with pytest.raises(SystemExit) as exc:
        cli.main(ARGS)
    assert exc.value.code == 2
    sdk[0].OpenQuoteContext.assert_not_called()
