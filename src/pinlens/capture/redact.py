"""脱敏：L0 / L1 / L2 三级转换，以及日志文本清洗。

数据分级见 ``docs/脱敏与合规.md``：

- L0：原始采集结果，含真实位号、网络名、型号与工程标识，禁止入库、禁止出网；
- L1：保留位号与网络名的结构摘要，禁止入库，仅限本地复核；
- L2：位号、网络名、图页名、工程名与型号全部替换为占位符，不含可还原设计的信息。

L2 是唯一能通过 K1 快照 schema（``level=L2``）并进入 ``pinlens review`` 的级别。
本模块同时在写出前做一次泄漏自检：只要 L2 结果里还能找到任一原始标识，就阻断。
"""

import copy
import re
from typing import Any, Iterable, Mapping

from .errors import CaptureError

LEVELS = ("L0", "L1", "L2")

LEVEL_NOTES = {
    "L0": "原始采集结果（L0）：含真实标识，禁止入库、禁止出网、禁止进入报告。",
    "L1": "部分脱敏（L1）：保留位号与网络名，禁止入库，仅限本地复核。",
    "L2": "L2 脱敏：位号、网络名、图页名、工程名与型号均替换为占位符，不含可还原设计的信息。",
}

_KIND_PREFIX = {"ic": "U", "connector": "J", "passive": "R"}

_UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\(?:[^\\\s\"']+\\)*[^\\\s\"']*")
_POSIX_PATH_RE = re.compile(r"(?<![\w.])/(?:[\w.@+-]+/)+[\w.@+-]*")
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_SECRET_RE = re.compile(
    r"(?i)\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}|xox[abp]-[A-Za-z0-9-]{8,}|"
    r"bearer\s+[A-Za-z0-9._-]{8,})"
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def redact_text(text: str, limit: int = 400) -> str:
    """清洗日志文本：去掉绝对路径、UUID、邮箱与密钥模式，并截断长度。"""

    if not text:
        return ""
    cleaned = _CONTROL_RE.sub(" ", str(text))
    cleaned = _WIN_PATH_RE.sub("<path>", cleaned)
    cleaned = _POSIX_PATH_RE.sub("<path>", cleaned)
    cleaned = _UUID_RE.sub("<uuid>", cleaned)
    cleaned = _EMAIL_RE.sub("<email>", cleaned)
    cleaned = _SECRET_RE.sub("<secret>", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:limit]


class Pseudonymizer:
    """按首次出现顺序生成稳定占位符，保证同一输入重复运行得到同一结果。"""

    def __init__(self) -> None:
        self._maps: dict[str, dict[str, str]] = {}
        self._counters: dict[str, int] = {}
        self._used: set[str] = set()

    def name(self, category: str, original: str, prefix: str) -> str:
        mapping = self._maps.setdefault(category, {})
        if original in mapping:
            return mapping[original]
        counter = self._counters.get(prefix, 0)
        while True:
            counter += 1
            candidate = f"{prefix}{counter}"
            if candidate != original and candidate not in self._used:
                break
        self._counters[prefix] = counter
        self._used.add(candidate)
        mapping[original] = candidate
        return candidate


def redact_payload(payload: Mapping[str, Any], level: str) -> dict[str, Any]:
    """按级别返回新的快照负载，并写入 ``fixture.level`` 与说明。"""

    normalized = level.upper()
    if normalized not in LEVELS:
        raise CaptureError("E-402", f"未知脱敏级别 {level}，允许值：{', '.join(LEVELS)}")

    if normalized == "L0":
        result = copy.deepcopy(dict(payload))
    elif normalized == "L1":
        result = _redact_l1(payload)
    else:
        result = _redact_l2(payload)

    fixture = result.setdefault("fixture", {})
    fixture["level"] = normalized
    fixture["note"] = LEVEL_NOTES[normalized]
    return result


def collect_identifiers(payload: Mapping[str, Any]) -> tuple[str, ...]:
    """收集必须从 L2 输出中消失的原始标识，供泄漏自检使用。

    ``fixture`` 是工具自身的元数据（id / note），不属于工程标识，不参与自检。
    """

    found: list[str] = []
    project = payload.get("project")
    if not isinstance(project, Mapping):
        return tuple(dict.fromkeys(found))
    for key in ("id", "name"):
        value = project.get(key)
        if isinstance(value, str):
            found.append(value)

    for sheet in _sequence(project.get("sheets")):
        if isinstance(sheet, Mapping):
            for key in ("id", "name"):
                value = sheet.get(key)
                if isinstance(value, str):
                    found.append(value)

    for component in _sequence(project.get("components")):
        if not isinstance(component, Mapping):
            continue
        ref = component.get("ref")
        if isinstance(ref, str):
            found.append(ref)
        attributes = component.get("attributes")
        if isinstance(attributes, Mapping):
            for value in attributes.values():
                if isinstance(value, str):
                    found.append(value)

    for net in _sequence(project.get("nets")):
        if isinstance(net, Mapping):
            name = net.get("name")
            if isinstance(name, str):
                found.append(name)

    return tuple(dict.fromkeys(found))


def assert_no_leak(text: str, identifiers: Iterable[str]) -> None:
    """若脱敏结果仍包含原始标识则阻断；不回显命中的具体内容。"""

    hits = [
        identifier
        for identifier in identifiers
        if len(identifier) >= 2 and not identifier.isdigit() and identifier in text
    ]
    if hits:
        raise CaptureError(
            "E-402",
            f"脱敏后仍包含 {len(hits)} 处原始标识，已阻断输出；请检查归一化是否遗漏字段",
        )


def _redact_l1(payload: Mapping[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(dict(payload))
    project = result.get("project")
    if isinstance(project, dict):
        project["id"] = "PRJ-L1-001"
        project["name"] = "脱敏工程（L1）"
        for component in _sequence(project.get("components")):
            if isinstance(component, dict):
                component["attributes"] = {}
        frozen = project.get("frozen_inputs")
        if isinstance(frozen, dict):
            frozen["mpn_authority"] = {}
    return result


def _redact_l2(payload: Mapping[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(dict(payload))
    project = result.get("project")
    if not isinstance(project, dict):
        return result

    project["id"] = "PRJ-L2-001"
    project["name"] = "脱敏工程（L2）"
    project["frozen_inputs"] = {
        "frozen": False,
        "mpn_authority": {},
        "note": "采集器不冻结外部资料；型号权威值需人工冻结后才能参与明确冲突判定。",
    }

    pseudonym = Pseudonymizer()
    components = [item for item in _sequence(project.get("components")) if isinstance(item, dict)]

    ref_map: dict[str, str] = {}
    for component in components:
        original_ref = str(component.get("ref", ""))
        kind = str(component.get("kind", "passive"))
        prefix = _KIND_PREFIX.get(kind, "R")
        ref_map[original_ref] = pseudonym.name("component", original_ref, prefix)

    sheet_map: dict[str, str] = {}
    sheets = []
    for position, sheet in enumerate(_sequence(project.get("sheets"))):
        if not isinstance(sheet, dict):
            continue
        original_id = str(sheet.get("id", ""))
        sheet_map[original_id] = pseudonym.name("sheet", original_id, "S")
        sheets.append(
            {
                "id": sheet_map[original_id],
                "name": f"图页 {position + 1}",
                "index": sheet.get("index", position + 1),
                "component_refs": [
                    ref_map[ref] for ref in _sequence(sheet.get("component_refs")) if ref in ref_map
                ],
            }
        )
    project["sheets"] = sheets

    net_map: dict[str, str] = {}
    for net in _sequence(project.get("nets")):
        if isinstance(net, dict):
            original_name = str(net.get("name", ""))
            net_map[original_name] = pseudonym.name("net", original_name, "N")

    redacted_components = []
    for component in components:
        original_ref = str(component.get("ref", ""))
        redacted_components.append(
            {
                "ref": ref_map[original_ref],
                "kind": component.get("kind", "passive"),
                "sheet_id": sheet_map.get(str(component.get("sheet_id", "")) or ""),
                "attributes": {},
                "pins": [_redact_pin(pin, net_map) for pin in _sequence(component.get("pins")) if isinstance(pin, dict)],
            }
        )
    project["components"] = redacted_components

    project["nets"] = [
        {
            "name": net_map[str(net.get("name", ""))],
            "endpoints": [
                {
                    "component": ref_map.get(str(endpoint.get("component", "")), ""),
                    "pin": str(endpoint.get("pin", "")),
                }
                for endpoint in _sequence(net.get("endpoints"))
                if isinstance(endpoint, dict)
                and str(endpoint.get("component", "")) in ref_map
            ],
        }
        for net in _sequence(project.get("nets"))
        if isinstance(net, dict)
    ]
    return result


def _redact_pin(pin: Mapping[str, Any], net_map: Mapping[str, str]) -> dict[str, Any]:
    net = pin.get("net")
    return {
        "number": str(pin.get("number", "")),
        "name": str(pin.get("name", "")),
        "functions": [str(item) for item in _sequence(pin.get("functions"))],
        "net": net_map.get(str(net)) if isinstance(net, str) and net else None,
    }


def _sequence(value: Any) -> tuple[Any, ...]:
    if isinstance(value, (list, tuple)):
        return tuple(value)
    return ()
