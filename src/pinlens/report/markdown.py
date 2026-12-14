"""中文 Markdown 报告：固定七节，模板生成，不调用模型。"""

from itertools import count

from ..contracts.enums import CLASS
from ..contracts.report import Report
from ..contracts.rule import Evidence, Verdict

SECTION_TITLES = (
    "任务与范围",
    "结论摘要",
    "明确冲突",
    "可疑连接",
    "资料不足",
    "待确认问题",
    "执行环境与边界",
)


def render_markdown(report: Report) -> str:
    evidence_ids: dict[int, tuple[str, ...]] = {}
    counter = count(1)
    for verdict in report.verdicts:
        evidence_ids[id(verdict)] = tuple(f"E-{next(counter):04d}" for _ in verdict.evidence)

    lines: list[str] = [
        f"# JLC_PINLens 审查报告：{report.project_name}",
        "",
        "> 本报告由确定性规则引擎与固定模板生成，不含模型措辞；结论等级只来自规则判定。",
        "",
    ]

    lines.extend(_scope_section(report))
    lines.extend(_summary_section(report))
    lines.extend(_findings_section(3, report, CLASS.CONFLICT, evidence_ids, "本次运行未发现明确冲突。"))
    lines.extend(_findings_section(4, report, CLASS.SUSPECT, evidence_ids, "本次运行未发现可疑连接。"))
    lines.extend(_insufficient_section(5, report, evidence_ids))
    lines.extend(_pending_section(6, report))
    lines.extend(_environment_section(7, report))

    return "\n".join(lines).rstrip() + "\n"


def _scope_section(report: Report) -> list[str]:
    lines = [
        f"## 1. {SECTION_TITLES[0]}",
        "",
        f"- 审查任务：{report.task}",
        f"- 输入快照：`{report.fixture_id}`（数据级别 {report.fixture_level}）",
        f"- 输入摘要：`{report.input_digest}`",
        f"- 工程名称：{report.project_name}",
        f"- 规则包：`{report.rule_pack}`；数据契约 schema `{report.schema_version}`",
        "",
        "本次执行的规则：",
        "",
        "| 规则 | 名称 | 版本 | 启用 | 结论数 |",
        "|---|---|---|---|---|",
    ]
    for run in report.rule_runs:
        lines.append(
            f"| {run.rule_id.value} | {run.name} | {run.version} | "
            f"{'是' if run.enabled else '否'} | {run.verdict_count} |"
        )
    lines.append("")
    lines.append("规则范围以各规则声明的对象集合为准；范围外对象不触发、不误报。")
    lines.append("")
    return lines


def _summary_section(report: Report) -> list[str]:
    counts = report.counts()
    total = len(report.verdicts)
    lines = [
        f"## 2. {SECTION_TITLES[1]}",
        "",
        "| 结论 | 数量 |",
        "|---|---|",
    ]
    for conclusion in (CLASS.CONFLICT, CLASS.SUSPECT, CLASS.INSUFFICIENT):
        lines.append(f"| {conclusion.label} | {counts[conclusion]} |")
    lines.append(f"| 合计 | {total} |")
    lines.append("")
    if total == 0:
        lines.append("本次运行未产生结论。")
    else:
        lines.append(
            f"本次运行共产生 {total} 条结论：明确冲突 {counts[CLASS.CONFLICT]} 条、"
            f"可疑连接 {counts[CLASS.SUSPECT]} 条、资料不足 {counts[CLASS.INSUFFICIENT]} 条。"
        )
    if counts[CLASS.INSUFFICIENT]:
        lines.append("")
        lines.append("资料不足项在补齐证据并冻结出处前，不得判定为明确冲突。")
    lines.append("")
    return lines


def _findings_section(
    index: int,
    report: Report,
    conclusion: CLASS,
    evidence_ids: dict[int, tuple[str, ...]],
    empty_text: str,
) -> list[str]:
    verdicts = report.of(conclusion)
    lines = [f"## {index}. {SECTION_TITLES[index - 1]}", ""]
    if not verdicts:
        lines.extend([empty_text, ""])
        return lines
    for verdict in verdicts:
        lines.extend(_finding_detail(verdict, evidence_ids[id(verdict)]))
    return lines


def _insufficient_section(
    index: int, report: Report, evidence_ids: dict[int, tuple[str, ...]]
) -> list[str]:
    verdicts = report.of(CLASS.INSUFFICIENT)
    lines = [f"## {index}. {SECTION_TITLES[index - 1]}", ""]
    if not verdicts:
        lines.extend(["本次运行没有资料不足项。", ""])
        return lines
    for verdict in verdicts:
        lines.extend(_finding_detail(verdict, evidence_ids[id(verdict)]))

    lines.extend(
        [
            "### 资料不足清单",
            "",
            "| 结论编号 | 对象 | 规则 | 缺失资料 | 影响 |",
            "|---|---|---|---|---|",
        ]
    )
    for verdict in verdicts:
        missing = "；".join(verdict.missing) or "未列明"
        lines.append(
            f"| {verdict.finding_id} | {verdict.subject} | {verdict.rule_id.value} | "
            f"{missing} | 补齐前不得判定为明确冲突 |"
        )
    lines.append("")
    return lines


def _finding_detail(verdict: Verdict, evidence_ids: tuple[str, ...]) -> list[str]:
    lines = [
        f"### {verdict.finding_id} · {verdict.rule_id.value} · {verdict.subject}",
        "",
        "| 项 | 内容 |",
        "|---|---|",
        f"| 结论 | {verdict.conclusion.label} |",
        f"| 对象 | {verdict.subject} |",
        f"| 摘要 | {verdict.summary} |",
        f"| 命中决策 | {verdict.decision} |",
        f"| 出处 | {verdict.provenance.describe()} |",
    ]
    if verdict.missing:
        lines.append(f"| 待补充资料 | {'；'.join(verdict.missing)} |")
    lines.extend(
        [
            "",
            "证据：",
            "",
            "| 证据 | 类型 | 对象 | 取值 | 出处 | 权威冻结 |",
            "|---|---|---|---|---|---|",
        ]
    )
    for evidence_id, evidence in zip(evidence_ids, verdict.evidence):
        lines.append(_evidence_row(evidence_id, evidence))
    lines.append("")
    return lines


def _evidence_row(evidence_id: str, evidence: Evidence) -> str:
    return (
        f"| {evidence_id} | {evidence.kind} | {evidence.subject} | {evidence.value} | "
        f"{evidence.source} | {'是' if evidence.frozen else '否'} |"
    )


def _pending_section(index: int, report: Report) -> list[str]:
    lines = [f"## {index}. {SECTION_TITLES[index - 1]}", ""]
    questions: list[str] = []
    for verdict in report.verdicts:
        if verdict.conclusion is CLASS.INSUFFICIENT:
            missing = "、".join(verdict.missing) or "相关资料"
            questions.append(
                f"【{verdict.finding_id}】请补充 {verdict.subject} 缺少的资料：{missing}；"
                "并注明手册版本与出处。补齐前该对象不给出明确结论。"
            )
        elif verdict.conclusion is CLASS.SUSPECT:
            missing = "、".join(verdict.missing) or "权威出处"
            questions.append(
                f"【{verdict.finding_id}】请核实 {verdict.subject} 的型号或连接依据，补充：{missing}；"
                "在权威出处冻结前不得升级为明确冲突。"
            )
    if not report.manual_frozen:
        questions.append("当前快照未声明已冻结的手册与对端引脚定义，方向类判定暂不可用。")
    if not questions:
        lines.extend(["无。", ""])
        return lines
    for position, question in enumerate(questions, start=1):
        lines.append(f"{position}. {question}")
    lines.append("")
    return lines


def _environment_section(index: int, report: Report) -> list[str]:
    lines = [f"## {index}. {SECTION_TITLES[index - 1]}", ""]
    for boundary in report.boundaries:
        lines.append(f"- {boundary}")
    lines.append("")
    return lines
