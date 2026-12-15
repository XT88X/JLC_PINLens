"""模型网关：按环境变量选择 provider，并执行 C1 / C2 与响应契约校验。

三道闸的 K4 口径：

- C1 payload 白名单：只允许结构化令牌（结论编号、规则 ID、结论等级、决策行号、
  证据类型、缺失资料类别），位号+引脚与网络名原文一律阻断；
- C2 外发过滤：请求发出前用正则拦截路径、密钥、工程文件、位号+引脚、网络名等模式；
- C3 运行记录：由独立复核函数在读盘后给出结论，写入侧不自证通过（见 records）。

模型响应只接受 ``{text, cited_verdict_ids}``；``cited_verdict_ids`` 必须是输入
``verdict_id`` 的子集。模型不能输出或修改 class、证据或规则。
"""

import os
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..contracts.enums import CLASS
from . import outbound_filter
from .payload_builder import (
    ALLOWED_RESPONSE_FIELDS,
    ExplainVerdict,
    PayloadError,
    build_payload,
    payload_text,
    validate_payload,
    verdict_ids,
)
from .providers.base import Provider, ProviderError
from .providers.mock import MockProvider
from .providers.openai_compatible import OpenAICompatibleProvider
from .records import sanitize_endpoint

DEFAULT_TIMEOUT = 30.0
PROVIDER_ENV = "PINLENS_MODEL_PROVIDER"

_CLASS_LABELS = {
    CLASS.CONFLICT.value: "明确冲突",
    CLASS.SUSPECT.value: "可疑连接",
    CLASS.INSUFFICIENT.value: "资料不足",
}


@dataclass(frozen=True)
class ProviderSelection:
    name: str
    provider: Provider | None
    model: str
    endpoint: str
    reason: str = ""


@dataclass(frozen=True)
class GatewayOutcome:
    status: str
    text: str
    cited_verdict_ids: tuple[str, ...]
    source: str
    gates: Mapping[str, str]
    notes: tuple[str, ...]
    provider: str
    model: str
    endpoint: str


def template_text(verdicts: Sequence[ExplainVerdict]) -> str:
    counts = {conclusion.value: 0 for conclusion in CLASS}
    for verdict in verdicts:
        if verdict.class_value in counts:
            counts[verdict.class_value] += 1
    if not verdicts:
        return "本次审查未产生结论。本段为固定模板措辞，未调用模型。"
    return (
        f"本次审查共产生 {len(verdicts)} 条结论："
        f"明确冲突 {counts[CLASS.CONFLICT.value]} 条、"
        f"可疑连接 {counts[CLASS.SUSPECT.value]} 条、"
        f"资料不足 {counts[CLASS.INSUFFICIENT.value]} 条。"
        "结论等级由规则引擎给出，本段为固定模板措辞，未调用模型。"
    )


def select_provider(env: Mapping[str, str] | None = None) -> ProviderSelection:
    values = os.environ if env is None else env
    name = (values.get(PROVIDER_ENV) or "").strip().lower()
    base_url = (values.get("PINLENS_MODEL_BASE_URL") or "").strip()
    model_name = (values.get("PINLENS_MODEL_NAME") or "").strip()
    api_key = (values.get("PINLENS_MODEL_API_KEY") or "").strip()
    timeout = _timeout(values)

    if not name or name == "auto":
        if base_url and model_name and api_key:
            name = "openai_compatible"
        else:
            name = "none"

    if name == "mock":
        provider = MockProvider()
        return ProviderSelection(name=provider.name, provider=provider, model=provider.model, endpoint=provider.endpoint)

    if name == "openai_compatible":
        missing = [
            env_name
            for env_name, value in (
                ("PINLENS_MODEL_BASE_URL", base_url),
                ("PINLENS_MODEL_NAME", model_name),
                ("PINLENS_MODEL_API_KEY", api_key),
            )
            if not value
        ]
        if missing:
            return ProviderSelection(
                name="openai_compatible",
                provider=None,
                model=model_name or "<未配置>",
                endpoint=sanitize_endpoint(base_url) if base_url else "<未配置>",
                reason=f"缺少环境变量 {', '.join(missing)}，未发起请求",
            )
        provider = OpenAICompatibleProvider(base_url, model_name, api_key, timeout=timeout)
        return ProviderSelection(
            name=provider.name,
            provider=provider,
            model=model_name,
            endpoint=provider.endpoint,
        )

    if name == "none":
        return ProviderSelection(
            name="none",
            provider=None,
            model="template",
            endpoint="<未调用>",
            reason="未配置模型 provider，使用模板措辞",
        )

    return ProviderSelection(
        name="none",
        provider=None,
        model="template",
        endpoint="<未调用>",
        reason="未知模型 provider，已回退模板措辞",
    )


def run_gateway(
    verdicts: Sequence[ExplainVerdict],
    *,
    env: Mapping[str, str] | None = None,
    provider_override: Provider | None = None,
    payload_override: Any | None = None,
    timeout: float | None = None,
) -> GatewayOutcome:
    """执行 C1 → C2 → provider → 响应契约校验。

    ``payload_override`` 仅供测试注入异常 payload；正常路径由白名单构造。
    """

    selection = _selection_for(provider_override, env)
    gates = {
        "C1_payload_whitelist": "pass",
        "C2_outbound_filter": "not_run",
        "C3_audit_record": "not_run",
    }

    if payload_override is None:
        try:
            payload = build_payload(verdicts)
        except PayloadError as exc:
            gates["C1_payload_whitelist"] = "fail"
            return _blocked(template_text(verdicts), gates, selection, f"C1 拦截：{exc}")
    else:
        payload = payload_override

    violations = validate_payload(payload)
    if violations:
        gates["C1_payload_whitelist"] = "fail"
        return _blocked(template_text(verdicts), gates, selection, f"C1 拦截：{violations[0]}")

    hits = outbound_filter.scan(payload_text(payload))
    if hits:
        gates["C2_outbound_filter"] = "fail"
        descriptions = "、".join(hit.description for hit in hits)
        return _blocked(
            template_text(verdicts),
            gates,
            selection,
            f"C2 拦截：请求命中 {descriptions}；未发送模型请求，未生成正式报告",
        )
    gates["C2_outbound_filter"] = "pass"

    if selection.provider is None:
        reason = selection.reason or "模型不可用，使用模板措辞"
        return GatewayOutcome(
            status="degraded",
            text=template_text(verdicts),
            cited_verdict_ids=tuple(verdict.verdict_id for verdict in verdicts),
            source="template",
            gates=gates,
            notes=(reason,),
            provider=selection.name,
            model=selection.model,
            endpoint=selection.endpoint,
        )

    try:
        response = selection.provider.complete(payload, timeout)
    except ProviderError as exc:
        return GatewayOutcome(
            status="degraded",
            text=template_text(verdicts),
            cited_verdict_ids=tuple(verdict.verdict_id for verdict in verdicts),
            source="template",
            gates=gates,
            notes=(f"{exc}；回退模板措辞，规则结论不变",),
            provider=selection.name,
            model=selection.model,
            endpoint=selection.endpoint,
        )

    try:
        text, cited = _validate_response(response, set(verdict_ids(payload)))
    except ProviderError as exc:
        return GatewayOutcome(
            status="degraded",
            text=template_text(verdicts),
            cited_verdict_ids=tuple(verdict.verdict_id for verdict in verdicts),
            source="template",
            gates=gates,
            notes=(f"模型输出被拒：{exc}；回退模板措辞，规则结论不变",),
            provider=selection.name,
            model=selection.model,
            endpoint=selection.endpoint,
        )

    text_hits = outbound_filter.scan(text)
    if text_hits:
        descriptions = "、".join(hit.description for hit in text_hits)
        return GatewayOutcome(
            status="degraded",
            text=template_text(verdicts),
            cited_verdict_ids=tuple(verdict.verdict_id for verdict in verdicts),
            source="template",
            gates=gates,
            notes=(f"模型输出命中 {descriptions}，已丢弃并回退模板措辞",),
            provider=selection.name,
            model=selection.model,
            endpoint=selection.endpoint,
        )

    notes = ["模型措辞通过 C1 / C2 与响应契约校验"]
    if selection.name == "mock":
        notes.append("mock provider：离线测试记录，不代表真实厂商调用")
    return GatewayOutcome(
        status="ok",
        text=text,
        cited_verdict_ids=cited,
        source="model",
        gates=gates,
        notes=tuple(notes),
        provider=selection.name,
        model=selection.model,
        endpoint=selection.endpoint,
    )


def _validate_response(
    response: Any, allowed_ids: set[str]
) -> tuple[str, tuple[str, ...]]:
    if not isinstance(response, Mapping):
        raise ProviderError("响应不是 JSON 对象")
    keys = set(response)
    extra = keys - ALLOWED_RESPONSE_FIELDS
    if extra:
        raise ProviderError(f"响应含契约外字段：{', '.join(sorted(map(str, extra)))}")
    absent = ALLOWED_RESPONSE_FIELDS - keys
    if absent:
        raise ProviderError(f"响应缺少字段：{', '.join(sorted(absent))}")
    text = response.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ProviderError("text 必须是非空字符串")
    cited = response.get("cited_verdict_ids")
    if not isinstance(cited, list) or not all(isinstance(item, str) for item in cited):
        raise ProviderError("cited_verdict_ids 必须是字符串数组")
    if len(set(cited)) != len(cited):
        raise ProviderError("cited_verdict_ids 含重复项")
    unknown = set(cited) - allowed_ids
    if unknown:
        raise ProviderError("cited_verdict_ids 不是输入 verdict_id 的子集")
    return text, tuple(cited)


def _selection_for(
    provider_override: Provider | None, env: Mapping[str, str] | None
) -> ProviderSelection:
    if provider_override is None:
        return select_provider(env)
    return ProviderSelection(
        name=getattr(provider_override, "name", "override"),
        provider=provider_override,
        model=getattr(provider_override, "model", "<override>"),
        endpoint=getattr(provider_override, "endpoint", "<override>"),
    )


def _blocked(
    text: str, gates: Mapping[str, str], selection: ProviderSelection, note: str
) -> GatewayOutcome:
    return GatewayOutcome(
        status="blocked",
        text=text,
        cited_verdict_ids=(),
        source="template",
        gates=dict(gates),
        notes=(note,),
        provider=selection.name,
        model=selection.model,
        endpoint="<未调用>" if selection.provider is not None else selection.endpoint,
    )


def _timeout(env: Mapping[str, str]) -> float:
    raw = (env.get("PINLENS_MODEL_TIMEOUT") or "").strip()
    if not raw:
        return DEFAULT_TIMEOUT
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_TIMEOUT
    return value if value > 0 else DEFAULT_TIMEOUT
