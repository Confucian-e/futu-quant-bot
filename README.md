# futu-quant-bot

[![Offline tests](https://github.com/Confucian-e/futu-quant-bot/actions/workflows/tests.yml/badge.svg)](https://github.com/Confucian-e/futu-quant-bot/actions/workflows/tests.yml) ![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB) [![MIT](https://img.shields.io/badge/license-MIT-087e73)](LICENSE) · [English](README.en.md)

用 Python 和富途 OpenD 研究美股策略。从一根已收盘的 K 线出发，追踪信号、委托、成交与账户权益，比较本地回放和富途模拟盘的决策。

**macOS · Python 3.12 · uv · SQLite · 仅模拟交易**

[快速上手](docs/getting-started.md) · [系统架构](docs/architecture.md) · [回测手册](docs/backtesting.md) · [模拟交易](docs/paper-trading.md) · [开发路线](docs/roadmap.md)

## 同一个策略，交易成本能改变多少收益？

在 AAPL 的 999 个交易日里，5 分钟双均线策略成交了 4,471 次。零成本时账户累计收益为 **+2.25%**。每次成交扣 0.50 美元和 2 个基点滑点后，收益降至 **−40.60%**。换成 60 分钟信号，同档成本下成交 319 次，收益为 **+6.02%**。

![AAPL 中档成本回测热力图，六行策略、五列周期，青色为正收益，橙色为负收益](docs/assets/returns-1.svg)

六种策略 × 五个信号周期 × 三档成本，共用 77,562 根常规时段 5 分钟线。每组从 10,000 美元空仓开始，固定交易 10 股。HOLD 各列复用同一入场规则。以上为样本内累计账户收益，持仓时间和风险敞口各不相同。

**[阅读研究报告](docs/research/aapl.md) · [查看全部 90 组数据](docs/research/results.md) · [下载交互版 HTML](docs/research/aapl.html)**

将仓库中的 `docs/research/aapl.html` 保存到本地，用浏览器打开即可切换成本、收益、回撤等指标。无需 Python、OpenD 或账户。

## 每季度重新选参数，结果更好吗？

在 245 组 60 分钟 MACD 参数中，每轮用过去 252 个交易日选出一组，再看接下来 63 个交易日。11 轮里，滚动选参有 5 轮跑赢默认值，平均收益为 **1.15%**，固定默认参数为 **1.43%**。各轮独立启动，结果仅适用于这段历史样本。

![滚动选参、固定参数与买入持有的逐轮收益](docs/assets/macd-folds.svg)

[阅读第二篇研究笔记](docs/research/macd.md) · [参数热力图](docs/assets/macd-grid.svg) · [批量实验与交易复盘](docs/backtesting.md)

**[研究笔记 03 · MACD 在哪些交易日赚钱？](docs/research/regimes.md)** 按前 20 日趋势和波动率拆解六种策略的每日盈亏，比较各组与买入持有的差距。

**[研究笔记 04 · SPY 或 QQQ 下跌后，暂停买入 AAPL 有用吗？](docs/research/market.md)** 对照三条行情状态时间轴，再从空仓重新模拟暂停买入的效果。

**[研究笔记 10 · 回测回撤低于 15%，换条路径呢？](docs/research/stress.md)** 交叉测试交易成本和成交延迟，用连续区块重采样观察尾部损失。

**[研究笔记 09 · 参数换一格，表现会变多少？](docs/research/sensitivity.md)** 在相同的 504 个交易日上比较 25 个固定规则、9 组滚动窗口和相邻参数稳定性。

**[研究笔记 08 · 每季度重选风控参数，值得吗？](docs/research/walk.md)** 用 11 轮连续验证比较滚动选参、固定规则、等权和 SPY。

**[研究笔记 07 · 少调仓能多赚吗？](docs/research/confirmation.md)** 比较连续确认和提高横盘仓位对收益、回撤和交易成本的影响。

**[研究笔记 06 · 动态仓位值得多交易吗？](docs/research/risk.md)** 用 SPY 状态调整仓位，与固定 70% 等权及 SPY 对照。

**[研究笔记 05 · 等权和逆波动率，哪种组合回撤更小？](docs/research/portfolio.md)** AAPL、QQQ、SPY 共用 10,000 美元，比较月度与季度调仓、权重上限和 SPY 基准。

## 从行情到报告

```mermaid
flowchart LR
    A[OpenD 历史行情] --> B[(SQLite)]
    B --> C[离线回放]
    D[OpenD 实时推送] --> E[在线决策]
    C --> F[本地撮合]
    E --> G[只读观察]
    E --> H[显式授权的模拟交易]
    F --> I[运行报告]
    G --> I
    H --> I
```

| 想解决的问题 | 从哪里开始 |
|---|---|
| 行情完整吗？ | [doctor、fetch、coverage](docs/getting-started.md) 检查连接、下载历史数据、定位缺口 |
| 策略经得起成本和样本外检验吗？ | [replay](docs/backtesting.md) 支持三种成交模型、参数扫描、分段及滚动验证 |
| 盈亏和回撤发生在哪些时刻？ | [report、dashboard](docs/backtesting.md) 查看逐笔明细、权益曲线、月报和年度统计 |
| 在线信号与回放一致吗？ | [observe、paper](docs/paper-trading.md) 使用 5 分钟 SMA 5/20，用 `report --audit` 重算历史决策并核对模拟订单意图 |

## 快速上手

在 macOS 安装 uv 后，从仓库根目录运行。测试采用固定行情和假网关，无需登录富途。

```bash
uv sync --locked
uv run python examples/offline_demo.py
uv run python -m pytest -q
uv run python -m futu_quant_bot --help
```

离线示例使用 24 根合成行情，不读取账户或本地数据库。美东 11:15 出现买入信号，11:20 才成交。11:25 出现卖出信号，11:30 成交。两次成交共扣 0.50 美元，最终净亏损 2.50 美元。

自行安装、启动并登录本机 OpenD 后，可以下载一周行情。前两条需要网关，回放可离线执行。

```bash
uv run python -m futu_quant_bot doctor --symbol US.AAPL
uv run python -m futu_quant_bot fetch --symbol US.AAPL --start 2025-06-02 --end 2025-06-06
uv run python -m futu_quant_bot replay --symbol US.AAPL --start 2025-06-02 --end 2025-06-06 --compare --shares 10 --fee 0.50 --slippage-bps 2
```

每个策略会输出独立的 `run_id`。将其中一个填入 `uv run python -m futu_quant_bot report --run-id RUN_ID --chart`，打开输出的 HTML 查看权益和回撤。详见[首次运行说明](docs/getting-started.md)。

## 交易边界与项目状态

- 只支持模拟交易，无实盘或交易解锁入口。只有显式执行 `paper --enable-paper-orders` 并通过检查后，程序才可提交或撤销模拟委托。
- 模拟执行仅允许 US.AAPL，整股做多，最多持有 1 股。遇到账户、行情或订单状态不明时暂停新单。
- 离线研究已覆盖 M1、M4–M7 的主要功能。M3 的富途模拟成交、撤单与重启对账仍待开市验收。参见[验收清单](docs/paper-trading.md)和[项目规格](SPEC.md)。
- 本项目用于学习和研究。回测采用简化成交模型，历史收益无法证明未来表现。

## 参与项目

[贡献指南](CONTRIBUTING.md) · [安全报告](SECURITY.md) · [MIT 许可](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md)

仓库附带的 .agents 技能供开发者按需使用，部分包含独立的交易工具说明。运行项目无需安装富途 CLI，程序不会调用这些技能。
