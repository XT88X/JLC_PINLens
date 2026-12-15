"""C1：请求 payload 白名单。"""

import json

import pytest

from pinlens.contracts.enums import CHK, CLASS
from pinlens.contracts.rule import Evidence, Verdict
from pinlens.model.payload_builder import (
    ALLOWED_VERDICT_FIELDS,
    ExplainVerdict,
    PayloadError,
    build_payload,
    from_contract_verdict,
    validate_payload,
)


def _contract_verdict() -> Verdict:
    return Verdict(
        finding_id="F-0001",
        rule_id=CHK.MPN,
        conclusion=CLASS.SUSPECT,
        subject="U1",
        summary="器件 U1 的型号属性与贴装型号属性不一致。",
        decision="D5 属性间型号不一致且无冻结清单",
        evidence=(
            Evidence(
                kind="attribute",
                subject="U1.attributes.mpn",
                value="SYNTH-8P-A",
                source="snapshot:components[U1]",
            ),
        ),
        missing=("已冻结的贴装清单或手册出处",),
    )


def test_build_payload_only_contains_whitelisted_fields():
    payload = build_payload([from_contract_verdict(_contract_verdict())])

    assert set(payload) == {"task", "verdicts"}
    assert set(payload["verdicts"][0]) == ALLOWED_VERDICT_FIELDS
    assert payload["verdicts"][0]["class"] == CLASS.SUSPECT.value

    text = json.dumps(payload, ensure_ascii=False)
    for forbidden in ("U1", "N_LINK_A", "SYNTH-8P-A", "/home/", "SK-"): 
        assert forbidden not in text


def test_validate_rejects_extra_top_level_field():
    payload = build_payload([from_contract_verdict(_contract_verdict())])
    payload["mpn"] = "SYNTH-8P-A"

    violations = validate_payload(payload)
    assert any("白名单外字段" in item for item in violations)


def test_validate_rejects_extra_verdict_field():
    payload = build_payload([from_contract_verdict(_contract_verdict())])
    payload["verdicts"][0]["evidence"] = ["SYNTH-8P-A"]

    violations = validate_payload(payload)
    assert any("verdicts[0] 含白名单外字段" in item for item in violations)


def test_validate_rejects_unknown_class():
    payload = build_payload([from_contract_verdict(_contract_verdict())])
    payload["verdicts"][0]["class"] = "CONFIRMED"

    violations = validate_payload(payload)
    assert any("结论等级" in item for item in violations)


def test_validate_rejects_duplicate_verdict_id():
    payload = build_payload([ExplainVerdict("F-0001", "CHK-MPN", "SUSPECT", "D5")])
    payload["verdicts"].append(dict(payload["verdicts"][0]))

    violations = validate_payload(payload)
    assert any("重复" in item for item in violations)


def test_build_payload_refuses_duplicate_verdict_id():
    duplicate = ExplainVerdict("F-0001", "CHK-MPN", "SUSPECT", "D5")
    with pytest.raises(PayloadError):
        build_payload([duplicate, duplicate])


def test_validate_rejects_non_object_payload():
    assert validate_payload("not-an-object") == ("payload 必须是 JSON 对象",)
