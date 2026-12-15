"""CLI：doctor / capture 的参数、退出码、dry-run 与输出物。"""

import json

import pytest

from pinlens.capture import commands
from pinlens.capture.version_gate import record_baseline
from pinlens.cli.main import main
from pinlens.contracts.snapshot import parse_snapshot

from fake_lceda import (
    FAKE_SESSION_ID,
    FAKE_SESSION_ID_2,
    SYNTHETIC_APIS,
    ScriptedClient,
    session_entry,
    synthetic_responses,
)


def _patch_client(monkeypatch, client):
    monkeypatch.setattr(
        commands, "build_client", lambda args, observer=None: client.build_client(args, observer=observer)
    )


def test_doctor_without_client_exits_five(capsys):
    code = main(["doctor", "--lceda-exe", "/nonexistent/lceda-pro"])
    assert code == 5
    assert "E-101" in capsys.readouterr().err


def test_doctor_reports_version_and_api_baseline(tmp_path, monkeypatch, capsys):
    client = ScriptedClient(apis=SYNTHETIC_APIS)
    _patch_client(monkeypatch, client)
    code = main(["doctor", "--record-baseline", "--baseline-dir", str(tmp_path)])
    assert code == 0
    out = capsys.readouterr().out
    assert "判定：通过" in out
    assert "版本：4.1.126（来源：session list title）" in out
    assert "会话：1 个（alive 1 个）" in out
    assert "mode=unverified" in out
    assert "demo-project" not in out, "会话标题不得出现在输出中"
    assert (tmp_path / "4.1.126.json").is_file()


def test_doctor_never_calls_version_flag(monkeypatch, capsys):
    client = ScriptedClient(apis=SYNTHETIC_APIS)
    _patch_client(monkeypatch, client)
    assert main(["doctor"]) == 0
    assert client.session_calls == 1
    assert "session list" in capsys.readouterr().out


def test_doctor_below_minimum_version_exits_five(monkeypatch, capsys):
    _patch_client(monkeypatch, ScriptedClient(version="4.1.59"))
    code = main(["doctor"])
    assert code == 5
    assert "E-103" in capsys.readouterr().err


def test_doctor_check_api_without_baseline_exits_eight(tmp_path, monkeypatch, capsys):
    _patch_client(monkeypatch, ScriptedClient(apis=SYNTHETIC_APIS))
    code = main(["doctor", "--check-api", "--baseline-dir", str(tmp_path)])
    assert code == 8
    assert "E-302" in capsys.readouterr().err


def test_doctor_check_api_match_exits_zero(tmp_path, monkeypatch, capsys):
    client = ScriptedClient(apis=SYNTHETIC_APIS)
    record_baseline(client, baseline_dir=tmp_path, version="4.1.126")
    _patch_client(monkeypatch, client)
    code = main(["doctor", "--check-api", "--baseline-dir", str(tmp_path)])
    assert code == 0
    assert "API 基线比对：通过" in capsys.readouterr().out


def test_capture_dry_run_touches_nothing(tmp_path, capsys):
    code = main(
        [
            "capture",
            "--project",
            "uuid-1",
            "--out-dir",
            str(tmp_path),
            "--dry-run",
            "--lceda-exe",
            "/nonexistent/lceda-pro",
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "不执行任何客户端命令" in out
    assert "lceda-pro session list" in out
    assert "openProject：拒绝" in out
    assert list(tmp_path.iterdir()) == []


def test_capture_writes_l2_snapshot_and_audit(tmp_path, monkeypatch, capsys):
    client = ScriptedClient(apis=SYNTHETIC_APIS, responses=synthetic_responses())
    _patch_client(monkeypatch, client)
    code = main(["capture", "--project", "uuid-1", "--out-dir", str(tmp_path)])
    assert code == 0

    snapshots = list(tmp_path.glob("*.snapshot.json"))
    assert len(snapshots) == 1
    payload = json.loads(snapshots[0].read_text(encoding="utf-8"))
    snapshot = parse_snapshot(payload, source="capture")
    assert snapshot.fixture_level == "L2"
    assert not any("project.open" in item["script"] for item in client.invocations)
    assert all(item["session"] == FAKE_SESSION_ID for item in client.invocations)

    summaries = list(tmp_path.glob("*.capture.json"))
    summary = json.loads(summaries[0].read_text(encoding="utf-8"))
    assert summary["redaction_level"] == "L2"
    assert len(summary["operations"]) == 6
    assert summary["object_counts"]["components"] == 2

    audit_files = list((tmp_path / "audit").glob("*.jsonl"))
    events = [json.loads(line)["event"] for line in audit_files[0].read_text(encoding="utf-8").splitlines()]
    assert "client_call" in events
    assert "operation" in events
    assert "hash_check" in events

    out = capsys.readouterr().out
    assert "采集完成" in out
    assert "hash_check=unavailable" in out


def test_capture_without_client_exits_five(tmp_path, capsys):
    code = main(
        ["capture", "--project", "uuid-1", "--out-dir", str(tmp_path), "--lceda-exe", "/nonexistent/lceda-pro"]
    )
    assert code == 5
    assert "E-101" in capsys.readouterr().err


def test_capture_business_failure_exits_seven(tmp_path, monkeypatch, capsys):
    responses = [{"ok": True, "value": {"ok": False, "error": "permission denied"}}]
    client = ScriptedClient(apis=SYNTHETIC_APIS, responses=responses)
    _patch_client(monkeypatch, client)
    code = main(["capture", "--project", "uuid-1", "--out-dir", str(tmp_path)])
    assert code == 7
    assert "E-203" in capsys.readouterr().err
    assert list(tmp_path.glob("*.snapshot.json")) == []

    audit = next((tmp_path / "audit").glob("*.jsonl"))
    events = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    hash_events = [event for event in events if event["event"] == "hash_check"]
    assert hash_events, "失败路径也必须留下 hash_check"
    assert hash_events[-1]["status"] == "unavailable"
    assert "未提供" in hash_events[-1]["note"]
    failed = [event for event in events if event["event"] == "capture_failed"]
    assert failed and failed[-1]["code"] == "E-203"


def test_capture_failure_records_before_and_after_hash(tmp_path, monkeypatch, capsys):
    project_file = tmp_path / "demo.eprj3"
    project_file.write_text("design-v1", encoding="utf-8")
    responses = [{"ok": True, "value": {"ok": False, "error": "permission denied"}}]
    client = ScriptedClient(apis=SYNTHETIC_APIS, responses=responses)
    _patch_client(monkeypatch, client)

    code = main(
        [
            "capture",
            "--project",
            "uuid-1",
            "--out-dir",
            str(tmp_path / "capture"),
            "--project-file",
            str(project_file),
        ]
    )

    assert code == 7
    audit = next((tmp_path / "capture" / "audit").glob("*.jsonl"))
    events = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    hash_event = [event for event in events if event["event"] == "hash_check"][-1]
    assert hash_event["status"] == "unchanged"
    assert hash_event["before"].startswith("sha256:")
    assert hash_event["before"] == hash_event["after"]
    assert [event["code"] for event in events if event["event"] == "capture_failed"] == ["E-203"]


def test_capture_failure_does_not_mask_hash_change(tmp_path, monkeypatch, capsys):
    project_file = tmp_path / "demo.eprj3"
    project_file.write_text("design-v1", encoding="utf-8")
    responses = [{"ok": True, "value": {"ok": False, "error": "permission denied"}}]
    client = ScriptedClient(apis=SYNTHETIC_APIS, responses=responses)
    client.on_invoke = lambda script, session: project_file.write_text("design-v2", encoding="utf-8")
    _patch_client(monkeypatch, client)

    code = main(
        [
            "capture",
            "--project",
            "uuid-1",
            "--out-dir",
            str(tmp_path / "capture"),
            "--project-file",
            str(project_file),
        ]
    )

    assert code == 7, "失败路径保留原始错误码，不被 E-403 覆盖"
    audit = next((tmp_path / "capture" / "audit").glob("*.jsonl"))
    events = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    hash_event = [event for event in events if event["event"] == "hash_check"][-1]
    assert hash_event["status"] == "changed"
    assert hash_event["before"] != hash_event["after"]
    assert [event["code"] for event in events if event["event"] == "capture_failed"] == ["E-203"]


def test_capture_hash_change_exits_six(tmp_path, monkeypatch, capsys):
    project_file = tmp_path / "demo.eprj3"
    project_file.write_text("design-v1", encoding="utf-8")
    client = ScriptedClient(apis=SYNTHETIC_APIS, responses=synthetic_responses())
    client.on_invoke = lambda script, session: project_file.write_text("design-v2", encoding="utf-8")
    _patch_client(monkeypatch, client)
    code = main(
        [
            "capture",
            "--project",
            "uuid-1",
            "--out-dir",
            str(tmp_path / "capture"),
            "--project-file",
            str(project_file),
        ]
    )
    assert code == 6
    assert "E-403" in capsys.readouterr().err


def test_capture_empty_sheet_list_exits_seven(tmp_path, monkeypatch, capsys):
    client = ScriptedClient(apis=SYNTHETIC_APIS, responses=[{"id": "PRJ-TEST-9001"}, []])
    _patch_client(monkeypatch, client)
    code = main(["capture", "--project", "uuid-1", "--out-dir", str(tmp_path)])
    assert code == 7
    assert "E-204" in capsys.readouterr().err


def test_capture_multiple_alive_sessions_requires_session_flag(tmp_path, monkeypatch, capsys):
    client = ScriptedClient(
        apis=SYNTHETIC_APIS,
        responses=synthetic_responses(),
        sessions=[
            session_entry(FAKE_SESSION_ID),
            session_entry(FAKE_SESSION_ID_2),
        ],
    )
    _patch_client(monkeypatch, client)
    code = main(["capture", "--project", "uuid-1", "--out-dir", str(tmp_path)])
    assert code == 5
    assert "E-104" in capsys.readouterr().err


def test_capture_explicit_session_is_used(tmp_path, monkeypatch):
    client = ScriptedClient(
        apis=SYNTHETIC_APIS,
        responses=synthetic_responses(),
        sessions=[
            session_entry(FAKE_SESSION_ID),
            session_entry(FAKE_SESSION_ID_2),
        ],
    )
    _patch_client(monkeypatch, client)
    code = main(
        [
            "capture",
            "--project",
            "uuid-1",
            "--out-dir",
            str(tmp_path),
            "--session",
            FAKE_SESSION_ID_2,
        ]
    )
    assert code == 0
    assert all(item["session"] == FAKE_SESSION_ID_2 for item in client.invocations)


def test_doctor_without_alive_session_exits_five(monkeypatch, capsys):
    client = ScriptedClient(sessions=[session_entry(status="dead")])
    _patch_client(monkeypatch, client)
    code = main(["doctor"])
    assert code == 5
    assert "E-104" in capsys.readouterr().err


def test_capture_allows_project_open_only_with_flag(tmp_path, monkeypatch):
    apis = SYNTHETIC_APIS + ["test.project.open"]
    responses = [True] + synthetic_responses()
    client = ScriptedClient(apis=apis, responses=responses)
    _patch_client(monkeypatch, client)
    code = main(
        [
            "capture",
            "--project",
            "uuid-1",
            "--out-dir",
            str(tmp_path),
            "--allow-project-open",
        ]
    )
    assert code == 0
    first = client.invocations[0]
    assert "test.project.open" in first["script"]
    assert '"uuid-1"' in first["script"]


def test_capture_l1_output_is_not_l2(tmp_path, monkeypatch, capsys):
    client = ScriptedClient(apis=SYNTHETIC_APIS, responses=synthetic_responses())
    _patch_client(monkeypatch, client)
    code = main(
        ["capture", "--project", "uuid-1", "--out-dir", str(tmp_path), "--redaction", "L1"]
    )
    assert code == 0
    payload = json.loads(next(tmp_path.glob("*.snapshot.json")).read_text(encoding="utf-8"))
    assert payload["fixture"]["level"] == "L1"
    assert "禁止入库" in capsys.readouterr().out


def test_capture_write_api_never_reaches_client(tmp_path, monkeypatch, capsys):
    apis = [name for name in SYNTHETIC_APIS if name != "test.sch.net.list"]
    apis.append("test.sch.net.getSave")
    responses = [
        dict({"id": "PRJ-TEST-9001", "name": "测试采集工程"}),
        [{"id": "sheet-token-a", "name": "主图页"}],
        [{"id": "comp-token-u1", "ref": "U1", "kind": "ic"}],
        [{"number": "1", "name": "VDD", "net": "N_VDD"}],
    ]
    client = ScriptedClient(apis=apis, responses=responses)
    _patch_client(monkeypatch, client)
    code = main(["capture", "--project", "uuid-1", "--out-dir", str(tmp_path)])
    assert code == 0
    assert not any("getSave" in item["script"] for item in client.invocations)
