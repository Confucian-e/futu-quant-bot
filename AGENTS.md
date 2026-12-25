# futu-quant-bot 开发约定

开始开发前阅读 [SPEC.md](SPEC.md)，按 M0 至 M3 的顺序交付。M0 只实现只读的 `doctor` 命令。

## Python 与依赖管理

- 本地开发和测试统一使用 **CPython 3.12.x**，优先使用该系列最新补丁版本。保留 `pyproject.toml` 中的 `requires-python = ">=3.12"`。
- 使用 **uv** 管理 Python、项目虚拟环境和依赖。M0 初始化时运行 `uv python pin 3.12`，将生成的 `.python-version` 纳入版本控制。
- 使用 `uv add futu-api` 添加运行依赖，使用 `uv add --dev pytest` 添加测试依赖。验证 SDK 与本机 OpenD 的兼容性后，一并提交 `pyproject.toml` 和 `uv.lock`。不手动编辑锁文件。
- 已有锁文件时运行 `uv sync --locked` 恢复环境。使用 `uv run python -m pytest -q` 运行测试，使用 `uv run python -m futu_quant_bot doctor --symbol US.AAPL` 执行只读检查。

## 富途官方文档

开发富途接口时，优先查阅 [Futu API 官方文档](https://openapi.futunn.com/futu-api-doc/)、[Python SDK 环境搭建](https://openapi.futunn.com/futu-api-doc/quick/env.html)和[官方示例](https://openapi.futunn.com/futu-api-doc/quick/demo.html)。可在 [PyPI](https://pypi.org/project/futu-api/) 查询 `futu-api` 发布版本。

按项目锁定的 `futu-api` 版本和对应官方文档核对 SDK 方法、参数、返回字段、枚举值及接口限制，避免凭记忆猜测。遇到差异时，在本机验证并记录结果。

[富途 OpenAPI 文档索引（llms.txt）](https://open.futunn.com/llms.txt) 主要面向云端 OpenAPI，仅供了解业务能力。不得将其中的 HTTP 接口、认证方式、参数或返回结构直接套用于本地 OpenD Python SDK。

## 富途接入与安全

- macOS 命令行版 OpenD 位于项目根目录下的 [Futu_OpenD_10.14.7408_Mac/](Futu_OpenD_10.14.7408_Mac/)，目录内的可执行文件为 `FutuOpenD.app/Contents/MacOS/FutuOpenD`。
- 运行时使用富途官方 Python SDK **`futu-api`**（`import futu`），通过 `src/futu_quant_bot/adapters/futu.py` 连接本机 OpenD。富途 CLI 仅供人工核对。离线回放和报告无需连接 OpenD。
- OpenD 由用户启动和登录。不得自动执行 `fixrun.sh`、修改网关 XML 或收集凭证。开发前先按 SPEC 补齐 `.gitignore`，日志中的账户只显示尾号。
- 仅支持模拟交易。只有显式运行 `paper --enable-paper-orders` 且通过账户与风控检查后才能提交模拟订单。账户、行情或订单状态不明时暂停新单。禁止接入实盘或交易解锁。
- 自动化测试使用假网关、假时钟和固定行情，不依赖网络或登录，不向券商提交订单。真实网关联调单独进行。
