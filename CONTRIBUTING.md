# 参与开发

先看 [SPEC](SPEC.md) 和 [架构图](docs/architecture.md)。欢迎提交带有最小复现的缺陷报告、文档改进及回测测试。安全问题请走[私密报告渠道](SECURITY.md)。

## 本地验证

使用 macOS、uv 和 CPython 3.12。在仓库根目录运行以下命令。

```bash
uv sync --locked
uv run python -m pytest -q
uv run python examples/offline_demo.py
```

测试使用合成行情、假时钟和假网关。不要在 CI 中连接 OpenD、提供账户信息或提交订单。新增策略请覆盖预热、交叉、下一窗口成交、成本和重复运行。依赖通过 uv 管理，提交对应锁文件。

## 提交变更

- 一次 PR 解决一个问题，说明动机、验证命令和已知限制。提交标题沿用 `fix(replay): ...` 等格式。
- 修改研究结论时提供样本区间、时段、股数、成本、成交模型及验证方法。不要上传行情库、交易日志或带有身份信息的截图。
- 保持模拟交易隔离。开发工具中的第三方技能独立于程序，禁止使用其交易功能验收本项目。更新技能时同步核对锁文件和[第三方许可](THIRD_PARTY_NOTICES.md)。
