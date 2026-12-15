"""C1 请求 payload 白名单。

请求只允许携带规则 ID、结论等级、决策行号、证据类型与缺失资料说明；
位号、网络名、型号原文、工程路径、账号与密钥一律不进入 payload。
模型响应也只允许 ``text`` 与 ``cited_verdict_ids`` 两个字段。
"""

import json
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from ..contracts.enums import CLASS
from ..contracts.rule import Verdict

TASK = "explain_verdicts"

ALLOWED_TOP_LEVEL = frozenset({"task", "verdicts"})
ALLOWED_VERDICT_FIELDS = frozenset(
    {
        "verdict_id",
        "rule_id",
        "class",
        "decision",
        "evidence_kinds",
        "missing",
    }
)
ALLOWED_RESPONSE_FIELDS = frozenset({"text", "cited_verdict_ids"})


class PayloadError(ValueError):
    """payload 不符合 C1 白名单。"""


@dataclass(frozen=True)
class ExplainVerdict:
    """送入模型网关的最小结论视图。

    ``subject`` 与 ``summary`` 只留在本地，用于模板措辞与报告，不进入 payload。
    """

    verdict_id: str
    rule_id: str
    class_value: str
    decision: str
    evidence_kinds: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    subject: str = ""
    summary: str = ""

    def as_payload_item(self) -> dict[str, Any]:
        return {
            "verdict_id": self.verdict_id,
            "rule_id": self.rule_id,
            "class": self.class_value,
            "decision": self.decision,
            "evidence_kinds": list(self.evidence_kinds),
            "missing": list(self.missing),
        }


def from_contract_verdict(verdict: Verdict) -> ExplainVerdict:
    return ExplainVerdict(
        verdict_id=verdict.finding_id,
        rule_id=verdict.rule_id.value,
        class_value=verdict.conclusion.value,
        decision=verdict.decision,
        evidence_kinds=tuple(dict.fromkeys(item.kind for item in verdict.evidence)),
        missing=verdict.missing,
        subject=verdict.subject,
        summary=verdict.summary,
    )


def build_payload(verdicts: Iterable[ExplainVerdict]) -> dict[str, Any]:
    """按白名单构造请求 payload；不写入任何工程标识。"""

    items = [verdict.as_payload_item() for verdict in verdicts]
    payload = {"task": TASK, "verdicts": items}
    violations = validate_payload(payload)
    if violations:
        raise PayloadError(violations[0])
    return payload


def payload_text(payload: Mapping[str, Any]) -> str:
    """稳定序列化，供 C2 扫描与摘要使用。"""

    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def validate_payload(payload: Any) -> tuple[str, ...]:
    """检查 payload 是否只包含白名单字段，返回违规说明（不包含字段取值）。"""

    violations: list[str] = []
    if not isinstance(payload, Mapping):
        return ("payload 必须是 JSON 对象",)

    extra_top = set(payload) - ALLOWED_TOP_LEVEL
    if extra_top:
        violations.append(f"payload 含白名单外字段：{', '.join(sorted(map(str, extra_top)))}")
    missing_top = ALLOWED_TOP_LEVEL - set(payload)
    if missing_top:
        violations.append(f"payload 缺少字段：{', '.join(sorted(missing_top))}")

    if payload.get("task") != TASK:
        violations.append(f"payload.task 必须为 {TASK}")

    verdicts = payload.get("verdicts")
    if not isinstance(verdicts, list):
        violations.append("payload.verdicts 必须是数组")
        return tuple(violations)

    seen: set[str] = set()
    for position, item in enumerate(verdicts):
        prefix = f"verdicts[{position}]"
        if not isinstance(item, Mapping):
            violations.append(f"{prefix} 必须是 JSON 对象")
            continue
        extra = set(item) - ALLOWED_VERDICT_FIELDS
        if extra:
            violations.append(f"{prefix} 含白名单外字段：{', '.join(sorted(map(str, extra)))}")
        absent = ALLOWED_VERDICT_FIELDS - set(item)
        if absent:
            violations.append(f"{prefix} 缺少字段：{', '.join(sorted(absent))}")
        verdict_id = item.get("verdict_id")
        if not isinstance(verdict_id, str) or not verdict_id:
            violations.append(f"{prefix}.verdict_id 必须是非空字符串")
        elif verdict_id in seen:
            violations.append(f"{prefix}.verdict_id 重复：{verdict_id}")
        else:
            seen.add(verdict_id)
        if not isinstance(item.get("rule_id"), str) or not item.get("rule_id"):
            violations.append(f"{prefix}.rule_id 必须是非空字符串")
        if item.get("class") not in {conclusion.value for conclusion in CLASS}:
            violations.append(f"{prefix}.class 不是允许的结论等级")
        if not isinstance(item.get("decision"), str):
            violations.append(f"{prefix}.decision 必须是字符串")
        if not _is_text_list(item.get("evidence_kinds")):
            violations.append(f"{prefix}.evidence_kinds 必须是字符串数组")
        if not _is_text_list(item.get("missing")):
            violations.append(f"{prefix}.missing 必须是字符串数组")

    return tuple(violations)


def verdict_ids(payload: Mapping[str, Any]) -> tuple[str, ...]:
    items = payload.get("verdicts", [])
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        return ()
    return tuple(item["verdict_id"] for item in items if isinstance(item, Mapping))


def _is_text_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)
