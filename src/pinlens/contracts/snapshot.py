"""快照解析与 schema 校验。

快照是离线审查的唯一输入。解析阶段只做结构校验，不做任何电气判断。
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .enums import SCHEMA_VERSION
from .models import (
    Component,
    FrozenInputs,
    Net,
    NetEndpoint,
    Pin,
    Project,
    Sheet,
)
from .provenance import Completeness, Provenance

ALLOWED_COMPONENT_KINDS = frozenset({"ic", "connector", "passive"})
ALLOWED_LEVELS = frozenset({"L2"})


class SchemaError(ValueError):
    """快照不符合 K1 数据契约。"""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}：{message}")
        self.path = path


@dataclass(frozen=True)
class Snapshot:
    schema_version: str
    fixture_id: str
    fixture_level: str
    fixture_note: str
    project: Project
    input_digest: str


def load_snapshot(path: str | Path) -> Snapshot:
    snapshot_path = Path(path)
    try:
        text = snapshot_path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise SchemaError(str(path), "快照文件不存在") from error
    except OSError as error:
        raise SchemaError(str(path), f"快照文件无法读取：{error.strerror or error}") from error
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise SchemaError(str(path), f"JSON 解析失败：{error.msg}（第 {error.lineno} 行）") from error
    return parse_snapshot(payload, source=str(snapshot_path))


def parse_snapshot(payload: Any, source: str = "<memory>") -> Snapshot:
    root = _mapping(payload, "$")
    schema_version = _text(root, "schema_version", "$")
    if schema_version != SCHEMA_VERSION:
        raise SchemaError("$.schema_version", f"期望 {SCHEMA_VERSION}，实际 {schema_version}")

    fixture = _mapping(_get(root, "fixture", "$"), "$.fixture")
    fixture_id = _text(fixture, "id", "$.fixture")
    fixture_level = _text(fixture, "level", "$.fixture")
    if fixture_level not in ALLOWED_LEVELS:
        raise SchemaError(
            "$.fixture.level",
            f"仅接受 L2 脱敏夹具，实际为 {fixture_level}；L0/L1 数据不得进入审查管线",
        )
    fixture_note = _optional_text(fixture, "note", "$.fixture") or ""

    project_payload = _mapping(_get(root, "project", "$"), "$.project")
    project = _build_project(project_payload, "$.project", source)

    return Snapshot(
        schema_version=schema_version,
        fixture_id=fixture_id,
        fixture_level=fixture_level,
        fixture_note=fixture_note,
        project=project,
        input_digest=_digest(payload),
    )


def _build_project(payload: Mapping[str, Any], path: str, source: str) -> Project:
    project_id = _text(payload, "id", path)
    project_name = _text(payload, "name", path)

    sheets_payload = _sequence(_get(payload, "sheets", path), f"{path}.sheets")
    components_payload = _sequence(_get(payload, "components", path), f"{path}.components")
    nets_payload = _sequence(_get(payload, "nets", path), f"{path}.nets")

    sheets = tuple(
        _build_sheet(_mapping(item, f"{path}.sheets[{index}]"), f"{path}.sheets[{index}]")
        for index, item in enumerate(sheets_payload)
    )
    components = tuple(
        _build_component(_mapping(item, f"{path}.components[{index}]"), f"{path}.components[{index}]")
        for index, item in enumerate(components_payload)
    )
    nets = tuple(
        _build_net(_mapping(item, f"{path}.nets[{index}]"), f"{path}.nets[{index}]")
        for index, item in enumerate(nets_payload)
    )
    frozen_inputs = _build_frozen_inputs(
        _mapping(_get(payload, "frozen_inputs", path), f"{path}.frozen_inputs"),
        f"{path}.frozen_inputs",
    )

    _ensure_unique((sheet.id for sheet in sheets), f"{path}.sheets", "图页 id")
    _ensure_unique((component.ref for component in components), f"{path}.components", "器件位号")
    _ensure_unique((net.name for net in nets), f"{path}.nets", "网络名")

    sheet_ids = {sheet.id for sheet in sheets}
    for sheet in sheets:
        for ref in sheet.component_refs:
            if not any(component.ref == ref for component in components):
                raise SchemaError(f"{path}.sheets[{sheet.id}].component_refs", f"引用了不存在的器件 {ref}")
    for component in components:
        if component.sheet_id is not None and component.sheet_id not in sheet_ids:
            raise SchemaError(
                f"{path}.components[{component.ref}].sheet_id", f"引用了不存在的图页 {component.sheet_id}"
            )

    _validate_nets(components, nets, path)

    return Project(
        id=project_id,
        name=project_name,
        sheets=sheets,
        components=components,
        nets=nets,
        frozen_inputs=frozen_inputs,
        provenance=Provenance(kind="fixture", source=source, reference="project", frozen=True),
        completeness=_completeness(
            ("id", "name", "sheets", "components", "nets"),
            {
                "id": bool(project_id),
                "name": bool(project_name),
                "sheets": bool(sheets),
                "components": bool(components),
                "nets": bool(nets),
            },
        ),
    )


def _build_sheet(payload: Mapping[str, Any], path: str) -> Sheet:
    sheet_id = _text(payload, "id", path)
    name = _text(payload, "name", path)
    index = _integer(payload, "index", path)
    refs = tuple(
        _as_text(item, f"{path}.component_refs[{position}]")
        for position, item in enumerate(_optional_sequence(payload, "component_refs", path))
    )
    return Sheet(
        id=sheet_id,
        name=name,
        index=index,
        component_refs=refs,
        provenance=Provenance(kind="fixture", source="snapshot", reference=path),
        completeness=_completeness(
            ("id", "name", "index"),
            {"id": True, "name": True, "index": True},
        ),
    )


def _build_component(payload: Mapping[str, Any], path: str) -> Component:
    ref = _text(payload, "ref", path)
    kind = _text(payload, "kind", path)
    if kind not in ALLOWED_COMPONENT_KINDS:
        raise SchemaError(
            f"{path}.kind",
            f"未知器件类型 {kind}，允许值：{', '.join(sorted(ALLOWED_COMPONENT_KINDS))}",
        )
    raw_attributes = _mapping(_optional_mapping(payload, "attributes", path), f"{path}.attributes")
    attributes: dict[str, str] = {}
    for key, value in raw_attributes.items():
        attributes[str(key)] = _as_text(value, f"{path}.attributes.{key}")
    pins = tuple(
        _build_pin(_mapping(item, f"{path}.pins[{index}]"), f"{path}.pins[{index}]")
        for index, item in enumerate(_sequence(_get(payload, "pins", path), f"{path}.pins"))
    )
    _ensure_unique((pin.number for pin in pins), f"{path}.pins", "引脚号")
    sheet_id = _optional_text(payload, "sheet_id", path)

    return Component(
        ref=ref,
        kind=kind,
        attributes=attributes,
        pins=pins,
        sheet_id=sheet_id,
        provenance=Provenance(kind="fixture", source="snapshot", reference=path),
        completeness=_completeness(
            ("ref", "kind", "pins"),
            {"ref": True, "kind": True, "pins": bool(pins)},
        ),
    )


def _build_pin(payload: Mapping[str, Any], path: str) -> Pin:
    number = _text(payload, "number", path)
    name = _text(payload, "name", path)
    functions = tuple(
        _as_text(item, f"{path}.functions[{position}]").lower()
        for position, item in enumerate(_optional_sequence(payload, "functions", path))
    )
    net = _optional_text(payload, "net", path)
    return Pin(
        number=number,
        name=name,
        functions=functions,
        net=net,
        provenance=Provenance(kind="fixture", source="snapshot", reference=path),
        completeness=_completeness(
            ("number", "name"),
            {"number": True, "name": True},
        ),
    )


def _build_net(payload: Mapping[str, Any], path: str) -> Net:
    name = _text(payload, "name", path)
    endpoints = tuple(
        _build_endpoint(_mapping(item, f"{path}.endpoints[{index}]"), f"{path}.endpoints[{index}]")
        for index, item in enumerate(_sequence(_get(payload, "endpoints", path), f"{path}.endpoints"))
    )
    return Net(
        name=name,
        endpoints=endpoints,
        provenance=Provenance(kind="fixture", source="snapshot", reference=path),
        completeness=_completeness(
            ("name", "endpoints"),
            {"name": True, "endpoints": bool(endpoints)},
        ),
    )


def _build_endpoint(payload: Mapping[str, Any], path: str) -> NetEndpoint:
    return NetEndpoint(
        component=_text(payload, "component", path),
        pin=_text(payload, "pin", path),
    )


def _build_frozen_inputs(payload: Mapping[str, Any], path: str) -> FrozenInputs:
    frozen = bool(payload.get("frozen", False))
    raw_authority = _optional_mapping(payload, "mpn_authority", path)
    authority: dict[str, str] = {}
    for ref, value in raw_authority.items():
        authority[str(ref)] = _as_text(value, f"{path}.mpn_authority.{ref}")
    note = _optional_text(payload, "note", path) or ""
    return FrozenInputs(
        mpn_authority=authority,
        frozen=frozen,
        note=note,
        provenance=Provenance(
            kind="frozen_input",
            source="snapshot:frozen_inputs",
            reference=path,
            frozen=frozen,
        ),
    )


def _validate_nets(
    components: Sequence[Component], nets: Sequence[Net], path: str
) -> None:
    net_names = {net.name for net in nets}
    endpoints_seen: set[tuple[str, str]] = set()
    for net in nets:
        for endpoint in net.endpoints:
            component = _find_component(components, endpoint.component)
            if component is None:
                raise SchemaError(
                    f"{path}.nets[{net.name}]", f"端点引用了不存在的器件 {endpoint.component}"
                )
            pin = component.pin(endpoint.pin)
            if pin is None:
                raise SchemaError(
                    f"{path}.nets[{net.name}]",
                    f"端点引用了 {endpoint.component} 不存在的引脚 {endpoint.pin}",
                )
            key = (endpoint.component, endpoint.pin)
            if key in endpoints_seen:
                raise SchemaError(f"{path}.nets[{net.name}]", f"端点重复：{endpoint.label()}")
            endpoints_seen.add(key)
            if pin.net != net.name:
                raise SchemaError(
                    f"{path}.nets[{net.name}]",
                    f"端点 {endpoint.label()} 的 net 字段为 {pin.net!r}，与所在网络不一致",
                )

    for component in components:
        for pin in component.pins:
            if pin.net is None:
                continue
            if pin.net not in net_names:
                raise SchemaError(
                    f"{path}.components[{component.ref}].pins[{pin.number}].net",
                    f"引用了不存在的网络 {pin.net}",
                )
            net = next(item for item in nets if item.name == pin.net)
            if not any(
                endpoint.component == component.ref and endpoint.pin == pin.number
                for endpoint in net.endpoints
            ):
                raise SchemaError(
                    f"{path}.components[{component.ref}].pins[{pin.number}].net",
                    f"网络 {pin.net} 的端点列表未包含该引脚",
                )


def _find_component(components: Sequence[Component], ref: str) -> Component | None:
    for component in components:
        if component.ref == ref:
            return component
    return None


def _digest(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _ensure_unique(values: Iterable[str], path: str, label: str) -> None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            raise SchemaError(path, f"{label}重复：{value}")
        seen.add(value)


def _completeness(required: Sequence[str], provided: Mapping[str, bool]) -> Completeness:
    return Completeness.of(
        required,
        [field for field, filled in provided.items() if filled],
    )


def _get(payload: Mapping[str, Any], key: str, path: str) -> Any:
    if key not in payload:
        raise SchemaError(f"{path}.{key}", "缺少必填字段")
    return payload[key]


def _mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise SchemaError(path, "期望 JSON 对象")
    return value


def _sequence(value: Any, path: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise SchemaError(path, "期望 JSON 数组")
    return value


def _optional_mapping(payload: Mapping[str, Any], key: str, path: str) -> Mapping[str, Any]:
    if key not in payload or payload[key] is None:
        return {}
    return _mapping(payload[key], f"{path}.{key}")


def _optional_sequence(payload: Mapping[str, Any], key: str, path: str) -> Sequence[Any]:
    if key not in payload or payload[key] is None:
        return ()
    return _sequence(payload[key], f"{path}.{key}")


def _text(payload: Mapping[str, Any], key: str, path: str) -> str:
    value = _as_text(_get(payload, key, path), f"{path}.{key}")
    if not value:
        raise SchemaError(f"{path}.{key}", "不得为空")
    return value


def _optional_text(payload: Mapping[str, Any], key: str, path: str) -> str | None:
    if key not in payload or payload[key] is None:
        return None
    return _as_text(payload[key], f"{path}.{key}")


def _integer(payload: Mapping[str, Any], key: str, path: str) -> int:
    value = _get(payload, key, path)
    if isinstance(value, bool) or not isinstance(value, int):
        raise SchemaError(f"{path}.{key}", "期望整数")
    return value


def _as_text(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise SchemaError(path, "期望字符串")
    return value
