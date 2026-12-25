# 从安装到第一次回放

[项目首页](../README.md) · [系统架构](architecture.md) · [研究案例](research/aapl.md)

只想看结果可以直接打开[离线交互报告](research/aapl.html)。从零下载行情需要另行安装 OpenD，仓库不附带网关、登录信息或行情库。所有终端命令从仓库根目录运行。

## 首次运行

在 macOS 项目根目录使用 uv。仓库固定 CPython 3.12 系列，本机已用 3.12.14 导入锁定的 futu-api 10.14.7408。

```bash
uv sync --locked
uv run python -m pytest -q
uv run python -m futu_quant_bot
```

测试使用假网关，无需 OpenD。最后一条命令显示帮助。

自行启动并登录本机 OpenD。项目中的可执行文件为
`Futu_OpenD_10.14.7408_Mac/FutuOpenD.app/Contents/MacOS/FutuOpenD`。
登录信息只交给 OpenD。确认 API 端口监听后执行以下命令，休市时也可以检查。

```bash
uv run python -m futu_quant_bot doctor --symbol US.AAPL
```

只连接 `127.0.0.1`，默认端口为 11111。自定义端口可在命令末尾加 `--port 12345`。SDK 初始化时需要能写入用户主目录下的富途日志目录。doctor 的 SDK 子进程最多等待 20 秒，超时请核对端口、网关响应与登录状态。

## 读懂结果

- 退出码 0 表示只读检查通过。常规时段休市可以通过，快照时间为美东当前价更新时间，可能停留在上个交易日。检查不判断实时推送是否及时。
- 退出码 1 表示连接、登录、权限、时段识别、快照或账户检查未通过。端口未监听时先检查 OpenD 是否已启动。未知表示无法确认，不能据此判断账户缺失。
- 退出码 2 表示参数或本地账户 ID 格式错误。运行 `uv run python -m futu_quant_bot doctor --help` 查看参数。
- 美股权限只读取 SDK 的 `UserInfoField.QOTRIGHT`。NO 表示无权限，BMP 不支持订阅。快照和权限等级均不能证明实时订阅成功。`doctor` 不发起订阅，所以不会单独批准进入 paper。
- 只统计拥有 US 市场权限、状态为 ACTIVE 的 SIMULATE / STOCK_AND_OPTION 账户。不设置 `FUTU_SIM_ACC_ID` 时统计全部候选，不自动选择。若有多个候选，在本机 shell 中设置该变量为目标模拟账户的数字 ID 后重试。可以用 `unset FUTU_SIM_ACC_ID` 恢复统计全部候选。程序不输出账户 ID，也不读取 .env 文件。

## SDK 核对记录

锁定版 SDK 的全局状态说明把登录标志写成字符串，底层协议实际为布尔值，检查兼容两种形式。SDK 将 `get_user_info` 标为内部保留接口，已用本地固定协议响应核对权限字段解析。若该接口不可用，权限显示未知，仍单独检查快照和账户。

参考富途官方[环境搭建](https://openapi.futunn.com/futu-api-doc/quick/env.html)、[示例](https://openapi.futunn.com/futu-api-doc/quick/demo.html)、[行情权限](https://openapi.futunn.com/futu-api-doc/intro/authority.html)、[快照](https://openapi.futunn.com/futu-api-doc/quote/get-market-snapshot.html)和[账户列表](https://openapi.futunn.com/futu-api-doc/trade/get-acc-list.html)。

## 选择交易时段

`fetch`、`replay`、`observe` 和 `paper` 都接受 `--session RTH` 或 `--session ETH`。默认保留 RTH。下表使用美东时间，按交易所日历处理夏令时、休市日与提前收市。

| 模式 | 普通交易日 | 半日市 | 五分钟线数量（普通 / 半日） |
| --- | --- | --- | --- |
| RTH 盘中 | 09:30–16:00 | 09:30–13:00 | 78 / 42 |
| ETH 盘前、盘中、盘后 | 04:00–20:00 | 04:00–17:00 | 192 / 156 |

ETH 不含夜盘。均线在所选时段内连续计算，盘前转盘中、盘中转盘后不重置。两种模式的行情缓存独立，下载与回放要选择相同模式。模拟仓位、进程锁、订单去重和每日 10 笔上限由同一账户共享，切换模式不会清空它们。盘前盘后使用最近逐笔成交时间校验时效，超过 30 秒、行情缺口或市场状态不符时禁止新单。盘前盘后成交稀疏时，触价成交模型可能高估成交机会。

```bash
uv run python -m futu_quant_bot fetch --symbol US.AAPL --session ETH --start 2025-07-03 --end 2025-07-03
uv run python -m futu_quant_bot replay --symbol US.AAPL --session ETH --start 2025-07-03 --end 2025-07-03
```

参考富途[交易时间](https://www.futuhk.com/cn/hant/support/topic2_135)、[逐笔成交](https://openapi.futunn.com/futu-api-doc/quote/get-ticker.html)与[模拟交易时段限制](https://openapi.futunn.com/futu-api-doc/qa/trade.html)。

## 下载和离线回放

在项目根目录执行。只有第一条需要登录 OpenD，可能占用历史行情标的额度。后两条可在同步依赖后离线运行。将 RUN_ID 替换为回放输出的标识。

```bash
uv run python -m futu_quant_bot fetch --symbol US.AAPL --start 2025-06-02 --end 2025-06-06
uv run python -m futu_quant_bot replay --symbol US.AAPL --start 2025-06-02 --end 2025-06-06 --fee 0
uv run python -m futu_quant_bot report --run-id RUN_ID --details
```

- 日期按美东计算，含首尾，选取已结束的交易日。使用 exchange-calendars 的 XNYS 日历，包含节假日及提前收市。单标的、默认常规时段、5 分钟、不复权。已用 OpenD 10.14.7408 核对示例周 390 根，美东时间 09:35 表示 09:30–09:35 的收盘。SQLite 存储 UTC 窗口和运行记录，路径为 `data/bot.sqlite3`。
- 历史请求每页最多 1000 条，限频时等待 31 秒再试一次。缺失、冲突、超时均不覆盖原缓存。回放要求区间完整，缺口不会通过插值补齐。遇拆合股等股本变化会重置均线，若持仓跨越该事件则中止并提示分段。未计现金分红。
- 每次从 10000 美元空仓开始。前 20 根预热，5/20 均线跨日连续，每笔 1 股，日提交上限 10。假设限价步长为 0.01 美元，买入向下、卖出向上取整，指标与估值仍用原始价格。零成交量窗口不发单也不成交。日末没有下一根可撮合时记录 `no_next_window`。次根触价按限价全部成交，否则撤销。每次成交扣固定美元费用，默认 0。忽略排队、深度和部分成交，模型偏乐观。
- 报告以最后收盘价估值，最大回撤按每根收盘权益相对历史峰值计算。相同数据摘要和配置可对比运行结果，运行 ID 每次独立。移除 `--details` 可只看汇总。

富途接口参考 [历史 K 线](https://openapi.futunn.com/futu-api-doc/quote/request-history-kline.html) 和 [复权因子](https://openapi.futunn.com/futu-api-doc/quote/get-rehab.html)。

## 第一次回放后看什么

1. 对照窗口数与缺口。若回放失败，用相同的日期、标的和时段执行 `coverage`，按输出补齐缺失交易日。
2. 用 `report --details` 找到第一条 BUY，对照信号时间、最终状态和状态时间。触价模型至少要等下一根线才有机会成交。
3. 用下面的命令生成图表。第一条只看某一次回放，第二条用于比较最近的离线记录。

```bash
uv run python -m futu_quant_bot report --run-id RUN_ID --chart
uv run python -m futu_quant_bot dashboard --limit 20
```

接下来可阅读[离线研究手册](backtesting.md)或进入[在线观察](paper-trading.md)。生成的本地 HTML、数据库及账户信息请保留在仓库之外或已忽略的目录中。
