"""readonly_guard：白名单、写入拒绝、前后哈希与 JSONL 审计。"""

import json

import pytest

from pinlens.capture.errors import CaptureError
from pinlens.capture.readonly_guard import (
    AuditLog,
    ReadonlyGuard,
    digest_file,
    looks_like_write,
)


def _guard(tmp_path, **kwargs):
    audit = AuditLog(tmp_path / "audit" / "run-test.jsonl", run_id="run-test", redaction="L2")
    return ReadonlyGuard(audit=audit, **kwargs), audit


def _lines(audit):
    return [json.loads(line) for line in audit.path.read_text(encoding="utf-8").splitlines()]


def test_unknown_operation_is_rejected(tmp_path):
    guard, audit = _guard(tmp_path)
    with pytest.raises(CaptureError) as error:
        guard.validate("project.delete")
    assert error.value.code == "E-401"
    assert int(error.value.exit_code) == 6
    assert _lines(audit)[0]["event"] == "guard_denied"


def test_write_api_name_is_rejected(tmp_path):
    guard, _ = _guard(tmp_path)
    with pytest.raises(CaptureError) as error:
        guard.validate("sheet.list", "eda.sch.saveAs")
    assert error.value.code == "E-401"
    assert "写入动词" in str(error.value)


def test_write_pattern_detection():
    assert not looks_like_write("eda.sch.PrimitiveComponent.getAll")
    assert looks_like_write("eda.sch.saveAs")
    assert looks_like_write("eda.dmt_Component.update")
    assert looks_like_write("eda.sheet.resetAll")
    assert looks_like_write("eda.project.deleteAll")


def test_write_script_is_rejected(tmp_path):
    guard, audit = _guard(tmp_path)
    with pytest.raises(CaptureError) as error:
        guard.validate_script("eda.project.save('x')")
    assert error.value.code == "E-401"
    assert _lines(audit)[-1]["event"] == "guard_denied"


def test_open_project_denied_by_default(tmp_path):
    guard, _ = _guard(tmp_path, project_uuid="uuid-1")
    with pytest.raises(CaptureError) as error:
        guard.validate("project.open", "eda.project.open")
    assert error.value.code == "E-404"


def test_open_project_requires_explicit_uuid(tmp_path):
    guard, _ = _guard(tmp_path, allow_project_open=True, project_uuid="")
    with pytest.raises(CaptureError) as error:
        guard.validate("project.open", "eda.project.open")
    assert error.value.code == "E-404"


def test_open_project_allowed_with_flag_and_uuid(tmp_path):
    guard, _ = _guard(tmp_path, allow_project_open=True, project_uuid="uuid-1")
    guard.validate("project.open", "eda.project.open")


def test_hash_unchanged_passes(tmp_path):
    project_file = tmp_path / "demo.eprj3"
    project_file.write_text("design-v1", encoding="utf-8")
    guard, audit = _guard(tmp_path, project_file=project_file)
    guard.start()
    check = guard.finish()
    assert check.status == "unchanged"
    assert check.before == digest_file(project_file)
    events = [line["event"] for line in _lines(audit)]
    assert "capture_start" in events
    assert "hash_check" in events


def test_hash_changed_exits_six(tmp_path):
    project_file = tmp_path / "demo.eprj3"
    project_file.write_text("design-v1", encoding="utf-8")
    guard, _ = _guard(tmp_path, project_file=project_file)
    guard.start()
    project_file.write_text("design-v2", encoding="utf-8")
    with pytest.raises(CaptureError) as error:
        guard.finish()
    assert error.value.code == "E-403"
    assert int(error.value.exit_code) == 6


def test_missing_project_file_is_input_error(tmp_path):
    guard, _ = _guard(tmp_path, project_file=tmp_path / "missing.eprj3")
    with pytest.raises(CaptureError) as error:
        guard.start()
    assert error.value.code == "E-105"
    assert int(error.value.exit_code) == 4


def test_hash_unavailable_is_recorded_not_passed(tmp_path):
    guard, audit = _guard(tmp_path)
    guard.start()
    check = guard.finish()
    assert check.status == "unavailable"
    record = [line for line in _lines(audit) if line["event"] == "hash_check"][0]
    assert record["status"] == "unavailable"


def test_audit_redacts_paths_emails_and_run_metadata(tmp_path):
    guard, audit = _guard(tmp_path)
    guard.record(
        "client_call",
        command="lceda-pro session list",
        stderr="open C:\\Users\\alice\\proj.eprj3 failed, mail alice@example.com",
    )
    record = _lines(audit)[0]
    assert record["run_id"] == "run-test"
    assert record["redaction"] == "L2"
    raw = audit.path.read_text(encoding="utf-8")
    assert "alice" not in raw
    assert "<path>" in raw
    assert "<email>" in raw
