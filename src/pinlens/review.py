"""离线审查管线：快照 → 规则判定 → 报告。不联网、不调用模型。"""

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .contracts.enums import CLASS, EXIT_CODE, FAIL_ON, RULE_PACK_VERSION, SCHEMA_VERSION
from .contracts.report import Report
from .contracts.rule import RuleOutcome
from .contracts.snapshot import Snapshot, load_snapshot
from .rules import run_rules

TASK = "只读语义审查：校验芯片引脚、复用功能与外围接口连接（离线快照）"

BOUNDARIES = (
    "运行环境：离线快照审查，未连接嘉立创 EDA 客户端，未访问网络。",
    "模型：未调用任何模型或外部服务，报告由固定模板生成，不含模型措辞。",
    "数据级别：输入为 L2 合成夹具，不含真实工程、位号、网络名、型号原文或公司信息。",
    "已实现规则：CHK-MPN 的型号缺失与属性不一致分支，CHK-UART-DIR 的缺失资料分支，"
    "CHK-PIN-FUNC 的触发集合与资料不足分支。",
    "未实现规则：CHK-PIN-FUNC 的手册复用判定分支、CHK-CAN、CHK-PWR、CHK-RESET、CHK-NC 不在本次范围。",
    "判定边界：UART 直连 / 交叉方向判定需要已冻结的对端定义与手册复用表，K1 不输出方向结论。",
    "可重放：输入摘要、规则包版本与固定模板共同决定输出，同一输入重复运行结果一致。",
)


@dataclass(frozen=True)
class ReviewOutcome:
    snapshot: Snapshot
    rules: RuleOutcome
    report: Report


def review_snapshot(path: str | Path) -> ReviewOutcome:
    return review(load_snapshot(path))


def review(snapshot: Snapshot) -> ReviewOutcome:
    rules = run_rules(snapshot.project)
    report = Report(
        schema_version=SCHEMA_VERSION,
        rule_pack=RULE_PACK_VERSION,
        task=TASK,
        project_name=snapshot.project.name,
        fixture_id=snapshot.fixture_id,
        fixture_level=snapshot.fixture_level,
        input_digest=snapshot.input_digest,
        manual_frozen=snapshot.project.frozen_inputs.frozen,
        rule_runs=rules.runs,
        verdicts=rules.verdicts,
        boundaries=BOUNDARIES,
    )
    return ReviewOutcome(snapshot=snapshot, rules=rules, report=report)


def resolve_exit_code(counts: Mapping[CLASS, int], fail_on: FAIL_ON) -> EXIT_CODE:
    """按最高结论等级与 fail-on 阈值决定退出码。"""
    present = [conclusion for conclusion, amount in counts.items() if amount]
    if not present or fail_on is FAIL_ON.NONE:
        return EXIT_CODE.OK
    highest = max(present, key=lambda conclusion: conclusion.severity)
    if highest.severity < fail_on.threshold:
        return EXIT_CODE.OK
    return EXIT_CODE.for_class(highest)
