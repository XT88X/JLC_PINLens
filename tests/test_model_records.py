"""C3：运行记录 JSONL、独立闸门复核、三类状态与密钥不落盘。"""

import json

import pytest

from pinlens.explain import ExplainError, explain_snapshot, verdicts_to_record
from pinlens.model.records import (
    AuditError,
    next_run_id,
    verify_record,
    write_record,
)
from pinlens.review import review_snapshot

RECORD_FIELDS = {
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


def _bad_verdicts_record(tmp_path, snapshot_path):
    data = verdicts_to_record(review_snapshot(snapshot_path).report)
    data["verdicts"][0]["decision"] = "来源路径 " + "/" + "home/reviewer/private/board.eprj3"
    path = tmp_path / "bad.verdicts.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_ok_record_is_jsonl_with_documented_fields(tmp_path, snapshot_path):
    outcome = explain_snapshot(
        snapshot_path,
        env={"PINLENS_MODEL_PROVIDER": "mock"},
        record_dir=tmp_path / "records",
        run_id="run-001",
        operator="reviewer-a",
    )

    assert outcome.status == "ok"
    assert outcome.record_path is not None
    assert outcome.record_path.name == "run-001.jsonl"
    line = outcome.record_path.read_text(encoding="utf-8").strip()
    record = json.loads(line)

    assert set(record) == RECORD_FIELDS
    assert record["run_id"] == "run-001"
    assert record["status"] == "ok"
    assert record["provider"] == "mock"
    assert record["model"] == "mock-1"
    assert record["endpoint"] == "mock://local"
    assert record["key_source"] == "env:PINLENS_MODEL_API_KEY"
    assert record["gates"] == {
        "C1_payload_whitelist": "pass",
        "C2_outbound_filter": "pass",
        "C3_audit_record": "not_run",
    }
    assert outcome.gates == {
        "C1_payload_whitelist": "pass",
        "C2_outbound_filter": "pass",
        "C3_audit_record": "pass",
    }
    assert record["findings"] == {"conflict": 0, "suspicious": 1, "insufficient": 1}
    assert record["output_digest"].startswith("sha256:")
    assert "mock" in record["notes"]

    assert outcome.gate_results_path is not None
    gate_path = outcome.gate_results_path
    assert gate_path.name == "run-001.gate-results.jsonl"
    gate = json.loads(gate_path.read_text(encoding="utf-8"))
    assert gate["run_id"] == "run-001"
    assert gate["record"] == "run-001.jsonl"
    assert gate["record_digest"].startswith("sha256:")
    assert gate["audit_result"] == "pass"
    assert gate["gate_results"]["C3_audit_record"] == "pass"
    assert gate["failures"] == []


def test_api_key_value_is_never_written(tmp_path, snapshot_path):
    secret = "unit-test-secret-value-123456"
    outcome = explain_snapshot(
        snapshot_path,
        env={"PINLENS_MODEL_PROVIDER": "mock", "PINLENS_MODEL_API_KEY": secret},
        record_dir=tmp_path / "records",
        run_id="run-001",
    )

    assert outcome.record_path is not None
    text = outcome.record_path.read_text(encoding="utf-8")
    assert secret not in text
    assert "env:PINLENS_MODEL_API_KEY" in text


def test_degraded_record_when_api_key_missing(tmp_path, snapshot_path):
    outcome = explain_snapshot(
        snapshot_path,
        env={
            "PINLENS_MODEL_PROVIDER": "openai_compatible",
            "PINLENS_MODEL_BASE_URL": "https://api.example.invalid/v1",
            "PINLENS_MODEL_NAME": "demo-model",
        },
        record_dir=tmp_path / "records",
        run_id="run-002",
    )

    assert outcome.status == "degraded"
    assert outcome.source == "template"
    record = json.loads(outcome.record_path.read_text(encoding="utf-8"))
    assert record["status"] == "degraded"
    assert record["provider"] == "openai_compatible"
    assert record["endpoint"] == "https://api.example.invalid/v1"
    assert record["gates"]["C1_payload_whitelist"] == "pass"
    assert record["gates"]["C2_outbound_filter"] == "pass"
    assert record["gates"]["C3_audit_record"] == "not_run"
    assert outcome.gates["C3_audit_record"] == "pass"
    assert record["output_digest"].startswith("sha256:")
    assert "PINLENS_MODEL_API_KEY" in record["notes"]


def test_blocked_record_when_c1_rejects_unstructured_decision(tmp_path, snapshot_path):
    bad_record = _bad_verdicts_record(tmp_path, snapshot_path)
    outcome = explain_snapshot(
        snapshot_path,
        from_record=bad_record,
        env={"PINLENS_MODEL_PROVIDER": "mock"},
        record_dir=tmp_path / "records",
        run_id="run-003",
    )

    assert outcome.status == "blocked"
    assert outcome.record_path is not None
    text = outcome.record_path.read_text(encoding="utf-8")
    record = json.loads(text)
    assert record["status"] == "blocked"
    assert record["gates"]["C1_payload_whitelist"] == "fail"
    assert record["gates"]["C2_outbound_filter"] == "not_run"
    assert record["gates"]["C3_audit_record"] == "not_run"
    assert outcome.gates["C3_audit_record"] == "pass"
    assert record["output_digest"] is None
    assert "C1 拦截" in record["notes"]
    assert "reviewer" not in text
    assert ".eprj3" not in text


def test_verify_record_rejects_writer_self_certified_c3(tmp_path):
    record_path = write_record(
        {
            "run_id": "run-009",
            "mode": "replay",
            "provider": "mock",
            "model": "mock-1",
            "endpoint": "mock://local",
            "key_source": "env:PINLENS_MODEL_API_KEY",
            "input_digest": "sha256:" + "0" * 64,
            "rule_pack": "rules-0.1.0",
            "gates": {
                "C1_payload_whitelist": "pass",
                "C2_outbound_filter": "pass",
                "C3_audit_record": "pass",
            },
            "status": "ok",
            "findings": {"conflict": 0, "suspicious": 0, "insufficient": 0},
            "output_digest": "sha256:" + "1" * 64,
            "started_at": "2026-12-15T00:00:00Z",
            "finished_at": "2026-12-15T00:00:01Z",
            "operator": "tester",
            "notes": "",
        },
        tmp_path,
    )

    audit = verify_record(record_path, run_id="run-009")

    assert not audit.passed
    assert audit.gates["C3_audit_record"] == "fail"
    assert any("自证" in failure for failure in audit.failures)


def test_verify_record_rejects_missing_or_extra_fields(tmp_path):
    record_path = write_record(
        {"run_id": "run-010", "status": "ok", "extra": "x"}, tmp_path
    )

    audit = verify_record(record_path, run_id="run-010")

    assert not audit.passed
    assert any("缺少字段" in failure for failure in audit.failures)
    assert any("契约外字段" in failure for failure in audit.failures)


def test_verify_record_rejects_unreadable_file(tmp_path):
    with pytest.raises(AuditError):
        verify_record(tmp_path / "missing.jsonl", run_id="run-404")


def test_no_model_does_not_write_a_model_run(tmp_path, snapshot_path):
    outcome = explain_snapshot(
        snapshot_path,
        use_model=False,
        record_dir=tmp_path / "records",
    )

    assert outcome.status == "ok"
    assert outcome.source == "template"
    assert outcome.record_path is None
    assert not (tmp_path / "records").exists()


def test_next_run_id_and_append(tmp_path):
    first = write_record({"run_id": "run-001", "status": "ok"}, tmp_path)
    assert first.name == "run-001.jsonl"
    assert next_run_id(tmp_path) == "run-002"

    write_record({"run_id": "run-001", "status": "degraded"}, tmp_path)
    lines = first.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2


def _record_with_digest(tmp_path, snapshot_path, digest):
    data = verdicts_to_record(review_snapshot(snapshot_path).report)
    if digest is None:
        data.pop("input_digest")
    else:
        data["input_digest"] = digest
    path = tmp_path / "replay.verdicts.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_from_record_accepts_matching_input_digest(tmp_path, snapshot_path):
    record = _record_with_digest(
        tmp_path, snapshot_path, review_snapshot(snapshot_path).report.input_digest
    )

    outcome = explain_snapshot(
        snapshot_path,
        from_record=record,
        env={"PINLENS_MODEL_PROVIDER": "mock"},
        record_dir=tmp_path / "records",
        run_id="run-011",
    )

    assert outcome.status == "ok"


def test_from_record_rejects_digest_mismatch(tmp_path, snapshot_path):
    record = _record_with_digest(tmp_path, snapshot_path, "sha256:" + "0" * 64)

    with pytest.raises(ExplainError) as error:
        explain_snapshot(
            snapshot_path,
            from_record=record,
            env={"PINLENS_MODEL_PROVIDER": "mock"},
            record_dir=tmp_path / "records",
        )

    assert "input_digest" in str(error.value)
    assert not (tmp_path / "records").exists()


def test_from_record_rejects_missing_or_invalid_digest(tmp_path, snapshot_path):
    for digest in (None, "sha256:0", ""):
        record = _record_with_digest(tmp_path, snapshot_path, digest)
        with pytest.raises(ExplainError) as error:
            explain_snapshot(
                snapshot_path,
                from_record=record,
                env={"PINLENS_MODEL_PROVIDER": "mock"},
                record_dir=tmp_path / "records",
            )
        assert "input_digest" in str(error.value)
