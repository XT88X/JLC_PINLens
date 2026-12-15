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
    missing_code,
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


def test_free_text_with_refdes_pin_and_net_name_never_enters_payload():
    verdict = ExplainVerdict(
        verdict_id="F-0002",
        rule_id="CHK-UART-DIR",
        class_value=CLASS.INSUFFICIENT.value,
        decision="U4/U5 对端方向资料缺失",
        evidence_kinds=("pin", "net"),
        missing=("对端 J1.1 的引脚功能定义", "网络 N_LINK_A 的连接信息"),
        subject="U1.3",
        summary="网络 N_LINK_A 上的对端 J1.1 缺少功能定义。",
    )

    payload = build_payload([verdict])
    text = json.dumps(payload, ensure_ascii=False)

    assert "J1.1" not in text
    assert "N_LINK_A" not in text
    assert "U1.3" not in text
    assert payload["verdicts"][0]["decision_code"] == "u4/u5"
    assert payload["verdicts"][0]["missing_codes"] == ["pin_function", "net_connection"]


def test_validate_rejects_refdes_pin_in_any_field():
    payload = build_payload([from_contract_verdict(_contract_verdict())])
    payload["verdicts"][0]["missing_codes"] = ["J1.1"]

    violations = validate_payload(payload)

    assert any("位号+引脚" in item for item in violations)
    assert all("J1.1" not in item for item in violations), "违规说明不得回显命中内容"


def test_validate_rejects_raw_net_name_in_any_field():
    payload = build_payload([from_contract_verdict(_contract_verdict())])
    payload["verdicts"][0]["rule_id"] = "N_LINK_A"

    violations = validate_payload(payload)

    assert any("网络名原文" in item for item in violations)


def test_missing_text_is_mapped_to_structured_category():
    assert missing_code("对端 J1.1 的引脚功能定义") == "pin_function"
    assert missing_code("网络 N_LINK_A 的连接信息") == "net_connection"
    assert missing_code("已冻结的贴装清单或手册出处") == "frozen_mounting_list"
    assert missing_code("手册 UART 复用表（已冻结）") == "manual_pinmux"
    assert missing_code("未分类的外部资料") == "other"
