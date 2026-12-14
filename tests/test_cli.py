"""CLI 测试：报告落盘与退出码契约。"""

import json

from pinlens.cli.main import main
from pinlens.contracts.enums import EXIT_CODE


def _run(tmp_path, snapshot_path, *extra):
    return main(
        [
            "review",
            "--snapshot",
            str(snapshot_path),
            "--out-dir",
            str(tmp_path),
            *extra,
        ]
    )


def test_review_with_fail_on_none_exits_zero(tmp_path, snapshot_path, capsys):
    code = _run(tmp_path, snapshot_path, "--fail-on", "none")
    assert code == int(EXIT_CODE.OK)
    report = tmp_path / "reports" / "synthetic-min.md"
    assert report.is_file()
    text = report.read_text(encoding="utf-8")
    assert "## 7. 执行环境与边界" in text
    output = capsys.readouterr().out
    assert "已生成报告" in output
    assert "可疑连接 1" in output


def test_default_fail_on_insufficient_returns_highest_class_code(tmp_path, snapshot_path):
    # 存在可疑连接与资料不足，未达到明确冲突：按最高等级返回 2。
    assert _run(tmp_path, snapshot_path) == int(EXIT_CODE.SUSPECT)


def test_insufficient_only_returns_three(tmp_path, payload):
    attributes = payload["project"]["components"][0]["attributes"]
    attributes["mpn_mounted"] = attributes["mpn"]
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    assert _run(tmp_path, snapshot, "--fail-on", "insufficient") == int(EXIT_CODE.INSUFFICIENT)


def test_fail_on_suspect_returns_two(tmp_path, snapshot_path):
    assert _run(tmp_path, snapshot_path, "--fail-on", "suspect") == int(EXIT_CODE.SUSPECT)


def test_fail_on_conflict_returns_zero_when_only_suspect(tmp_path, snapshot_path):
    assert _run(tmp_path, snapshot_path, "--fail-on", "conflict") == int(EXIT_CODE.OK)


def test_missing_snapshot_returns_input_error(tmp_path, capsys):
    code = _run(tmp_path, tmp_path / "missing.json", "--fail-on", "none")
    assert code == int(EXIT_CODE.INPUT_ERROR)
    assert "快照文件不存在" in capsys.readouterr().err


def test_invalid_json_returns_input_error(tmp_path, capsys):
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert _run(tmp_path, broken) == int(EXIT_CODE.INPUT_ERROR)
    assert "JSON 解析失败" in capsys.readouterr().err


def test_conflict_snapshot_returns_one(tmp_path, payload, capsys):
    frozen_inputs = payload["project"]["frozen_inputs"]
    frozen_inputs["frozen"] = True
    frozen_inputs["mpn_authority"] = {"U1": "SYNTH-8P-C"}
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    code = _run(tmp_path, snapshot, "--fail-on", "conflict")
    assert code == int(EXIT_CODE.CONFLICT)
    report = tmp_path / "reports" / "synthetic-min.md"
    text = report.read_text(encoding="utf-8")
    assert "| 明确冲突 | 1 |" in text
    assert "| 权威冻结 |" in text


def test_missing_subcommand_returns_input_error(capsys):
    assert main([]) == int(EXIT_CODE.INPUT_ERROR)
    assert "review" in capsys.readouterr().out
