"""version_gate：从 session list 标题取版本、UNKNOWN_FLAG 事实与 API 基线。"""

import json

import pytest

from pinlens.capture.cli_client import LcedaClient, parse_sessions
from pinlens.capture.envelope import EnvelopeState, parse_envelope
from pinlens.capture.errors import CaptureError
from pinlens.capture.version_gate import (
    DEFAULT_BASELINE_DIR,
    api_names_from_envelope,
    baseline_path,
    check_api_baseline,
    compare_baseline,
    detect_version,
    ensure_minimum,
    load_baseline,
    parse_version,
    record_baseline,
)

from fake_lceda import (
    FAKE_SESSION_ID,
    FAKE_SESSION_ID_2,
    ScriptedClient,
    session_entry,
)


def _session_envelope(*sessions):
    return parse_envelope(json.dumps({"ok": True, "value": list(sessions)}))


def test_client_has_no_version_flag_helper():
    """客户端没有 --version，封装层不得保留任何版本命令入口。"""

    assert not hasattr(LcedaClient, "version_text")


def test_unknown_flag_response_is_top_level_failure():
    envelope = parse_envelope(
        '{"ok":false,"error":{"code":"UNKNOWN_FLAG","message":"Unknown global flag: --version"}}'
    )
    assert envelope.state is EnvelopeState.TOP_LEVEL_FAILURE
    with pytest.raises(CaptureError) as error:
        envelope.ensure_ok()
    assert error.value.code == "E-202"
    assert "Unknown global flag" in str(error.value)


def test_detect_version_from_session_title():
    envelope = _session_envelope(session_entry(version="4.1.128"))
    info = detect_version(envelope)
    assert info.version == "4.1.128"
    assert info.source == "session list title"


def test_detect_version_prefers_requested_session():
    envelope = _session_envelope(
        session_entry(FAKE_SESSION_ID, version="4.1.128"),
        session_entry(FAKE_SESSION_ID_2, version="4.1.120"),
    )
    info = detect_version(envelope, session_id=FAKE_SESSION_ID_2)
    assert info.version == "4.1.120"


def test_detect_version_title_without_version_returns_none():
    envelope = parse_envelope(
        json.dumps(
            {
                "ok": True,
                "value": [
                    {"sessionId": FAKE_SESSION_ID, "status": "alive", "title": "demo project"}
                ],
            }
        )
    )
    info = detect_version(envelope)
    assert info.version is None
    assert info.source == "session list title"


def test_parse_version_variants():
    assert parse_version("V4.1.128") == "4.1.128"
    assert parse_version("demo | 嘉立创EDA(专业版) - V4.1.126") == "4.1.126"
    assert parse_version("no version here") is None


def test_version_below_minimum_is_e103():
    with pytest.raises(CaptureError) as error:
        ensure_minimum("4.1.59")
    assert error.value.code == "E-103"
    assert int(error.value.exit_code) == 5


def test_version_exactly_minimum_passes():
    assert ensure_minimum("4.1.60") == "4.1.60"


def test_unknown_version_fails_gate_without_version_flag_hint():
    with pytest.raises(CaptureError) as error:
        ensure_minimum(None)
    assert error.value.code == "E-103"
    assert "--version" in error.value.hint
    assert "不要调用" in error.value.hint


def test_api_names_supports_common_shapes():
    assert api_names_from_envelope(parse_envelope('{"ok": true, "value": ["b.api", "a.api"]}')) == (
        "a.api",
        "b.api",
    )
    assert api_names_from_envelope(
        parse_envelope('{"ok": true, "value": [{"name": "x.api"}, {"apiName": "y.api"}]}')
    ) == ("x.api", "y.api")
    assert api_names_from_envelope(parse_envelope('{"ok": true, "value": {"z.api": "doc"}}')) == (
        "z.api",
    )


def test_api_names_empty_raises_e204():
    with pytest.raises(CaptureError) as error:
        api_names_from_envelope(parse_envelope('{"ok": true, "value": []}'))
    assert error.value.code == "E-204"


def test_record_baseline_writes_names_only(tmp_path):
    client = ScriptedClient(apis=["b.api", "a.api"])
    path, baseline = record_baseline(client, baseline_dir=tmp_path, version="4.1.128")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["client_version"] == "4.1.128"
    assert payload["apis"] == ["a.api", "b.api"]
    assert payload["api_count"] == 2
    assert baseline.digest.startswith("sha256:")


def test_load_baseline_missing_is_e302(tmp_path):
    with pytest.raises(CaptureError) as error:
        load_baseline(tmp_path / "4.1.128.json")
    assert error.value.code == "E-302"
    assert int(error.value.exit_code) == 8


def test_load_baseline_invalid_is_e302(tmp_path):
    path = tmp_path / "4.1.128.json"
    path.write_text('{"client_version": "4.1.128", "apis": "not-a-list"}', encoding="utf-8")
    with pytest.raises(CaptureError) as error:
        load_baseline(path)
    assert error.value.code == "E-302"


def test_check_api_baseline_match(tmp_path):
    client = ScriptedClient(apis=["b.api", "a.api"])
    record_baseline(client, baseline_dir=tmp_path, version="4.1.128")
    diff, current = check_api_baseline(client=client, baseline_dir=tmp_path, client_version="4.1.128")
    assert diff.is_match
    assert current == ("a.api", "b.api")


def test_check_api_baseline_drift_is_e301(tmp_path):
    record_baseline(ScriptedClient(apis=["a.api"]), baseline_dir=tmp_path, version="4.1.128")
    client = ScriptedClient(apis=["a.api", "new.api"])
    with pytest.raises(CaptureError) as error:
        check_api_baseline(client=client, baseline_dir=tmp_path, client_version="4.1.128")
    assert error.value.code == "E-301"
    assert int(error.value.exit_code) == 8
    assert "new.api" in str(error.value)


def test_compare_baseline_reports_missing_and_added(tmp_path):
    path, baseline = record_baseline(
        ScriptedClient(apis=["a.api", "b.api"]), baseline_dir=tmp_path, version="4.1.128"
    )
    diff = compare_baseline(["b.api", "c.api"], baseline, client_version="4.1.128")
    assert diff.missing == ("a.api",)
    assert diff.added == ("c.api",)
    assert not diff.is_match
    assert baseline_path(DEFAULT_BASELINE_DIR, "4.1.128").name == "4.1.128.json"
    assert path.name == "4.1.128.json"


def test_parse_sessions_accepts_real_fixture():
    envelope = _session_envelope(session_entry(version="4.1.128"))
    sessions = parse_sessions(envelope)
    assert sessions[0].id == FAKE_SESSION_ID
    assert sessions[0].status == "alive"
    assert sessions[0].headless is False
