"""C3 运行记录：JSONL 审计。

一条运行一行 JSON，写入 ``records/model-runs/run-NNN.jsonl``。记录只含摘要、
计数与闸门结果，不含位号、网络名、型号原文、工程路径或密钥。
"""

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit, urlunsplit

DEFAULT_RECORD_DIR = Path("records") / "model-runs"
KEY_SOURCE = "env:PINLENS_MODEL_API_KEY"
ALLOWED_STATUS = frozenset({"ok", "degraded", "blocked"})
_RUN_ID_PATTERN = re.compile(r"^run-(\d+)\.jsonl$")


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
