"""C1 请求 payload 白名单。

请求只允许携带**结构化令牌**：结论 ID、规则 ID、结论等级、决策行号、证据类型
与缺失资料类别。位号、位号+引脚、网络名、型号原文、工程路径、账号与密钥一律
不进入 payload——判断器与白名单同时生效：

- 构造侧：``ExplainVerdict`` 的自由文本（decision / missing）只用于本地模板与
  报告，送入模型前被压缩成固定词表中的令牌；
- 校验侧：``validate_payload`` 复核字段名、令牌格式与内容，任何字符串出现
  位号+引脚或网络名原文即视为违规，整份 payload 被 C1 阻断。

模型响应只允许 ``text`` 与 ``cited_verdict_ids`` 两个字段。
"""

import json
import re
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
        "decision_code",
        "evidence_kinds",
        "missing_codes",
    }
)
ALLOWED_RESPONSE_FIELDS = frozenset({"text", "cited_verdict_ids"})

# 结构化令牌格式：所有字段只能落在这些固定形状内。
VERDICT_ID_RE = re.compile(r"^F-\d{4,}$")
RULE_ID_RE = re.compile(r"^CHK-[A-Z0-9]+(?:-[A-Z0-9]+)*$")
DECISION_CODE_RE = re.compile(r"^[a-z]{1,3}\d+(?:/[a-z]{1,3}\d+)?$")
TOKEN_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_DECISION_TOKEN_RE = re.compile(r"^[A-Z]{1,3}\d+(?:/[A-Z]{1,3}\d+)?$")

# 内容侧兜底：即使令牌格式被绕过，也不允许位号+引脚或 N_ 前缀网络名出现。
IDENTIFIER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "refdes_pin",
        re.compile(r"(?<![A-Za-z0-9_])[A-Z]{1,3}\d{1,4}\.\d{1,4}(?![A-Za-z0-9_])"),
    ),
    ("net_name", re.compile(r"(?<![A-Za-z0-9_])N_[A-Z0-9_]+")),
)

# 缺失资料类别：规则文本 → 固定令牌，未知文本落到 ``other``。
# 令牌只表达“缺什么类型的资料”，不携带任何工程标识。
MISSING_KIND_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("uart_direction", ("方向",)),
    ("pin_function", ("功能",)),
    ("mpn_attribute", ("型号", "mpn")),
    ("frozen_mounting_list", ("清单", "装")),
    ("manual_pinmux", ("手册", "复用")),
    ("net_connection", ("网络",)),
    ("pin_definition", ("引脚",)),
)
MISSING_OTHER = "other"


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
            "decision_code": decision_code(self.decision),
            "evidence_kinds": list(self.evidence_kinds),
            "missing_codes": list(missing_codes(self.missing)),
        }


def decision_code(decision: str) -> str:
    """从决策行提取结构化行号并转为小写令牌，例如 ``D5`` → ``d5``。

    小写化的目的是让令牌与位号（``U1`` / ``J1``）在正则层面不再混淆；
    任何不符合 ``字母+数字`` 形状的行号都会被 C1 拒绝。
    """

    token = (decision or "").strip().split(" ", 1)[0]
    if not _DECISION_TOKEN_RE.fullmatch(token):
        raise PayloadError("决策行号不是结构化令牌（应为 D5、U4/U5 这类形状）")
    return token.lower()


def missing_code(text: str) -> str:
    """把缺失资料说明压缩成固定类别令牌，不保留原文与工程标识。"""

    lowered = (text or "").lower()
    for code, keywords in MISSING_KIND_RULES:
        if any(keyword in lowered for keyword in keywords):
            return code
    return MISSING_OTHER


def missing_codes(items: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(missing_code(item) for item in items))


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
    """按白名单构造请求 payload；不写入任何工程标识或自由文本。"""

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
    """检查 payload 是否只包含结构化令牌，返回违规说明（不回显取值）。"""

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
        for key, value in item.items():
            violations.extend(_identifier_violations(f"{prefix}.{key}", value))

        verdict_id = item.get("verdict_id")
        if not isinstance(verdict_id, str) or not verdict_id:
            violations.append(f"{prefix}.verdict_id 必须是非空字符串")
        elif not VERDICT_ID_RE.fullmatch(verdict_id):
            violations.append(f"{prefix}.verdict_id 不是结构化令牌")
        elif verdict_id in seen:
            violations.append(f"{prefix}.verdict_id 重复")
        else:
            seen.add(verdict_id)
        rule_id = item.get("rule_id")
        if not isinstance(rule_id, str) or not RULE_ID_RE.fullmatch(rule_id):
            violations.append(f"{prefix}.rule_id 不是结构化令牌")
        if item.get("class") not in {conclusion.value for conclusion in CLASS}:
            violations.append(f"{prefix}.class 不是允许的结论等级")
        code = item.get("decision_code")
        if not isinstance(code, str) or not DECISION_CODE_RE.fullmatch(code):
            violations.append(f"{prefix}.decision_code 不是结构化令牌")
        if not _is_token_list(item.get("evidence_kinds")):
            violations.append(f"{prefix}.evidence_kinds 必须是结构化令牌数组")
        if not _is_token_list(item.get("missing_codes")):
            violations.append(f"{prefix}.missing_codes 必须是结构化令牌数组")

    return tuple(violations)


def verdict_ids(payload: Mapping[str, Any]) -> tuple[str, ...]:
    items = payload.get("verdicts", [])
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        return ()
    return tuple(item["verdict_id"] for item in items if isinstance(item, Mapping))


def _identifier_violations(prefix: str, value: Any) -> list[str]:
    if isinstance(value, str):
        texts = (value,)
    elif isinstance(value, list):
        texts = tuple(item for item in value if isinstance(item, str))
    else:
        return []
    violations: list[str] = []
    for text in texts:
        for name, pattern in IDENTIFIER_PATTERNS:
            if pattern.search(text):
                violations.append(f"{prefix} 含具体位号+引脚或网络名原文（命中 {name}）")
                break
    return violations


def _is_token_list(value: Any) -> bool:
    return isinstance(value, list) and all(
        isinstance(item, str) and TOKEN_RE.fullmatch(item) for item in value
    )
