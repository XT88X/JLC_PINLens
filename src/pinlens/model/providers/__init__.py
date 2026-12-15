"""provider 实现集合。测试只使用 mock，不发起真实网络请求。"""

from .base import Provider, ProviderError
from .mock import MockProvider

__all__ = ["MockProvider", "Provider", "ProviderError"]
