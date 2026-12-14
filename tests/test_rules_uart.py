"""CHK-UART-DIR 缺失资料分支测试：只出 INSUFFICIENT，方向判定留待 K2。"""

from pinlens.contracts.enums import CHK, CLASS
from pinlens.contracts.snapshot import parse_snapshot
from pinlens.rules import run_rules


def _uart_verdicts(payload):
    project = parse_snapshot(payload).project
    return tuple(verdict for verdict in run_rules(project).verdicts if verdict.rule_id is CHK.UART_DIR)


def _component(payload, ref):
    return next(item for item in payload["project"]["components"] if item["ref"] == ref)


def _net(payload, name):
    return next(item for item in payload["project"]["nets"] if item["name"] == name)


def test_undefined_peer_pin_is_insufficient(payload):
    verdicts = _uart_verdicts(payload)
    assert len(verdicts) == 1
    verdict = verdicts[0]
    assert verdict.conclusion is CLASS.INSUFFICIENT
    assert verdict.subject == "U1.3"
    assert verdict.decision.startswith("U4")
    assert any("J1.1" in item for item in verdict.missing)
    assert "手册 UART 复用表（已冻结）" in verdict.missing


def test_complete_peer_definition_produces_no_verdict(payload):
    _component(payload, "J1")["pins"][0]["functions"] = ["uart_rx"]
    assert _uart_verdicts(payload) == ()


def test_unconnected_uart_pin_is_insufficient(payload):
    _component(payload, "U1")["pins"][2]["net"] = None
    net = _net(payload, "N_LINK_A")
    net["endpoints"] = [endpoint for endpoint in net["endpoints"] if endpoint["component"] != "U1"]
    verdicts = _uart_verdicts(payload)
    assert len(verdicts) == 1
    assert verdicts[0].decision.startswith("U1")


def test_net_without_peer_is_insufficient(payload):
    _net(payload, "N_LINK_A")["endpoints"] = [{"component": "U1", "pin": "3"}]
    _component(payload, "J1")["pins"][0]["net"] = None
    verdicts = _uart_verdicts(payload)
    assert len(verdicts) == 1
    assert verdicts[0].decision.startswith("U3")


def test_uart_rule_never_emits_conflict_or_suspect(payload):
    for conclusion in {verdict.conclusion for verdict in _uart_verdicts(payload)}:
        assert conclusion is CLASS.INSUFFICIENT


def test_rules_are_deterministic(snapshot_path):
    from pinlens.contracts.snapshot import load_snapshot

    project = load_snapshot(snapshot_path).project
    assert run_rules(project).verdicts == run_rules(project).verdicts
