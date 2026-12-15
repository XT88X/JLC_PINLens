"""K5 UART 三夹具：直连（正常）、交叉（异常）、对端定义缺失（资料不足）。

本文件只使用 L2 合成夹具，不读取真实工程数据，不访问网络，不调用模型。
CHK-UART-DIR 的方向判定不在 v0.1 范围，交叉用例以 strict xfail 作为 post-v0.1 标记
K5-DEF-001；规则实现后该用例会变为 XPASS 并让测试变红，提示移除标记并更新文档。
"""

import json
from pathlib import Path

import pytest

from pinlens.cli.main import main
from pinlens.contracts.enums import CHK, CLASS, EXIT_CODE
from pinlens.contracts.snapshot import load_snapshot
from pinlens.rules import run_rules

K5_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "k5-uart"

CASES = {
    "direct": K5_DIR / "uart-direct.json",
    "crossed": K5_DIR / "uart-crossed.json",
    "peer-undefined": K5_DIR / "uart-peer-undefined.json",
}

CASE_KEYS = tuple(CASES)


def _load(key: str):
    return load_snapshot(CASES[key])


def _payload(key: str) -> dict:
    return json.loads(CASES[key].read_text(encoding="utf-8"))


def _uart_verdicts(key: str):
    project = _load(key).project
    return tuple(verdict for verdict in run_rules(project).verdicts if verdict.rule_id is CHK.UART_DIR)


def _pin(snapshot, ref: str, number: str):
    pin = snapshot.project.pin(ref, number)
    assert pin is not None
    return pin


def _review(tmp_path: Path, key: str, fail_on: str) -> int:
    return main(
        [
            "review",
            "--snapshot",
            str(CASES[key]),
            "--out-dir",
            str(tmp_path),
            "--fail-on",
            fail_on,
        ]
    )


def test_three_fixtures_are_l2_and_carry_source_and_expectation():
    for key in CASE_KEYS:
        snapshot = _load(key)
        assert snapshot.fixture_level == "L2"
        assert snapshot.fixture_id == f"k5-uart-{key}"
        assert "来源" in snapshot.fixture_note
        assert "预期结论" in snapshot.fixture_note
        assert "对应用例" in snapshot.fixture_note
        assert snapshot.project.frozen_inputs.frozen is True
        assert "不代表任何真实" in snapshot.project.frozen_inputs.note


def test_fixtures_share_topology_and_differ_only_in_peer_functions():
    payloads = {key: _payload(key) for key in CASE_KEYS}

    u1_components = [
        next(item for item in payloads[key]["project"]["components"] if item["ref"] == "U1")
        for key in CASE_KEYS
    ]
    assert u1_components[0] == u1_components[1] == u1_components[2]

    nets = [payloads[key]["project"]["nets"] for key in CASE_KEYS]
    assert nets[0] == nets[1] == nets[2]

    j1_components = [
        next(item for item in payloads[key]["project"]["components"] if item["ref"] == "J1")
        for key in CASE_KEYS
    ]
    shapes = []
    for component in j1_components:
        shapes.append([(pin["number"], pin["name"], pin["net"]) for pin in component["pins"]])
    assert shapes[0] == shapes[1] == shapes[2]

    functions = {
        key: {pin["number"]: pin["functions"] for pin in component["pins"]}
        for key, component in zip(CASE_KEYS, j1_components)
    }
    assert functions["direct"] == {"1": ["uart_rx"], "2": ["uart_tx"], "3": ["ground"], "4": ["power"]}
    assert functions["crossed"] == {"1": ["uart_tx"], "2": ["uart_rx"], "3": ["ground"], "4": ["power"]}
    assert functions["peer-undefined"]["1"] == []
    assert functions["peer-undefined"]["2"] == []


def test_direct_fixture_declares_opposite_peer_directions():
    snapshot = _load("direct")
    assert _pin(snapshot, "U1", "3").functions == ("uart_tx",)
    assert _pin(snapshot, "J1", "1").functions == ("uart_rx",)
    assert _pin(snapshot, "U1", "4").functions == ("uart_rx",)
    assert _pin(snapshot, "J1", "2").functions == ("uart_tx",)


def test_direct_fixture_is_normal_with_no_verdicts():
    snapshot = _load("direct")
    assert _uart_verdicts("direct") == ()
    assert run_rules(snapshot.project).verdicts == ()


def test_crossed_fixture_declares_same_direction_on_both_sides():
    snapshot = _load("crossed")
    assert _pin(snapshot, "U1", "3").functions == ("uart_tx",)
    assert _pin(snapshot, "J1", "1").functions == ("uart_tx",)
    assert _pin(snapshot, "U1", "4").functions == ("uart_rx",)
    assert _pin(snapshot, "J1", "2").functions == ("uart_rx",)


@pytest.mark.xfail(
    strict=True,
    reason="K5-DEF-001（post-v0.1）：CHK-UART-DIR 方向判定不在 v0.1 范围，交叉夹具当前不产生任何结论",
)
def test_crossed_fixture_must_report_two_conflicts():
    verdicts = _uart_verdicts("crossed")
    assert {verdict.subject for verdict in verdicts} == {"U1.3", "U1.4"}
    assert {verdict.conclusion for verdict in verdicts} == {CLASS.CONFLICT}
    assert all(verdict.missing == () for verdict in verdicts)


def test_peer_undefined_fixture_has_no_peer_function_definitions():
    snapshot = _load("peer-undefined")
    assert _pin(snapshot, "J1", "1").functions == ()
    assert _pin(snapshot, "J1", "2").functions == ()
    assert _pin(snapshot, "U1", "3").functions == ("uart_tx",)
    assert _pin(snapshot, "U1", "4").functions == ("uart_rx",)


def test_peer_undefined_fixture_reports_insufficient_for_both_uart_pins():
    verdicts = _uart_verdicts("peer-undefined")
    assert {verdict.subject for verdict in verdicts} == {"U1.3", "U1.4"}
    assert {verdict.conclusion for verdict in verdicts} == {CLASS.INSUFFICIENT}

    missing = [item for verdict in verdicts for item in verdict.missing]
    assert any("J1.1" in item for item in missing)
    assert any("J1.2" in item for item in missing)
    for verdict in verdicts:
        assert "手册 UART 复用表（已冻结）" in verdict.missing


def test_peer_undefined_fixture_never_upgrades_to_conflict_or_suspect():
    conclusions = {verdict.conclusion for verdict in _uart_verdicts("peer-undefined")}
    assert conclusions == {CLASS.INSUFFICIENT}


@pytest.mark.parametrize("key", CASE_KEYS)
def test_k5_fixture_rules_are_deterministic(key):
    first = _load(key).project
    second = _load(key).project
    assert run_rules(first).verdicts == run_rules(second).verdicts


def test_direct_cli_exits_zero_at_conflict_threshold(tmp_path):
    assert _review(tmp_path, "direct", "conflict") == int(EXIT_CODE.OK)
    report = tmp_path / "reports" / "k5-uart-direct.md"
    assert report.is_file()


def test_peer_undefined_cli_exits_three_at_insufficient_threshold(tmp_path):
    assert _review(tmp_path, "peer-undefined", "insufficient") == int(EXIT_CODE.INSUFFICIENT)
    report = tmp_path / "reports" / "k5-uart-peer-undefined.md"
    assert report.is_file()
