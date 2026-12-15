"""嘉立创 EDA 专业版 CLI 客户端封装。

真实接口事实（本机实测，2026-12）：

- ``lceda-pro --version`` **不存在**，返回 ``UNKNOWN_FLAG``；版本只能从
  ``session list`` 的 ``value[].title`` 解析，形如 ``V4.1.128``。
- ``session list`` 返回 ``value`` 数组，字段包括 ``sessionId`` / ``status`` /
  ``title`` / ``headless`` / ``origin`` / ``path`` / ``renderId``；
  ``status=alive`` 表示会话可用，**没有 ONLINE 字段**。
- ``invoke`` 的真实参数面：``--session``、``--code``、``--fn``、``--args``、
  ``--ext-uuid``、``--timeout``、``--code-file``；没有 ``--script``。
  大段源码走 ``--code-file``（临时 JS 文件），``--code`` 仅用于小片段。

因此本模块只封装三条命令：

| 命令 | 用途 |
|---|---|
| ``lceda-pro session list`` | 会话探测；取 sessionId 与版本 |
| ``lceda-pro invoke --session <id> --ext-uuid eda --code-file <path> --args <json> --timeout <ms>`` | 执行采集脚本 |
| ``lceda-pro doc api`` | 查询接口清单；额外参数可配置，不写死未知参数 |

可配置项：

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| ``PINLENS_LCEDA_EXE`` | ``lceda-pro``（走 PATH） | 客户端可执行文件 |
| ``PINLENS_LCEDA_CODE_MODE`` | ``file`` | ``file`` 用 ``--code-file``；``code`` 用 ``--code``（仅小片段） |
| ``PINLENS_LCEDA_INVOKE_TIMEOUT_MS`` | ``60000`` | 传给 invoke 的 ``--timeout``（毫秒） |
| ``PINLENS_LCEDA_DOC_API_ARGS`` | 空 | 追加给 ``doc api`` 的参数，如 ``--json`` |
| ``PINLENS_LCEDA_TIMEOUT`` | ``60`` | 单条本地命令超时秒数 |
| ``PINLENS_LCEDA_ENCODING`` | ``utf-8`` | 输出解码；Windows 控制台异常时可改 ``gbk`` |
"""

import json
import os
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .envelope import Envelope, parse_envelope
from .errors import CaptureError
from .redact import redact_text

DEFAULT_EXE = "lceda-pro"
DEFAULT_TIMEOUT = 60.0
DEFAULT_INVOKE_TIMEOUT_MS = 60000
DEFAULT_CODE_MODE = "file"
CODE_MAX_CHARS = 4000
EXT_UUID = "eda"

EXE_ENV = "PINLENS_LCEDA_EXE"
CODE_MODE_ENV = "PINLENS_LCEDA_CODE_MODE"
INVOKE_TIMEOUT_ENV = "PINLENS_LCEDA_INVOKE_TIMEOUT_MS"
DOC_API_ARGS_ENV = "PINLENS_LCEDA_DOC_API_ARGS"
TIMEOUT_ENV = "PINLENS_LCEDA_TIMEOUT"
ENCODING_ENV = "PINLENS_LCEDA_ENCODING"

INVOKE_FLAGS = frozenset(
    {"--session", "--code", "--fn", "--args", "--ext-uuid", "--timeout", "--code-file"}
)
SESSION_ID_KEYS = ("sessionId", "session_id", "id", "session", "uuid")
SESSION_CONTAINER_KEYS = ("sessions", "list", "items", "data", "result")

Runner = Callable[[Sequence[str], float], Any]


@dataclass(frozen=True)
class ClientCommand:
    argv: tuple[str, ...]
    display_argv: tuple[str, ...] | None = None

    def display(self) -> str:
        """脱敏后的命令展示：会话 id、脚本与 args 都不进日志。"""

        parts = self.display_argv if self.display_argv is not None else self.argv
        return " ".join(parts)


@dataclass(frozen=True)
class CommandResult:
    command: ClientCommand
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class SessionInfo:
    id: str
    title: str = ""
    status: str = ""
    headless: bool = False
    origin: str = ""

    @property
    def alive(self) -> bool:
        return self.status.strip().lower() == "alive"

    @property
    def mode(self) -> str:
        """session list 没有 ONLINE 字段，一律标记为未验证。"""

        return "unverified"


@dataclass(frozen=True)
class ClientConfig:
    executable: str | None
    timeout: float
    encoding: str
    code_mode: str
    invoke_timeout_ms: int
    doc_api_args: tuple[str, ...]

    @classmethod
    def from_sources(
        cls,
        executable: str | None,
        env: Mapping[str, str],
        timeout: float | None = None,
    ) -> "ClientConfig":
        raw_timeout = env.get(TIMEOUT_ENV, "").strip()
        code_mode = (env.get(CODE_MODE_ENV, "").strip().lower() or DEFAULT_CODE_MODE)
        if code_mode not in {"file", "code"}:
            code_mode = DEFAULT_CODE_MODE
        return cls(
            executable=executable or env.get(EXE_ENV, "").strip() or None,
            timeout=timeout if timeout is not None else _positive_float(raw_timeout, DEFAULT_TIMEOUT),
            encoding=env.get(ENCODING_ENV, "").strip() or "utf-8",
            code_mode=code_mode,
            invoke_timeout_ms=_positive_int(
                env.get(INVOKE_TIMEOUT_ENV, "").strip(), DEFAULT_INVOKE_TIMEOUT_MS
            ),
            doc_api_args=tuple(shlex.split(env.get(DOC_API_ARGS_ENV, ""))),
        )


class LcedaClient:
    """只读命令封装。所有命令执行结果都会回调 ``observer`` 以便写审计日志。"""

    def __init__(
        self,
        executable: str | None = None,
        *,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
        runner: Runner | None = None,
        observer: Callable[[str, CommandResult], None] | None = None,
        cwd: str | os.PathLike[str] | None = None,
    ) -> None:
        self._env = dict(os.environ) if env is None else dict(env)
        self._config = ClientConfig.from_sources(executable, self._env, timeout=timeout)
        self._runner: Runner = runner or partial(
            _default_runner, encoding=self._config.encoding
        )
        self._observer = observer
        self._cwd = str(cwd) if cwd is not None else None
        self._resolved_exe: str | None = None

    @property
    def config(self) -> ClientConfig:
        return self._config

    @property
    def executable_hint(self) -> str:
        return self._config.executable or DEFAULT_EXE

    def resolve_executable(self) -> str:
        if self._resolved_exe:
            return self._resolved_exe
        candidate = self._config.executable
        resolved = _which(candidate, self._env) if candidate else _which(DEFAULT_EXE, self._env)
        if not resolved:
            raise CaptureError(
                "E-101",
                f"未找到嘉立创 EDA 专业版 CLI：{candidate or DEFAULT_EXE}",
                hint=(
                    "确认客户端已安装并启动，然后用 --lceda-exe 指定完整路径，"
                    "或设置环境变量 PINLENS_LCEDA_EXE。"
                ),
            )
        self._resolved_exe = resolved
        return resolved

    def session_list(self) -> Envelope:
        return self._call(("session", "list"), "lceda-pro session list")

    def doc_api(self, name: str | None = None) -> Envelope:
        args = ["doc", "api", *self._config.doc_api_args]
        label = f"lceda-pro doc api {name}" if name else "lceda-pro doc api"
        if name:
            args.append(name)
        return self._call(tuple(args), label)

    def invoke(
        self,
        script: str,
        *,
        session: str,
        args: Mapping[str, Any] | None = None,
        timeout_ms: int | None = None,
        code_mode: str | None = None,
    ) -> Envelope:
        """执行采集脚本。

        ``session`` 必填：多开客户端时不能猜测目标会话。大段源码写临时文件后
        通过 ``--code-file`` 传入；``--code`` 只在显式选择 ``code`` 模式时使用。
        """

        if not session:
            raise CaptureError(
                "E-104",
                "缺少会话标识，无法执行 invoke",
                hint="先运行 lceda-pro session list 获取 sessionId，再用 --session 指定。",
            )
        mode = (code_mode or self._config.code_mode).lower()
        payload = json.dumps(dict(args or {}), ensure_ascii=False, separators=(",", ":"))
        timeout_value = int(timeout_ms if timeout_ms is not None else self._config.invoke_timeout_ms)
        base = ["invoke", "--session", session, "--ext-uuid", EXT_UUID]
        display_base = ["invoke", "--session", "<session-id>", "--ext-uuid", EXT_UUID]

        temp_path: str | None = None
        if mode == "code":
            if len(script) > CODE_MAX_CHARS:
                raise CaptureError(
                    "E-106",
                    f"--code 仅用于小片段，当前脚本 {len(script)} 字符超过 {CODE_MAX_CHARS}",
                    hint="改用默认的 --code-file 模式（PINLENS_LCEDA_CODE_MODE=file）。",
                )
            argv = base + ["--code", script, "--args", payload, "--timeout", str(timeout_value)]
            display = display_base + [
                "--code",
                f"<code:{len(script)}B>",
                "--args",
                "<args>",
                "--timeout",
                str(timeout_value),
            ]
        else:
            temp_path = _write_temp_script(script)
            argv = base + ["--code-file", temp_path, "--args", payload, "--timeout", str(timeout_value)]
            display = display_base + [
                "--code-file",
                "<code-file>",
                "--args",
                "<args>",
                "--timeout",
                str(timeout_value),
            ]
        try:
            return self._call(
                tuple(argv), "lceda-pro invoke --ext-uuid eda", display=tuple(display)
            )
        finally:
            if temp_path is not None:
                Path(temp_path).unlink(missing_ok=True)

    def _call(
        self, args: Sequence[str], label: str, *, display: Sequence[str] | None = None
    ) -> Envelope:
        result = self._execute(args, label, display=display)
        if result.returncode != 0:
            detail = redact_text(result.stderr.strip() or result.stdout.strip(), 300) or "无输出"
            raise CaptureError("E-102", f"{label} 返回码 {result.returncode}：{detail}")
        return parse_envelope(result.stdout, what=label)

    def _execute(
        self, args: Sequence[str], label: str, *, display: Sequence[str] | None = None
    ) -> CommandResult:
        argv = (self.resolve_executable(), *args)
        command = ClientCommand(argv, tuple(display) if display is not None else None)
        try:
            raw = self._runner(argv, self._config.timeout)
        except subprocess.TimeoutExpired as error:
            raise CaptureError(
                "E-102",
                f"{label} 超时（超过 {self._config.timeout:g} 秒）",
                hint="确认客户端无阻塞弹窗；可用 PINLENS_LCEDA_TIMEOUT 调整超时。",
            ) from error
        except FileNotFoundError as error:
            raise CaptureError(
                "E-101",
                f"客户端可执行文件无法启动：{error.filename or self.executable_hint}",
                hint="用 --lceda-exe 指定 lceda-pro 的完整路径。",
            ) from error
        except OSError as error:
            raise CaptureError("E-102", f"{label} 执行失败：{error.strerror or error}") from error

        result = CommandResult(
            command=command,
            returncode=int(getattr(raw, "returncode", 1)),
            stdout=_decode(getattr(raw, "stdout", ""), self._config.encoding),
            stderr=_decode(getattr(raw, "stderr", ""), self._config.encoding),
        )
        if self._observer is not None:
            self._observer(label, result)
        return result


def parse_sessions(envelope: Envelope) -> tuple[SessionInfo, ...]:
    """解析 ``session list``：``value`` 数组 + ``status=alive`` 判定。

    没有任何会话或没有 alive 会话时明确失败并提示启动客户端。
    """

    envelope.ensure_ok(what="session list")
    sessions: list[SessionInfo] = []
    for entry in _session_entries(envelope.value):
        if not isinstance(entry, Mapping):
            continue
        identifier = _first_text(entry, SESSION_ID_KEYS)
        if not identifier:
            continue
        sessions.append(
            SessionInfo(
                id=identifier,
                title=_first_text(entry, ("title", "name", "projectName")),
                status=_first_text(entry, ("status", "state")),
                headless=bool(entry.get("headless", False)),
                origin=_first_text(entry, ("origin",)),
            )
        )
    if not sessions:
        raise CaptureError(
            "E-104",
            "session list 未返回任何会话",
            hint="请先启动嘉立创 EDA 专业版客户端并打开工程，再重新执行。",
        )
    if not any(session.alive for session in sessions):
        raise CaptureError(
            "E-104",
            "session list 中没有 status=alive 的会话",
            hint="请先启动嘉立创 EDA 专业版客户端，确认进程存活后重试。",
        )
    return tuple(sessions)


def command_plan(exe: str | None = None) -> tuple[str, ...]:
    """``--dry-run`` 使用的命令骨架，不执行任何命令。"""

    resolved = exe or DEFAULT_EXE
    return (
        f"{resolved} session list",
        f"{resolved} invoke --session <session-id> --ext-uuid {EXT_UUID} "
        "--code-file <js-file> --args <json> --timeout <ms>",
        f"{resolved} invoke --session <session-id> --ext-uuid {EXT_UUID} "
        "--code <js> --args <json> --timeout <ms>（仅小片段）",
        f"{resolved} doc api",
        f"{resolved} doc api <api-name>",
    )


def dumps_js_argument(value: str) -> str:
    """把字符串安全转成 JS 字面量，供采集脚本拼接。"""

    return json.dumps(value, ensure_ascii=False)


def _session_entries(value: Any) -> tuple[Any, ...]:
    if isinstance(value, Mapping):
        for key in SESSION_CONTAINER_KEYS:
            nested = value.get(key)
            if isinstance(nested, Sequence) and not isinstance(nested, (str, bytes)):
                return tuple(nested)
        if any(key in value for key in SESSION_ID_KEYS):
            return (value,)
        return ()
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return tuple(value)
    return ()


def _first_text(payload: Mapping[str, Any], keys: Sequence[str]) -> str:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _write_temp_script(script: str) -> str:
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".js", delete=False, encoding="utf-8", newline="\n"
    )
    try:
        handle.write(script)
    finally:
        handle.close()
    return handle.name


def _which(candidate: str, env: Mapping[str, str]) -> str | None:
    if os.path.sep in candidate or (os.path.altsep and os.path.altsep in candidate):
        return candidate if Path(candidate).is_file() else None
    path_value = env.get("PATH")
    return shutil.which(candidate, path=path_value)


def _default_runner(
    argv: Sequence[str], timeout: float, *, encoding: str = "utf-8"
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        encoding=encoding,
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _decode(value: Any, encoding: str) -> str:
    if isinstance(value, bytes):
        try:
            return value.decode(encoding, errors="replace")
        except LookupError:
            return value.decode("utf-8", errors="replace")
    return str(value or "")


def _positive_float(raw: str, default: float) -> float:
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _positive_int(raw: str, default: int) -> int:
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default
