"""K1 数据契约。"""

from .enums import CHK, CLASS, EXIT_CODE, FAIL_ON, RULE_PACK_VERSION, SCHEMA_VERSION, SOURCE_KIND
from .models import Component, FrozenInputs, Net, NetEndpoint, Pin, Project, Sheet
from .provenance import Completeness, Provenance
from .rule import Evidence, Rule, RuleOutcome, RuleRun, Verdict
from .snapshot import SchemaError, Snapshot, load_snapshot, parse_snapshot

__all__ = [
    "CHK",
    "CLASS",
    "EXIT_CODE",
    "FAIL_ON",
    "RULE_PACK_VERSION",
    "SCHEMA_VERSION",
    "SOURCE_KIND",
    "Completeness",
    "Component",
    "Evidence",
    "FrozenInputs",
    "Net",
    "NetEndpoint",
    "Pin",
    "Project",
    "Provenance",
    "Rule",
    "RuleOutcome",
    "RuleRun",
    "SchemaError",
    "Sheet",
    "Snapshot",
    "Verdict",
    "load_snapshot",
    "parse_snapshot",
]
