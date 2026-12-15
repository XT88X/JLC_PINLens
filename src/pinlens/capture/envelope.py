"""客户端返回信封：顶层 ``ok`` 与 ``value`` 业务结果双层校验。

嘉立创 EDA 专业版 CLI 的返回值分两层：

1. 顶层信封 ``{"ok": true|false, "value": ...}``：``ok=false`` 表示命令本身失败；
2. ``value`` 内部还有业务结果：扩展脚本可能返回 ``{ok: false, error: ...}``，
   或返回 ``status=failed`` 等业务失败标记。

本模块把四种情况区分开，禁止把“命令跑通”当成“业务成功”：

| 状态 | 含义 | 对应错误码 |
|---|---|---|
| ``ok`` | 双层都通过 | — |
| ``empty`` | 结构合法但 value 为空（空数组 / null） | E-204（需要非空时） |
| ``top_level_failure`` | 顶层 ``ok=false`` | E-202 |
| ``business_failure`` | ``value`` 内业务失败 | E-203 |

无法解析为 JSON 为 E-201，结构不是对象、缺 ``ok`` 或类型不符为 E-205。

识别 ``value`` 业务结果的字段是**假设契约**，不是客户端文档保证：``ok`` / ``success``
（布尔）、``status``（字符串）、``error`` / ``errorCode`` / ``errCode`` /
``errorMessage``（真值）。首次在真机使用时请用 ``pinlens doctor --record-baseline``
记录真实返回，再核对本表；未识别的字段一律记录为“无法确认业务结果”，不猜测成功。
"""

import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Sequence

from .errors import CaptureError
from .redact import redact_text

TOP_OK_KEY = "ok"
VALUE_KEY = "value"

FAILURE_STATUS = frozenset({"error", "failed", "fail", "failure", "denied", "invalid", "rejected"})
SUCCESS_STATUS = frozenset({"ok", "success", "succeeded", "done", "finished", "pass"})
BOOLEAN_BUSINESS_KEYS = ("ok", "success")
ERROR_KEYS = ("error", "errorCode", "errCode", "errorMessage")
MESSAGE_KEYS = ("message", "msg", "errorMessage", "reason", "detail", "error", "err")


class EnvelopeState(str, Enum):
    OK = "ok"
    EMPTY = "empty"
    TOP_LEVEL_FAILURE = "top_level_failure"
    BUSINESS_FAILURE = "business_failure"


@dataclass(frozen=True)
class Envelope:
    state: EnvelopeState
    value: Any = None
    message: str = ""
    payload: Mapping[str, Any] = field(default_factory=dict)
    recognized: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.state in {EnvelopeState.OK, EnvelopeState.EMPTY}

    def ensure_ok(self, *, what: str = "客户端返回") -> "Envelope":
        if self.state is EnvelopeState.TOP_LEVEL_FAILURE:
            raise CaptureError(
                "E-202",
                f"{what} 顶层 ok=false：{self.message or '未提供错误说明'}",
                hint="检查客户端是否已登录、为 ONLINE 模式，以及命令参数是否正确。",
            )
        if self.state is EnvelopeState.BUSINESS_FAILURE:
            raise CaptureError(
                "E-203",
                f"{what} value 业务失败：{self.message or '未提供错误说明'}",
                hint="查看 pinlens doctor --record-baseline 记录的真实返回，确认接口语义。",
            )
        return self


def parse_envelope(text: str, *, what: str = "客户端返回") -> Envelope:
    """把 stdout 解析为信封；不判断业务值类型，只做双层状态判定。"""

    payload = extract_json(text, what=what)
    if not isinstance(payload, Mapping):
        raise CaptureError(
            "E-205",
            f"{what} 不是 JSON 对象，实际为 {type(payload).__name__}",
            hint="确认客户端输出格式；用 doctor --record-baseline 记录真实返回后再核对解析假设。",
        )
    if TOP_OK_KEY not in payload:
        raise CaptureError(
            "E-205",
            f"{what} 缺少顶层 {TOP_OK_KEY} 字段",
            hint="该输出不符合 ok/value 信封契约，请先记录真实返回格式。",
        )
    top_ok = payload[TOP_OK_KEY]
    if not isinstance(top_ok, bool):
        raise CaptureError("E-205", f"{what} 顶层 {TOP_OK_KEY} 不是布尔值")

    if not top_ok:
        message = _message_of(payload) or _message_of(payload.get(VALUE_KEY))
        return Envelope(
            state=EnvelopeState.TOP_LEVEL_FAILURE,
            value=None,
            message=redact_text(message),
            payload=payload,
        )

    if VALUE_KEY not in payload:
        raise CaptureError("E-205", f"{what} 缺少 {VALUE_KEY} 字段")

    value = payload[VALUE_KEY]
    state, message, recognized = _business_state(value)
    return Envelope(
        state=state,
        value=value,
        message=redact_text(message),
        payload=payload,
        recognized=recognized,
    )


def extract_json(text: str, *, what: str = "客户端返回") -> Any:
    """从 stdout 中提取 JSON；允许日志行出现在 JSON 之前或之后。"""

    stripped = (text or "").strip()
    if not stripped:
        raise CaptureError(
            "E-201",
            f"{what} 为空，无法解析 JSON",
            hint="确认客户端已启动；用 doctor 检查 session list 是否有输出。",
        )
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    for line in reversed(stripped.splitlines()):
        candidate = line.strip()
        if not candidate.startswith(("{", "[")):
            continue
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue

    for candidate in _brace_candidates(stripped):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue

    raise CaptureError(
        "E-201",
        f"{what} 不是可解析的 JSON（{len(stripped)} 字节）",
        hint="客户端可能输出表格或日志文本；用 doctor --record-baseline 记录真实输出后再调整解析。",
    )


def require_value(envelope: Envelope, *, what: str = "客户端返回") -> Any:
    envelope.ensure_ok(what=what)
    if envelope.state is EnvelopeState.EMPTY:
        raise CaptureError("E-204", f"{what} 的 value 为空（空数组或 null）")
    return envelope.value


def require_mapping(envelope: Envelope, *, what: str = "客户端返回") -> Mapping[str, Any]:
    value = require_value(envelope, what=what)
    if not isinstance(value, Mapping):
        raise CaptureError("E-205", f"{what} 的 value 不是 JSON 对象")
    return value


def require_list(envelope: Envelope, *, what: str = "客户端返回") -> Sequence[Any]:
    envelope.ensure_ok(what=what)
    if envelope.state is EnvelopeState.EMPTY:
        raise CaptureError("E-204", f"{what} 的 value 是空数组")
    value = envelope.value
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise CaptureError("E-205", f"{what} 的 value 不是 JSON 数组")
    if not value:
        raise CaptureError("E-204", f"{what} 的 value 是空数组")
    return value


def _business_state(value: Any) -> tuple[EnvelopeState, str, tuple[str, ...]]:
    if value is None:
        return EnvelopeState.EMPTY, "", ()
    if isinstance(value, Mapping):
        recognized: list[str] = []
        for key in BOOLEAN_BUSINESS_KEYS:
            flag = value.get(key)
            if isinstance(flag, bool):
                recognized.append(key)
                if not flag:
                    return EnvelopeState.BUSINESS_FAILURE, _message_of(value), tuple(recognized)
        status = value.get("status")
        if isinstance(status, str):
            normalized = status.strip().lower()
            if normalized in FAILURE_STATUS:
                return (
                    EnvelopeState.BUSINESS_FAILURE,
                    _message_of(value) or f"status={status}",
                    tuple(recognized + ["status"]),
                )
            if normalized in SUCCESS_STATUS:
                recognized.append("status")
        for key in ERROR_KEYS:
            error = value.get(key)
            if error:
                return (
                    EnvelopeState.BUSINESS_FAILURE,
                    _message_of(value) or str(error),
                    tuple(recognized + [key]),
                )
        if not value:
            return EnvelopeState.EMPTY, "", tuple(recognized)
        return EnvelopeState.OK, "", tuple(recognized)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        if not value:
            return EnvelopeState.EMPTY, "", ()
        return EnvelopeState.OK, "", ()
    return EnvelopeState.OK, "", ()


def _message_of(value: Any) -> str:
    if isinstance(value, Mapping):
        for key in MESSAGE_KEYS:
            message = value.get(key)
            if isinstance(message, str) and message.strip():
                return message.strip()
            if isinstance(message, Mapping):
                nested = _message_of(message)
                if nested:
                    return nested
    return ""


def _brace_candidates(text: str) -> tuple[str, ...]:
    candidates: list[str] = []
    depth = 0
    start: int | None = None
    for index, char in enumerate(text):
        if char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                candidates.append(text[start : index + 1])
                start = None
    return tuple(reversed(candidates))
