#!/usr/bin/env bash
#
# JLC_PINLens K5 可复现脚本
#
# 用途：第三方仅凭本仓库与 fixtures/synthetic-min，即可在无嘉立创 EDA 客户端、
#       无网络、无模型密钥的环境下复算 verdicts.json 与中文 Markdown 报告，
#       并与 fixtures/synthetic-min/expected.json 的期望结论逐项对照。
#
# 用法（在任意目录执行均可，脚本内部使用相对仓库根的路径）：
#   bash scripts/reproduce.sh
#
# 可选：PYTHON=/path/to/python3.11 bash scripts/reproduce.sh
#
# 产物（已被 .gitignore 忽略）：
#   out/reproduce/reports/synthetic-min.md
#   out/reproduce/reports/synthetic-min.verdicts.json
#
# 退出码：0 全部检查通过；1 复算结果与期望结论不一致或环境不满足。

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
ROOT_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd -P)"
cd "${ROOT_DIR}"

SNAPSHOT="fixtures/synthetic-min/snapshot.json"
EXPECTED="fixtures/synthetic-min/expected.json"
OUT_DIR="out/reproduce"

find_python() {
  if [ -n "${PYTHON:-}" ]; then
    printf '%s\n' "${PYTHON}"
    return 0
  fi
  if [ -x ".venv/bin/python" ]; then
    printf '%s\n' ".venv/bin/python"
    return 0
  fi
  if command -v python3 >/dev/null 2>&1; then
    command -v python3
    return 0
  fi
  if command -v python >/dev/null 2>&1; then
    command -v python
    return 0
  fi
  return 1
}

PYTHON_BIN="$(find_python)" || {
  echo "错误：未找到 Python 解释器。请安装 Python ≥ 3.11，或用 PYTHON=/path/to/python3.11 指定。" >&2
  exit 1
}

if ! "${PYTHON_BIN}" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "错误：需要 Python ≥ 3.11，当前为 $("${PYTHON_BIN}" --version 2>&1)。" >&2
  exit 1
fi

# 直接以源码目录为导入路径，无需 pip install，也不依赖全局安装的 pinlens。
export PYTHONPATH="${ROOT_DIR}/src${PYTHONPATH:+:${PYTHONPATH}}"

file_sha256() {
  "${PYTHON_BIN}" - "$1" <<'PY'
import hashlib
import pathlib
import sys

print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())
PY
}

run_review() {
  local fail_on="$1"
  local code=0
  set +e
  "${PYTHON_BIN}" -m pinlens review \
    --snapshot "${SNAPSHOT}" \
    --out-dir "${OUT_DIR}" \
    --fail-on "${fail_on}" >/dev/null 2>&1
  code=$?
  set -e
  printf '%s\n' "${code}"
}

echo "== 1/5 环境 =="
echo "解释器：${PYTHON_BIN}（$("${PYTHON_BIN}" --version 2>&1)）"
echo "工作目录：仓库根目录（脚本内全部使用相对路径）"
echo "运行方式：离线快照审查，不联网、不调用模型、不连接嘉立创 EDA 客户端。"
echo ""

echo "== 2/5 记录夹具哈希 =="
BEFORE_SHA="$(file_sha256 "${SNAPSHOT}")"
echo "fixtures/synthetic-min/snapshot.json sha256：${BEFORE_SHA}"
echo ""

rm -rf "${OUT_DIR}"
mkdir -p "${OUT_DIR}"

echo "== 3/5 复算 review 结论与退出码 =="
EXIT_NONE="$(run_review none)"
EXIT_INSUFFICIENT="$(run_review insufficient)"
EXIT_SUSPECT="$(run_review suspect)"
EXIT_CONFLICT="$(run_review conflict)"
echo "--fail-on none          → 退出码 ${EXIT_NONE}"
echo "--fail-on insufficient  → 退出码 ${EXIT_INSUFFICIENT}"
echo "--fail-on suspect       → 退出码 ${EXIT_SUSPECT}"
echo "--fail-on conflict      → 退出码 ${EXIT_CONFLICT}"
echo ""

AFTER_SHA="$(file_sha256 "${SNAPSHOT}")"

echo "== 4/5 对照 expected.json =="
"${PYTHON_BIN}" - \
  "${EXPECTED}" \
  "${OUT_DIR}/reports/synthetic-min.verdicts.json" \
  "${OUT_DIR}/reports/synthetic-min.md" \
  "${BEFORE_SHA}" \
  "${AFTER_SHA}" \
  "${EXIT_NONE}" \
  "${EXIT_INSUFFICIENT}" \
  "${EXIT_SUSPECT}" \
  "${EXIT_CONFLICT}" <<'PY'
import json
import sys
from pathlib import Path

(
    expected_path,
    verdicts_path,
    report_path,
    before_sha,
    after_sha,
    exit_none,
    exit_insufficient,
    exit_suspect,
    exit_conflict,
) = sys.argv[1:]

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(("PASS  " if condition else "FAIL  ") + name + (f"：{detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


expected = json.loads(Path(expected_path).read_text(encoding="utf-8"))
actual = json.loads(Path(verdicts_path).read_text(encoding="utf-8"))
report = Path(report_path).read_text(encoding="utf-8")

# 1. 只读不变量：夹具文件在复算前后未被修改，且与期望文件记录的哈希一致。
check("只读不变量：夹具文件未被修改", before_sha == after_sha == expected["fixture_sha256"], f"{before_sha} / {after_sha}")

# 2. 结论记录头部字段。
check("schema_version 一致", actual.get("schema_version") == expected["schema_version"], str(actual.get("schema_version")))
check("fixture_id 一致", actual.get("fixture_id") == expected["fixture_id"], str(actual.get("fixture_id")))
check("rule_pack 一致", actual.get("rule_pack") == expected["rule_pack"], str(actual.get("rule_pack")))
check("input_digest 一致", actual.get("input_digest") == expected["input_digest"], str(actual.get("input_digest")))

# 3. 逐条结论完全一致：编号、规则、等级、对象、措辞、决策行、证据类型与缺失资料。
actual_verdicts = actual.get("verdicts")
expected_verdicts = expected["expected_verdicts"]
if actual_verdicts == expected_verdicts:
    check(f"结论逐条一致（{len(expected_verdicts)} 条）", True)
else:
    actual_by_id = {item.get("verdict_id"): item for item in actual_verdicts or []}
    expected_by_id = {item.get("verdict_id"): item for item in expected_verdicts}
    detail = []
    for verdict_id in sorted(set(actual_by_id) | set(expected_by_id)):
        if actual_by_id.get(verdict_id) != expected_by_id.get(verdict_id):
            detail.append(f"{verdict_id} 实际={actual_by_id.get(verdict_id)!r} 期望={expected_by_id.get(verdict_id)!r}")
    check("结论逐条一致", False, "；".join(detail) or "结论条数或顺序不一致")

# 4. 三分类计数。
counts = {"CONFLICT": 0, "SUSPECT": 0, "INSUFFICIENT": 0}
for item in actual_verdicts or []:
    counts[item.get("class", "")] = counts.get(item.get("class", ""), 0) + 1
check("三分类计数一致", counts == expected["expected_counts"], f"实际 {counts}，期望 {expected['expected_counts']}")

# 5. 退出码：none / insufficient / suspect / conflict。
actual_exit = {
    "none": int(exit_none),
    "insufficient": int(exit_insufficient),
    "suspect": int(exit_suspect),
    "conflict": int(exit_conflict),
}
check("退出码一致", actual_exit == expected["expected_exit_codes"], f"实际 {actual_exit}，期望 {expected['expected_exit_codes']}")

# 6. 报告七节齐全且顺序固定。
positions = [report.find(section) for section in expected["expected_report_sections"]]
check(
    f"报告七节齐全且顺序固定（{len(expected['expected_report_sections'])} 节）",
    all(position >= 0 for position in positions) and positions == sorted(positions),
    f"缺失或乱序：{expected['expected_report_sections']}",
)

if failures:
    print("")
    print(f"复算失败：{len(failures)} 项不一致")
    raise SystemExit(1)

print("")
print("复算通过与期望结论一致。")
PY

echo ""
echo "== 5/5 负向与只读自检 =="
"${PYTHON_BIN}" - "${SNAPSHOT}" "${EXPECTED}" <<'PY'
import json
import subprocess
import sys
import tempfile
from pathlib import Path

snapshot_path, expected_path = sys.argv[1], sys.argv[2]
expected = json.loads(Path(expected_path).read_text(encoding="utf-8"))
payload = json.loads(Path(snapshot_path).read_text(encoding="utf-8"))

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(("PASS  " if condition else "FAIL  ") + name + (f"：{detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def run_review(data: dict, work_dir: Path) -> tuple[int, Path]:
    """在临时目录里审查给定时快照副本，绝不写入仓库。"""

    work_dir.mkdir(parents=True, exist_ok=True)
    target = work_dir / "snapshot.json"
    target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    out_dir = work_dir / "out"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pinlens",
            "review",
            "--snapshot",
            str(target),
            "--out-dir",
            str(out_dir),
            "--fail-on",
            "none",
        ],
        capture_output=True,
        text=True,
    )
    return proc.returncode, out_dir


with tempfile.TemporaryDirectory() as raw_tmp:
    tmp = Path(raw_tmp)

    # 异常样例一：把 mpn_mounted 改成与 mpn 一致，D5 不再成立，期望文件必须能识别漂移。
    tampered = json.loads(json.dumps(payload))
    attributes = tampered["project"]["components"][0]["attributes"]
    attributes["mpn_mounted"] = attributes["mpn"]
    code, out_dir = run_review(tampered, tmp / "tamper")
    verdicts_file = out_dir / "reports" / "synthetic-min.verdicts.json"
    tampered_verdicts = json.loads(verdicts_file.read_text(encoding="utf-8"))["verdicts"] if verdicts_file.is_file() else None
    check(
        "异常样例：篡改合成夹具后与期望结论不一致（漂移可检出）",
        code == 0 and tampered_verdicts is not None and tampered_verdicts != expected["expected_verdicts"],
        f"退出码 {code}",
    )

    # 异常样例二：非 L2 输入必须被拒绝，不得进入审查管线。
    non_l2 = json.loads(json.dumps(payload))
    non_l2["fixture"]["level"] = "L1"
    code, _ = run_review(non_l2, tmp / "non-l2")
    check("异常样例：非 L2 输入被拒绝（退出码 4）", code == 4, f"退出码 {code}")

    # 只读样例：审查运行不在夹具目录留下任何新文件。
    fixture_dir = Path(snapshot_path).parent
    before = sorted(item.name for item in fixture_dir.iterdir())
    run_review(payload, tmp / "readonly")
    after = sorted(item.name for item in fixture_dir.iterdir())
    check("只读样例：审查不在夹具目录写文件", before == after, f"{before} → {after}")

if failures:
    print("")
    print(f"自检失败：{len(failures)} 项不符合预期")
    raise SystemExit(1)

print("")
print("负向与只读自检通过。")
PY

echo ""
echo "生成产物（相对仓库根的路径，已被 .gitignore 忽略）："
echo "  ${OUT_DIR}/reports/synthetic-min.verdicts.json"
echo "  ${OUT_DIR}/reports/synthetic-min.md"
