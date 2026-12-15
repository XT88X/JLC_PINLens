"""嘉立创 EDA 专业版 CLI 客户端封装。

只封装三条命令，不提供任意脚本执行入口：

| 命令 | 用途 |
|---|---|
| ``lceda-pro session list`` | 会话与环境探测（是否已启动、是否 ONLINE） |
| ``lceda-pro invoke --ext-uuid eda ...`` | 执行采集脚本，必须带 ``--ext-uuid eda`` |
| ``lceda-pro doc api [name]`` | 查询接口清单与接口说明，用于 API 基线 |

命令骨架按 4.1.123 / 4.1.126 的已知形态实现，但**参数名未经本仓库自动验证**：
远端沙箱无法运行客户端，必须在用户本机用 ``lceda-pro --help`` 与
``lceda-pro invoke --help`` 核对。可执行文件路径与 invoke 载荷参数都可覆盖：

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| ``PINLENS_LCEDA_EXE`` | ``lceda-pro``（走 PATH） | 客户端可执行文件 |
| ``PINLENS_LCEDA_INVOKE_BODY_FLAG`` | ``--script`` | invoke 传入 JS 的参数名 |
| ``PINLENS_LCEDA_SESSION_FLAG`` | ``--session`` | invoke 指定会话的参数名 |
| ``PINLENS_LCEDA_TIMEOUT`` | ``60`` | 单条命令超时秒数 |
| ``PINLENS_LCEDA_ENCODING`` | ``utf-8`` | 输出解码，Windows 控制台异常时可改 ``gbk`` |
"""

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .envelope import Envelope, parse_envelope
from .errors import CaptureError
from .redact import redact_text

DEFAULT_EXE = "lceda-pro"
DEFAULT_BODY_FLAG = "--script"
DEFAULT_SESSION_FLAG = "--session"
DEFAULT_TIMEOUT = 60.0
EXT_UUID = "eda"

EXE_ENV = "PINLENS_LCEDA_EXE"
BODY_FLAG_ENV = "PINLENS_LCEDA_INVOKE_BODY_FLAG"
SESSION_FLAG_ENV = "PINLENS_LCEDA_SESSION_FLAG"
TIMEOUT_ENV = "PINLENS_LCEDA_TIMEOUT"
ENCODING_ENV = "PINLENS_LCEDA_ENCODING"

MODE_KEYS = ("mode", "sessionMode", "status", "connection", "state")
SESSION_ID_KEYS = ("id", "sessionId", "session_id", "session", "uuid", "key")
SESSION_CONTAINER_KEYS = ("sessions", "list", "items", "data", "value", "result")

Runner = Callable[[Sequence[str], float], Any]


@dataclass(frozen=True)
class ClientCommand:
    argv: tuple[str, ...]

    def display(self) -> str:
        """脱去脚本正文的命令展示形式，可安全写入审计日志。"""

        parts = []
        for part in self.argv:
            parts.append(f"<js:{len(part)}B>" if len(part) > 120 else part)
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
    name: str = ""
    mode: str = "UNKNOWN"

    @property
    def is_online(self) -> bool:
        return self.mode == "ONLINE"


@dataclass(frozen=True)
class ClientConfig:
    executable: str | None
    body_flag: str
    session_flag: str
    timeout: float
    encoding: str

    @classmethod
    def from_sources(
        cls,
        executable: str | None,
        env: Mapping[str, str],
        timeout: float | None = None,
    ) -> "ClientConfig":
        raw_timeout = env.get(TIMEOUT_ENV, "").strip()
        resolved_timeout = timeout if timeout is not None else _positive_float(raw_timeout, DEFAULT_TIMEOUT)
        return cls(
            executable=executable or env.get(EXE_ENV, "").strip() or None,
            body_flag=env.get(BODY_FLAG_ENV, "").strip() or DEFAULT_BODY_FLAG,
            session_flag=env.get(SESSION_FLAG_ENV, "").strip() or DEFAULT_SESSION_FLAG,
            timeout=resolved_timeout,
            encoding=env.get(ENCODING_ENV, "").strip() or "utf-8",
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
        self._runner: Runner = runner or _default_runner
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
        if candidate:
            resolved = _which(candidate, self._env)
        else:
            resolved = _which(DEFAULT_EXE, self._env)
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
        args = ("doc", "api") + ((name,) if name else ())
        label = f"lceda-pro doc api {name}" if name else "lceda-pro doc api"
        return self._call(args, label)

    def invoke(self, script: str, *, session: str | None = None) -> Envelope:
        args = ["invoke", "--ext-uuid", EXT_UUID, self._config.body_flag, script]
        if session:
            args += [self._config.session_flag, session]
        return self._call(tuple(args), "lceda-pro invoke --ext-uuid eda")

    def version_text(self) -> str:
        result = self._execute(("--version",), "lceda-pro --version")
        if result.returncode != 0:
            raise CaptureError("E-102", f"lceda-pro --version 返回码 {result.returncode}")
        return f"{result.stdout}\n{result.stderr}"

    def _call(self, args: Sequence[str], label: str) -> Envelope:
        result = self._execute(args, label)
        if result.returncode != 0:
            detail = redact_text(result.stderr.strip() or result.stdout.strip(), 300) or "无输出"
            raise CaptureError("E-102", f"{label} 返回码 {result.returncode}：{detail}")
        return parse_envelope(result.stdout, what=label)

    def _execute(self, args: Sequence[str], label: str) -> CommandResult:
        argv = (self.resolve_executable(), *args)
        command = ClientCommand(argv)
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
    """解析 ``session list`` 输出；结构不符时明确失败，不静默当作“无会话”。"""

    envelope.ensure_ok(what="session list")
    entries = _session_entries(envelope.value)
    sessions: list[SessionInfo] = []
    for entry in entries:
        if isinstance(entry, str):
            if entry.strip():
                sessions.append(SessionInfo(id=entry.strip()))
            continue
        if not isinstance(entry, Mapping):
            continue
        identifier = _first_text(entry, SESSION_ID_KEYS)
        if not identifier:
            continue
        sessions.append(
            SessionInfo(
                id=identifier,
                name=_first_text(entry, ("name", "title", "projectName")),
                mode=_normalize_mode(_first_text(entry, MODE_KEYS)),
            )
        )
    if not sessions:
        raise CaptureError(
            "E-104",
            "session list 未返回可用会话",
            hint="在客户端打开工程并确认已登录；远端沙箱无法运行客户端，请在本机执行。",
        )
    return tuple(sessions)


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


def _normalize_mode(raw: str) -> str:
    if not raw:
        return "UNKNOWN"
    upper = raw.strip().upper()
    if "OFFLINE" in upper:
        return "OFFLINE"
    if "ONLINE" in upper:
        return "ONLINE"
    return "UNKNOWN"


def _first_text(payload: Mapping[str, Any], keys: Sequence[str]) -> str:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _which(candidate: str, env: Mapping[str, str]) -> str | None:
    if os.path.sep in candidate or (os.path.altsep and os.path.altsep in candidate):
        return candidate if Path(candidate).is_file() else None
    path_value = env.get("PATH")
    return shutil.which(candidate, path=path_value)


def _default_runner(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        encoding="utf-8",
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


def command_plan(exe: str | None = None, *, body_flag: str | None = None, session_flag: str | None = None) -> tuple[str, ...]:
    """``--dry-run`` 使用的命令骨架，不执行任何命令。"""

    resolved = exe or DEFAULT_EXE
    body = body_flag or DEFAULT_BODY_FLAG
    session = session_flag or DEFAULT_SESSION_FLAG
    return (
        f"{resolved} session list",
        f"{resolved} invoke --ext-uuid {EXT_UUID} {body} <js>",
        f"{resolved} invoke --ext-uuid {EXT_UUID} {body} <js> {session} <session-id>",
        f"{resolved} doc api",
        f"{resolved} doc api <api-name>",
    )


def dumps_js_argument(value: str) -> str:
    """把字符串安全转成 JS 字面量，供采集脚本拼接。"""

    return json.dumps(value, ensure_ascii=False)
