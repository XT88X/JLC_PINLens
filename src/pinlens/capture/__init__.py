"""K2 本地采集适配器：只读接入嘉立创 EDA 专业版 CLI。

模块职责：

| 模块 | 职责 |
|---|---|
| ``cli_client`` | 封装 ``session list`` / ``invoke --ext-uuid eda`` / ``doc api`` |
| ``envelope`` | 顶层 ``ok`` 与 ``value`` 业务结果双层校验 |
| ``readonly_guard`` | 操作白名单、写入拒绝、前后哈希、JSONL 审计 |
| ``version_gate`` | 客户端版本闸与 API 基线记录 / 比对 |
| ``collectors`` | 工程、图页、器件、引脚、网表提取 |
| ``normalize`` | 原始数据 → K1 快照负载 |
| ``redact`` | L0 / L1 / L2 脱敏与泄漏自检 |
| ``commands`` | ``doctor`` / ``capture`` 编排与输出 |
"""

from .errors import CaptureError, CaptureExit

__all__ = ["CaptureError", "CaptureExit"]
