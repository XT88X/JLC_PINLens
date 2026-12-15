"""provider 协议与错误类型。"""

from typing import Any, Mapping, Protocol, runtime_checkable


class ProviderError(RuntimeError):
    """provider 不可用、超时或返回内容无法解析。错误信息不得包含密钥。"""


@runtime_checkable
class Provider(Protocol):
    name: str
    model: str
    endpoint: str

    def complete(self, payload: Mapping[str, Any], timeout: float | None = None) -> Mapping[str, Any]:
        """发送 payload 并返回模型响应对象。"""
