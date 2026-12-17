#!/usr/bin/env bash
#
# JLC_PINLens K5 可复现脚本
#
# 用途：第三方仅凭本仓库，即可在无嘉立创 EDA 客户端、无网络、无模型密钥的环境下
#       复算 verdicts.json 与中文 Markdown 报告，并与 fixtures/synthetic-min/expected.json
#       的期望结论逐项对照。
#
# 覆盖范围（同一个期望文件、同一个脚本，避免 K5 产物分裂）：
#   - synthetic-min              基线合成快照
#   - k5-uart-direct             UART 直连：v0.1 门槛，零误报
#   - k5-uart-peer-undefined     对端定义缺失：v0.1 门槛，仅 INSUFFICIENT
#   - k5-uart-crossed            UART 交叉：post-v0.1，v0.1 只要求不误报
#
# 用法（在任意目录执行均可，脚本内部使用相对仓库根的路径）：
#   bash scripts/reproduce.sh
#
# 可选：PYTHON=/path/to/python3.11 bash scripts/reproduce.sh
#
# 产物（已被 .gitignore 忽略）：
#   out/reproduce/<fixture-id>/reports/<fixture-id>.md
#   out/reproduce/<fixture-id>/reports/<fixture-id>.verdicts.json
#
# 退出码：0 全部检查通过；1 复算结果与期望结论不一致或环境不满足。

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
ROOT_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd -P)"
cd "${ROOT_DIR}"

EXPECTED="fixtures/synthetic-min/expected.json"
OUT_DIR="out/reproduce"

# fixture-id|快照路径（相对仓库根）。新增 K5 夹具时在此登记，并同步 expected.json。
CASES=(
  "synthetic-min|fixtures/synthetic-min/snapshot.json"
  "k5-uart-direct|fixtures/k5-uart/uart-direct.json"
  "k5-uart-crossed|fixtures/k5-uart/uart-crossed.json"
  "k5-uart-peer-undefined|fixtures/k5-uart/uart-peer-undefined.json"
)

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
  local snapshot="$1"
  local case_out="$2"
  local fail_on="$3"
  local code=0
  set +e
  "${PYTHON_BIN}" -m pinlens review \
    --snapshot "${snapshot}" \
    --out-dir "${case_out}" \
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
for entry in "${CASES[@]}"; do
  snapshot="${entry#*|}"
  echo "${snapshot} sha256：$(file_sha256 "${snapshot}")"
done
echo ""

rm -rf "${OUT_DIR}"
mkdir -p "${OUT_DIR}"
MANIFEST="${OUT_DIR}/run-manifest.tsv"
: > "${MANIFEST}"

echo "== 3/5 复算 review 结论与退出码 =="
for entry in "${CASES[@]}"; do
  fixture_id="${entry%%|*}"
  snapshot="${entry#*|}"
  case_out="${OUT_DIR}/${fixture_id}"

  before_sha="$(file_sha256 "${snapshot}")"
  exit_none="$(run_review "${snapshot}" "${case_out}" none)"
  exit_insufficient="$(run_review "${snapshot}" "${case_out}" insufficient)"
  exit_suspect="$(run_review "${snapshot}" "${case_out}" suspect)"
  exit_conflict="$(run_review "${snapshot}" "${case_out}" conflict)"
  after_sha="$(file_sha256 "${snapshot}")"

  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "${fixture_id}" "${snapshot}" "${case_out}" "${before_sha}" "${after_sha}" \
    "${exit_none}" "${exit_insufficient}" "${exit_suspect}" "${exit_conflict}" >> "${MANIFEST}"

  echo "${fixture_id}：none=${exit_none} insufficient=${exit_insufficient} suspect=${exit_suspect} conflict=${exit_conflict}"
done
echo ""

echo "== 4/5 对照 expected.json =="
"${PYTHON_BIN}" - "${EXPECTED}" "${MANIFEST}" <<'PY'
import json
import sys
from pathlib import Path

expected_path, manifest_path = sys.argv[1], sys.argv[2]
expected = json.loads(Path(expected_path).read_text(encoding="utf-8"))

index = {expected["fixture_id"]: expected}
for case in expected.get("k5_uart_cases", []):
    index[case["fixture_id"]] = case

rows = [line.split("\t") for line in Path(manifest_path).read_text(encoding="utf-8").splitlines() if line.strip()]

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(("PASS  " if condition else "FAIL  ") + name + (f"：{detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def verdict_diff(actual_verdicts, expected_verdicts) -> str:
    actual_by_id = {item.get("verdict_id"): item for item in actual_verdicts or []}
    expected_by_id = {item.get("verdict_id"): item for item in expected_verdicts}
    detail = []
    for verdict_id in sorted(set(actual_by_id) | set(expected_by_id)):
        if actual_by_id.get(verdict_id) != expected_by_id.get(verdict_id):
            detail.append(
                f"{verdict_id} 实际={actual_by_id.get(verdict_id)!r} 期望={expected_by_id.get(verdict_id)!r}"
            )
    return "；".join(detail) or "结论条数或顺序不一致"


if len(rows) != len(index):
    check("夹具登记与 expected.json 覆盖一致", False, f"运行 {len(rows)} 个，期望文件 {len(index)} 个")

for row in rows:
    fixture_id, snapshot, case_out, before_sha, after_sha, *exit_codes = row
    case = index.get(fixture_id)
    print(f"\n[{fixture_id}] 场景={case.get('scenario', 'baseline') if case else '未登记'} 门槛={case.get('gate', 'baseline') if case else '未知'}")
    if case is None:
        check("expected.json 含该夹具", False, fixture_id)
        continue

    out_dir = Path(case_out)
    verdicts_path = out_dir / "reports" / f"{fixture_id}.verdicts.json"
    report_path = out_dir / "reports" / f"{fixture_id}.md"
    actual = json.loads(verdicts_path.read_text(encoding="utf-8"))
    report = report_path.read_text(encoding="utf-8")

    # 1. 只读不变量：夹具文件在复算前后未被修改，且与期望文件记录的哈希一致。
    check(
        "只读不变量：夹具未被修改",
        before_sha == after_sha == case["fixture_sha256"],
        f"{before_sha} / {after_sha} / 期望 {case['fixture_sha256']}",
    )

    # 2. 结论记录头部字段。
    check("schema_version 一致", actual.get("schema_version") == case["schema_version"], str(actual.get("schema_version")))
    check("fixture_id 一致", actual.get("fixture_id") == fixture_id, str(actual.get("fixture_id")))
    check("rule_pack 一致", actual.get("rule_pack") == case["rule_pack"], str(actual.get("rule_pack")))
    check("input_digest 一致", actual.get("input_digest") == case["input_digest"], str(actual.get("input_digest")))

    # 3. 逐条结论完全一致：编号、规则、等级、对象、措辞、决策行、证据类型与缺失资料。
    actual_verdicts = actual.get("verdicts")
    expected_verdicts = case["expected_verdicts"]
    if actual_verdicts == expected_verdicts:
        check(f"结论逐条一致（{len(expected_verdicts)} 条）", True)
    else:
        check("结论逐条一致", False, verdict_diff(actual_verdicts, expected_verdicts))

    # 4. 三分类计数。
    counts = {"CONFLICT": 0, "SUSPECT": 0, "INSUFFICIENT": 0}
    for item in actual_verdicts or []:
        counts[item.get("class", "")] = counts.get(item.get("class", ""), 0) + 1
    check("三分类计数一致", counts == case["expected_counts"], f"实际 {counts}，期望 {case['expected_counts']}")

    # 5. 退出码：none / insufficient / suspect / conflict。
    actual_exit = dict(zip(("none", "insufficient", "suspect", "conflict"), (int(code) for code in exit_codes)))
    check("退出码一致", actual_exit == case["expected_exit_codes"], f"实际 {actual_exit}，期望 {case['expected_exit_codes']}")

    # 6. 报告七节齐全且顺序固定。
    positions = [report.find(section) for section in case["expected_report_sections"]]
    check(
        f"报告七节齐全且顺序固定（{len(case['expected_report_sections'])} 节）",
        all(position >= 0 for position in positions) and positions == sorted(positions),
        f"缺失或乱序：{case['expected_report_sections']}",
    )

    # 7. v0.1 门槛与 post-v0.1 跟踪项的显式断言。
    scenario = case.get("scenario")
    if scenario == "direct":
        check(
            "v0.1 门槛：直连零误报（0 条结论，无 CONFLICT / SUSPECT / INSUFFICIENT）",
            not actual_verdicts and not any(counts.values()),
            f"实际 {counts}",
        )
    elif scenario == "peer-undefined":
        check(
            "v0.1 门槛：缺对端只出 INSUFFICIENT，不升级为 CONFLICT / SUSPECT",
            counts["INSUFFICIENT"] == 2 and counts["CONFLICT"] == 0 and counts["SUSPECT"] == 0,
            f"实际 {counts}",
        )
    elif scenario == "crossed":
        post = case.get("post_v0_1_expected", {})
        check(
            "post-v0.1：交叉判定未启用，v0.1 不产生 CONFLICT / SUSPECT 误报",
            case.get("gate") == "post-v0.1"
            and counts["CONFLICT"] == 0
            and counts["SUSPECT"] == 0
            and post.get("counts", {}).get("CONFLICT") == 2
            and post.get("subjects") == ["U1.3", "U1.4"],
            f"gate={case.get('gate')} 实际 {counts}",
        )

if failures:
    print("")
    print(f"复算失败：{len(failures)} 项不一致")
    raise SystemExit(1)

print("")
print(f"复算通过：{len(rows)} 个夹具与期望结论一致。")
PY

echo ""
echo "== 5/5 负向与只读自检 =="
"${PYTHON_BIN}" - "fixtures/synthetic-min/snapshot.json" "${EXPECTED}" <<'PY'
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
    """在临时目录里审查快照副本，绝不写入仓库。"""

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
    fixture_dirs = [Path("fixtures/synthetic-min"), Path("fixtures/k5-uart")]
    before = {path: sorted(item.name for item in path.iterdir()) for path in fixture_dirs}
    run_review(payload, tmp / "readonly")
    after = {path: sorted(item.name for item in path.iterdir()) for path in fixture_dirs}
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
for entry in "${CASES[@]}"; do
  fixture_id="${entry%%|*}"
  echo "  ${OUT_DIR}/${fixture_id}/reports/${fixture_id}.verdicts.json"
  echo "  ${OUT_DIR}/${fixture_id}/reports/${fixture_id}.md"
done
