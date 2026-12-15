"""K1 数据契约的枚举与版本常量。

所有枚举取值都是稳定标识，中文展示文案由 ``label`` 属性提供，避免把展示文案
写进判定逻辑。
"""

from enum import Enum


SCHEMA_VERSION = "1.0"
RULE_PACK_VERSION = "rules-0.1.0"


class CHK(str, Enum):
    """已实现的检查规则 ID。"""

    MPN = "CHK-MPN"
    UART_DIR = "CHK-UART-DIR"
    PIN_FUNC = "CHK-PIN-FUNC"


class CLASS(str, Enum):
    """三分类结论。"""

    CONFLICT = "CONFLICT"
    SUSPECT = "SUSPECT"
    INSUFFICIENT = "INSUFFICIENT"

    @property
    def label(self) -> str:
        return {
            CLASS.CONFLICT: "明确冲突",
            CLASS.SUSPECT: "可疑连接",
            CLASS.INSUFFICIENT: "资料不足",
        }[self]

    @property
    def severity(self) -> int:
        """等级强度，仅用于 fail-on 阈值比较，不参与判定。"""
        return {
            CLASS.INSUFFICIENT: 1,
            CLASS.SUSPECT: 2,
            CLASS.CONFLICT: 3,
        }[self]


class EXIT_CODE(int, Enum):
    """CLI 退出码。"""

    OK = 0
    CONFLICT = 1
    SUSPECT = 2
    INSUFFICIENT = 3
    INPUT_ERROR = 4

    @classmethod
    def for_class(cls, conclusion: CLASS) -> "EXIT_CODE":
        return {
            CLASS.CONFLICT: cls.CONFLICT,
            CLASS.SUSPECT: cls.SUSPECT,
            CLASS.INSUFFICIENT: cls.INSUFFICIENT,
        }[conclusion]


class FAIL_ON(str, Enum):
    """``--fail-on`` 取值：低于阈值不改变退出码。"""

    NONE = "none"
    INSUFFICIENT = "insufficient"
    SUSPECT = "suspect"
    CONFLICT = "conflict"

    @property
    def threshold(self) -> int:
        return {
            FAIL_ON.NONE: 0,
            FAIL_ON.INSUFFICIENT: CLASS.INSUFFICIENT.severity,
            FAIL_ON.SUSPECT: CLASS.SUSPECT.severity,
            FAIL_ON.CONFLICT: CLASS.CONFLICT.severity,
        }[self]


class SOURCE_KIND(str, Enum):
    """provenance 的来源类型。"""

    FIXTURE = "fixture"
    ATTRIBUTE = "attribute"
    PIN = "pin"
    NET = "net"
    MANUAL = "manual"
    DOC = "doc"
    FROZEN_INPUT = "frozen_input"
