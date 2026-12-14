"""CLI 入口：``pinlens review``。"""

import argparse
import sys
from pathlib import Path

from ..contracts.enums import CLASS, EXIT_CODE, FAIL_ON
from ..contracts.snapshot import SchemaError
from ..report import render_markdown
from ..review import resolve_exit_code, review_snapshot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pinlens",
        description="JLC_PINLens 只读语义审查（K1 离线最小闭环）",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="命令")
    review = subparsers.add_parser(
        "review",
        help="审查离线快照并生成中文 Markdown 报告",
        description="读取 L2 脱敏快照，执行已启用规则，输出中文报告；不联网、不调用模型。",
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
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command != "review":
        parser.print_help()
        return int(EXIT_CODE.INPUT_ERROR)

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

    counts = outcome.report.counts()
    print(f"已生成报告：{report_path.as_posix()}")
    print(
        f"结论：明确冲突 {counts[CLASS.CONFLICT]} / "
        f"可疑连接 {counts[CLASS.SUSPECT]} / 资料不足 {counts[CLASS.INSUFFICIENT]}"
    )
    exit_code = resolve_exit_code(counts, fail_on)
    print(f"退出码：{int(exit_code)}（--fail-on {fail_on.value}）")
    return int(exit_code)
