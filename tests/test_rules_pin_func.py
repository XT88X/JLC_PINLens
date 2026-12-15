"""CHK-PIN-FUNC 触发集合测试：只覆盖 U1 四个 UART 相关引脚，范围外零触发。"""

from pinlens.contracts.enums import CHK, CLASS
from pinlens.contracts.snapshot import parse_snapshot
from pinlens.rules import run_rules
from pinlens.rules.pin_func import TRIGGER_PIN_NAMES

EXPECTED_SUBJECTS = {"U1.3", "U1.4", "U1.5", "U1.6"}


def _pin_func_verdicts(payload):
    project = parse_snapshot(payload).project
    return tuple(verdict for verdict in run_rules(project).verdicts if verdict.rule_id is CHK.PIN_FUNC)


def _component(payload, ref):
    return next(item for item in payload["project"]["components"] if item["ref"] == ref)


def _net(payload, name):
    return next(item for item in payload["project"]["nets"] if item["name"] == name)


def test_trigger_names_are_frozen():
    assert TRIGGER_PIN_NAMES == ("TXD0", "RXD0", "IO17", "IO18")


def test_trigger_set_is_exactly_the_four_u1_pins(pin_func_payload):
    verdicts = _pin_func_verdicts(pin_func_payload)
    assert len(verdicts) == 4
    assert {verdict.subject for verdict in verdicts} == EXPECTED_SUBJECTS


def test_all_triggered_verdicts_are_insufficient(pin_func_payload):
    for verdict in _pin_func_verdicts(pin_func_payload):
        assert verdict.conclusion is CLASS.INSUFFICIENT
        assert verdict.decision.startswith("P3")
        assert "U1 完整型号与手册版本" in verdict.missing
        assert "U1 手册引脚复用表（已冻结）" in verdict.missing
        assert "复用功能判定分支（v0.1 未实现）" in verdict.missing


def test_trigger_evidence_contains_pin_and_net(pin_func_payload):
    verdict = next(item for item in _pin_func_verdicts(pin_func_payload) if item.subject == "U1.3")
    values = {evidence.subject: evidence.value for evidence in verdict.evidence}
    assert values["U1.pins[3]"].startswith("TXD0 /")
    assert "U1.3" in values["nets[N_TXD0]"]
    assert "J1.1" in values["nets[N_TXD0]"]


def test_u1_out_of_scope_pins_do_not_trigger(pin_func_payload):
    subjects = {verdict.subject for verdict in _pin_func_verdicts(pin_func_payload)}
    assert subjects.isdisjoint({"U1.1", "U1.2", "U1.7", "U1.8"})


def test_same_named_pins_on_other_ref_do_not_trigger(pin_func_payload):
    for verdict in _pin_func_verdicts(pin_func_payload):
        assert verdict.subject.startswith("U1.")
        assert not verdict.subject.startswith("J1.")


def test_trigger_matching_ignores_case_and_spaces(pin_func_payload):
    _component(pin_func_payload, "U1")["pins"][2]["name"] = "  txd0 "
    subjects = {verdict.subject for verdict in _pin_func_verdicts(pin_func_payload)}
    assert "U1.3" in subjects


def test_trigger_does_not_require_uart_function(pin_func_payload):
    for pin in _component(pin_func_payload, "U1")["pins"][2:6]:
        pin["functions"] = []
    subjects = {verdict.subject for verdict in _pin_func_verdicts(pin_func_payload)}
    assert subjects == EXPECTED_SUBJECTS


def test_unconnected_trigger_pin_lists_missing_net(pin_func_payload):
    _component(pin_func_payload, "U1")["pins"][4]["net"] = None
    net = _net(pin_func_payload, "N_IO17")
    net["endpoints"] = [endpoint for endpoint in net["endpoints"] if endpoint["component"] != "U1"]

    verdict = next(item for item in _pin_func_verdicts(pin_func_payload) if item.subject == "U1.5")
    assert verdict.conclusion is CLASS.INSUFFICIENT
    assert "该引脚连接的网络与对端器件" in verdict.missing
    assert all(evidence.kind != "net" for evidence in verdict.evidence)


def test_manual_frozen_still_only_insufficient(pin_func_payload):
    pin_func_payload["project"]["frozen_inputs"]["frozen"] = True
    for verdict in _pin_func_verdicts(pin_func_payload):
        assert verdict.conclusion is CLASS.INSUFFICIENT
        assert verdict.decision.startswith("P4")
        assert "复用功能判定分支（v0.1 未实现）" in verdict.missing


def test_rule_is_deterministic(pin_func_payload):
    assert _pin_func_verdicts(pin_func_payload) == _pin_func_verdicts(pin_func_payload)
