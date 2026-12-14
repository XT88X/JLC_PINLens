"""provenance 与 completeness：每条数据与结论都要能追溯、能说明缺什么。"""

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class Provenance:
    """数据出处。

    ``frozen`` 只表示“该来源是否已冻结并可作权威依据”，不表示文件是否只读。
    来自合成夹具的属性值一律 ``frozen=False``，因为它不是电气语义的权威来源。
    """

    kind: str
    source: str
    reference: str = ""
    frozen: bool = False

    def describe(self) -> str:
        parts = [self.source]
        if self.reference:
            parts.append(self.reference)
        return " · ".join(parts)


@dataclass(frozen=True)
class Completeness:
    """必填字段与已填字段的对照，缺失项用于生成「资料不足」证据。"""

    required: tuple[str, ...] = ()
    present: tuple[str, ...] = ()

    @property
    def missing(self) -> tuple[str, ...]:
        present = set(self.present)
        return tuple(field for field in self.required if field not in present)

    @property
    def is_complete(self) -> bool:
        return not self.missing

    @classmethod
    def of(cls, required: Iterable[str], present: Iterable[str]) -> "Completeness":
        return cls(required=tuple(required), present=tuple(present))
