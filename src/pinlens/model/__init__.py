"""K4 模型网关离线骨架。

模型只负责改写规则引擎已经判定的结论措辞，不参与电气判断。本包提供：

- ``payload_builder``：C1 请求 payload 白名单；
- ``outbound_filter``：C2 外发内容正则拦截；
- ``records``：C3 运行记录（JSONL）；
- ``gateway``：按环境变量选择 provider 并执行三道闸；
- ``providers``：``mock`` 与 ``openai_compatible`` 两种协议实现。

默认不发起任何网络请求；只有显式选择 ``openai_compatible`` 且配置完整时才会联网。
"""

from .gateway import GatewayOutcome, ProviderError, run_gateway, template_text
from .payload_builder import ExplainVerdict, PayloadError, build_payload, validate_payload
from .records import DEFAULT_RECORD_DIR, build_record, next_run_id, write_record

__all__ = [
    "DEFAULT_RECORD_DIR",
    "ExplainVerdict",
    "GatewayOutcome",
    "PayloadError",
    "ProviderError",
    "build_payload",
    "build_record",
    "next_run_id",
    "run_gateway",
    "template_text",
    "validate_payload",
    "write_record",
]
