"""只读守卫：操作白名单、写入类调用拒绝、采集前后哈希与审计日志。

约束来源：``docs/架构与边界.md`` 第 5 节。

- 只允许一小组读取操作；``invoke`` 只能由采集器按这些操作生成脚本，CLI 不暴露任意脚本入口；
- ``openProject`` 默认拒绝，必须同时提供显式工程 UUID 与 ``--allow-project-open``；
- 任何 API 名称或脚本命中写入动词，立即拒绝并以退出码 6 结束；
- 每次 API 调用写一行 JSONL 审计，只含摘要、摘要值与状态，不含工程路径、原始返回或位号；
- 采集前后对用户指定的工程文件做哈希比对，不一致即失败（退出码 6）。
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from .errors import CaptureError
from .redact import redact_text

READ_OPERATIONS = frozenset(
    {
        "session.list",
        "api.list",
        "api.doc",
        "project.meta",
        "project.open",
        "sheet.list",
        "component.list",
        "pin.list",
        "net.list",
    }
)

WRITE_WORDS = frozenset(
    {
        "save",
        "saveas",
        "delete",
        "remove",
        "rename",
        "update",
        "modify",
        "create",
        "write",
        "import",
        "export",
        "move",
        "duplicate",
        "undo",
        "redo",
        "apply",
        "commit",
        "set",
        "add",
        "place",
        "route",
        "assign",
        "edit",
        "close",
        "quit",
        "upload",
        "sync",
        "publish",
        "clear",
        "reset",
    }
)

_WRITE_CALL_RE = re.compile(
    r"\.\s*(?:save|saveAs|delete|remove|rename|update|modify|create|write|import|export|"
    r"move|duplicate|undo|redo|apply|commit|set|add|place|route|assign|edit|close|quit|"
    r"upload|sync|publish|clear|reset)\w*\s*\(",
    re.IGNORECASE,
)
_SEGMENT_RE = re.compile(r"[^A-Za-z0-9]+|(?<=[a-z0-9])(?=[A-Z])")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def digest_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest_file(path: str | Path) -> str:
    hasher = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return "sha256:" + hasher.hexdigest()


def looks_like_write(api: str) -> bool:
    """按 camelCase / snake_case / 点分名称切分后判断是否含写入动词。"""

    return any(segment.lower() in WRITE_WORDS for segment in _SEGMENT_RE.split(api) if segment)


class AuditLog:
    """JSONL 审计：一次采集一行事件，字段全部经过日志脱敏。"""

    def __init__(self, path: str | Path, *, run_id: str, redaction: str) -> None:
        self.path = Path(path)
        self.run_id = run_id
        self.redaction = redaction

    def write(self, event: str, fields: Mapping[str, Any] | None = None) -> None:
        record: dict[str, Any] = {
            "ts": utc_now(),
            "run_id": self.run_id,
            "redaction": self.redaction,
            "event": event,
        }
        for key, value in (fields or {}).items():
            record[key] = _sanitize(value)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, sort_keys=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


@dataclass(frozen=True)
class HashCheck:
    before: str | None
    after: str | None
    status: str = "unavailable"

    @property
    def unchanged(self) -> bool:
        return self.status == "unchanged"


@dataclass
class ReadonlyGuard:
    audit: AuditLog | None = None
    project_file: str | Path | None = None
    allow_project_open: bool = False
    project_uuid: str = ""

    _before: str | None = field(default=None, init=False)
    _check: HashCheck | None = field(default=None, init=False)
    _denied: list[str] = field(default_factory=list, init=False)

    def start(self) -> None:
        if self.project_file is not None:
            self._before = self._hash_project_file()
        self.record(
            "capture_start",
            project_uuid_digest=digest_text(self.project_uuid) if self.project_uuid else "",
            project_file=digest_text(str(self.project_file)) if self.project_file else "",
            project_file_digest=self._before or "unavailable",
            allow_project_open=self.allow_project_open,
        )

    def validate(self, operation: str, api: str | None = None) -> None:
        """在生成或执行调用前校验操作与 API 名称。"""

        if operation not in READ_OPERATIONS:
            self._deny(operation, api, f"操作 {operation} 不在只读白名单内")
        if operation == "project.open":
            if not self.allow_project_open:
                self._deny(
                    operation,
                    api,
                    "openProject 默认拒绝：打开工程可能丢失客户端未保存变更",
                    code="E-404",
                )
            if not self.project_uuid.strip():
                self._deny(operation, api, "使用 openProject 必须提供显式工程 UUID", code="E-404")
        if api and looks_like_write(api):
            self._deny(operation, api, f"API {api} 命中写入动词黑名单")

    def validate_script(self, script: str) -> None:
        if _WRITE_CALL_RE.search(script):
            self._deny("invoke", None, "采集脚本命中写入类调用模式")

    def finish(self, *, raise_on_change: bool = True) -> HashCheck:
        """完成前后哈希闭环；重复调用复用首次结果，不重复写审计。"""

        check = self._check if self._check is not None else self._compute_hash_check()
        self._check = check
        if check.status == "changed" and raise_on_change:
            raise CaptureError(
                "E-403",
                "采集前后工程文件哈希不一致，已按只读约束终止",
                hint=(
                    "确认是否有其他程序或客户端写入工程；不要忽略该错误。"
                    "如需采集，请先保存并关闭写入方，或改用工程副本。"
                ),
            )
        return check

    def abort(self, error: BaseException) -> HashCheck:
        """采集失败时仍完成哈希闭环：记录 before/after 或 unavailable 原因。"""

        try:
            check = self.finish(raise_on_change=False)
        except CaptureError as hash_error:
            check = HashCheck(before=self._before, after=None, status="unavailable")
            self.record(
                "hash_check",
                status=check.status,
                before=self._before or "",
                after="",
                note=f"采集失败后无法计算哈希：{hash_error.code}",
            )
        code = getattr(error, "code", type(error).__name__)
        message = getattr(error, "message", str(error))
        self.record("capture_failed", code=code, reason=message)
        return check

    def _compute_hash_check(self) -> HashCheck:
        if self.project_file is None:
            check = HashCheck(before=None, after=None, status="unavailable")
            self.record(
                "hash_check",
                status=check.status,
                before="",
                after="",
                note="未提供 --project-file，前后哈希不可比",
            )
            return check
        after = self._hash_project_file()
        status = "unchanged" if after == self._before else "changed"
        check = HashCheck(before=self._before, after=after, status=status)
        self.record("hash_check", status=status, before=self._before or "", after=after)
        return check

    def record_call(self, label: str, result: Any) -> None:
        self.record(
            "client_call",
            operation=label,
            command=getattr(getattr(result, "command", None), "display", lambda: "")(),
            returncode=getattr(result, "returncode", None),
            stdout_digest=digest_text(getattr(result, "stdout", "") or ""),
            stderr=redact_text(getattr(result, "stderr", "") or "", 200),
        )

    def record_operation(
        self,
        *,
        operation: str,
        api: str,
        state: str,
        value_digest: str = "",
        subject_digest: str = "",
        note: str = "",
    ) -> None:
        self.record(
            "operation",
            operation=operation,
            api=api,
            state=state,
            value_digest=value_digest,
            subject_digest=subject_digest,
            note=note,
        )

    def record(self, event: str, **fields: Any) -> None:
        if self.audit is not None:
            self.audit.write(event, fields)

    @property
    def denied(self) -> tuple[str, ...]:
        return tuple(self._denied)

    def _deny(self, operation: str, api: str | None, reason: str, *, code: str = "E-401") -> None:
        self._denied.append(reason)
        self.record("guard_denied", operation=operation, api=api or "", reason=reason)
        raise CaptureError(
            code,
            f"只读守卫拒绝调用：{reason}",
            hint="本工具不提供写入能力；如确需打开工程，请显式提供 --project 与 --allow-project-open。",
        )

    def _hash_project_file(self) -> str:
        assert self.project_file is not None
        path = Path(self.project_file)
        if not path.is_file():
            raise CaptureError(
                "E-105",
                "工程文件不存在或不可读，无法建立只读哈希基线",
                hint="检查 --project-file 路径；ONLINE 工程若无本地文件，可省略该参数但将无法验证前后哈希。",
            )
        return digest_file(path)


def _sanitize(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value, 300)
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _sanitize(item) for key, item in value.items()}
    if isinstance(value, Iterable):
        return [_sanitize(item) for item in value]
    return redact_text(str(value), 300)
