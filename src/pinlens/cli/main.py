"""CLI 入口：``pinlens review`` 与 ``pinlens explain``。"""

import argparse
import json
import sys
from pathlib import Path

from ..contracts.enums import CLASS, EXIT_CODE, FAIL_ON
from ..contracts.snapshot import SchemaError
from ..explain import ExplainError, explain_snapshot, write_verdicts_record
from ..model.records import DEFAULT_RECORD_DIR
from ..report import render_markdown
from ..review import resolve_exit_code, review_snapshot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pinlens",
        description="JLC_PINLens 只读语义审查（K1 离线闭环 + K4 模型网关离线骨架）",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="命令")

    review = subparsers.add_parser(
        "review",
        help="审查离线快照并生成中文 Markdown 报告",
        description="读取 L2 脱敏快照，执行已启用规则，输出中文报告与 verdicts.json；不联网、不调用模型。",
    )
    review.add_argument(
        "--snapshot",
        required=True,
        metavar="PATH",
        help="快照 JSON 路径，例如 fixtures/synthetic-min/snapshot.json",
    )
    review.add_argument(
        "--fail-on",
        choices=[item.value for item in FAIL_ON],
        default=FAIL_ON.INSUFFICIENT.value,
        help="结论达到该等级时返回非零退出码，默认 insufficient；none 表示始终返回 0",
    )
    review.add_argument(
        "--out-dir",
        default="out",
        metavar="DIR",
        help="输出根目录，报告写入 <DIR>/reports/，默认 out",
    )

    explain = subparsers.add_parser(
        "explain",
        help="基于规则结论生成报告措辞（可选模型网关）",
        description=(
            "读取 L2 脱敏快照或 review 生成的 verdicts.json，调用模型网关改写措辞。"
            "默认模式按环境变量选择 provider；--no-model 直接使用模板，结论集合与默认模式一致。"
        ),
    )
    explain.add_argument(
        "--snapshot",
        required=True,
        metavar="PATH",
        help="快照 JSON 路径，例如 fixtures/synthetic-min/snapshot.json",
    )
    explain.add_argument(
        "--from-record",
        default=None,
        metavar="PATH",
        help="review 生成的 verdicts.json，按记录重放结论而不重新判定",
    )
    explain.add_argument(
        "--no-model",
        action="store_true",
        help="不调用模型，直接使用模板措辞；用于对照结论集合",
    )
    explain.add_argument(
        "--out-dir",
        default="out",
        metavar="DIR",
        help="解释输出目录，写入 <DIR>/explain/，默认 out",
    )
    explain.add_argument(
        "--record-dir",
        default=str(DEFAULT_RECORD_DIR),
        metavar="DIR",
        help=f"运行记录目录，默认 {DEFAULT_RECORD_DIR.as_posix()}",
    )
    explain.add_argument(
        "--run-id",
        default=None,
        metavar="ID",
        help="运行编号，如 run-001；缺省时按记录目录自动递增",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "review":
        return _review(args)
    if args.command == "explain":
        return _explain(args)
    parser.print_help()
    return int(EXIT_CODE.INPUT_ERROR)


def _review(args: argparse.Namespace) -> int:
    fail_on = FAIL_ON(args.fail_on)
    try:
        outcome = review_snapshot(args.snapshot)
    except SchemaError as error:
        print(f"错误：{error}", file=sys.stderr)
        return int(EXIT_CODE.INPUT_ERROR)

    report_dir = Path(args.out_dir) / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"{outcome.snapshot.fixture_id}.md"
    report_path.write_text(render_markdown(outcome.report), encoding="utf-8")
    verdicts_path = write_verdicts_record(
        outcome.report, report_dir / f"{outcome.snapshot.fixture_id}.verdicts.json"
    )

    counts = outcome.report.counts()
    print(f"已生成报告：{report_path.as_posix()}")
    print(f"已生成结论记录：{verdicts_path.as_posix()}")
    print(
        f"结论：明确冲突 {counts[CLASS.CONFLICT]} / "
        f"可疑连接 {counts[CLASS.SUSPECT]} / 资料不足 {counts[CLASS.INSUFFICIENT]}"
    )
    exit_code = resolve_exit_code(counts, fail_on)
    print(f"退出码：{int(exit_code)}（--fail-on {fail_on.value}）")
    return int(exit_code)


def _explain(args: argparse.Namespace) -> int:
    try:
        outcome = explain_snapshot(
            args.snapshot,
            from_record=args.from_record,
            use_model=not args.no_model,
            record_dir=args.record_dir,
            run_id=args.run_id,
        )
    except (SchemaError, ExplainError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return int(EXIT_CODE.INPUT_ERROR)

    print(f"运行状态：{outcome.status}（措辞来源：{outcome.source}）")
    print(
        f"结论：明确冲突 {outcome.counts['conflict']} / "
        f"可疑连接 {outcome.counts['suspicious']} / 资料不足 {outcome.counts['insufficient']}"
    )
    print("")
    print(outcome.text)
    if outcome.record_path is not None:
        print("")
        print(f"已写入运行记录：{outcome.record_path.as_posix()}")

    if outcome.status == "blocked":
        for note in outcome.notes:
            print(f"阻断原因：{note}", file=sys.stderr)
        return int(EXIT_CODE.INPUT_ERROR)

    output_dir = Path(args.out_dir) / "explain"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{outcome.fixture_id}.json"
    output_path.write_text(
        json.dumps(outcome.as_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print("")
    print(f"已生成解释输出：{output_path.as_posix()}")
    return int(EXIT_CODE.OK)
