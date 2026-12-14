"""报告契约：一次审查运行的可渲染结果。"""

from dataclasses import dataclass
from typing import Mapping

from .enums import CLASS
from .rule import RuleRun, Verdict


@dataclass(frozen=True)
class Report:
    schema_version: str
    rule_pack: str
    task: str
    project_name: str
    fixture_id: str
    fixture_level: str
    input_digest: str
    manual_frozen: bool
    rule_runs: tuple[RuleRun, ...]
    verdicts: tuple[Verdict, ...]
    boundaries: tuple[str, ...]

    def counts(self) -> Mapping[CLASS, int]:
        result = {conclusion: 0 for conclusion in CLASS}
        for verdict in self.verdicts:
            result[verdict.conclusion] += 1
        return result

    def of(self, conclusion: CLASS) -> tuple[Verdict, ...]:
        return tuple(verdict for verdict in self.verdicts if verdict.conclusion is conclusion)
