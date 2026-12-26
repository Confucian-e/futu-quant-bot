# 在线观察与模拟交易

[项目首页](../README.md) · [系统架构](architecture.md) · [研究案例](research/aapl.md)

先完成[只读诊断](getting-started.md)，再检查订阅。实际模拟成交、撤单及重启对账仍待完整验收。线上固定使用 5 分钟 SMA 5/20，离线研究中的策略、仓位与周期不会自动生效。

## 在线观察

在项目根目录的本地 `.env` 中写入一行 `FUTU_SIM_ACC_ID=你的模拟账户数字ID`，将等号右边替换为美股股票模拟账户的 OpenAPI acc_id。使用 `chmod 600 .env` 限制读取权限。不要写入登录密码、交易密码或令牌，也不要提交此文件。

从项目根目录运行。doctor、observe、paper 优先使用终端环境变量，未设置时只读取当前目录 `.env` 中的账户 ID。文件无法开启下单。用 `--once` 验证账户、持仓、资金和订阅，省略它则持续观察，按 Ctrl-C 退出。

```zsh
uv run python -m futu_quant_bot observe --symbol US.AAPL --once
uv run python -m futu_quant_bot observe --symbol US.AAPL
# 如需同时观察盘前和盘后，改用下面这条命令
uv run python -m futu_quant_bot observe --symbol US.AAPL --session ETH
```

观察器只查询账户。SDK 回调将窗口通知入队，消费循环用下一窗口的推送确认前一根结束，再读取前一交易日及当天已收盘的不复权历史线校验完整性并预热。每根最多决策一次，启动前、断线期间、超过 30 秒及收盘后的窗口不追单。连接变化自动重建，最多重试 3 次。日志使用本地 SQLite，可用 `report --run-id RUN_ID --details` 查看。观察不会生成虚构成交。

## 模拟交易

首次启动前在 App 中确认指定美股模拟账户的 AAPL 持仓和未完成委托均为零。保持 OpenD 登录，先运行上述只读检查。在同一个终端、同一个项目根目录，确认愿意让策略自动提交和撤销模拟委托后执行以下命令。

```bash
uv run python -m futu_quant_bot paper --symbol US.AAPL --enable-paper-orders
```

如需允许模拟单在盘前和盘后成交，在上述命令追加 `--session ETH`，仅支持富途允许扩展交易的美股股票模拟账户。

- 该命令持续运行，只有在所选美股交易时段内，出现新的 5/20 均线交叉且检查通过后才下单。首版白名单只有 US.AAPL。每单 1 股，只做多，最多持有 1 股，最多 1 笔挂单，每个美东交易日最多 10 笔意图。提交结果未知也计入当日额度。可用现金、可卖量、交易状态、报价时效、价格步长和本地账本都要通过检查。
- 委托为模拟环境的 DAY 限价单，使用信号收盘价，报价步长必须为 0.01 美元，买入向下、卖出向上取整。到下一窗口结束仍未完成时请求撤余单。Ctrl-C 会停止新单并尝试撤销和确认本程序的未结订单，不自动卖出已有持仓。
- 进程锁和订单账本保存在项目的 `data/` 中。不要跨副本运行同一账户，不要删除账本规避风控。程序在提交前持久化唯一意图，推送仅触发指定模拟账户的重新查询，按累计成交量和均价更新。重启时核对当前委托、历史订单和持仓，不自动重发状态不明的订单。发现外部订单、持仓差异、撤单未确认或账本冲突时，先在富途 App 核对，不要反复启动。
- 终端会显示 run_id。用 `uv run python -m futu_quant_bot report --run-id RUN_ID --details` 对照 App 中的订单尾号、成交、撤单及持仓。报告基于已确认成交，估值取最后一次决策的收盘价，费用未知。采样回撤用可用现金和该标的市值计算，会受到冻结资金影响。
- 已通过假网关测试。首次接入实际模拟账户时，需要在所选交易时段验证推送与成交结果。运行 `unset FUTU_SIM_ACC_ID` 仅取消终端覆盖，下次会恢复使用本地文件。

SDK 参考 [订阅](https://openapi.futunn.com/futu-api-doc/quote/sub.html)、[模拟交易](https://openapi.futunn.com/futu-api-doc/qa/trade.html)、[下单](https://openapi.futunn.com/futu-api-doc/trade/place-order.html)、[改单撤单](https://openapi.futunn.com/futu-api-doc/trade/modify-order.html)、[订单查询](https://openapi.futunn.com/futu-api-doc/trade/get-order-list.html) 和 [历史订单](https://openapi.futunn.com/futu-api-doc/trade/get-history-order-list.html)。

### 模拟账户资金字段

本机 OpenD 10.14.7408 联调中，指定 USD 查询时模拟账户的汇总币种仍可能返回 N/A。仅在冻结金额为零时使用明确标为美元的 `us_cash`，若有 `usd_net_cash_power` 则取两者较小值。汇总币种未知且有冻结资金、缺少美元现金等情况会暂停。字段定义见[富途账户资金文档](https://openapi.futunn.com/futu-api-doc/trade/get-funds.html)。

## 开市验收清单

只在用户明确选择模拟交易后开展写入验收。交易信号由行情触发，不为通过验收而放宽风控。

| 检查点 | 应保留的证据 |
|---|---|
| 观察期间 | 决策时间、目标持仓和原因。确认没有新增委托 |
| 首个买卖信号 | 相同已收盘行情与持仓下重算 SMA，核对方向、限价与拒绝原因 |
| 成交 | App 与报告中的订单尾号、累计成交量、均价及持仓一致 |
| 超时撤单 | 下一窗口结束后核对最终状态，区分撤单请求与已撤销 |
| 重启 | 原订单可识别，持仓和当日次数延续，同一信号不重复提交 |
| 停止 | 停止新增委托，列出未解决订单，保留已有仓位 |

如果整场只有 hold，记录观察范围，成交和撤单继续标为待验证。若行情摘要无法重建，先保留原始本地账本和报告，再调查行情修订、缓存覆盖与数值序列化。不要将完整账户、订单号或原始推送上传到仓库。
