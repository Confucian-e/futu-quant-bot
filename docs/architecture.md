# 系统架构与决策追踪

[项目首页](../README.md) · [回测手册](backtesting.md) · [模拟验收](paper-trading.md)

核心问题是给定同一批已收盘价格和同样的持仓，线上与离线会不会给出相同的目标？要解释差异，先比较信号，再比较风控动作，最后比较成交。

## 数据如何进入策略

```mermaid
flowchart TB
    SDK["本机 OpenD · Python SDK"] --> A["adapters/futu.py"]
    A -->|历史分页| B["bars.py · 校验时区、价格与缺口"]
    B -->|fetch| DB[("SQLite · bars")]
    DB --> T["timeframes.py · 可选聚合"]
    T --> R["replay.py · 先撮合上一笔"]
    A -->|推送通知| Q["事件队列"]
    Q --> C["engine.py · 单消费者"]
    C -->|拉取历史并预热| B
    B -->|在线完整窗口| C
    R --> S["策略 · 目标持仓与原因"]
    C --> S
    S --> K["risk.py · 动作或拒绝原因"]
    K -->|replay| F["execution.py · 下一窗口撮合"]
    K -->|observe| O["只记录拟执行动作"]
    K -->|paper| P["paper.py · 复查并预留意图"]
    P --> J["orders.py · 订单账本与对账"]
    J -->|仅模拟账户| A
    O --> L[("SQLite · 运行记录")]
    J --> L
    F --> L
    L --> V["report.py · 报告与图表"]
```

图中箭头表示数据与事件流。离线命令只需本地缓存。图表与看板读取已保存的结果，不重新生成信号。

| 环节 | 回放 | 在线观察与模拟 |
|---|---|---|
| 时间 | 事件时间顺序推进 | 下一窗口的推送确认前一根结束，超过 30 秒跳过 |
| 预热 | 从所选区间首根开始 | 读取上一交易日和当天已完成窗口 |
| 策略 | 六种策略，可调参数与周期 | 固定 5 分钟 SMA 5/20 |
| 持仓 | 从空仓开始，按模拟成交更新 | 查询指定模拟账户，paper 另核对本地账本 |
| 执行 | 触价、穿透一档或次根开盘 | observe 只读，paper 仅提交受限的模拟限价单 |

默认 SMA 复用 [MovingAverage](../src/futu_quant_bot/strategy.py)。[离线策略工厂](../src/futu_quant_bot/research.py)负责其他参数和策略。[风控函数](../src/futu_quant_bot/risk.py)检查目标、挂单、每日次数和资金。在线与离线的账户来源、预热历史及可交易窗口可能不同。

## 跟踪一次交叉

前 20 根收盘价均为 100，第 21 根收于 101。快线从 100 升到 100.20，慢线升到 100.05。若空仓且检查通过，策略在第 21 根结束时产生买入意图。默认离线模型等第 22 根最低价触及 101 才能成交，还要求有成交量。若最低价为 101.01，订单到期撤销。两条路径拥有相同信号，之后的持仓却不同。

## 模拟订单如何恢复

```mermaid
stateDiagram-v2
    [*] --> PREPARED: 事务写入唯一意图
    PREPARED --> UNKNOWN: 发出请求前落盘
    UNKNOWN --> SUBMIT_FAILED: 最终检查失败
    UNKNOWN --> ACCEPTED: 收到订单号
    UNKNOWN --> Reconcile: 响应丢失或重启
    PREPARED --> Reconcile: 重启
    ACCEPTED --> Reconcile: 查询或推送通知
    Reconcile --> Paused: 身份不明或账本冲突
    Reconcile --> Working: 已受理或部分成交
    Working --> Reconcile: 累计成交更新
    Working --> CANCEL_REQUESTED: 到期或退出
    CANCEL_REQUESTED --> Reconcile: 查询最终状态
    Reconcile --> Terminal: 全成、已撤或失败
    Terminal --> [*]
    SUBMIT_FAILED --> [*]
```

这是简化的生命周期。重启后根据账户别名、标的、策略和信号时间防止重复写入。订单号与备注等字段用于识别订单。累计成交量只向前更新，撤单请求发出后仍可能成交。身份无法确认时暂停并要求人工核查。

## 查哪张表

| 要核对的内容 | SQLite 表 |
|---|---|
| 时段、配置、版本及行情摘要 | `runs`、`bars` |
| 信号、目标股数、动作与权益 | `decisions`、`positions` |
| 离线订单、最终状态与成本 | `orders`、`order_events`、`replay_fills` |
| 在线决策输入摘要、收盘价与预热根数 | `inputs` |
| M9 在线完整行情、持仓、现金、可卖量、当日计数、挂单标志、价格步长 | `decision_snapshots` |
| 模拟订单及累计状态变更 | `intents`、`updates` |

优先使用 `report --run-id RUN_ID --details`。若信号不同，核对时段、预热、公司行动和持仓。若信号相同而动作不同，检查现金、挂单、计数和时效。动作相同再对比成交价、数量和成本。缓存可被后续下载覆盖，仅有摘要的旧记录无法还原原始输入。M9 新记录将完整预热行情和风控状态压缩保存，与决策在同一事务内追加。用 [report --audit](paper-trading.md) 独立复核，快照含敏感账户状态，禁止公开数据库。
