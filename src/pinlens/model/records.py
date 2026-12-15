"""C3 运行记录：JSONL 审计与独立闸门复核。

一条运行一行 JSON，写入 ``records/model-runs/run-NNN.jsonl``。记录只含摘要、
计数与闸门结果，不含位号、网络名、型号原文、工程路径或密钥。

写入侧只记录 C1 / C2 的网关结果，并把 ``C3_audit_record`` 固定为 ``not_run``：
C3 不得由写入记录的同一路径自证通过。运行结束后由 ``verify_record`` 重新读盘，
独立核对字段、摘要、状态与敏感模式，再把三道闸结果写入旁边的
``run-NNN.gate-results.jsonl``。
"""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit, urlunsplit

from .outbound_filter import scan_secrets

DEFAULT_RECORD_DIR = Path("records") / "model-runs"
KEY_SOURCE = "env:PINLENS_MODEL_API_KEY"
ALLOWED_STATUS = frozenset({"ok", "degraded", "blocked"})
ALLOWED_MODES = frozenset({"interactive", "batch", "replay"})
GATE_NAMES = ("C1_payload_whitelist", "C2_outbound_filter", "C3_audit_record")
GATE_VALUES = frozenset({"pass", "fail", "not_run"})
RECORD_FIELDS = frozenset(
    {
        "run_id",
        "mode",
        "provider",
        "model",
        "endpoint",
        "key_source",
        "input_digest",
        "rule_pack",
        "gates",
        "status",
        "findings",
        "output_digest",
        "started_at",
        "finished_at",
        "operator",
        "notes",
    }
)
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_RUN_ID_PATTERN = re.compile(r"^run-(\d+)\.jsonl$")
_CLASS_KEYS = ("conflict", "suspicious", "insufficient")


class AuditError(ValueError):
    """运行记录无法独立复核。"""


@dataclass(frozen=True)
class GateAudit:
    run_id: str
    record_path: Path
    record_digest: str
    gates: Mapping[str, str]
    failures: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.failures


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def digest_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def sanitize_endpoint(url: str) -> str:
    """去掉账号、查询参数与片段，只保留协议、主机与路径。"""

    if not url or url.startswith("<"):
        return url
    parts = urlsplit(url)
    if not parts.scheme:
        return url
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def next_run_id(record_dir: str | Path = DEFAULT_RECORD_DIR) -> str:
    directory = Path(record_dir)
    highest = 0
    if directory.is_dir():
        for path in directory.iterdir():
            match = _RUN_ID_PATTERN.match(path.name)
            if match:
                highest = max(highest, int(match.group(1)))
    return f"run-{highest + 1:03d}"


def build_record(
    *,
    run_id: str,
    mode: str,
    provider: str,
    model: str,
    endpoint: str,
    key_source: str,
    input_digest: str,
    rule_pack: str,
    gates: Mapping[str, str],
    status: str,
    findings: Mapping[str, int],
    output_digest: str | None,
    started_at: str,
    finished_at: str,
    operator: str,
    notes: str,
) -> dict[str, Any]:
    if status not in ALLOWED_STATUS:
        raise ValueError(f"未知运行状态：{status}")
    return {
        "run_id": run_id,
        "mode": mode,
        "provider": provider,
        "model": model,
        "endpoint": sanitize_endpoint(endpoint),
        "key_source": key_source,
        "input_digest": input_digest,
        "rule_pack": rule_pack,
        "gates": dict(gates),
        "status": status,
        "findings": dict(findings),
        "output_digest": output_digest,
        "started_at": started_at,
        "finished_at": finished_at,
        "operator": operator,
        "notes": notes,
    }


def write_record(record: Mapping[str, Any], record_dir: str | Path = DEFAULT_RECORD_DIR) -> Path:
    """追加写入一行 JSONL，返回记录文件路径。"""

    directory = Path(record_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{record['run_id']}.jsonl"
    line = json.dumps(record, ensure_ascii=False, sort_keys=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    return path


def verify_record(record_path: str | Path, *, run_id: str) -> GateAudit:
    """重新读盘并独立核对运行记录，返回三道闸结果。

    该函数不共享写入侧的中间状态：只接受已落盘的 JSONL，重新解析、校验字段
    与敏感模式，并计算记录摘要。``C3_audit_record`` 只在这里给出结论。
    """

    path = Path(record_path)
    try:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError as error:
        raise AuditError(f"运行记录不可读：{error.strerror or error}") from error
    if not lines:
        raise AuditError("运行记录为空")

    raw = lines[-1]
    try:
        record = json.loads(raw)
    except json.JSONDecodeError as error:
        raise AuditError(f"运行记录不是合法 JSON：{error.msg}") from error

    failures: list[str] = []

    def require(condition: bool, message: str) -> None:
        if not condition:
            failures.append(message)

    recorded_gates: Mapping[str, Any] = {}
    require(isinstance(record, Mapping), "顶层必须是 JSON 对象")
    if isinstance(record, Mapping):
        missing = RECORD_FIELDS - set(record)
        extra = set(record) - RECORD_FIELDS
        require(not missing, "记录缺少字段：" + ",".join(sorted(missing)))
        require(not extra, "记录含契约外字段：" + ",".join(sorted(extra)))
        require(record.get("run_id") == run_id, "run_id 与预期不一致")
        require(record.get("mode") in ALLOWED_MODES, "mode 非法")
        require(record.get("status") in ALLOWED_STATUS, "status 非法")
        require(record.get("key_source") == KEY_SOURCE, "key_source 必须为固定值")
        require(isinstance(record.get("provider"), str) and bool(record["provider"]), "provider 缺失")
        require(isinstance(record.get("model"), str) and bool(record["model"]), "model 缺失")
        require(isinstance(record.get("operator"), str) and bool(record["operator"]), "operator 缺失")
        require(isinstance(record.get("rule_pack"), str) and bool(record["rule_pack"]), "rule_pack 缺失")
        require(isinstance(record.get("notes"), str), "notes 必须是字符串")
        require(
            DIGEST_RE.fullmatch(str(record.get("input_digest", ""))) is not None,
            "input_digest 格式非法",
        )

        status = record.get("status")
        output = record.get("output_digest")
        if status == "blocked":
            require(output is None, "blocked 记录的 output_digest 必须为空")
        else:
            require(
                isinstance(output, str) and DIGEST_RE.fullmatch(output) is not None,
                "output_digest 格式非法",
            )

        for key in ("started_at", "finished_at"):
            require(
                _TIMESTAMP_RE.fullmatch(str(record.get(key, ""))) is not None,
                f"{key} 时间格式非法",
            )

        endpoint = record.get("endpoint")
        require(isinstance(endpoint, str) and bool(endpoint), "endpoint 缺失")
        if isinstance(endpoint, str):
            require(
                endpoint.startswith("<") or sanitize_endpoint(endpoint) == endpoint,
                "endpoint 未脱敏",
            )

        findings = record.get("findings")
        require(isinstance(findings, Mapping), "findings 必须是对象")
        if isinstance(findings, Mapping):
            require(set(findings) == set(_CLASS_KEYS), "findings 键集合不符")
            require(
                all(
                    isinstance(findings.get(key), int)
                    and not isinstance(findings.get(key), bool)
                    and findings.get(key) >= 0
                    for key in _CLASS_KEYS
                ),
                "findings 必须是非负整数",
            )

        recorded_gates = record.get("gates")
        require(isinstance(recorded_gates, Mapping), "gates 必须是对象")
        if isinstance(recorded_gates, Mapping):
            require(set(recorded_gates) == set(GATE_NAMES), "gates 必须且只能包含三道闸")
            require(
                all(recorded_gates.get(name) in GATE_VALUES for name in GATE_NAMES),
                "gates 取值非法",
            )
            require(
                recorded_gates.get("C3_audit_record") == "not_run",
                "写入侧不得自证 C3 通过",
            )

    hits = scan_secrets(raw)
    require(not hits, "记录命中敏感模式：" + "、".join(sorted({hit.name for hit in hits})))

    gates = {
        name: _gate_value(recorded_gates, name)
        for name in GATE_NAMES
    }
    gates["C3_audit_record"] = "pass" if not failures else "fail"
    return GateAudit(
        run_id=run_id,
        record_path=path,
        record_digest=digest_text(raw),
        gates=gates,
        failures=tuple(failures),
    )


def write_gate_results(
    audit: GateAudit, record_dir: str | Path = DEFAULT_RECORD_DIR
) -> Path:
    """把独立复核结果写入 ``<run_id>.gate-results.jsonl``，与运行记录分离。"""

    directory = Path(record_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{audit.run_id}.gate-results.jsonl"
    entry = {
        "run_id": audit.run_id,
        "record": audit.record_path.name,
        "record_digest": audit.record_digest,
        "gate_results": dict(audit.gates),
        "audit_result": "pass" if audit.passed else "fail",
        "failures": list(audit.failures),
        "checked_at": utc_now(),
    }
    line = json.dumps(entry, ensure_ascii=False, sort_keys=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    return path


def audit_record(
    record_path: str | Path,
    *,
    run_id: str,
    record_dir: str | Path = DEFAULT_RECORD_DIR,
) -> tuple[GateAudit, Path]:
    """独立复核运行记录并落盘闸门结果，返回 ``(复核结果, gates 文件路径)``。"""

    audit = verify_record(record_path, run_id=run_id)
    gate_path = write_gate_results(audit, record_dir)
    return audit, gate_path


def _gate_value(gates: Mapping[str, Any], name: str) -> str:
    value = gates.get(name) if isinstance(gates, Mapping) else None
    return value if value in GATE_VALUES else "not_run"
