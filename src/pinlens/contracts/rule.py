"""规则包契约与判定产物。"""

from dataclasses import dataclass, field
from typing import Mapping

from .enums import CHK, CLASS
from .provenance import Completeness, Provenance


@dataclass(frozen=True)
class Rule:
    """规则声明。字段与 docs/审查缺陷类型目录.md 的「规则包契约」一一对应。"""

    id: CHK
    name: str
    version: str
    scope: str
    inputs: tuple[str, ...]
    preconditions: tuple[str, ...]
    predicate: str
    evidence_requirements: tuple[str, ...]
    conclusions: frozenset[CLASS]
    enabled: bool
    references: tuple[Provenance, ...]
    counterexamples: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.references:
            raise ValueError(f"规则 {self.id.value} 必须声明出处")
        if not self.counterexamples:
            raise ValueError(f"规则 {self.id.value} 必须声明反例")


@dataclass(frozen=True)
class Evidence:
    """单条证据。

    ``frozen`` 表示该证据来自已冻结、可作权威依据的来源；合成夹具里的属性值
    一律为 False，因此不足以支撑「明确冲突」。
    """

    kind: str
    subject: str
    value: str
    source: str
    frozen: bool = False


@dataclass(frozen=True)
class Verdict:
    """规则结论。finding_id 由引擎按确定性顺序分配。"""

    finding_id: str
    rule_id: CHK
    conclusion: CLASS
    subject: str
    summary: str
    decision: str
    evidence: tuple[Evidence, ...]
    missing: tuple[str, ...] = ()
    provenance: Provenance = field(default_factory=lambda: Provenance(kind="fixture", source=""))
    completeness: Completeness = field(default_factory=Completeness)


@dataclass(frozen=True)
class RuleRun:
    """单条规则的执行摘要，用于报告中的规则执行表。"""

    rule_id: CHK
    name: str
    version: str
    enabled: bool
    verdict_count: int


@dataclass(frozen=True)
class RuleOutcome:
    """引擎一次运行的完整结果。"""

    verdicts: tuple[Verdict, ...]
    runs: tuple[RuleRun, ...]

    def counts(self) -> Mapping[CLASS, int]:
        result = {conclusion: 0 for conclusion in CLASS}
        for verdict in self.verdicts:
            result[verdict.conclusion] += 1
        return result
