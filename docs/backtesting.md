# 离线研究手册

[项目首页](../README.md) · [系统架构](architecture.md) · [研究案例](research/aapl.md)

从一个问题开始。例如，想知道交易成本能否改变策略的盈亏方向，可以固定数据、股数和周期，只改变费用与滑点。保存两次运行的 run_id，对比成交次数、净盈亏和最大回撤。

## 策略与参数

先按[入门指南](getting-started.md)下载完整行情。以下示例复用同一段本地 RTH 缓存，无需启动 OpenD。每个组合单独保存运行 ID，重复执行会产生新记录。研究参数只供 replay 使用，observe 和 paper 仍使用 SMA 5/20 和一股限制。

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

## 读懂离线指标

- 初始资金 10,000 USD，固定 1 至 10,000 股，默认 1 股。每次成交扣一次固定费用，再按成交额乘以滑点基点数除以 10,000 扣除额外成本。两项默认均为零。滑点不改变限价和触价条件。买入资金须覆盖全部成本。期末按最后收盘价估值，不强制平仓。
- 总收益率为净盈亏除以初始资金。理论基准按首根收盘价买入相同股数，扣一次买入成本，期末同价估值。hold 策略仍需次根触价，收益可能与基准不同。首根资金不足或区间内跨公司行动时基准不可用。超额为账户与基准收益率之差。平均资金利用率为逐根持仓市值占权益比例的平均值。
- 最大回撤按每根收盘权益与历史峰值计算。每个美东交易日取所选时段最后一根权益，首日相对初始资金。至少 20 个交易日且每日权益为正才按 252 日复合年化。夏普使用日收益样本标准差，索提诺使用负收益平方在全部交易日的均值开方，两者以零为基准并乘以 √252。卡玛为年化收益率除以最大回撤。
- 胜率、盈亏比和利润因子只统计已平仓且扣除双边成本的交易。持平交易计入胜率分母。盈亏比比较平均盈利与平均亏损绝对值，利润因子比较盈利总额与亏损总额绝对值。无法计算的值显示 N/A。旧运行保留原报告，可直接导出已有权益曲线。

### 交互图表

运行 `uv run python -m futu_quant_bot report --run-id RUN_ID --chart`，用浏览器打开输出的本地 HTML 路径。图表保存在 data/reports，包含逐根持仓和权益，请按私有数据保管。无需网络或外部脚本。移动指针或聚焦图表后按左右方向键查看同一时刻的权益和回撤。虚线代表初始资金。

## 长期历史数据与样本外验证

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

replay 支持逗号分隔的标的列表，最多 20 个。先分别 fetch 所有标的。运行前检查全部行情，每个标的独立分配初始资金与风控额度，不合并为组合收益。大量标的或长时间段建议分批运行。

dashboard 生成可在浏览器打开的本地 HTML 快照，支持搜索和列排序，最多列出最近 1000 条离线记录。文件位于 data/reports，包含回测结果和运行 ID。只读取离线回放，不包含账户信息和在线记录。

## 成交与费用

`replay --fill touch` 沿用次根触价按限价成交。`through` 要求买单最低价低于限价至少一美分，卖单最高价高于限价至少一美分，仍按限价成交。`open` 模拟次根开盘市价成交，参考价仅用于信号时的预算检查，跳空后现金不足则取消，数量不重算。零量不成交。限价模型可设 `--participation 5`，整笔超过撮合窗口成交量的 5% 就取消，不部分成交。开盘模式禁用事后整根成交量比例。

每次成交收取 `--fee` 其他固定费、`--platform-fee` 平台费以及每股佣金 `--commission` 乘股数与 `--min-commission` 中较大者（美元），另扣单边滑点。默认各项为零，训练、验证和基准使用相同收费规则。`report --details` 展示新运行的实际模拟成交价、数量、费用及滑点。仅用于离线研究，不改变在线订单。

`report --yearly` 与 `--monthly` 分别按美东年、月统计，首尾可为部分周期。平均持仓从买入成交至卖出成交按交易窗口差计，最长回撤持续期为连续低于权益峰值的窗口数，均以 5 分钟为单位。单笔期望与最长连亏仅统计闭合净盈亏，持平中断连亏。盈亏平衡总成本为固定成交路径的扣费前盈亏（含浮盈）除以成交次数，毛亏损或无成交显示 N/A。事后同平均市值基准用持仓市值之和除以收盘价之和得到理论恒定股数，允许小数，首根收盘买入并扣一次费用。它仅用于解释平均美元敞口，不参与决策或选参，不代表同等风险。

## 多周期回放

`uv run python -m futu_quant_bot replay --symbol US.AAPL --start 2023-01-01 --end 2026-12-24 --interval 30m --compare --shares 10 --fee 0.50 --slippage-bps 2`

- `--interval 5m|15m|30m|60m|1d` 决定信号周期，默认 5m。按所选交易时段的开盘时间对齐，最后不足一小时的部分在收市时独立成根。按美东日历检查完整性，处理夏令时与半日市。日线使用所选时段的全部窗口。
- 仅聚合完成后更新指标。成交、权益和回撤仍用原始 5 分钟线。日内信号只允许当日下一根撮合。日线在收盘后保留信号，下一交易日开盘新建 DAY 单，仅首根可成交，遇公司行动丢弃信号。样本末尾不向区间外交易。HOLD 无周期指标，统一从首根 5 分钟线开始尝试，作为对照。
- 各周期使用相同指标根数，覆盖的实际时间长度不同。训练和验证独立聚合与预热。看板中信号周期与原始行情周期分列，旧记录默认 5m。

## M10 批量实验与存储

所有选项只影响离线回放。先用 [coverage](getting-started.md) 检查相同日期与时段的缓存。以下扫描会在本地 SQLite 新增 245 条汇总记录。

```bash
uv run python -m futu_quant_bot replay --symbol US.AAPL --start 2023-01-01 --end 2026-12-24 --interval 60m --shares 10 --fee 0.50 --slippage-bps 2 --macd-grid 6,8,10,12,14,16,18 20,22,24,26,28,30,32 5,7,9,11,13 --batch aapl-macd --storage summary
uv run python -m futu_quant_bot experiments
uv run python -m futu_quant_bot experiments --batch aapl-macd --export csv
uv run python -m futu_quant_bot experiments --batch aapl-macd --export json
uv run python -m futu_quant_bot experiments --batch aapl-macd --export sqlite
```

三轴依次为 fast、slow、signal，按输入顺序做笛卡尔积，各轴不重复，每个快线都要短于每个慢线，最多 512 组。可组合 --split 或 --walk-forward。样本内逐组显示进度。三轴扫描默认 summary，其他回放默认 full。已有运行仍按 full 读取。

| --storage | 保存内容 | 支持的报告 |
|---|---|---|
| summary | 配置、行情摘要、汇总指标 | 普通报告和看板 |
| trades | 另存交叉和入场信号、订单、事件及成交 | 另支持 --details |
| full | 另存所有决策及逐根持仓与权益 | 全部离线报告 |

存储模式只减少落盘量，回放过程仍在内存中计算完整路径。写入后无法从 summary 恢复逐笔明细，需要原数据重跑。运行中断时已保存的组合仍在库中。重复识别对比同一查询范围内的行情摘要和配置，忽略批次与存储模式；参数字符串的不同写法可能被视为不同实验。不会自动跳过或删除记录。

experiments 显示整个主库大小和筛选后的离线记录数。CSV 适合表格比较，JSON 保留完整配置和汇总。指定批次后可导出 SQLite，保留该批次已有的明细，不复制原始行情、在线记录或账户账本。归档不清理原库。导出文件写入 data/reports，包含本地运行 ID，请勿直接提交。

## K 线交易复盘

```bash
uv run python -m futu_quant_bot report --run-id RUN_ID --trades-chart
```

打开本地 HTML，点击上下事件按钮跳转，滚轮缩放、拖动平移或用方向键逐根查看。价格、持仓背景、权益和回撤使用同一 5 分钟时间轴。参考 SMA、EMA、MACD、RSI 在决策窗口更新，周期见图例。HOLD 按 5 分钟更新。参考指标不参与下单。

菱形表示交叉或入场信号，即便持仓不变也可能出现。三角形表示成交，叉号表示撤销。时间指撮合窗口结束时刻。卖出成交处给出扣除双边成本的单笔盈亏。图表读取完整回放和当前行情缓存，摘要不一致时拒绝绘制。生成后不依赖网络，文件包含行情和策略明细，仅供本地使用。

[阅读 MACD 参数稳定性研究](research/macd.md)

## M11 趋势与波动归因

```bash
uv run python -m futu_quant_bot report --run-id RUN_ID --regimes
uv run python -m futu_quant_bot report --run-id RUN_ID --regime-days > data/regime-days.csv
```

仅支持 full 离线回放，命令只读本地数据库，要求完整行情与原摘要一致。第一条按六种状态和预热期输出天数、正收益天数、总盈亏及日均盈亏。没有样本的组显示 N/A。第二条输出美东日期、状态、前 20 日涨跌幅、年化波动率、当日美元盈亏与日末权益。涨跌幅和波动率使用小数，0.25 表示 25%。

状态使用前 21 个完整交易日的收盘价。前 20 日涨跌幅达到 ±5% 区分上涨、横盘、下跌，年化波动率达到 25% 标记高波。预热期指标留空。公司行动当日重置历史，样本外回放只在验证段内预热。首次分类需要第 22 个交易日。分类不改变交易信号或成交。详见[研究笔记 03](research/regimes.md)。

### 使用 SPY 或 QQQ 作为状态来源

在项目根目录运行。先分别使用 fetch 下载同一时段、同一区间的 US.SPY、US.QQQ 行情，再用 coverage 确认完整性。研究笔记 04 使用 2023-01-01 至 2026-12-24 的 RTH 缓存。已有数据无需重复下载。

```bash
uv run python -m futu_quant_bot report --run-id RUN_ID --regimes --regime-source US.SPY
uv run python -m futu_quant_bot report --run-id RUN_ID --regime-days --regime-source US.QQQ > data/qqq-days.csv
```

省略 --regime-source 时使用回放标的。仅更换标签，现金、订单和盈亏仍属于 RUN_ID。参照行情使用当前本地缓存，按 UTC 窗口逐根对齐后按美东交易日聚合，不借用其他时段。历史修订可能改变标签，复核时对比 source_digest。逐日 CSV 在原有列后追加 prior_atr14、prior_adx14、symbol、regime_source、source_digest。

ATR14 以参照标的价格为单位，使用最高价与昨收的较大值减去最低价与昨收的较小值衡量真实波幅。ADX14 用于观察方向性强弱。高点上移与低点下移只保留正且较大的一侧，相等时两侧均为零。两侧平滑值差的绝对值除以和再乘 100 得到 DX，分母为零取 0。ATR、方向移动和 DX 都以首 14 个有效观测的均值初始化，之后使用 1/14 权重递推。首日没有昨收，因此最早第 16 天能看到前日 ATR，第 29 天能看到前日 ADX。预热留空，参照标的公司行动会重新预热。这两项指标只作观察，不改变六类状态或订单。

计算参考 [TA-Lib ATR](https://github.com/TA-Lib/ta-lib/blob/main/src/ta_func/ta_ATR.c) 和 [TA-Lib ADX](https://github.com/TA-Lib/ta-lib/blob/main/src/ta_func/ta_ADX.c)。初始窗口以本项目上述约定为准。

[研究笔记 04 · ETF 状态归因与暂停买入实验](research/market.md)

## M12 共享资金组合

`replay` 对各标的分配独立账户。`portfolio` 在每个方案内共用现金，同时输出等权、逆波动率、SPY 买入持有三个方案。只读本地 SQLite，不启动 OpenD，不写入模拟交易账本。

```bash
uv run python -m futu_quant_bot portfolio --symbol US.AAPL,US.QQQ,US.SPY --start 2023-01-01 --end 2026-12-24
uv run python -m futu_quant_bot portfolio --symbol US.AAPL,US.QQQ,US.SPY --start 2023-01-01 --end 2026-12-24 --rebalance quarterly --max-weight 40
```

| 参数 | 默认 | 说明 |
|---|---|---|
| --symbol | 必填 | 2–20 个不同美股代码。即使不配置 SPY，也要为基准准备 SPY 缓存 |
| --initial | 10000 | 每种方案的初始美元现金 |
| --rebalance | monthly | monthly 按月，quarterly 按自然季度 |
| --lookback | 20 | 2–252 个日收益，初始建仓需额外两个交易日 |
| --max-weight | 100 | 单标的目标上限，单位为百分比。上限乘标的数量至少为 100 |
| --fee、--slippage-bps | 0.50、2 | 每笔实际成交固定美元费及单边滑点基点 |

- 使用 RTH 数据。缺失 5 分钟窗口、区间含股本变化标记或调仓时遇到零波动率时拒绝生成结果。先用 coverage 检查每个标的。
- 预热后首次建仓，之后每个新周期首个交易日开盘调仓。按前收盘权益计算目标金额，超过上限的标的先锁定权重，其余按原比例重新分配。目标股数向下取整，权重上限不保证盘中市值占比始终低于上限。
- 首个 5 分钟窗口零量则跳过。卖出先于买入，每侧按代码排序。开盘跳空导致资金不足时缩小买量或跳过，绝不增加原计划股数。SPY 对照不受组合上限约束，仅首次建仓。所有方案期末保留持仓。
- 命令输出独立的本地 HTML 路径，滑块可查看每日现金、股数和权益。同目录 portfolio.json 含配置、摘要、每日快照、调仓目标和逐笔现金变化。requested 和 filled 为带方向股数，负数代表卖出。相关矩阵为投资期收盘收益的事后统计，恒定序列显示缺失。年化波动率使用账户日收益样本标准差乘 √252，少于 20 天不展示。
- 本地明细含成交价格，请勿提交到公开仓库。[研究笔记 05](research/portfolio.md)仅展示汇总和收益曲线。

### 按 SPY 状态调整组合总仓位

```bash
uv run python -m futu_quant_bot portfolio --symbol US.AAPL,US.QQQ,US.SPY --start 2023-01-01 --end 2026-12-24 --dynamic-risk
```

开启后同时输出原三组和动态等权、动态逆波动率。五组都使用 max(20, lookback) + 1 个收盘价预热。SPY 始终使用前 20 个日收益。高波优先降至 20%，低波时上涨、横盘、下跌对应 100%、70%、40%。月初或季初重新计算基础权重，先应用单标的上限，再乘总目标仓位。期间仅在档位变化时按原基础权重重新分配，若与定期调仓重合只执行一次。跳过或缩量的订单不在次日自动补单。

HTML 滑块可对照前一日信号和各组日末实际仓位。portfolio.json 的 risk.daily 保留 SPY 分类、涨跌幅、年化波动和目标仓位。动态方案 plans 中 scheduled 表示建仓或定期调仓，risk 表示额外调仓。固定 70% 对照及分段回放见[研究笔记 06](research/risk.md)。

### 仓位确认与机会成本

```bash
uv run python -m futu_quant_bot portfolio --symbol US.AAPL,US.QQQ,US.SPY --start 2023-01-01 --end 2026-12-24 --dynamic-risk --confirm-days 3 --sideways-weight 90
uv run python -m examples.portfolio_confirmation
```

两个参数仅用于动态组合。--confirm-days 接受 1–20 个交易日，默认 1。--sideways-weight 接受 41–99 的整数百分比，默认 70。首次按信号直接建仓。进入高波立即以 20% 为目标。其余仓位切换，包括退出高波，要求同一信号连续出现指定天数。等待期间遇到定期调仓，仍按生效仓位更新基础配比。risk.daily 中 signal 为原始目标，streak 为同档连续天数，exposure 为生效目标。信号只用前收盘及更早数据。

各组 ratios 和 HTML 显示风险调整后收益。以 252 日年化，无风险利率和最低目标收益均为零。Sharpe 为日均收益乘 √252 除以日收益样本标准差。Sortino 将分母换成负收益的均方根，非负日按零计入全部天数。Calmar 为复合年化收益除以最大日末回撤。少于 20 个投资日或分母为零时对应比率留空。参见[研究笔记 07](research/confirmation.md)。

## M13 组合 Walk-forward

```bash
uv run python -m futu_quant_bot portfolio --symbol US.AAPL,US.QQQ,US.SPY --start 2023-01-01 --end 2026-12-24 --walk-forward 252 63
```

- 两个数字为训练和验证的交易日数，最低分别为 20 和 1。组合命令使用固定候选集，不能同时传 --dynamic-risk、--confirm-days 或 --sideways-weight。单标的 replay --walk-forward 保留原有的净盈亏选参、分段空仓验证逻辑。
- 每段训练额外使用 max(lookback, 20) + 1 个交易日预热。四个等权候选各自从相同现金开始，使用同样的调仓频率、费用、滑点。训练结束以日末持仓市值计价。按四位小数 Sharpe 最大值选择，同分按 1d_70、1d_90、3d_70、3d_90 顺序，缺失不参与，全部缺失回退 1d_70。3d_90 表示 3 日确认、横盘目标仓位 90%。
- 选定的规则在整个下一段锁定，仓位仍按每日 SPY 信号变化。所有候选从首次验证开始独立跟踪确认状态，每日只读取前收盘及更早信息。切换规则时采用新规则当时的生效目标，目标变化或到达定期调仓日才交易。跨段保留实际持仓、现金和权益峰值。每段收益基于上段期末权益，首段从初始现金起算。
- 窗口每次推进一个验证期。已结束的验证数据可以进入后续训练。末尾不完整窗口跳过。四个方案严格使用相同验证日期，相关矩阵仅覆盖这些日期。
- 本地 index.html 展示训练评分和验证收益。portfolio.json 含逐日信号、委托和权益。walk.json 和 walk.svg 仅含汇总与组合曲线，见[研究笔记 08](research/walk.md)。

## M13 参数敏感性与稳定性热力图

```bash
uv run python -m futu_quant_bot portfolio --symbol US.AAPL,US.QQQ,US.SPY --start 2023-01-01 --end 2026-12-24 --sensitivity
```

使用已有 RTH 缓存。可调整初始资金、成本、基础调仓频率和权重上限。此命令自行设置参数网格，不能同时传 --walk-forward、--dynamic-risk、--confirm-days 或 --sideways-weight。

- 预热为 max(20, lookback) + 1 日。预留最长 378 日训练后，从末日向前取尽可能多的完整 126 日区块，保证所有窗口起止日一致。默认至少需要 525 个完整交易日。短训练期只取各轮验证前最近的对应天数。
- 动态等权的确认天数按 1、2、3、4、5 排列，每行横盘仓位按 50%、60%、70%、80%、90% 排列。固定规则各自连续回放。滚动组每轮分别在 25 组中按训练 Sharpe 选参，同分按上述顺序，全部缺失回退到 1 日 / 70%。另按 63 日验证长度重跑原四候选，保持第一阶段同分规则。
- 训练窗口为 126、252、378 日，验证期为 21、63、126 日。验证账户跨轮保留现金、持仓及权益峰值。分段收益以每 126 日末权益相对上段末权益计算，第一段从初始资金开始。分段收益连乘还原累计收益。
- 输出目录包含本地 index.html、fixed.svg、rolling.svg 和 sensitivity.json。JSON 的 fixed 和 rolling 记录每格指标，blocks 按 block_ends 排列，folds 包含每轮训练评分和选择。original_at_63 保存四候选对照。
- 上下左右相邻格分别只改变一个参数。gap 为本格与可用邻格 Sharpe 差的绝对值均值，不含对角线。每格可用邻居数记作 neighbors。本格无 Sharpe 或无可用邻居时留空。详见[研究笔记 09](research/sensitivity.md)。

## M13 压力测试与 Monte Carlo

```bash
uv run python -m futu_quant_bot portfolio --symbol US.AAPL,US.QQQ,US.SPY --start 2023-01-01 --end 2026-12-24 --stress --paths 10000 --block-days 21 --seed 42
```

- 路径数 20–50000，默认 10000。区块长度 1–504 个交易日，默认 21。种子默认 42。压力模式独立运行，不能与手动风险参数、--dynamic-risk、--walk-forward 或 --sensitivity 合用。
- 需要 max(20, lookback) + 1 日预热、252 日初始训练和最近 504 日验证，默认至少 777 日。固定组使用 1 日确认与横盘 70%。滚动组按原四候选、252 日训练和 63 日验证选参，训练采用基准成本及开盘成交。各压力情景复用对应的目标仓位序列，股数仍由各自的昨日净值决定。
- 手续费和滑点同步乘 1、2、5。每档分别在美东 09:30、09:35、10:00 的 5 分钟窗口按开盘价模拟成交，不使用窗口收盘价。窗口成交量为零则跳过，资金不足缩量，先卖后买。此延迟模型没有订单队列、部分成交或实时流动性。
- 每条模拟路径从扣费后的 504 个组合日收益中均匀有放回地抽取连续区块，越过末日时从首日继续，末块截断至总长 504 日。相同种子使各情景使用相同区块起点。净值连乘，峰值从初始资金开始，跨区块持续计算日末回撤。
- 分位数用升序最近秩，尾部取向上取整的 5% 条路径。worst_returns_mean 与 worst_drawdowns_mean 独立按收益最低、回撤最大取均值。loss 为期末收益低于零的占比，above_15 为最大回撤严格超过 15% 的占比。
- 输出目录含 index.html、stress.svg、stress.json。图中数字为收益 P5 和回撤 P95。详见[研究笔记 10](research/stress.md)。
