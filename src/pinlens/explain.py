"""``pinlens explain`` 编排：规则结论 → 模型网关 → 措辞与运行记录。

默认模式调用 provider（未配置时降级为模板措辞）；``--no-model`` 直接使用模板，
两条路径共用同一份规则结论，结论集合必须完全一致。
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .contracts.enums import CLASS, RULE_PACK_VERSION, SCHEMA_VERSION
from .contracts.report import Report
from .contracts.snapshot import load_snapshot
from .model.gateway import run_gateway, template_text
from .model.payload_builder import ExplainVerdict, from_contract_verdict
from .model.records import (
    DEFAULT_RECORD_DIR,
    DIGEST_RE,
    KEY_SOURCE,
    audit_record,
    build_record,
    digest_text,
    next_run_id,
    utc_now,
    write_record,
)
from .review import review


class ExplainError(ValueError):
    """explain 输入不符合契约。"""


@dataclass(frozen=True)
class ExplainOutcome:
    fixture_id: str
    input_digest: str
    rule_pack: str
    conclusions: tuple[dict[str, str], ...]
    counts: Mapping[str, int]
    status: str
    source: str
    text: str
    cited_verdict_ids: tuple[str, ...]
    gates: Mapping[str, str]
    notes: tuple[str, ...]
    record_path: Path | None
    gate_results_path: Path | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "fixture_id": self.fixture_id,
            "input_digest": self.input_digest,
            "rule_pack": self.rule_pack,
            "status": self.status,
            "source": self.source,
            "text": self.text,
            "cited_verdict_ids": list(self.cited_verdict_ids),
            "conclusions": [dict(item) for item in self.conclusions],
            "counts": dict(self.counts),
            "gates": dict(self.gates),
            "notes": list(self.notes),
            "record": self.record_path.as_posix() if self.record_path else None,
            "gate_results": (
                self.gate_results_path.as_posix() if self.gate_results_path else None
            ),
        }


@dataclass(frozen=True)
class VerdictsRecord:
    fixture_id: str
    rule_pack: str
    input_digest: str
    verdicts: tuple[ExplainVerdict, ...]


def verdicts_to_record(report: Report) -> dict[str, Any]:
    """生成 ``review`` 的结论记录，供 ``explain --from-record`` 重放。"""

    return {
        "schema_version": SCHEMA_VERSION,
        "fixture_id": report.fixture_id,
        "input_digest": report.input_digest,
        "rule_pack": report.rule_pack,
        "verdicts": [
            {
                "verdict_id": verdict.finding_id,
                "rule_id": verdict.rule_id.value,
                "class": verdict.conclusion.value,
                "subject": verdict.subject,
                "summary": verdict.summary,
                "decision": verdict.decision,
                "evidence_kinds": list(dict.fromkeys(item.kind for item in verdict.evidence)),
                "missing": list(verdict.missing),
            }
            for verdict in report.verdicts
        ],
    }


def write_verdicts_record(report: Report, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(verdicts_to_record(report), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def load_verdicts_record(path: str | Path) -> VerdictsRecord:
    source = Path(path)
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ExplainError(f"{path}：结论记录不存在") from error
    except OSError as error:
        raise ExplainError(f"{path}：结论记录无法读取：{error.strerror or error}") from error
    except json.JSONDecodeError as error:
        raise ExplainError(f"{path}：结论记录 JSON 解析失败：{error.msg}") from error

    if not isinstance(payload, Mapping):
        raise ExplainError(f"{path}：结论记录必须是 JSON 对象")
    fixture_id = payload.get("fixture_id")
    if not isinstance(fixture_id, str) or not fixture_id:
        raise ExplainError(f"{path}：缺少 fixture_id")
    rule_pack = payload.get("rule_pack")
    if not isinstance(rule_pack, str) or not rule_pack:
        rule_pack = RULE_PACK_VERSION
    input_digest = payload.get("input_digest")
    if not isinstance(input_digest, str) or DIGEST_RE.fullmatch(input_digest) is None:
        raise ExplainError(f"{path}：input_digest 缺失或格式非法，拒绝重放")

    raw_verdicts = payload.get("verdicts")
    if not isinstance(raw_verdicts, list):
        raise ExplainError(f"{path}：verdicts 必须是数组")

    verdicts: list[ExplainVerdict] = []
    seen: set[str] = set()
    allowed_classes = {conclusion.value for conclusion in CLASS}
    for position, item in enumerate(raw_verdicts):
        prefix = f"{path}：verdicts[{position}]"
        if not isinstance(item, Mapping):
            raise ExplainError(f"{prefix} 必须是 JSON 对象")
        verdict_id = item.get("verdict_id")
        rule_id = item.get("rule_id")
        class_value = item.get("class")
        decision = item.get("decision")
        if not isinstance(verdict_id, str) or not verdict_id:
            raise ExplainError(f"{prefix}.verdict_id 必须是非空字符串")
        if verdict_id in seen:
            raise ExplainError(f"{prefix}.verdict_id 重复")
        seen.add(verdict_id)
        if not isinstance(rule_id, str) or not rule_id:
            raise ExplainError(f"{prefix}.rule_id 必须是非空字符串")
        if class_value not in allowed_classes:
            raise ExplainError(f"{prefix}.class 不是允许的结论等级")
        if not isinstance(decision, str):
            raise ExplainError(f"{prefix}.decision 必须是字符串")
        evidence_kinds = item.get("evidence_kinds", [])
        missing = item.get("missing", [])
        if not _is_text_list(evidence_kinds):
            raise ExplainError(f"{prefix}.evidence_kinds 必须是字符串数组")
        if not _is_text_list(missing):
            raise ExplainError(f"{prefix}.missing 必须是字符串数组")
        verdicts.append(
            ExplainVerdict(
                verdict_id=verdict_id,
                rule_id=rule_id,
                class_value=class_value,
                decision=decision,
                evidence_kinds=tuple(evidence_kinds),
                missing=tuple(missing),
                subject=item.get("subject") if isinstance(item.get("subject"), str) else "",
                summary=item.get("summary") if isinstance(item.get("summary"), str) else "",
            )
        )

    return VerdictsRecord(
        fixture_id=fixture_id,
        rule_pack=rule_pack,
        input_digest=input_digest,
        verdicts=tuple(verdicts),
    )


def explain_snapshot(
    snapshot_path: str | Path,
    *,
    from_record: str | Path | None = None,
    use_model: bool = True,
    env: Mapping[str, str] | None = None,
    record_dir: str | Path = DEFAULT_RECORD_DIR,
    run_id: str | None = None,
    operator: str = "local-user",
    mode: str = "replay",
    timeout: float | None = None,
) -> ExplainOutcome:
    snapshot = load_snapshot(snapshot_path)
    if from_record is None:
        report = review(snapshot).report
        verdicts = tuple(from_contract_verdict(verdict) for verdict in report.verdicts)
        rule_pack = report.rule_pack
    else:
        record = load_verdicts_record(from_record)
        if record.fixture_id != snapshot.fixture_id:
            raise ExplainError(
                f"结论记录 fixture_id={record.fixture_id!r} 与快照 {snapshot.fixture_id!r} 不一致"
            )
        if record.input_digest != snapshot.input_digest:
            raise ExplainError("结论记录 input_digest 与快照输入摘要不一致，拒绝重放")
        verdicts = record.verdicts
        rule_pack = record.rule_pack

    counts = _counts(verdicts)
    conclusions = tuple(
        {
            "verdict_id": verdict.verdict_id,
            "rule_id": verdict.rule_id,
            "class": verdict.class_value,
        }
        for verdict in verdicts
    )

    if not use_model:
        return ExplainOutcome(
            fixture_id=snapshot.fixture_id,
            input_digest=snapshot.input_digest,
            rule_pack=rule_pack,
            conclusions=conclusions,
            counts=counts,
            status="ok",
            source="template",
            text=template_text(verdicts),
            cited_verdict_ids=tuple(verdict.verdict_id for verdict in verdicts),
            gates={
                "C1_payload_whitelist": "not_run",
                "C2_outbound_filter": "not_run",
                "C3_audit_record": "not_run",
            },
            notes=("按 --no-model 跳过模型调用，使用模板措辞",),
            record_path=None,
        )

    started_at = utc_now()
    result = run_gateway(verdicts, env=env, timeout=timeout)
    finished_at = utc_now()

    # 写入侧只落 C1 / C2；C3 固定 not_run，等独立复核后再给结论。
    written_gates = {
        "C1_payload_whitelist": result.gates.get("C1_payload_whitelist", "not_run"),
        "C2_outbound_filter": result.gates.get("C2_outbound_filter", "not_run"),
        "C3_audit_record": "not_run",
    }
    resolved_run_id = run_id or next_run_id(record_dir)
    record = build_record(
        run_id=resolved_run_id,
        mode=mode,
        provider=result.provider,
        model=result.model,
        endpoint=result.endpoint,
        key_source=KEY_SOURCE,
        input_digest=snapshot.input_digest,
        rule_pack=rule_pack,
        gates=written_gates,
        status=result.status,
        findings=counts,
        output_digest=None if result.status == "blocked" else digest_text(result.text),
        started_at=started_at,
        finished_at=finished_at,
        operator=operator,
        notes="；".join(result.notes),
    )
    record_path = write_record(record, record_dir)

    audit, gate_results_path = audit_record(
        record_path, run_id=resolved_run_id, record_dir=record_dir
    )
    if not audit.passed:
        raise ExplainError("C3 审计记录复核失败：" + "；".join(audit.failures))

    return ExplainOutcome(
        fixture_id=snapshot.fixture_id,
        input_digest=snapshot.input_digest,
        rule_pack=rule_pack,
        conclusions=conclusions,
        counts=counts,
        status=result.status,
        source=result.source,
        text=result.text,
        cited_verdict_ids=result.cited_verdict_ids,
        gates=audit.gates,
        notes=result.notes,
        record_path=record_path,
        gate_results_path=gate_results_path,
    )


def _counts(verdicts: tuple[ExplainVerdict, ...]) -> dict[str, int]:
    keys = {
        CLASS.CONFLICT.value: "conflict",
        CLASS.SUSPECT.value: "suspicious",
        CLASS.INSUFFICIENT.value: "insufficient",
    }
    counts = {"conflict": 0, "suspicious": 0, "insufficient": 0}
    for verdict in verdicts:
        key = keys.get(verdict.class_value)
        if key is not None:
            counts[key] += 1
    return counts


def _is_text_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)
