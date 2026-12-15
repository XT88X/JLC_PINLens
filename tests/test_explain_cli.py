"""CLI：review 的 verdicts.json 与 explain 的 --no-model 对照、blocked 退出码。"""

import json

from pinlens.cli.main import main
from pinlens.contracts.enums import EXIT_CODE

ENV_KEYS = (
    "PINLENS_MODEL_PROVIDER",
    "PINLENS_MODEL_BASE_URL",
    "PINLENS_MODEL_NAME",
    "PINLENS_MODEL_API_KEY",
    "PINLENS_MODEL_TIMEOUT",
)


def _clear_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _review(tmp_path, snapshot_path):
    return main(
        [
            "review",
            "--snapshot",
            str(snapshot_path),
            "--out-dir",
            str(tmp_path),
            "--fail-on",
            "none",
        ]
    )


def _explain(out_dir, snapshot_path, *extra):
    return main(
        [
            "explain",
            "--snapshot",
            str(snapshot_path),
            "--out-dir",
            str(out_dir),
            *extra,
        ]
    )


def test_review_writes_verdicts_json(tmp_path, snapshot_path):
    assert _review(tmp_path, snapshot_path) == int(EXIT_CODE.OK)

    path = tmp_path / "reports" / "synthetic-min.verdicts.json"
    assert path.is_file()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["fixture_id"] == "synthetic-min"
    assert data["input_digest"].startswith("sha256:")
    assert [item["verdict_id"] for item in data["verdicts"]] == ["F-0001", "F-0002"]
    assert [item["class"] for item in data["verdicts"]] == ["SUSPECT", "INSUFFICIENT"]


def test_no_model_matches_default_conclusions(tmp_path, snapshot_path, monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("PINLENS_MODEL_PROVIDER", "mock")

    no_model_dir = tmp_path / "no-model"
    default_dir = tmp_path / "default"
    assert _explain(no_model_dir, snapshot_path, "--no-model") == int(EXIT_CODE.OK)
    assert (
        _explain(
            default_dir,
            snapshot_path,
            "--record-dir",
            str(default_dir / "records"),
            "--run-id",
            "run-001",
        )
        == int(EXIT_CODE.OK)
    )

    no_model = json.loads((no_model_dir / "explain" / "synthetic-min.json").read_text(encoding="utf-8"))
    default = json.loads((default_dir / "explain" / "synthetic-min.json").read_text(encoding="utf-8"))

    assert no_model["conclusions"] == default["conclusions"]
    assert no_model["counts"] == default["counts"]
    assert no_model["source"] == "template"
    assert no_model["record"] is None
    assert default["source"] == "model"
    assert default["status"] == "ok"
    assert (default_dir / "records" / "run-001.jsonl").is_file()


def test_blocked_from_record_returns_input_error(tmp_path, snapshot_path, monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("PINLENS_MODEL_PROVIDER", "mock")

    assert _review(tmp_path, snapshot_path) == int(EXIT_CODE.OK)
    record_path = tmp_path / "reports" / "synthetic-min.verdicts.json"
    data = json.loads(record_path.read_text(encoding="utf-8"))
    data["verdicts"][0]["decision"] = "来源路径 " + "/" + "home/reviewer/private/board.eprj3"
    bad_record = tmp_path / "bad.verdicts.json"
    bad_record.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    out_dir = tmp_path / "blocked"
    code = _explain(
        out_dir,
        snapshot_path,
        "--from-record",
        str(bad_record),
        "--record-dir",
        str(out_dir / "records"),
        "--run-id",
        "run-003",
    )

    assert code == int(EXIT_CODE.INPUT_ERROR)
    record = json.loads((out_dir / "records" / "run-003.jsonl").read_text(encoding="utf-8"))
    assert record["status"] == "blocked"
    assert record["gates"]["C1_payload_whitelist"] == "fail"
    gates = json.loads(
        (out_dir / "records" / "run-003.gate-results.jsonl").read_text(encoding="utf-8")
    )
    assert gates["gate_results"]["C3_audit_record"] == "pass"
    assert not (out_dir / "explain" / "synthetic-min.json").exists()


def test_missing_from_record_returns_input_error(tmp_path, snapshot_path, monkeypatch):
    _clear_env(monkeypatch)
    code = _explain(
        tmp_path,
        snapshot_path,
        "--from-record",
        str(tmp_path / "missing.verdicts.json"),
        "--record-dir",
        str(tmp_path / "records"),
    )
    assert code == int(EXIT_CODE.INPUT_ERROR)


def test_from_record_fixture_mismatch_returns_input_error(tmp_path, snapshot_path, monkeypatch):
    _clear_env(monkeypatch)
    record = {
        "fixture_id": "another-fixture",
        "rule_pack": "rules-0.1.0",
        "input_digest": "sha256:0",
        "verdicts": [],
    }
    path = tmp_path / "other.verdicts.json"
    path.write_text(json.dumps(record), encoding="utf-8")

    code = _explain(
        tmp_path,
        snapshot_path,
        "--from-record",
        str(path),
        "--record-dir",
        str(tmp_path / "records"),
    )
    assert code == int(EXIT_CODE.INPUT_ERROR)


def test_from_record_digest_mismatch_returns_input_error(tmp_path, snapshot_path):
    assert _review(tmp_path, snapshot_path) == int(EXIT_CODE.OK)
    path = tmp_path / "reports" / "synthetic-min.verdicts.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["input_digest"] = "sha256:" + "0" * 64
    tampered = tmp_path / "tampered.verdicts.json"
    tampered.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    code = _explain(
        tmp_path,
        snapshot_path,
        "--from-record",
        str(tampered),
        "--record-dir",
        str(tmp_path / "records"),
    )

    assert code == int(EXIT_CODE.INPUT_ERROR)
    assert not (tmp_path / "records").exists()
