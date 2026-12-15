"""version_gate：版本闸、API 基线记录与比对。"""

import json

import pytest

from pinlens.capture.envelope import parse_envelope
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

from fake_lceda import ScriptedClient, envelope


def test_parse_version_variants():
    assert parse_version("lceda-pro 4.1.126") == "4.1.126"
    assert parse_version("V4.1.123 (build 1)") == "4.1.123"
    assert parse_version("no version here") is None


def test_version_below_minimum_is_e103():
    with pytest.raises(CaptureError) as error:
        ensure_minimum("4.1.59")
    assert error.value.code == "E-103"
    assert int(error.value.exit_code) == 5


def test_version_exactly_minimum_passes():
    assert ensure_minimum("4.1.60") == "4.1.60"


def test_unknown_version_fails_gate():
    with pytest.raises(CaptureError) as error:
        ensure_minimum(None)
    assert error.value.code == "E-103"


def test_detect_version_prefers_cli_flag():
    client = ScriptedClient(version="4.1.126")
    info = detect_version(client)
    assert info.version == "4.1.126"
    assert info.source == "lceda-pro --version"


def test_detect_version_falls_back_to_session_value():
    class NoVersionClient(ScriptedClient):
        def version_text(self):
            raise CaptureError("E-102", "unsupported flag")

    client = NoVersionClient(version="4.1.120")
    session = envelope([{"id": "s1", "mode": "ONLINE", "version": "4.1.125"}])
    info = detect_version(client, session)
    assert info.version == "4.1.125"
    assert info.source == "session list"


def test_api_names_supports_common_shapes():
    assert api_names_from_envelope(envelope(["b.api", "a.api"])) == ("a.api", "b.api")
    assert api_names_from_envelope(
        envelope([{"name": "x.api"}, {"apiName": "y.api"}])
    ) == ("x.api", "y.api")
    assert api_names_from_envelope(envelope({"z.api": "doc"})) == ("z.api",)


def test_api_names_empty_raises_e204():
    with pytest.raises(CaptureError) as error:
        api_names_from_envelope(envelope([]))
    assert error.value.code == "E-204"


def test_record_baseline_writes_names_only(tmp_path):
    client = ScriptedClient(apis=["b.api", "a.api"])
    path, baseline = record_baseline(client, baseline_dir=tmp_path, version="4.1.126")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["client_version"] == "4.1.126"
    assert payload["apis"] == ["a.api", "b.api"]
    assert payload["api_count"] == 2
    assert "工程" not in path.read_text(encoding="utf-8")
    assert baseline.digest.startswith("sha256:")


def test_load_baseline_missing_is_e302(tmp_path):
    with pytest.raises(CaptureError) as error:
        load_baseline(tmp_path / "4.1.126.json")
    assert error.value.code == "E-302"
    assert int(error.value.exit_code) == 8


def test_load_baseline_invalid_is_e302(tmp_path):
    path = tmp_path / "4.1.126.json"
    path.write_text('{"client_version": "4.1.126", "apis": "not-a-list"}', encoding="utf-8")
    with pytest.raises(CaptureError) as error:
        load_baseline(path)
    assert error.value.code == "E-302"


def test_check_api_baseline_match(tmp_path):
    client = ScriptedClient(apis=["b.api", "a.api"])
    record_baseline(client, baseline_dir=tmp_path, version="4.1.126")
    diff, current = check_api_baseline(client=client, baseline_dir=tmp_path, client_version="4.1.126")
    assert diff.is_match
    assert current == ("a.api", "b.api")


def test_check_api_baseline_drift_is_e301(tmp_path):
    record_baseline(ScriptedClient(apis=["a.api"]), baseline_dir=tmp_path, version="4.1.126")
    client = ScriptedClient(apis=["a.api", "new.api"])
    with pytest.raises(CaptureError) as error:
        check_api_baseline(client=client, baseline_dir=tmp_path, client_version="4.1.126")
    assert error.value.code == "E-301"
    assert int(error.value.exit_code) == 8
    assert "new.api" in str(error.value)


def test_compare_baseline_reports_missing_and_added(tmp_path):
    path, baseline = record_baseline(
        ScriptedClient(apis=["a.api", "b.api"]), baseline_dir=tmp_path, version="4.1.126"
    )
    diff = compare_baseline(["b.api", "c.api"], baseline, client_version="4.1.126")
    assert diff.missing == ("a.api",)
    assert diff.added == ("c.api",)
    assert not diff.is_match
    assert baseline_path(DEFAULT_BASELINE_DIR, "4.1.126").name == "4.1.126.json"
    assert path.name == "4.1.126.json"
