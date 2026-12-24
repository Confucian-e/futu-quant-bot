# futu-quant-bot

M0 仅提供只读的 `doctor`。它连接本机 OpenD，检查行情、交易服务器登录状态和美股模拟账户。不会下单、撤单、解锁交易或自动启动网关。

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

只连接 `127.0.0.1`，默认端口为 11111。自定义端口可在命令末尾加 `--port 12345`。SDK 初始化时需要能写入用户主目录下的富途日志目录。SDK 子进程最多等待 20 秒，超时请核对端口、网关响应与登录状态。

## 读懂结果

- 退出码 0 表示只读检查通过。常规时段休市可以通过，快照时间为美东当前价更新时间，可能停留在上个交易日。检查不判断实时推送是否及时。
- 退出码 1 表示连接、登录、权限、时段识别、快照或账户检查未通过。端口未监听时先检查 OpenD 是否已启动。未知表示无法确认，不能据此判断账户缺失。
- 退出码 2 表示参数或本地账户 ID 格式错误。运行 `uv run python -m futu_quant_bot doctor --help` 查看参数。
- 美股权限只读取 SDK 的 `UserInfoField.QOTRIGHT`。NO 表示无权限，BMP 不支持订阅。快照和权限等级均不能证明实时订阅成功。M0 不发起订阅，始终显示不可进入 paper。
- 只统计拥有 US 市场权限、状态为 ACTIVE 的 SIMULATE / STOCK_AND_OPTION 账户。不设置 `FUTU_SIM_ACC_ID` 时统计全部候选，不自动选择。若有多个候选，在本机 shell 中设置该变量为目标模拟账户的数字 ID 后重试。可以用 `unset FUTU_SIM_ACC_ID` 恢复统计全部候选。程序不输出账户 ID，也不读取 .env 文件。

## SDK 核对记录

锁定版 SDK 的全局状态说明把登录标志写成字符串，底层协议实际为布尔值，检查兼容两种形式。SDK 将 `get_user_info` 标为内部保留接口，已用本地固定协议响应核对权限字段解析。若该接口不可用，权限显示未知，仍单独检查快照和账户。

参考富途官方[环境搭建](https://openapi.futunn.com/futu-api-doc/quick/env.html)、[示例](https://openapi.futunn.com/futu-api-doc/quick/demo.html)、[行情权限](https://openapi.futunn.com/futu-api-doc/intro/authority.html)、[快照](https://openapi.futunn.com/futu-api-doc/quote/get-market-snapshot.html)和[账户列表](https://openapi.futunn.com/futu-api-doc/trade/get-acc-list.html)。
