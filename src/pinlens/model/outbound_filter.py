"""C2 外发内容过滤。

在请求离开本机之前扫描序列化后的 payload，命中绝对路径、密钥模式、工程文件
扩展名、邮箱、位号+引脚或网络名原文等高风险模式时立即阻断，不发送请求。
"""

import re
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class FilterHit:
    name: str
    description: str


_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "posix_absolute_path",
        "POSIX 绝对路径",
        re.compile(
            r"(?<![\w:])/(?:home|root|Users|workspace|tmp|var|opt|mnt|media|etc|srv)/[^\s\"'，。；、]*"
        ),
    ),
    (
        "windows_absolute_path",
        "Windows 绝对路径",
        re.compile(r"\b[A-Za-z]:\\\\?[^\s\"']+"),
    ),
    (
        "api_key_like",
        "疑似密钥",
        re.compile(r"\b(?:sk|ak|pk|ghp|gho|ghu|ghs|ghr)_?-[A-Za-z0-9_\-]{8,}\b"),
    ),
    (
        "bearer_token",
        "Bearer 凭证",
        re.compile(r"\bBearer\s+\S{8,}", re.IGNORECASE),
    ),
    (
        "env_secret_assignment",
        "环境变量密钥赋值",
        re.compile(r"PINLENS_MODEL_API_KEY\s*=\s*\S+", re.IGNORECASE),
    ),
    (
        "email_address",
        "邮箱地址",
        re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}"),
    ),
    (
        "eda_project_file",
        "EDA 工程或库文件",
        re.compile(r"\.(?:eprj3|eprj2|epro|elib|enet2?)\b", re.IGNORECASE),
    ),
    (
        # 位号+引脚（J1.1、U1.3）或裸位号（U1、J1）；前后加边界避免误伤 UART1。
        "refdes_pin",
        "位号或位号+引脚",
        re.compile(r"(?<![A-Za-z0-9_])[A-Z]{1,3}\d{1,4}(?:\.\d{1,4})?(?![A-Za-z0-9_])"),
    ),
    (
        "net_name",
        "网络名原文",
        re.compile(r"(?<![A-Za-z0-9_])N_[A-Z0-9_]+"),
    ),
)

# C3 审计记录检查使用：排除位号/网络名模式，避免模型名称等正常字段误报。
_RECORD_FORBIDDEN = frozenset(
    {
        "posix_absolute_path",
        "windows_absolute_path",
        "api_key_like",
        "bearer_token",
        "env_secret_assignment",
        "email_address",
        "eda_project_file",
    }
)


def scan(text: str) -> tuple[FilterHit, ...]:
    """返回命中的过滤规则；只记录规则名，不回显命中内容。"""

    hits: list[FilterHit] = []
    for name, description, pattern in _PATTERNS:
        if pattern.search(text):
            hits.append(FilterHit(name=name, description=description))
    return tuple(hits)


def scan_all(texts: Iterable[str]) -> tuple[FilterHit, ...]:
    hits: list[FilterHit] = []
    for text in texts:
        hits.extend(scan(text))
    return tuple(hits)


def scan_secrets(text: str) -> tuple[FilterHit, ...]:
    """只扫描路径、密钥、邮箱与工程文件模式，用于运行记录自检。"""

    return tuple(hit for hit in scan(text) if hit.name in _RECORD_FORBIDDEN)