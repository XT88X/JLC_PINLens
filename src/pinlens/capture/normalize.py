"""原始采集数据 → K1 快照负载。

客户端返回结构随版本变化，这里只做**结构归一化**，不改变电气语义：

- 字段别名表覆盖常见命名（``ref`` / ``designator`` / ``reference`` 等）；
- 缺字段不编造电气事实：工程名、图页名可回退为占位符，但引脚、网络缺失会记为缺口；
- 生成结果在脱敏后必须通过 ``contracts.snapshot.parse_snapshot`` 校验，否则 E-501；
- 同一输入重复归一化，输出逐字节一致（排序 + 稳定占位符）。
"""

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..contracts.enums import SCHEMA_VERSION
from ..contracts.snapshot import ALLOWED_COMPONENT_KINDS, SchemaError, parse_snapshot
from .collectors import (
    COMPONENT_LIST,
    NET_LIST,
    PIN_LIST,
    PROJECT_META,
    SHEET_LIST,
    RawCollection,
    entries_of,
)
from .errors import CaptureError

_COMPONENT_ID_KEYS = ("id", "uuid", "token", "key", "componentId")
_REF_KEYS = ("ref", "designator", "reference", "name", "title")
_PIN_NUMBER_KEYS = ("number", "pinNumber", "pinNo", "no", "index", "id")
_PIN_NAME_KEYS = ("name", "pinName", "label", "title")
_NET_NAME_KEYS = ("name", "net", "netName", "title", "netId")
_ENDPOINT_KEYS = ("pins", "nodes", "endpoints", "connections", "members")
_FUNCTION_KEYS = ("functions", "function", "pinFunctions", "pinFunction")
_ENDPOINT_COMPONENT_KEYS = ("component", "ref", "designator", "componentRef", "componentName", "componentId")
_ENDPOINT_PIN_KEYS = ("pin", "pinNumber", "number", "pinNo")

L0_NOTE = "原始采集结果（L0）：含真实标识，禁止入库、禁止出网。"


@dataclass(frozen=True)
class NormalizedSnapshot:
    payload: dict[str, Any]
    notes: tuple[str, ...] = ()


def build_payload(raw: RawCollection, *, level: str = "L0") -> NormalizedSnapshot:
    """把采集结果转成快照负载；``level`` 只是初始标记，脱敏阶段会覆盖。"""

    notes: list[str] = []
    project_entry = _first_entry(raw.values(PROJECT_META))

    sheet_entries = _flatten(raw.values(SHEET_LIST))
    sheets, sheet_token_to_id = _build_sheets(sheet_entries, notes)

    components, ref_by_token, component_sheets = _build_components(raw, sheet_token_to_id, notes)
    pins_by_ref = _build_pins(raw, ref_by_token, notes)
    nets, claims = _build_nets(raw, pins_by_ref, notes)

    _apply_net_claims(pins_by_ref, nets, claims, notes)
    _fill_sheet_refs(sheets, component_sheets)

    project = {
        "id": _first_text(project_entry, ("id", "uuid", "projectId", "token")) or raw.project_uuid,
        "name": _first_text(project_entry, ("name", "title", "projectName")) or "采集工程",
        "sheets": sheets,
        "components": [
            {
                "ref": ref,
                "kind": components[ref]["kind"],
                "sheet_id": component_sheets.get(ref),
                "attributes": components[ref]["attributes"],
                "pins": pins_by_ref.get(ref, []),
            }
            for ref in sorted(components, key=_natural_key)
        ],
        "nets": nets,
        "frozen_inputs": {
            "frozen": False,
            "mpn_authority": {},
            "note": "采集器不冻结外部资料；型号权威值需人工冻结后才能参与明确冲突判定。",
        },
    }

    payload = {
        "schema_version": SCHEMA_VERSION,
        "fixture": {"id": "pending", "level": level, "note": L0_NOTE},
        "project": project,
    }
    return NormalizedSnapshot(payload=payload, notes=tuple(dict.fromkeys(notes)))


def finalize(payload: Mapping[str, Any]) -> dict[str, Any]:
    """写入内容摘要派生的 fixture id，使同一输入得到同一 id。"""

    result = json.loads(json.dumps(payload, ensure_ascii=False))
    digest = _digest(result.get("project", {}))
    result["fixture"]["id"] = f"capture-{digest[7:19]}"
    return result


def ensure_contract(payload: Mapping[str, Any]) -> None:
    """L2 快照必须通过 K1 schema 校验，否则说明归一化产出了不合契约的数据。"""

    try:
        parse_snapshot(payload, source="capture")
    except SchemaError as error:
        raise CaptureError(
            "E-501",
            f"归一化结果不满足 K1 快照契约：{error}",
            hint="检查采集范围是否完整，或回传脱敏后的结构摘要以便扩展归一化规则。",
        ) from error


def _build_sheets(
    entries: Sequence[Any], notes: list[str]
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    sheets: list[dict[str, Any]] = []
    token_to_id: dict[str, str] = {}
    seen: set[str] = set()
    for position, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            continue
        token = _first_text(entry, _COMPONENT_ID_KEYS + ("name",))
        sheet_id = _first_text(entry, ("id", "uuid", "token", "key")) or token or f"sheet-{position + 1}"
        if sheet_id in seen:
            notes.append("sheet.list：存在重复图页标识，已跳过重复项")
            continue
        seen.add(sheet_id)
        if token:
            token_to_id[token] = sheet_id
        token_to_id.setdefault(sheet_id, sheet_id)
        sheets.append(
            {
                "id": sheet_id,
                "name": _first_text(entry, ("name", "title")) or f"图页 {position + 1}",
                "index": _index_of(entry, position),
                "component_refs": [],
            }
        )
    if not sheets:
        notes.append("sheet.list：无可用图页条目，已按单图页处理")
        sheets.append({"id": "S1", "name": "图页 1", "index": 1, "component_refs": []})
        token_to_id["S1"] = "S1"
    return sheets, token_to_id


def _build_components(
    raw: RawCollection, sheet_token_to_id: Mapping[str, str], notes: list[str]
) -> tuple[dict[str, dict[str, Any]], dict[str, str], dict[str, str]]:
    components: dict[str, dict[str, Any]] = {}
    ref_by_token: dict[str, str] = {}
    component_sheets: dict[str, str] = {}
    for key, subject, value in _iter_values(raw, COMPONENT_LIST):
        sheet_id = sheet_token_to_id.get(subject)
        if sheet_id is None:
            notes.append("component.list：图页标识未匹配，器件图页归属标记为缺失")
        for entry in entries_of(value):
            if not isinstance(entry, Mapping):
                continue
            ref = _first_text(entry, _REF_KEYS)
            token = _first_text(entry, _COMPONENT_ID_KEYS)
            if not ref:
                notes.append("component.list：存在缺少位号的器件，已跳过")
                continue
            if ref in components:
                raise CaptureError(
                    "E-501",
                    "采集结果存在重复位号，无法生成唯一器件对象",
                    hint="确认是否跨图页重复采集了同一器件；本工具不回显位号。",
                )
            components[ref] = {
                "kind": _infer_kind(entry, ref),
                "attributes": _attributes_of(entry),
            }
            if sheet_id:
                component_sheets[ref] = sheet_id
            if token:
                ref_by_token[token] = ref
            ref_by_token.setdefault(ref, ref)
    if not components:
        notes.append("component.list：未取得任何器件，快照将为空")
    return components, ref_by_token, component_sheets


def _build_pins(
    raw: RawCollection, ref_by_token: Mapping[str, str], notes: list[str]
) -> dict[str, list[dict[str, Any]]]:
    pins_by_ref: dict[str, list[dict[str, Any]]] = {}
    seen: set[tuple[str, str]] = set()
    used: set[str] = set()
    for _key, subject, value in _iter_values(raw, PIN_LIST):
        ref = ref_by_token.get(subject)
        if not ref:
            notes.append("pin.list：引脚所属器件未匹配，已跳过该批引脚")
            continue
        used.add(ref)
        for entry in entries_of(value):
            if not isinstance(entry, Mapping):
                continue
            number = _first_text(entry, _PIN_NUMBER_KEYS)
            if not number:
                notes.append("pin.list：存在缺少引脚号的引脚，已跳过")
                continue
            if (ref, number) in seen:
                notes.append("pin.list：同一器件存在重复引脚号，已保留首个")
                continue
            seen.add((ref, number))
            name = _first_text(entry, _PIN_NAME_KEYS) or f"PIN_{number}"
            net = _net_text(entry)
            pins_by_ref.setdefault(ref, []).append(
                {
                    "number": number,
                    "name": name,
                    "functions": _functions_of(entry),
                    "net": net or None,
                }
            )
    for ref in ref_by_token.values():
        if ref not in used:
            notes.append("pin.list：存在未采集到引脚的器件")
    for pins in pins_by_ref.values():
        pins.sort(key=lambda pin: _natural_key(pin["number"]))
    return pins_by_ref


def _build_nets(
    raw: RawCollection,
    pins_by_ref: Mapping[str, Sequence[Mapping[str, Any]]],
    notes: list[str],
) -> tuple[list[dict[str, Any]], dict[tuple[str, str], str]]:
    claims: dict[tuple[str, str], str] = {}
    endpoints: dict[str, dict[tuple[str, str], None]] = {}
    pin_numbers = {ref: {pin["number"] for pin in pins} for ref, pins in pins_by_ref.items()}

    for _key, _subject, value in _iter_values(raw, NET_LIST):
        for entry in entries_of(value):
            if not isinstance(entry, Mapping):
                continue
            net_name = _first_text(entry, _NET_NAME_KEYS)
            if not net_name:
                notes.append("net.list：存在缺少网络名的条目，已跳过")
                continue
            for endpoint in _endpoints_of(entry):
                ref = _first_text(endpoint, _ENDPOINT_COMPONENT_KEYS)
                pin = _first_text(endpoint, _ENDPOINT_PIN_KEYS)
                _claim(claims, endpoints, net_name, ref, pin, pin_numbers, notes)

    for ref, pins in pins_by_ref.items():
        for pin in pins:
            net_name = pin.get("net")
            if not isinstance(net_name, str) or not net_name:
                continue
            key = (ref, pin["number"])
            if key in claims:
                if claims[key] != net_name:
                    notes.append("net.list：引脚 net 字段与网表连接冲突，以网表为准")
                    pin["net"] = claims[key]
                continue
            _claim(claims, endpoints, net_name, ref, pin["number"], pin_numbers, notes)

    nets: list[dict[str, Any]] = []
    for net_name in sorted(endpoints, key=_natural_key):
        members = sorted(endpoints[net_name], key=lambda item: (_natural_key(item[0]), _natural_key(item[1])))
        if not members:
            continue
        nets.append(
            {
                "name": net_name,
                "endpoints": [{"component": ref, "pin": pin} for ref, pin in members],
            }
        )
    if not nets:
        notes.append("net.list：未取得任何网络，网表为空")
    return nets, claims


def _claim(
    claims: dict[tuple[str, str], str],
    endpoints: dict[str, dict[tuple[str, str], None]],
    net_name: str,
    ref: str,
    pin: str,
    pin_numbers: Mapping[str, set[str]],
    notes: list[str],
) -> None:
    if not ref or not pin:
        notes.append("net.list：存在缺少器件或引脚的网络端点，已丢弃")
        return
    if ref not in pin_numbers:
        notes.append("net.list：端点引用了未采集的器件，已丢弃")
        return
    if pin not in pin_numbers[ref]:
        notes.append("net.list：端点引用了未采集的引脚，已丢弃")
        return
    key = (ref, pin)
    existing = claims.get(key)
    if existing is not None and existing != net_name:
        notes.append("net.list：同一引脚被多个网络引用，已保留首个")
        return
    claims[key] = net_name
    endpoints.setdefault(net_name, {})[key] = None


def _apply_net_claims(
    pins_by_ref: Mapping[str, list[dict[str, Any]]],
    nets: Sequence[Mapping[str, Any]],
    claims: Mapping[tuple[str, str], str],
    notes: list[str],
) -> None:
    net_names = {str(net["name"]) for net in nets}
    for ref, pins in pins_by_ref.items():
        for pin in pins:
            claimed = claims.get((ref, pin["number"]))
            if claimed is not None:
                pin["net"] = claimed
            elif pin.get("net") and pin["net"] not in net_names:
                notes.append("net.list：引脚 net 字段未出现在网表中，已清空以避免悬空引用")
                pin["net"] = None


def _fill_sheet_refs(
    sheets: Sequence[dict[str, Any]], component_sheets: Mapping[str, str]
) -> None:
    by_id = {str(sheet["id"]): sheet for sheet in sheets}
    for ref, sheet_id in component_sheets.items():
        sheet = by_id.get(sheet_id)
        if sheet is not None:
            sheet.setdefault("component_refs", []).append(ref)
    for sheet in sheets:
        sheet["component_refs"] = sorted(set(sheet.get("component_refs", [])), key=_natural_key)


def _iter_values(raw: RawCollection, key: str):
    for op in raw.ops:
        if op.key == key:
            yield op.key, op.subject, op.value


def _first_entry(values: Sequence[Any]) -> Mapping[str, Any]:
    for value in values:
        entries = entries_of(value)
        for entry in entries:
            if isinstance(entry, Mapping):
                return entry
    return {}


def _flatten(values: Sequence[Any]) -> tuple[Any, ...]:
    collected: list[Any] = []
    for value in values:
        collected.extend(entries_of(value))
    return tuple(collected)


def _first_text(entry: Mapping[str, Any], keys: Sequence[str]) -> str:
    if not isinstance(entry, Mapping):
        return ""
    for key in keys:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _net_text(entry: Mapping[str, Any]) -> str:
    value = entry.get("net")
    if isinstance(value, Mapping):
        return _first_text(value, _NET_NAME_KEYS)
    text = _first_text(entry, ("net", "netName", "network"))
    return text


def _functions_of(entry: Mapping[str, Any]) -> list[str]:
    functions: list[str] = []
    for key in _FUNCTION_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            functions.append(value.strip().lower())
        elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            functions.extend(str(item).strip().lower() for item in value if str(item).strip())
    return sorted(set(functions))


def _attributes_of(entry: Mapping[str, Any]) -> dict[str, str]:
    attributes: dict[str, str] = {}
    for key in ("attributes", "props", "properties", "attr"):
        value = entry.get(key)
        if isinstance(value, Mapping):
            for name, item in value.items():
                if isinstance(item, str):
                    attributes[str(name)] = item
                elif isinstance(item, (int, float)) and not isinstance(item, bool):
                    attributes[str(name)] = str(item)
    for key in ("mpn", "mpn_mounted"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            attributes[key] = value.strip()
    return attributes


def _index_of(entry: Mapping[str, Any], fallback: int) -> int:
    value = entry.get("index")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return fallback + 1


def _infer_kind(entry: Mapping[str, Any], ref: str) -> str:
    declared = entry.get("kind")
    if isinstance(declared, str) and declared.lower() in ALLOWED_COMPONENT_KINDS:
        return declared.lower()
    prefix_match = re.match(r"[A-Za-z]+", ref)
    prefix = prefix_match.group(0).upper() if prefix_match else ""
    if prefix.startswith("U") or prefix.startswith("IC"):
        return "ic"
    if prefix.startswith(("J", "CN", "CON")):
        return "connector"
    return "passive"


def _endpoints_of(entry: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    for key in _ENDPOINT_KEYS:
        value = entry.get(key)
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            return tuple(item for item in value if isinstance(item, Mapping))
    return ()


def _natural_key(value: str) -> tuple[Any, ...]:
    return tuple(int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", str(value)))


def _digest(value: Any) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
