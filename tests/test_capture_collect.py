"""collectors / normalize / redact：解析、归一化、脱敏与 K1 契约。"""

import copy
import json

import pytest

from pinlens.capture.collectors import (
    COMPONENT_LIST,
    NET_LIST,
    PIN_LIST,
    PROJECT_META,
    PROJECT_OPEN,
    SHEET_LIST,
    collect,
    resolve_operations,
)
from pinlens.capture.errors import CaptureError
from pinlens.capture.normalize import build_payload, ensure_contract, finalize
from pinlens.capture.readonly_guard import ReadonlyGuard
from pinlens.capture.redact import (
    assert_no_leak,
    collect_identifiers,
    redact_payload,
)
from pinlens.contracts.snapshot import parse_snapshot

from fake_lceda import (
    FAKE_SESSION_ID,
    SYNTHETIC_APIS,
    SYNTHETIC_NETS,
    SYNTHETIC_PINS,
    SYNTHETIC_PROJECT,
    SYNTHETIC_COMPONENTS,
    SYNTHETIC_SHEETS,
    ScriptedClient,
    synthetic_responses,
)


def _guard(**kwargs):
    return ReadonlyGuard(project_uuid="uuid-1", **kwargs)


def _collect(*, apis=None, responses=None, allow_project_open=False):
    api_names = list(apis if apis is not None else SYNTHETIC_APIS)
    client = ScriptedClient(apis=api_names, responses=responses if responses is not None else synthetic_responses())
    raw = collect(
        client,
        project_uuid="uuid-1",
        guard=_guard(allow_project_open=allow_project_open),
        api_names=api_names,
        allow_project_open=allow_project_open,
        session=FAKE_SESSION_ID,
    )
    return raw, client


def _l2_payload():
    raw, _ = _collect()
    normalized = build_payload(raw)
    identifiers = collect_identifiers(normalized.payload)
    redacted = redact_payload(normalized.payload, "L2")
    assert_no_leak(json.dumps(redacted, ensure_ascii=False, sort_keys=True), identifiers)
    return finalize(redacted), normalized, identifiers


def test_resolve_operations_uses_doc_api_names():
    resolution = resolve_operations(SYNTHETIC_APIS, _guard(), allow_project_open=False)
    assert resolution.resolved[PROJECT_META] == "test.project.getInfo"
    assert resolution.resolved[SHEET_LIST] == "test.sch.sheet.list"
    assert resolution.resolved[COMPONENT_LIST] == "test.sch.component.list"
    assert resolution.resolved[PIN_LIST] == "test.sch.pin.list"
    assert resolution.resolved[NET_LIST] == "test.sch.net.list"
    assert PROJECT_OPEN not in resolution.resolved


def test_resolve_operations_missing_required_is_e303():
    with pytest.raises(CaptureError) as error:
        resolve_operations(["test.project.getInfo"], _guard(), allow_project_open=False)
    assert error.value.code == "E-303"
    assert int(error.value.exit_code) == 8


def test_resolve_operations_skips_write_like_candidates():
    apis = ["test.sch.sheet.getSave", "test.sch.sheet.list"] + [
        name for name in SYNTHETIC_APIS if name != "test.sch.sheet.list"
    ]
    resolution = resolve_operations(apis, _guard(), allow_project_open=False)
    assert resolution.resolved[SHEET_LIST] == "test.sch.sheet.list"
    assert any("getSave" in note for note in resolution.notes)


def test_collect_requires_session():
    client = ScriptedClient(apis=SYNTHETIC_APIS, responses=synthetic_responses())
    with pytest.raises(CaptureError) as error:
        collect(
            client,
            project_uuid="uuid-1",
            guard=_guard(),
            api_names=SYNTHETIC_APIS,
            session="",
        )
    assert error.value.code == "E-104"


def test_collect_records_all_operations_and_subjects():
    raw, client = _collect()
    keys = [op.key for op in raw.ops]
    assert keys == [
        PROJECT_META,
        SHEET_LIST,
        COMPONENT_LIST,
        PIN_LIST,
        PIN_LIST,
        NET_LIST,
    ]
    assert raw.subjects(PIN_LIST) == ("comp-token-u1", "comp-token-j1")
    assert len(client.invocations) == 6
    assert all(item["session"] == FAKE_SESSION_ID for item in client.invocations)
    for invocation in client.invocations:
        assert "await fn(" in invocation["script"]
        assert "save" not in invocation["script"]


def test_collect_empty_sheet_list_is_e204():
    responses = [dict(SYNTHETIC_PROJECT), []]
    with pytest.raises(CaptureError) as error:
        _collect(responses=responses)
    assert error.value.code == "E-204"


def test_collect_without_netlist_derives_nets_from_pins():
    apis = [name for name in SYNTHETIC_APIS if name != "test.sch.net.list"]
    responses = [
        dict(SYNTHETIC_PROJECT),
        list(SYNTHETIC_SHEETS),
        list(SYNTHETIC_COMPONENTS),
        list(SYNTHETIC_PINS["comp-token-u1"]),
        list(SYNTHETIC_PINS["comp-token-j1"]),
    ]
    raw, _ = _collect(apis=apis, responses=responses)
    normalized = build_payload(raw)
    nets = {net["name"]: net for net in normalized.payload["project"]["nets"]}
    assert set(nets) == {"N_VDD", "N_GND", "N_TX"}
    assert {"component": "U1", "pin": "1"} in nets["N_VDD"]["endpoints"]


def test_normalize_pin_net_conflicts_follow_netlist():
    pins = copy.deepcopy(SYNTHETIC_PINS["comp-token-u1"])
    pins[0]["net"] = "N_WRONG"
    responses = [
        dict(SYNTHETIC_PROJECT),
        list(SYNTHETIC_SHEETS),
        list(SYNTHETIC_COMPONENTS),
        pins,
        list(SYNTHETIC_PINS["comp-token-j1"]),
        list(SYNTHETIC_NETS),
    ]
    raw, _ = _collect(responses=responses)
    normalized = build_payload(raw)
    component = next(
        item for item in normalized.payload["project"]["components"] if item["ref"] == "U1"
    )
    assert component["pins"][0]["net"] == "N_VDD"
    assert any("冲突" in note for note in normalized.notes)


def test_l2_payload_passes_k1_contract_and_hides_identifiers():
    payload, normalized, identifiers = _l2_payload()
    snapshot = parse_snapshot(payload, source="capture")
    assert snapshot.fixture_level == "L2"
    text = json.dumps(payload, ensure_ascii=False)
    for identifier in identifiers:
        assert identifier not in text or identifier.isdigit()

    refs = {component.ref for component in snapshot.project.components}
    assert refs.isdisjoint({"U1", "J1"})
    net_names = {net.name for net in snapshot.project.nets}
    assert net_names.isdisjoint({"N_VDD", "N_GND", "N_TX"})
    assert all(component.attributes == {} for component in snapshot.project.components)
    assert normalized.payload["fixture"]["level"] == "L0"


def test_normalization_is_deterministic():
    first, _, _ = _l2_payload()
    second, _, _ = _l2_payload()
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_l1_keeps_refs_but_drops_attributes():
    raw, _ = _collect()
    normalized = build_payload(raw)
    payload = redact_payload(normalized.payload, "L1")
    refs = {component["ref"] for component in payload["project"]["components"]}
    assert refs == {"U1", "J1"}
    assert all(component["attributes"] == {} for component in payload["project"]["components"])
    assert payload["fixture"]["level"] == "L1"


def test_l0_keeps_raw_values():
    raw, _ = _collect()
    normalized = build_payload(raw)
    payload = redact_payload(normalized.payload, "L0")
    assert payload["fixture"]["level"] == "L0"
    component = next(item for item in payload["project"]["components"] if item["ref"] == "U1")
    assert component["attributes"]["mpn"] == "TEST-MPN-A"


def test_unknown_redaction_level_is_rejected():
    with pytest.raises(CaptureError) as error:
        redact_payload({"project": {}}, "L9")
    assert error.value.code == "E-402"


def test_leak_guard_blocks_residual_identifier():
    with pytest.raises(CaptureError) as error:
        assert_no_leak('{"net": "N_SECRET"}', ["N_SECRET"])
    assert error.value.code == "E-402"


def test_duplicate_component_ref_is_e501():
    responses = [
        dict(SYNTHETIC_PROJECT),
        list(SYNTHETIC_SHEETS),
        [{"id": "c1", "ref": "U1"}, {"id": "c2", "ref": "U1"}],
        list(SYNTHETIC_PINS["comp-token-u1"]),
        list(SYNTHETIC_PINS["comp-token-j1"]),
        list(SYNTHETIC_NETS),
    ]
    raw, _ = _collect(responses=responses)
    with pytest.raises(CaptureError) as error:
        build_payload(raw)
    assert error.value.code == "E-501"


def test_ensure_contract_rejects_non_snapshot_payload():
    with pytest.raises(CaptureError) as error:
        ensure_contract({"schema_version": "1.0", "project": {}})
    assert error.value.code == "E-501"
