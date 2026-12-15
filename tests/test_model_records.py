"""C3：运行记录 JSONL、三类状态与密钥不落盘。"""

import json

from pinlens.explain import explain_snapshot, verdicts_to_record
from pinlens.model.records import next_run_id, write_record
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
    data["verdicts"][0]["decision"] = "D5 来源路径 " + "/" + "home/reviewer/private/board.eprj3"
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
        "C3_audit_record": "pass",
    }
    assert record["findings"] == {"conflict": 0, "suspicious": 1, "insufficient": 1}
    assert record["output_digest"].startswith("sha256:")
    assert "mock" in record["notes"]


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
    assert record["gates"]["C3_audit_record"] == "pass"
    assert record["output_digest"].startswith("sha256:")
    assert "PINLENS_MODEL_API_KEY" in record["notes"]


def test_blocked_record_when_c2_hits(tmp_path, snapshot_path):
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
    assert record["gates"]["C1_payload_whitelist"] == "pass"
    assert record["gates"]["C2_outbound_filter"] == "fail"
    assert record["gates"]["C3_audit_record"] == "pass"
    assert record["output_digest"] is None
    assert "C2 拦截" in record["notes"]
    assert "reviewer" not in text
    assert ".eprj3" not in text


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
