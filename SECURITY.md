# Security policy · 安全报告

本项目处于实验阶段，安全修复优先针对 main。请通过 GitHub 仓库的 **Security → Report a vulnerability** 私密报告账户隔离、重复订单、敏感信息泄露或其他安全问题。请勿在公开 Issue、讨论区或 PR 中披露细节。

请提供受影响的提交、Python 与 SDK 版本、预期行为、实际行为，以及使用合成行情或假网关的最小复现。请勿发送密码、令牌、账号、原始推送、数据库、OpenD 配置或完整日志。

仅允许富途模拟环境。遇到未确认的订单状态时停止新增委托，在富途 App 核对模拟持仓与委托。不要删除账本或通过反复重启重试。

The experimental main branch receives security fixes. Use GitHub private vulnerability reporting. Include a synthetic reproduction and affected revision. Omit credentials, account identifiers and brokerage data.
