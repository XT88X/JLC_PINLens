"""K5 期望文件守卫：``expected.json`` 必须覆盖基线快照与三个 K5 UART 夹具。

对应测试报告 d8f3c03 的 DEF-01~03（K5 产物分裂）：期望文件、可复现脚本与夹具必须
落在同一仓库状态里。任一夹具未登记、哈希漂移、结论漂移或脚本未覆盖，测试都会变红，
避免 expected.json / reproduce.sh 再次与 fixtures 脱节。
"""

import hashlib
import json
from pathlib import Path

import pytest

from pinlens.contracts.enums import CLASS, FAIL_ON
from pinlens.explain import verdicts_to_record
from pinlens.review import resolve_exit_code, review_snapshot

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_PATH = ROOT / "fixtures" / "synthetic-min" / "expected.json"
REPRODUCE_PATH = ROOT / "scripts" / "reproduce.sh"
K5_FIXTURE_DIR = ROOT / "fixtures" / "k5-uart"


def _expected() -> dict:
    return json.loads(EXPECTED_PATH.read_text(encoding="utf-8"))


def _all_cases() -> list[dict]:
    expected = _expected()
    return [expected, *expected["k5_uart_cases"]]


def _k5_cases() -> dict[str, dict]:
    return {case["fixture_id"]: case for case in _expected()["k5_uart_cases"]}


def test_expected_and_reproduce_cover_every_k5_uart_fixture():
    cases = _k5_cases()
    fixture_ids = {
        json.loads(path.read_text(encoding="utf-8"))["fixture"]["id"]
        for path in K5_FIXTURE_DIR.glob("*.json")
    }
    assert set(cases) == fixture_ids
    assert len(cases) == 3

    # v0.1 门槛只包含直连与缺对端；交叉必须显式标为 post-v0.1 并保留跟踪期望。
    assert cases["k5-uart-direct"]["gate"] == "v0.1"
    assert cases["k5-uart-peer-undefined"]["gate"] == "v0.1"
    assert cases["k5-uart-crossed"]["gate"] == "post-v0.1"
    assert cases["k5-uart-crossed"]["post_v0_1_expected"]["counts"]["CONFLICT"] == 2
    assert cases["k5-uart-crossed"]["post_v0_1_expected"]["subjects"] == ["U1.3", "U1.4"]

    # 可复现脚本必须与期望文件登记同一批夹具，避免 K5 产物分裂。
    script = REPRODUCE_PATH.read_text(encoding="utf-8")
    assert "fixtures/synthetic-min/expected.json" in script
    for case in cases.values():
        assert case["fixture_path"] in script
        assert case["fixture_id"] in script


@pytest.mark.parametrize("case", _all_cases(), ids=lambda case: case["fixture_id"])
def test_expected_matches_current_review_output(case):
    fixture = ROOT / case["fixture_path"]
    assert hashlib.sha256(fixture.read_bytes()).hexdigest() == case["fixture_sha256"]

    outcome = review_snapshot(fixture)
    record = verdicts_to_record(outcome.report)
    assert record["schema_version"] == case["schema_version"]
    assert record["fixture_id"] == case["fixture_id"]
    assert record["rule_pack"] == case["rule_pack"]
    assert record["input_digest"] == case["input_digest"]
    assert record["verdicts"] == case["expected_verdicts"]

    counts = {conclusion.value: amount for conclusion, amount in outcome.report.counts().items()}
    assert counts == case["expected_counts"]
    for fail_on in FAIL_ON:
        assert int(resolve_exit_code(outcome.report.counts(), fail_on)) == case["expected_exit_codes"][fail_on.value]

    runs = [
        {
            "rule_id": run.rule_id.value,
            "version": run.version,
            "enabled": run.enabled,
            "verdict_count": run.verdict_count,
        }
        for run in outcome.rules.runs
    ]
    assert runs == case["expected_rule_runs"]


def test_v0_1_gate_direct_zero_false_positive_and_peer_insufficient_only():
    cases = _k5_cases()

    direct = review_snapshot(ROOT / cases["k5-uart-direct"]["fixture_path"]).report
    assert direct.verdicts == ()

    peer = review_snapshot(ROOT / cases["k5-uart-peer-undefined"]["fixture_path"]).report
    assert {verdict.conclusion for verdict in peer.verdicts} == {CLASS.INSUFFICIENT}
    assert {verdict.subject for verdict in peer.verdicts} == {"U1.3", "U1.4"}

    # 交叉判定属于 post-v0.1：当前规则不得冒充实现，也不得误报。
    crossed = review_snapshot(ROOT / cases["k5-uart-crossed"]["fixture_path"]).report
    conclusions = {verdict.conclusion for verdict in crossed.verdicts}
    assert CLASS.CONFLICT not in conclusions
    assert CLASS.SUSPECT not in conclusions
