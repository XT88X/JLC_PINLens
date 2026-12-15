"""确定性规则引擎：按固定顺序执行规则并分配结论编号。

不读取模型输出、不访问网络、不使用随机数或当前时间，同一输入重复执行结果一致。
"""

from typing import Callable

from ..contracts.enums import CLASS
from ..contracts.models import Project
from ..contracts.rule import Rule, RuleOutcome, RuleRun, Verdict
from . import mpn, pin_func, uart_dir


class RuleError(RuntimeError):
    """规则输出违反规则包契约。"""


Check = Callable[[Project], tuple[Verdict, ...]]

REGISTERED_RULES: tuple[tuple[Rule, Check], ...] = (
    (mpn.RULE, mpn.check),
    (uart_dir.RULE, uart_dir.check),
    (pin_func.RULE, pin_func.check),
)


def run_rules(project: Project, registry: tuple[tuple[Rule, Check], ...] = REGISTERED_RULES) -> RuleOutcome:
    verdicts: list[Verdict] = []
    runs: list[RuleRun] = []

    for rule, check in registry:
        if not rule.enabled:
            runs.append(RuleRun(rule.id, rule.name, rule.version, False, 0))
            continue
        produced = check(project)
        for verdict in produced:
            _enforce_contract(rule, verdict)
            verdicts.append(verdict)
        runs.append(RuleRun(rule.id, rule.name, rule.version, True, len(produced)))

    numbered = tuple(
        Verdict(
            finding_id=f"F-{position:04d}",
            rule_id=verdict.rule_id,
            conclusion=verdict.conclusion,
            subject=verdict.subject,
            summary=verdict.summary,
            decision=verdict.decision,
            evidence=verdict.evidence,
            missing=verdict.missing,
            provenance=verdict.provenance,
            completeness=verdict.completeness,
        )
        for position, verdict in enumerate(verdicts, start=1)
    )
    return RuleOutcome(verdicts=numbered, runs=tuple(runs))


def _enforce_contract(rule: Rule, verdict: Verdict) -> None:
    if verdict.rule_id is not rule.id:
        raise RuleError(f"规则 {rule.id.value} 输出了属于 {verdict.rule_id.value} 的结论")
    if verdict.conclusion not in rule.conclusions:
        raise RuleError(
            f"规则 {rule.id.value} 未声明结论等级 {verdict.conclusion.value}，拒绝输出"
        )
    if verdict.conclusion is CLASS.CONFLICT and not any(item.frozen for item in verdict.evidence):
        raise RuleError(
            f"规则 {rule.id.value} 在缺少已冻结出处时试图输出明确冲突，拒绝输出"
        )
