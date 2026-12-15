"""cli_client：真实命令面（--code-file / --session / --args / --timeout）与会话解析。"""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from pinlens.capture.cli_client import (
    INVOKE_FLAGS,
    LcedaClient,
    parse_sessions,
)
from pinlens.capture.envelope import parse_envelope
from pinlens.capture.errors import CaptureError

from fake_lceda import (
    FAKE_SESSION_ID,
    FAKE_SESSION_ID_2,
    QueueRunner,
    envelope_text,
    session_entry,
)


def _client(tmp_path, outputs, **kwargs):
    executable = tmp_path / "lceda-pro"
    executable.write_text("", encoding="utf-8")
    runner = QueueRunner(outputs)
    client = LcedaClient(executable=str(executable), runner=runner, **kwargs)
    return client, runner


def test_session_list_uses_real_shape_and_alive_status(tmp_path):
    session = session_entry()
    client, runner = _client(tmp_path, [{"stdout": envelope_text([session])}])
    sessions = parse_sessions(client.session_list())
    assert runner.calls[0][0][1:] == ("session", "list")
    assert sessions[0].id == FAKE_SESSION_ID
    assert sessions[0].alive is True
    assert sessions[0].mode == "unverified"
    assert "V4.1.126" in sessions[0].title


def test_invoke_uses_code_file_and_real_flag_surface(tmp_path):
    script = "(async () => ({ok: true, value: 1}))()"
    seen = {}

    def runner(argv, timeout):
        code_index = list(argv).index("--code-file")
        code_path = Path(argv[code_index + 1])
        seen["path"] = code_path
        seen["content"] = code_path.read_text(encoding="utf-8")
        seen["argv"] = tuple(argv)
        return SimpleNamespace(returncode=0, stdout=envelope_text({"ok": True, "value": 1}), stderr="")

    client = LcedaClient(
        executable=str(_touch(tmp_path / "lceda-pro")), runner=runner
    )
    envelope = client.invoke(script, session=FAKE_SESSION_ID)
    argv = seen["argv"]

    assert envelope.value == {"ok": True, "value": 1}
    assert argv[1] == "invoke"
    assert argv[2] == "--session" and argv[3] == FAKE_SESSION_ID
    assert argv[4:6] == ("--ext-uuid", "eda")
    assert "--code-file" in argv
    assert "--script" not in argv
    assert argv[argv.index("--args") + 1] == "{}"
    assert argv[argv.index("--timeout") + 1] == "60000"
    assert seen["content"] == script
    assert not seen["path"].exists(), "临时 JS 文件必须在调用后清理"

    flags = {part for part in argv if part.startswith("--")}
    assert flags <= INVOKE_FLAGS


def test_invoke_flag_surface_matches_real_help():
    assert INVOKE_FLAGS == {
        "--session",
        "--code",
        "--fn",
        "--args",
        "--ext-uuid",
        "--timeout",
        "--code-file",
    }


def test_code_mode_uses_inline_code_for_small_snippet(tmp_path):
    client, runner = _client(
        tmp_path,
        [{"stdout": envelope_text({"ok": True})}],
        env={"PINLENS_LCEDA_CODE_MODE": "code"},
    )
    client.invoke("(async () => 1)()", session=FAKE_SESSION_ID)
    argv = runner.calls[0][0]
    assert "--code" in argv
    assert "--code-file" not in argv


def test_code_mode_rejects_large_script(tmp_path):
    client, _ = _client(tmp_path, [], env={"PINLENS_LCEDA_CODE_MODE": "code"})
    with pytest.raises(CaptureError) as error:
        client.invoke("x" * 5000, session=FAKE_SESSION_ID)
    assert error.value.code == "E-106"
    assert int(error.value.exit_code) == 4


def test_invoke_requires_session(tmp_path):
    client, _ = _client(tmp_path, [])
    with pytest.raises(CaptureError) as error:
        client.invoke("(async () => 1)()", session="")
    assert error.value.code == "E-104"


def test_observer_display_hides_session_code_and_args(tmp_path):
    seen = []
    client, _ = _client(
        tmp_path,
        [{"stdout": envelope_text({"ok": True})}],
        observer=lambda label, result: seen.append(result.command.display()),
    )
    client.invoke("(async () => 1)()", session=FAKE_SESSION_ID)
    display = seen[0]
    assert FAKE_SESSION_ID not in display
    assert "<session-id>" in display
    assert "<code-file>" in display
    assert "<args>" in display


def test_doc_api_extra_args_are_configurable(tmp_path):
    client, runner = _client(
        tmp_path,
        [{"stdout": envelope_text(["a.b"])}],
        env={"PINLENS_LCEDA_DOC_API_ARGS": "--json"},
    )
    client.doc_api()
    assert runner.calls[0][0][1:] == ("doc", "api", "--json")


def test_doc_api_optional_name(tmp_path):
    client, runner = _client(
        tmp_path,
        [{"stdout": envelope_text(["a.b"])}, {"stdout": envelope_text({"name": "a.b"})}],
    )
    client.doc_api()
    client.doc_api("a.b")
    assert runner.calls[0][0][1:] == ("doc", "api")
    assert runner.calls[1][0][1:] == ("doc", "api", "a.b")


def test_missing_executable_raises_e101():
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


def test_parse_sessions_missing_id_is_ignored():
    envelope = parse_envelope('{"ok": true, "value": [{"status": "alive"}]}')
    with pytest.raises(CaptureError) as error:
        parse_sessions(envelope)
    assert error.value.code == "E-104"


def test_parse_sessions_no_alive_is_e104():
    envelope = parse_envelope(
        json.dumps({"ok": True, "value": [session_entry(status="dead")]})
    )
    with pytest.raises(CaptureError) as error:
        parse_sessions(envelope)
    assert error.value.code == "E-104"
    assert "启动" in error.value.hint


def test_parse_sessions_empty_is_e104():
    envelope = parse_envelope('{"ok": true, "value": []}')
    with pytest.raises(CaptureError) as error:
        parse_sessions(envelope)
    assert error.value.code == "E-104"


def test_parse_sessions_keeps_all_sessions():
    envelope = parse_envelope(
        json.dumps(
            {
                "ok": True,
                "value": [session_entry(FAKE_SESSION_ID), session_entry(FAKE_SESSION_ID_2)],
            }
        )
    )
    sessions = parse_sessions(envelope)
    assert [session.id for session in sessions] == [FAKE_SESSION_ID, FAKE_SESSION_ID_2]
    assert all(session.alive for session in sessions)


def _patch_subprocess(monkeypatch, seen, stdout):
    def fake_run(argv, **kwargs):
        seen["encoding"] = kwargs.get("encoding")
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr(
        "pinlens.capture.cli_client.subprocess.run", fake_run
    )


def test_encoding_defaults_to_utf8_for_subprocess(tmp_path, monkeypatch):
    seen = {}
    _patch_subprocess(monkeypatch, seen, envelope_text([session_entry()]))
    client = LcedaClient(executable=str(_touch(tmp_path / "lceda-pro")))

    client.session_list()

    assert seen["encoding"] == "utf-8"


def test_encoding_env_is_applied_by_default(tmp_path, monkeypatch):
    seen = {}
    _patch_subprocess(monkeypatch, seen, envelope_text([session_entry()]))
    client = LcedaClient(
        executable=str(_touch(tmp_path / "lceda-pro")),
        env={"PINLENS_LCEDA_ENCODING": "gbk"},
    )

    client.session_list()

    assert seen["encoding"] == "gbk"


def test_bytes_stdout_is_decoded_with_configured_encoding(tmp_path):
    text = envelope_text([session_entry()])

    def runner(argv, timeout):
        return SimpleNamespace(returncode=0, stdout=text.encode("gbk"), stderr="")

    client = LcedaClient(
        executable=str(_touch(tmp_path / "lceda-pro")),
        env={"PINLENS_LCEDA_ENCODING": "gbk"},
        runner=runner,
    )

    sessions = parse_sessions(client.session_list())

    assert sessions[0].id == FAKE_SESSION_ID


def _touch(path):
    path.write_text("", encoding="utf-8")
    return path
