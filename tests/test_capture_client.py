"""cli_client：命令构造、可执行文件解析、错误映射与会话解析。"""

import subprocess

import pytest

from pinlens.capture.cli_client import LcedaClient, parse_sessions
from pinlens.capture.envelope import parse_envelope
from pinlens.capture.errors import CaptureError

from fake_lceda import QueueRunner, envelope_text


def _client(tmp_path, outputs, **kwargs):
    executable = tmp_path / "lceda-pro"
    executable.write_text("", encoding="utf-8")
    runner = QueueRunner(outputs)
    client = LcedaClient(executable=str(executable), runner=runner, **kwargs)
    return client, runner


def test_session_list_invokes_expected_subcommand(tmp_path):
    client, runner = _client(tmp_path, [{"stdout": envelope_text([{"id": "s1", "mode": "ONLINE"}])}])
    envelope = client.session_list()
    argv, timeout = runner.calls[0]
    assert argv[1:] == ("session", "list")
    assert timeout == 60.0
    assert parse_sessions(envelope)[0].is_online


def test_invoke_passes_ext_uuid_and_body_flag(tmp_path):
    script = "(async () => ({ok: true, value: 1}))()"
    client, runner = _client(tmp_path, [{"stdout": envelope_text({"ok": True, "value": 1})}])
    envelope = client.invoke(script, session="session-1")
    argv, _ = runner.calls[0]
    assert argv[1:5] == ("invoke", "--ext-uuid", "eda", "--script")
    assert argv[5] == script
    assert argv[6:] == ("--session", "session-1")
    assert envelope.value == {"ok": True, "value": 1}


def test_invoke_without_session_omits_session_flag(tmp_path):
    client, runner = _client(tmp_path, [{"stdout": envelope_text({"x": 1})}])
    client.invoke("(async () => 1)()")
    argv, _ = runner.calls[0]
    assert "--session" not in argv


def test_doc_api_optional_name(tmp_path):
    client, runner = _client(
        tmp_path,
        [{"stdout": envelope_text(["a.b"])}, {"stdout": envelope_text({"name": "a.b"})}],
    )
    client.doc_api()
    client.doc_api("a.b")
    assert runner.calls[0][0][1:] == ("doc", "api")
    assert runner.calls[1][0][1:] == ("doc", "api", "a.b")


def test_body_flag_can_be_overridden_for_local_client(tmp_path):
    client, runner = _client(
        tmp_path,
        [{"stdout": envelope_text({})}],
        env={"PINLENS_LCEDA_INVOKE_BODY_FLAG": "--code"},
    )
    client.invoke("(async () => 1)()")
    assert runner.calls[0][0][4] == "--code"


def test_missing_executable_raises_e101(tmp_path):
    client = LcedaClient(env={"PATH": ""}, runner=QueueRunner([]))
    with pytest.raises(CaptureError) as error:
        client.session_list()
    assert error.value.code == "E-101"
    assert int(error.value.exit_code) == 5


def test_nonexistent_explicit_path_raises_e101(tmp_path):
    client = LcedaClient(executable=str(tmp_path / "missing" / "lceda-pro"))
    with pytest.raises(CaptureError) as error:
        client.resolve_executable()
    assert error.value.code == "E-101"


def test_nonzero_returncode_raises_e102_and_redacts_stderr(tmp_path):
    client, _ = _client(
        tmp_path,
        [{"returncode": 2, "stderr": "cannot open C:\\Users\\alice\\demo.eprj3"}],
    )
    with pytest.raises(CaptureError) as error:
        client.session_list()
    assert error.value.code == "E-102"
    assert "alice" not in str(error.value)
    assert "<path>" in str(error.value)


def test_timeout_raises_e102(tmp_path):
    client, _ = _client(tmp_path, [subprocess.TimeoutExpired(cmd="lceda-pro", timeout=1)])
    with pytest.raises(CaptureError) as error:
        client.session_list()
    assert error.value.code == "E-102"
    assert "超时" in str(error.value)


def test_observer_receives_each_call(tmp_path):
    seen = []
    client, _ = _client(
        tmp_path,
        [{"stdout": envelope_text([{"id": "s1"}])}],
        observer=lambda label, result: seen.append((label, result.returncode)),
    )
    client.session_list()
    assert seen == [("lceda-pro session list", 0)]


def test_parse_sessions_container_shape():
    envelope = parse_envelope(
        '{"ok": true, "value": {"sessions": [{"sessionId": "abc", "status": "ONLINE"}]}}'
    )
    sessions = parse_sessions(envelope)
    assert sessions[0].id == "abc"
    assert sessions[0].is_online


def test_parse_sessions_unknown_mode_is_not_online():
    envelope = parse_envelope('{"ok": true, "value": [{"id": "s1", "title": "demo"}]}')
    sessions = parse_sessions(envelope)
    assert sessions[0].mode == "UNKNOWN"
    assert not sessions[0].is_online


def test_parse_sessions_empty_raises_e104():
    envelope = parse_envelope('{"ok": true, "value": []}')
    with pytest.raises(CaptureError) as error:
        parse_sessions(envelope)
    assert error.value.code == "E-104"


def test_parse_sessions_ignores_entries_without_id():
    envelope = parse_envelope('{"ok": true, "value": [{"mode": "ONLINE"}]}')
    with pytest.raises(CaptureError) as error:
        parse_sessions(envelope)
    assert error.value.code == "E-104"
