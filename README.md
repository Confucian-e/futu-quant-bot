# futu-quant-bot

支持只读诊断、历史行情下载、离线回放、在线观察和富途模拟交易。只有 `paper --enable-paper-orders` 可以提交或撤销模拟订单。没有实盘模式或交易解锁入口。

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

## M2 在线观察

在项目根目录打开 zsh 终端，输入与你的美股股票模拟账户对应的 OpenAPI `acc_id`，不要输入牛牛号、登录密码或交易密码。下面的 read 命令会隐藏输入，按回车结束。请勿将账户 ID 写入仓库。用 `--once` 验证账户、持仓、资金和订阅，省略它则持续观察，按 Ctrl-C 退出。

```zsh
read -rs "FUTU_SIM_ACC_ID?美股模拟账户 acc_id: "
echo
export FUTU_SIM_ACC_ID
uv run python -m futu_quant_bot observe --symbol US.AAPL --once
uv run python -m futu_quant_bot observe --symbol US.AAPL
# 如需同时观察盘前和盘后，改用下面这条命令
uv run python -m futu_quant_bot observe --symbol US.AAPL --session ETH
```

观察器只查询账户。SDK 回调将窗口通知入队，消费循环用下一窗口的推送确认前一根结束，再读取前一交易日及当天已收盘的不复权历史线校验完整性并预热。每根最多决策一次，启动前、断线期间、超过 30 秒及收盘后的窗口不追单。连接变化自动重建，最多重试 3 次。日志使用本地 SQLite，可用 `report --run-id RUN_ID --details` 查看。观察不会生成虚构成交。

## M3 模拟交易

首次启动前在 App 中确认指定美股模拟账户的 AAPL 持仓和未完成委托均为零。保持 OpenD 登录，先运行上述只读检查。在同一个终端、同一个项目根目录，确认愿意让策略自动提交和撤销模拟委托后执行以下命令。

```bash
uv run python -m futu_quant_bot paper --symbol US.AAPL --enable-paper-orders
```

如需允许模拟单在盘前和盘后成交，在上述命令追加 `--session ETH`，仅支持富途允许扩展交易的美股股票模拟账户。

- 该命令持续运行，只有在所选美股交易时段内，出现新的 5/20 均线交叉且检查通过后才下单。首版白名单只有 US.AAPL。每单 1 股，只做多，最多持有 1 股，最多 1 笔挂单，每个美东交易日最多 10 笔意图。提交结果未知也计入当日额度。可用现金、可卖量、交易状态、报价时效、价格步长和本地账本都要通过检查。
- 委托为模拟环境的 DAY 限价单，使用信号收盘价，报价步长必须为 0.01 美元，买入向下、卖出向上取整。到下一窗口结束仍未完成时请求撤余单。Ctrl-C 会停止新单并尝试撤销和确认本程序的未结订单，不自动卖出已有持仓。
- 进程锁和订单账本保存在项目的 `data/` 中。不要跨副本运行同一账户，不要删除账本规避风控。程序在提交前持久化唯一意图，推送仅触发指定模拟账户的重新查询，按累计成交量和均价更新。重启时核对当前委托、历史订单和持仓，不自动重发状态不明的订单。发现外部订单、持仓差异、撤单未确认或账本冲突时，先在富途 App 核对，不要反复启动。
- 终端会显示 run_id。用 `uv run python -m futu_quant_bot report --run-id RUN_ID --details` 对照 App 中的订单尾号、成交、撤单及持仓。报告基于已确认成交，估值取最后一次决策的收盘价，费用未知。采样回撤用可用现金和该标的市值计算，会受到冻结资金影响。
- 已通过假网关测试。首次接入实际模拟账户时，需要在所选交易时段验证推送与成交结果。账户 ID 只在本机设置，完成后可运行 `unset FUTU_SIM_ACC_ID`。

SDK 参考 [订阅](https://openapi.futunn.com/futu-api-doc/quote/sub.html)、[模拟交易](https://openapi.futunn.com/futu-api-doc/qa/trade.html)、[下单](https://openapi.futunn.com/futu-api-doc/trade/place-order.html)、[改单撤单](https://openapi.futunn.com/futu-api-doc/trade/modify-order.html)、[订单查询](https://openapi.futunn.com/futu-api-doc/trade/get-order-list.html) 和 [历史订单](https://openapi.futunn.com/futu-api-doc/trade/get-history-order-list.html)。

### 模拟账户资金字段

本机 OpenD 10.14.7408 联调中，指定 USD 查询时模拟账户的汇总币种仍可能返回 N/A。仅在冻结金额为零时使用明确标为美元的 `us_cash`，若有 `usd_net_cash_power` 则取两者较小值。汇总币种未知且有冻结资金、缺少美元现金等情况会暂停。字段定义见[富途账户资金文档](https://openapi.futunn.com/futu-api-doc/trade/get-funds.html)。

## M4 / M5 离线策略研究

先按上文下载完整行情。以下示例复用同一段本地 RTH 缓存，无需启动 OpenD。每个组合单独保存运行 ID，重复执行会产生新记录。研究参数只供 replay 使用，observe 和 paper 仍使用 SMA 5/20 和一股限制。

```bash
# 同样的仓位和成本，对比六种默认策略
uv run python -m futu_quant_bot replay --symbol US.AAPL --start 2025-06-02 --end 2025-06-06 --compare --shares 10 --fee 0.50 --slippage-bps 2

# 自定义单组参数或扫描多组快慢周期
uv run python -m futu_quant_bot replay --symbol US.AAPL --start 2025-06-02 --end 2025-06-06 --strategy sma --fast 10 --slow 30
uv run python -m futu_quant_bot replay --symbol US.AAPL --start 2025-06-02 --end 2025-06-06 --strategy ema --grid 5:20,10:30,12:26

# 替换 RUN_ID，查看交易明细或将逐根权益曲线导出为 CSV
uv run python -m futu_quant_bot report --run-id RUN_ID --details
uv run python -m futu_quant_bot report --run-id RUN_ID --curve > data/equity.csv
```

| --strategy | 默认参数 | 目标仓位变化 |
| --- | --- | --- |
| sma（默认） | --fast 5 --slow 20 | 快均线上穿慢均线买入，下穿卖出 |
| ema | --fast 5 --slow 20 | 指数均线上穿买入，下穿卖出 |
| macd | --fast 12 --slow 26 --signal 9 | 快慢 EMA 之差上穿信号 EMA 买入，下穿卖出 |
| rsi | --period 14 --lower 30 --upper 70 | Wilder RSI 上穿下限买入，下穿上限卖出，涨跌均为零取 50 |
| bollinger | --period 20 --width 2 | 收盘价上穿下轨买入，下穿上轨卖出，轨道使用总体标准差 |
| hold | 无 | 空仓时尝试买入，未成交则在后续窗口重试，持有至期末 |

指标参数取正整数，快线周期小于慢线周期。EMA 与 Wilder 平滑均用首个完整窗口均值初始化。连续两次指标有效后才能判断交叉。--grid 支持 sma、ema、macd 的最多 32 组不同周期。--compare 使用各策略默认参数。结果按输入顺序列出，样本内比较不能证明未来表现，另留未参与选参的时间段验证。

### 读懂离线指标

- 初始资金 10,000 USD，固定 1 至 10,000 股，默认 1 股。每次成交扣一次固定费用，再按成交额乘以滑点基点数除以 10,000 扣除额外成本。两项默认均为零。滑点不改变限价和触价条件。买入资金须覆盖全部成本。期末按最后收盘价估值，不强制平仓。
- 总收益率为净盈亏除以初始资金。理论基准按首根收盘价买入相同股数，扣一次买入成本，期末同价估值。hold 策略仍需次根触价，收益可能与基准不同。首根资金不足或区间内跨公司行动时基准不可用。超额为账户与基准收益率之差。平均资金利用率为逐根持仓市值占权益比例的平均值。
- 最大回撤按每根收盘权益与历史峰值计算。每个美东交易日取所选时段最后一根权益，首日相对初始资金。至少 20 个交易日且每日权益为正才按 252 日复合年化。夏普使用日收益样本标准差，索提诺使用负收益平方在全部交易日的均值开方，两者以零为基准并乘以 √252。卡玛为年化收益率除以最大回撤。
- 胜率、盈亏比和利润因子只统计已平仓且扣除双边成本的交易。持平交易计入胜率分母。盈亏比比较平均盈利与平均亏损绝对值，利润因子比较盈利总额与亏损总额绝对值。无法计算的值显示 N/A。旧运行保留原报告，可直接导出已有权益曲线。

### 交互图表

运行 `uv run python -m futu_quant_bot report --run-id RUN_ID --chart`，用浏览器打开输出的本地 HTML 路径。图表保存在 data/reports，包含逐根持仓和权益，请按私有数据保管。无需网络或外部脚本。移动指针或聚焦图表后按左右方向键查看同一时刻的权益和回撤。虚线代表初始资金。

### 长期历史数据与样本外验证

```bash
uv run python -m futu_quant_bot coverage --symbol US.AAPL --start 2025-01-01 --end 2025-12-31
uv run python -m futu_quant_bot replay --symbol US.AAPL --start 2025-01-01 --end 2025-12-31 --strategy ema --grid 5:20,10:30,12:26 --split 2025-10-01 --shares 10 --fee 0.5 --slippage-bps 2
uv run python -m futu_quant_bot report --run-id RUN_ID --monthly
```

1. coverage 只读本地缓存，按所选时段（默认 RTH）检查已收市的完整交易日。有缺口时退出码为 1，按月列出需要补齐的连续交易日和对应 fetch 命令。执行 fetch 会重新下载所列日期的完整行情，可能使用历史行情额度。补齐后重新检查。
2. --split 按美东日期拆分。示例用前三季度选择参数，只在第四季度验证所选组合。也可用 --compare 替代 --strategy 和 --grid。训练净盈亏最高者入选，同分取输入顺序首项，零成交也参与排名。两段都从空仓和初始资金开始，指标重新预热。两段各自遵守公司行动限制。
3. 保存一次样本外运行，包含训练数据摘要、候选成绩和验证段的逐根记录。后续报告、月报及图表均以验证段为准。反复根据同一验证段调整参数会引入选择偏差。
4. --monthly 也可用于普通回放。月份按美东时间划分，期初取上月最后一根权益，首月取初始资金。月内回撤从本月期初重新计算，包含隔夜变动。首尾月份可能只有部分交易日。

### 滚动验证与风险分析

```bash
uv run python -m futu_quant_bot replay --symbol US.AAPL --start 2025-01-01 --end 2025-12-31 --compare --walk-forward 120 30 --allocation 25 --fee 0.50 --slippage-bps 2
uv run python -m futu_quant_bot report --run-id RUN_ID --monte-carlo 1000 --seed 42
```

- 每轮用前 120 个交易日的净盈亏选策略，用之后 30 个交易日独立验证，向前移动 30 天。尾部不足完整验证期时打印跳过天数。每轮独立保存、空仓重启，不能直接拼成连续账户收益。--walk-forward 与 --split 互斥。
- --allocation 与 --shares 互斥。按入场时现金的 1–100% 分配含费用和滑点的预算，向下取整，最多 10,000 股。数量在提交时锁定，持有期间不调仓，卖出全部持股。理论基准按首根价格用同一预算规则独立计算。
- --monte-carlo 从至少 20 个交易日的日末权益计算日收益，有放回独立抽样 100–10,000 条等长路径，默认种子 42。分位数按最近秩计算。回撤只看日末，结果忽略时间相关性和未观测极端行情，不能作为未来损失上限。

### 多标的独立回测与本地看板

```bash
uv run python -m futu_quant_bot replay --symbol US.AAPL,US.MSFT --start 2025-06-02 --end 2025-06-06 --compare --allocation 25
uv run python -m futu_quant_bot dashboard --limit 100
```

仅 replay 支持逗号分隔的标的列表，最多 20 个。先分别 fetch 所有标的。运行前检查全部行情，每个标的独立分配初始资金与风控额度，不合并为组合收益。大量标的或长时间段建议分批运行。

dashboard 生成可在浏览器打开的本地 HTML 快照，支持搜索和列排序，最多列出最近 1000 条离线记录。文件位于 data/reports，包含回测结果和运行 ID。只读取离线回放，不包含账户信息和在线记录。

### M6 离线成交与费用

`replay --fill touch` 延用次根触价按限价成交。`through` 要求买单最低价低于限价至少一美分，卖单最高价高于限价至少一美分，仍按限价成交。`open` 模拟次根开盘市价成交，参考价仅用于信号时的预算检查，跳空后现金不足则取消，数量不重算。零量不成交。限价模型可设 `--participation 5`，整笔超过撮合窗口成交量的 5% 就取消，不部分成交。开盘模式禁用事后整根成交量比例。

每次成交收取 `--fee` 其他固定费、`--platform-fee` 平台费以及每股佣金 `--commission` 乘股数与 `--min-commission` 中较大者（美元），另扣单边滑点。默认各项为零，训练、验证和基准使用相同收费规则。`report --details` 展示新运行的实际模拟成交价、数量、费用及滑点。仅用于离线研究，不改变在线订单。

`report --yearly` 与 `--monthly` 分别按美东年、月统计，首尾可为部分周期。平均持仓从买入成交至卖出成交按交易窗口差计，最长回撤持续期为连续低于权益峰值的窗口数，均以 5 分钟为单位。单笔期望与最长连亏仅统计闭合净盈亏，持平中断连亏。盈亏平衡总成本为固定成交路径的扣费前盈亏（含浮盈）除以成交次数，毛亏损或无成交显示 N/A。事后同平均市值基准用持仓市值之和除以收盘价之和得到理论恒定股数，允许小数，首根收盘买入并扣一次费用。它仅用于解释平均美元敞口，不参与决策或选参，不代表同等风险。

### M7 多周期回放

`uv run python -m futu_quant_bot replay --symbol US.AAPL --start 2023-01-01 --end 2026-12-24 --interval 30m --compare --shares 10 --fee 0.50 --slippage-bps 2`

- `--interval 5m|15m|30m|60m|1d` 决定信号周期，默认 5m。按所选交易时段的开盘时间对齐，最后不足一小时的部分在收市时独立成根。按美东日历检查完整性，处理夏令时与半日市。日线使用所选时段的全部窗口。
- 仅聚合完成后更新指标。成交、权益和回撤仍用原始 5 分钟线。日内信号只允许当日下一根撮合。日线在收盘后保留信号，下一交易日开盘新建 DAY 单，仅首根可成交，遇公司行动丢弃信号。样本末尾不向区间外交易。HOLD 无周期指标，统一从首根 5 分钟线开始尝试，作为对照。
- 各周期使用相同指标根数，覆盖的实际时间长度不同。训练和验证独立聚合与预热。看板中信号周期与原始行情周期分列，旧记录默认 5m。

### 复现 AAPL 90 组研究

在项目根目录运行 `uv run python examples/interval_report.py`。需要 2023-01-01 至 2026-12-24 完整 RTH 本地缓存。运行期间请避免其他进程新增回放记录。脚本会新建 90 条运行记录及逐根权益，预留约 3 GB 空间。六个默认策略 × 五个信号周期 × 三档固定费及单边滑点（0/0、0.50/2、1/5，单位为美元/基点）。固定 10 股、次根触价、无成交量上限。脚本核对行情摘要、逐笔成本与期末权益，生成本地交互热力图及月末曲线。可用 `uv run python examples/interval_report.py --ids data/reports/目录名/ids.json` 从原库重新生成，不必重跑。报告与 ID 清单仅保存在 data 下。
