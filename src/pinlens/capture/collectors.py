"""只读采集器：工程、图页、器件、引脚、网表。

接口名称**不在代码里写死**。``doc api`` 返回的真实接口清单才是唯一依据：
采集器用模式匹配在清单里解析出每个采集步骤对应的接口名，解析不到就报 E-303，
不会退回“凭记忆猜接口”。匹配规则只是候选模式，最终调用名会写入审计日志，
可用 ``pinlens doctor --record-baseline`` 记录本机清单后复核。

每次 ``invoke`` 都要求显式 ``--session <sessionId>``（由 ``session list`` 的
``status=alive`` 条目提供），脚本正文经临时 JS 文件由 ``--code-file`` 传入。
脚本只读取数据并返回 ``{ok, value}``；正文还要经过只读守卫的写入模式扫描。
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .cli_client import dumps_js_argument
from .envelope import Envelope, EnvelopeState
from .errors import CaptureError
from .readonly_guard import ReadonlyGuard, digest_text
from .version_gate import api_names_from_envelope

PROJECT_OPEN = "project.open"
PROJECT_META = "project.meta"
SHEET_LIST = "sheet.list"
COMPONENT_LIST = "component.list"
PIN_LIST = "pin.list"
NET_LIST = "net.list"

_ID_KEYS = ("id", "uuid", "token", "key", "sheetId", "componentId", "netId")
_REF_KEYS = ("ref", "designator", "reference", "name", "title")
_CONTAINER_KEYS = (
    "list",
    "items",
    "data",
    "result",
    "sheets",
    "components",
    "devices",
    "pins",
    "nets",
    "netlist",
)


@dataclass(frozen=True)
class CollectorOp:
    key: str
    label: str
    patterns: tuple[str, ...]
    required: bool = False


OPS: tuple[CollectorOp, ...] = (
    CollectorOp(
        key=PROJECT_OPEN,
        label="打开工程",
        patterns=(
            r"(?i)\b(project|design|document)\w*\.(open|load)\b",
            r"(?i)\b(open|load)\w*(project|design)\b",
        ),
    ),
    CollectorOp(
        key=PROJECT_META,
        label="工程信息",
        patterns=(
            r"(?i)\b(project|design)\w*\.(get\w*|info|meta\w*|detail\w*)\b",
            r"(?i)\bget\w*(project|design)\b",
        ),
    ),
    CollectorOp(
        key=SHEET_LIST,
        label="图页列表",
        patterns=(
            r"(?i)\bsheet\w*\.(list|all|get\w*|query)\b",
            r"(?i)\b(get|list)\w*sheets?\b",
        ),
        required=True,
    ),
    CollectorOp(
        key=COMPONENT_LIST,
        label="器件列表",
        patterns=(
            r"(?i)\b(component|device|part)\w*\.(list|all|get\w*|query)\b",
            r"(?i)\b(get|list)\w*(components?|devices?|parts?)\b",
        ),
        required=True,
    ),
    CollectorOp(
        key=PIN_LIST,
        label="引脚列表",
        patterns=(
            r"(?i)\bpin\w*\.(list|all|get\w*|query)\b",
            r"(?i)\b(get|list)\w*pins?\b",
        ),
    ),
    CollectorOp(
        key=NET_LIST,
        label="网表",
        patterns=(
            r"(?i)\b(net|netlist|wire)\w*\.(list|all|get\w*|query)\b",
            r"(?i)\b(get|list)\w*(nets?|netlist)\b",
        ),
    ),
)


@dataclass(frozen=True)
class Resolution:
    resolved: Mapping[str, str]
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class RawOp:
    key: str
    api: str
    subject: str
    state: str
    value: Any = None
    message: str = ""


@dataclass(frozen=True)
class RawCollection:
    project_uuid: str
    resolved: Mapping[str, str]
    ops: tuple[RawOp, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)

    def values(self, key: str) -> tuple[Any, ...]:
        return tuple(op.value for op in self.ops if op.key == key)

    def subjects(self, key: str) -> tuple[str, ...]:
        return tuple(op.subject for op in self.ops if op.key == key)

    def state_of(self, key: str) -> str:
        states = {op.state for op in self.ops if op.key == key}
        if not states:
            return "absent"
        if states == {EnvelopeState.EMPTY.value}:
            return EnvelopeState.EMPTY.value
        return EnvelopeState.OK.value


def build_script(api: str, args: Sequence[str] = ()) -> str:
    joined = ", ".join(args)
    return (
        "(async () => { try {"
        f" const fn = {api};"
        " if (typeof fn !== 'function') { return {ok: false, error: {code: 'API_UNAVAILABLE'}}; }"
        f" const value = await fn({joined});"
        " return {ok: true, value: value};"
        " } catch (e) { return {ok: false, error: {code: 'API_CALL_FAILED',"
        " message: String((e && e.message) || e)}}; } })()"
    )


def resolve_operations(
    api_names: Sequence[str],
    guard: ReadonlyGuard,
    *,
    allow_project_open: bool,
) -> Resolution:
    resolved: dict[str, str] = {}
    notes: list[str] = []
    for op in OPS:
        if op.key == PROJECT_OPEN and not allow_project_open:
            notes.append("project.open：默认拒绝，未解析（需 --allow-project-open）")
            continue
        chosen = None
        for pattern in op.patterns:
            candidates = sorted(name for name in api_names if re.search(pattern, name))
            for candidate in candidates:
                try:
                    guard.validate(op.key, candidate)
                except CaptureError as error:
                    if error.code in {"E-401", "E-404"}:
                        notes.append(f"{op.key}：候选 {candidate} 被只读守卫拒绝")
                        continue
                    raise
                chosen = candidate
                break
            if chosen:
                break
        if chosen:
            resolved[op.key] = chosen
        elif op.required:
            raise CaptureError(
                "E-303",
                f"无法从 doc api 清单解析出「{op.label}」接口",
                hint=(
                    "本收集器不猜测接口名。请在本机执行 pinlens doctor --record-baseline，"
                    "把 baselines/api/<版本>.json 回传后据此扩展模式表。"
                ),
            )
        elif op.key == PROJECT_OPEN:
            notes.append("project.open：已允许打开，但 doc api 清单中无匹配接口，未执行打开")
        else:
            notes.append(f"{op.key}：未解析到接口，该部分数据将标记为缺失")
    guard.record("api_resolved", resolved=resolved, notes=notes)
    return Resolution(resolved=dict(resolved), notes=tuple(notes))


def collect(
    client: Any,
    *,
    project_uuid: str,
    guard: ReadonlyGuard,
    sheet_tokens: Sequence[str] = (),
    api_names: Sequence[str] | None = None,
    allow_project_open: bool = False,
    session: str,
) -> RawCollection:
    if not project_uuid.strip():
        raise CaptureError(
            "E-401",
            "采集必须提供显式工程 UUID",
            hint="用 --project 指定工程 UUID；本工具不会按名称模糊打开工程。",
        )
    if not session:
        raise CaptureError(
            "E-104",
            "缺少会话标识，无法执行只读采集",
            hint="先运行 lceda-pro session list，取 status=alive 的 sessionId 并用 --session 指定。",
        )

    names = tuple(api_names) if api_names is not None else api_names_from_envelope(client.doc_api())
    resolution = resolve_operations(names, guard, allow_project_open=allow_project_open)
    resolved = resolution.resolved
    notes = list(resolution.notes)
    ops: list[RawOp] = []

    if allow_project_open and PROJECT_OPEN in resolved:
        ops.append(_run_op(client, guard, PROJECT_OPEN, resolved[PROJECT_OPEN], [dumps_js_argument(project_uuid)], session))

    if PROJECT_META in resolved:
        ops.append(_run_op(client, guard, PROJECT_META, resolved[PROJECT_META], [], session))
    else:
        notes.append("project.meta：缺失，工程名称将使用占位符")

    sheet_env = _run_op(client, guard, SHEET_LIST, resolved[SHEET_LIST], [dumps_js_argument(project_uuid)], session)
    ops.append(sheet_env)
    sheet_entries = entries_of(sheet_env.value)
    if sheet_env.state == EnvelopeState.EMPTY.value:
        notes.append("sheet.list：返回空数组，工程可能为空或接口语义不符")

    tokens = [token for token in sheet_tokens if token] or [
        token for token in (_token_of(entry) for entry in sheet_entries) if token
    ]
    if not tokens:
        raise CaptureError(
            "E-204",
            "无法确定图页标识：sheet.list 未返回可用标识，且未提供 --sheet",
            hint="用 --sheet 指定图页 token，或核对 sheet.list 返回结构。",
        )

    for token in tokens:
        component_op = _run_op(
            client, guard, COMPONENT_LIST, resolved[COMPONENT_LIST], [dumps_js_argument(token)], session, subject=token
        )
        ops.append(component_op)
        components = entries_of(component_op.value)
        if component_op.state == EnvelopeState.EMPTY.value:
            notes.append("component.list：图页返回空数组")

        if PIN_LIST in resolved:
            for component in components:
                component_token = _token_of(component) or _ref_of(component)
                if not component_token:
                    notes.append("pin.list：存在缺少标识的器件，已跳过其引脚采集")
                    continue
                ops.append(
                    _run_op(
                        client,
                        guard,
                        PIN_LIST,
                        resolved[PIN_LIST],
                        [dumps_js_argument(component_token)],
                        session,
                        subject=component_token,
                    )
                )
        else:
            notes.append("pin.list：接口未解析，引脚数据将标记为缺失")

        if NET_LIST in resolved:
            net_op = _run_op(
                client, guard, NET_LIST, resolved[NET_LIST], [dumps_js_argument(token)], session, subject=token
            )
            ops.append(net_op)
            if net_op.state == EnvelopeState.EMPTY.value:
                notes.append("net.list：返回空数组，网络将由引脚 net 字段反推")
        else:
            notes.append("net.list：接口未解析，网络将由引脚 net 字段反推")

    return RawCollection(
        project_uuid=project_uuid,
        resolved=dict(resolved),
        ops=tuple(ops),
        notes=tuple(notes),
    )


def entries_of(value: Any) -> tuple[Any, ...]:
    """把接口返回值归一化为条目列表；容错常见容器字段。"""

    if value is None:
        return ()
    if isinstance(value, Mapping):
        for key in _CONTAINER_KEYS:
            nested = value.get(key)
            if isinstance(nested, Sequence) and not isinstance(nested, (str, bytes)):
                return tuple(nested)
        return (value,)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return tuple(value)
    return ()


def _run_op(
    client: Any,
    guard: ReadonlyGuard,
    key: str,
    api: str,
    args: Sequence[str],
    session: str,
    *,
    subject: str = "",
) -> RawOp:
    script = build_script(api, args)
    guard.validate(key, api)
    guard.validate_script(script)
    envelope = client.invoke(script, session=session)
    _record(guard, envelope, key, api, subject)
    envelope.ensure_ok(what=key)
    return RawOp(
        key=key,
        api=api,
        subject=subject,
        state=envelope.state.value,
        value=envelope.value,
        message=envelope.message,
    )


def _record(guard: ReadonlyGuard, envelope: Envelope, key: str, api: str, subject: str) -> None:
    guard.record_operation(
        operation=key,
        api=api,
        state=envelope.state.value,
        value_digest=digest_text(_canonical(envelope.value)),
        subject_digest=digest_text(subject) if subject else "",
        note=envelope.message,
    )


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return repr(value)


def _token_of(entry: Any) -> str:
    if not isinstance(entry, Mapping):
        return ""
    for key in _ID_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _ref_of(entry: Any) -> str:
    if not isinstance(entry, Mapping):
        return ""
    for key in _REF_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def plan_lines() -> tuple[str, ...]:
    """``--dry-run`` 展示的采集步骤与接口候选模式（不含真实数据）。"""

    lines = []
    for op in OPS:
        requirement = "必需" if op.required else "可选"
        lines.append(f"  {op.key:<16}{op.label}（{requirement}）")
        for pattern in op.patterns:
            lines.append(f"      ← {pattern}")
    return tuple(lines)
