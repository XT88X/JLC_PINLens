"""OpenAI Chat Completions 兼容 provider（DeepSeek 等）。

只在显式配置且三要素齐全时联网；密钥只从环境变量读取，不落盘、不写日志。
"""

import json
from typing import Any, Mapping
from urllib import error, request

from ...contracts.enums import CLASS
from ..records import sanitize_endpoint
from .base import ProviderError

SYSTEM_PROMPT = (
    "你是报告措辞助手。只能根据给定的规则结论改写措辞，"
    "不得新增、删除或改变结论等级，不得补充未提供的型号、引脚、网络或数量，"
    "不得输出 class、证据或规则字段。"
    "只输出一个 JSON 对象，字段为 text（字符串）与 cited_verdict_ids（字符串数组），"
    "cited_verdict_ids 必须是输入 verdict_id 的子集。"
)

_CLASS_LABELS = {
    CLASS.CONFLICT.value: "明确冲突",
    CLASS.SUSPECT.value: "可疑连接",
    CLASS.INSUFFICIENT.value: "资料不足",
}

_MISSING_LABELS = {
    "mpn_attribute": "型号属性",
    "frozen_mounting_list": "已冻结的贴装清单",
    "pin_definition": "引脚定义",
    "pin_function": "引脚功能定义",
    "uart_direction": "UART 收发方向定义",
    "manual_pinmux": "手册引脚复用表",
    "net_connection": "网络连接信息",
    "other": "其他资料",
}


class OpenAICompatibleProvider:
    name = "openai_compatible"

    def __init__(self, base_url: str, model: str, api_key: str, timeout: float = 30.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.model = model
        self.endpoint = sanitize_endpoint(base_url)
        self.timeout = timeout

    def complete(self, payload: Mapping[str, Any], timeout: float | None = None) -> Mapping[str, Any]:
        body = {
            "task": "report_wording",
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": _user_content(payload)},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        raw_request = request.Request(
            url=f"{self._base_url}/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with request.urlopen(raw_request, timeout=timeout or self.timeout) as response:
                raw = response.read().decode("utf-8")
        except error.HTTPError as exc:
            raise ProviderError(f"模型接口返回 HTTP {exc.code}") from None
        except (error.URLError, TimeoutError, OSError) as exc:
            raise ProviderError(f"模型接口不可用：{type(exc).__name__}") from None

        try:
            envelope = json.loads(raw)
        except json.JSONDecodeError:
            raise ProviderError("模型接口响应不是合法 JSON") from None
        try:
            content = envelope["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("模型接口响应缺少 choices[0].message.content") from None

        if isinstance(content, Mapping):
            return content
        if not isinstance(content, str):
            raise ProviderError("模型输出类型不是字符串")
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError:
            raise ProviderError("模型输出不是合法 JSON") from None
        if not isinstance(parsed, Mapping):
            raise ProviderError("模型输出必须是 JSON 对象")
        return parsed


def _user_content(payload: Mapping[str, Any]) -> str:
    lines = ["规则引擎已给出以下结论，请只改写措辞，不要改变结论集合或等级："]
    for item in payload.get("verdicts", []):
        label = _CLASS_LABELS.get(item.get("class", ""), item.get("class", ""))
        missing = (
            "、".join(
                _MISSING_LABELS.get(code, code) for code in item.get("missing_codes", [])
            )
            or "无"
        )
        lines.append(
            f"- {item.get('verdict_id')}｜{item.get('rule_id')}｜{label}｜"
            f"决策行号 {item.get('decision_code', '')}｜缺失资料类别：{missing}"
        )
    lines.append("请输出 JSON：{\"text\": \"...\", \"cited_verdict_ids\": [\"...\"]}。")
    return "\n".join(lines)
