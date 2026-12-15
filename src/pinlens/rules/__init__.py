"""K1 规则包：CHK-MPN、CHK-UART-DIR 与 CHK-PIN-FUNC（仅资料不足分支）。"""

from ..contracts.rule import Rule, RuleOutcome
from .engine import REGISTERED_RULES, RuleError, run_rules

__all__ = ["REGISTERED_RULES", "Rule", "RuleError", "RuleOutcome", "run_rules"]
