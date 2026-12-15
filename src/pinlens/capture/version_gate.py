"""客户端版本闸与 API 基线比对。

规则：

- 客户端版本必须 ≥ 4.1.60，否则 E-103 并退出码 5；
- API 能力以 ``lceda-pro doc api`` 的实际返回为准，不凭记忆假定接口存在；
- 仓库内**不预置任何真实基线**。基线必须由用户在本机执行
  ``pinlens doctor --record-baseline`` 生成到 ``baselines/api/<version>.json``；
  基线只含接口名称与摘要，不含工程数据；
- ``doctor --check-api`` 用当前 ``doc api`` 返回与基线比对，不一致报 E-301，
  基线缺失报 E-302。
"""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from .cli_client import parse_sessions
from .envelope import Envelope
from .errors import CaptureError

MIN_CLIENT_VERSION = (4, 1, 60)
TESTED_VERSIONS = ("4.1.123", "4.1.126", "4.1.128")
DEFAULT_BASELINE_DIR = Path("baselines") / "api"

_VERSION_RE = re.compile(r"(?<!\d)(\d+)\.(\d+)\.(\d+)(?!\d)")
_API_NAME_KEYS = ("name", "api", "apiName", "key", "id")
_API_CONTAINER_KEYS = ("apis", "list", "items", "data", "value", "result")


@dataclass(frozen=True)
class VersionInfo:
    version: str | None
    source: str


@dataclass(frozen=True)
class Baseline:
    client_version: str
    apis: tuple[str, ...]
    digest: str
    recorded_at: str = ""


@dataclass(frozen=True)
class BaselineDiff:
    client_version: str
    baseline_version: str
    missing: tuple[str, ...]
    added: tuple[str, ...]

    @property
    def is_match(self) -> bool:
        return not self.missing and not self.added


def parse_version(text: str) -> str | None:
    match = _VERSION_RE.search(text or "")
    if not match:
        return None
    return f"{int(match.group(1))}.{int(match.group(2))}.{int(match.group(3))}"


def version_tuple(version: str) -> tuple[int, int, int]:
    match = _VERSION_RE.search(version or "")
    if not match:
        raise CaptureError("E-103", f"无法解析客户端版本号：{version!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def ensure_minimum(version: str | None) -> str:
    if not version:
        raise CaptureError(
            "E-103",
            "无法识别客户端版本，未通过版本闸",
            hint=(
                "从 lceda-pro session list 的 value[].title 读取形如 V4.1.128 的版本；"
                "本工具要求 ≥ 4.1.60。客户端没有 --version 参数，不要调用它。"
            ),
        )
    if version_tuple(version) < MIN_CLIENT_VERSION:
        minimum = ".".join(str(part) for part in MIN_CLIENT_VERSION)
        raise CaptureError(
            "E-103",
            f"客户端版本 {version} 低于最低要求 {minimum}",
            hint="升级嘉立创 EDA 专业版后重试；不要用未验证的旧接口采集。",
        )
    return version


def detect_version(session_envelope: Envelope, *, session_id: str | None = None) -> VersionInfo:
    """从 ``session list`` 的 ``title`` 解析版本，例如 ``... - V4.1.128``。

    客户端没有 ``--version`` 参数（调用会返回 ``UNKNOWN_FLAG``），因此这里只读
    session list，不发起任何额外命令。
    """

    sessions = parse_sessions(session_envelope)
    ordered = [session for session in sessions if session.id == session_id] if session_id else []
    ordered += [session for session in sessions if session.id != session_id]
    for session in ordered:
        version = parse_version(session.title)
        if version:
            return VersionInfo(version=version, source="session list title")
    return VersionInfo(version=None, source="session list title")


def api_names_from_envelope(envelope: Envelope, *, what: str = "doc api") -> tuple[str, ...]:
    """把 ``doc api`` 返回归一化为稳定排序的接口名列表。"""

    envelope.ensure_ok(what=what)
    names = _collect_api_names(envelope.value)
    unique = tuple(sorted({name for name in names if name}))
    if not unique:
        raise CaptureError(
            "E-204",
            f"{what} 未返回可用接口名",
            hint="确认客户端已登录且为 ONLINE 模式；必要时先用 --record-baseline 记录真实返回结构。",
        )
    return unique


def baseline_path(baseline_dir: str | Path, version: str) -> Path:
    return Path(baseline_dir) / f"{version}.json"


def record_baseline(
    client: Any,
    *,
    baseline_dir: str | Path = DEFAULT_BASELINE_DIR,
    version: str,
) -> tuple[Path, Baseline]:
    """用本机 ``doc api`` 生成基线；只写接口名与摘要，不写工程数据。"""

    names = api_names_from_envelope(client.doc_api())
    digest = _names_digest(names)
    baseline = Baseline(
        client_version=version,
        apis=names,
        digest=digest,
        recorded_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    )
    path = baseline_path(baseline_dir, version)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "1.0",
        "client_version": baseline.client_version,
        "recorded_at": baseline.recorded_at,
        "source": "lceda-pro doc api",
        "api_count": len(baseline.apis),
        "digest": baseline.digest,
        "apis": list(baseline.apis),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path, baseline


def load_baseline(path: str | Path) -> Baseline:
    baseline_file = Path(path)
    if not baseline_file.is_file():
        raise CaptureError(
            "E-302",
            f"未找到 API 基线：{baseline_file.name}",
            hint="先在本机执行 pinlens doctor --record-baseline 生成基线，再执行 --check-api。",
        )
    try:
        payload = json.loads(baseline_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise CaptureError("E-302", f"API 基线无法读取或解析：{error}") from error
    if not isinstance(payload, Mapping):
        raise CaptureError("E-302", "API 基线格式错误：顶层不是对象")
    apis = payload.get("apis")
    if not isinstance(apis, list) or not all(isinstance(item, str) for item in apis):
        raise CaptureError("E-302", "API 基线格式错误：apis 必须是字符串数组")
    version = payload.get("client_version")
    if not isinstance(version, str) or not version:
        raise CaptureError("E-302", "API 基线格式错误：缺少 client_version")
    return Baseline(
        client_version=version,
        apis=tuple(sorted(set(apis))),
        digest=str(payload.get("digest", _names_digest(apis))),
        recorded_at=str(payload.get("recorded_at", "")),
    )


def compare_baseline(
    current: Sequence[str], baseline: Baseline, *, client_version: str
) -> BaselineDiff:
    current_set = set(current)
    baseline_set = set(baseline.apis)
    return BaselineDiff(
        client_version=client_version,
        baseline_version=baseline.client_version,
        missing=tuple(sorted(baseline_set - current_set)),
        added=tuple(sorted(current_set - baseline_set)),
    )


def check_api_baseline(
    *,
    client: Any,
    baseline_dir: str | Path = DEFAULT_BASELINE_DIR,
    client_version: str,
) -> tuple[BaselineDiff, tuple[str, ...]]:
    path = baseline_path(baseline_dir, client_version)
    baseline = load_baseline(path)
    current = api_names_from_envelope(client.doc_api())
    diff = compare_baseline(current, baseline, client_version=client_version)
    if not diff.is_match:
        details = []
        if diff.missing:
            details.append(f"缺少 {len(diff.missing)} 个基线接口（如 {', '.join(diff.missing[:5])}）")
        if diff.added:
            details.append(f"新增 {len(diff.added)} 个基线外接口（如 {', '.join(diff.added[:5])}）")
        raise CaptureError(
            "E-301",
            f"客户端 {client_version} 的 API 与基线 {baseline.client_version} 不一致：" + "；".join(details),
            hint=(
                "确认客户端是否升级或降级；核实差异后再重新生成基线。"
                "不得跳过基线比对继续采集。"
            ),
        )
    return diff, current


def _collect_api_names(value: Any, depth: int = 0) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, Mapping):
        for key in _API_CONTAINER_KEYS:
            if key in value:
                nested = _collect_api_names(value[key], depth + 1)
                if nested:
                    return nested
        if depth == 0 and value and all(isinstance(key, str) for key in value):
            return tuple(value.keys())
        for key in _API_NAME_KEYS:
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate:
                return (candidate,)
        return ()
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        collected: list[str] = []
        for item in value:
            if isinstance(item, str):
                collected.append(item)
            elif isinstance(item, Mapping):
                name = next(
                    (item[key] for key in _API_NAME_KEYS if isinstance(item.get(key), str) and item[key]),
                    "",
                )
                if name:
                    collected.append(name)
                else:
                    collected.extend(_collect_api_names(item, depth + 1))
        return tuple(collected)
    return ()


def _names_digest(names: Sequence[str]) -> str:
    canonical = json.dumps(sorted(names), ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
