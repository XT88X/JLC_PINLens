"""数据契约与 schema 校验测试。"""

import pytest

from pinlens.contracts import SCHEMA_VERSION, SchemaError, load_snapshot, parse_snapshot


def test_snapshot_matches_schema_and_carries_provenance(snapshot_path):
    snapshot = load_snapshot(snapshot_path)
    assert snapshot.schema_version == SCHEMA_VERSION
    assert snapshot.fixture_level == "L2"
    assert snapshot.input_digest.startswith("sha256:")

    project = snapshot.project
    assert project.provenance.reference == "project"
    assert project.completeness.is_complete
    for component in project.components:
        assert component.provenance.kind == "fixture"
        assert component.provenance.source
        assert component.completeness.is_complete
        for pin in component.pins:
            assert pin.provenance.source
    for net in project.nets:
        assert net.provenance.source
        assert net.completeness.is_complete


def test_missing_required_section_is_rejected(payload):
    del payload["project"]["nets"]
    with pytest.raises(SchemaError) as error:
        parse_snapshot(payload)
    assert "$.project.nets" in str(error.value)


def test_dangling_endpoint_is_rejected(payload):
    payload["project"]["nets"][2]["endpoints"][1]["pin"] = "99"
    with pytest.raises(SchemaError, match="不存在的引脚"):
        parse_snapshot(payload)


def test_unknown_net_on_pin_is_rejected(payload):
    payload["project"]["components"][0]["pins"][4]["net"] = "N_GHOST"
    with pytest.raises(SchemaError, match="不存在的网络"):
        parse_snapshot(payload)


def test_pin_missing_from_net_endpoints_is_rejected(payload):
    payload["project"]["components"][0]["pins"][4]["net"] = "N_VDD"
    with pytest.raises(SchemaError, match="端点列表未包含该引脚"):
        parse_snapshot(payload)


def test_non_l2_fixture_is_rejected(payload):
    payload["fixture"]["level"] = "L1"
    with pytest.raises(SchemaError, match="仅接受 L2"):
        parse_snapshot(payload)


def test_schema_version_mismatch_is_rejected(payload):
    payload["schema_version"] = "2.0"
    with pytest.raises(SchemaError, match="schema_version"):
        parse_snapshot(payload)


def test_duplicate_component_ref_is_rejected(payload):
    payload["project"]["components"][1]["ref"] = "U1"
    with pytest.raises(SchemaError, match="器件位号重复"):
        parse_snapshot(payload)


def test_unknown_component_kind_is_rejected(payload):
    payload["project"]["components"][0]["kind"] = "mystery"
    with pytest.raises(SchemaError, match="未知器件类型"):
        parse_snapshot(payload)
