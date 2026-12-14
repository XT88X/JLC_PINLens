"""CHK-MPN 决策表测试：SUSPECT / INSUFFICIENT，且无冻结出处不得出 CONFLICT。"""

from pinlens.contracts.enums import CHK, CLASS
from pinlens.contracts.snapshot import parse_snapshot
from pinlens.rules import run_rules


def _mpn_verdicts(payload):
    project = parse_snapshot(payload).project
    return tuple(verdict for verdict in run_rules(project).verdicts if verdict.rule_id is CHK.MPN)


def test_attribute_mismatch_is_suspect(payload):
    verdicts = _mpn_verdicts(payload)
    assert len(verdicts) == 1
    verdict = verdicts[0]
    assert verdict.conclusion is CLASS.SUSPECT
    assert verdict.subject == "U1"
    assert verdict.decision.startswith("D5")
    values = {evidence.subject: evidence.value for evidence in verdict.evidence}
    assert values["U1.attributes.mpn"] == "SYNTH-8P-A"
    assert values["U1.attributes.mpn_mounted"] == "SYNTH-8P-B"
    assert all(not evidence.frozen for evidence in verdict.evidence)
    assert verdict.missing


def test_missing_mpn_is_insufficient(payload):
    del payload["project"]["components"][0]["attributes"]["mpn"]
    verdicts = _mpn_verdicts(payload)
    assert len(verdicts) == 1
    assert verdicts[0].conclusion is CLASS.INSUFFICIENT
    assert verdicts[0].decision.startswith("D1")
    assert "器件型号属性 mpn" in verdicts[0].missing


def test_missing_benchmark_is_insufficient(payload):
    del payload["project"]["components"][0]["attributes"]["mpn_mounted"]
    verdicts = _mpn_verdicts(payload)
    assert len(verdicts) == 1
    assert verdicts[0].conclusion is CLASS.INSUFFICIENT
    assert verdicts[0].decision.startswith("D4")
    assert "已冻结的贴装清单或手册出处" in verdicts[0].missing


def test_consistent_attributes_produce_no_verdict(payload):
    attributes = payload["project"]["components"][0]["attributes"]
    attributes["mpn_mounted"] = attributes["mpn"]
    assert _mpn_verdicts(payload) == ()


def test_frozen_authority_mismatch_is_conflict(payload):
    frozen_inputs = payload["project"]["frozen_inputs"]
    frozen_inputs["frozen"] = True
    frozen_inputs["mpn_authority"] = {"U1": "SYNTH-8P-C"}
    verdicts = _mpn_verdicts(payload)
    assert len(verdicts) == 1
    verdict = verdicts[0]
    assert verdict.conclusion is CLASS.CONFLICT
    assert verdict.decision.startswith("D2")
    assert any(evidence.frozen for evidence in verdict.evidence)


def test_unfrozen_authority_downgrades_to_suspect(payload):
    payload["project"]["frozen_inputs"]["mpn_authority"] = {"U1": "SYNTH-8P-C"}
    verdicts = _mpn_verdicts(payload)
    assert len(verdicts) == 1
    assert verdicts[0].conclusion is CLASS.SUSPECT
    assert verdicts[0].decision.startswith("D3")


def test_connector_is_out_of_scope(payload):
    verdicts = _mpn_verdicts(payload)
    assert all(verdict.subject != "J1" for verdict in verdicts)
