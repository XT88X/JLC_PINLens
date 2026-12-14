"""工程 / 图页 / 器件 / 引脚 / 网络的标准数据模型。

K1 只覆盖离线快照需要的字段；模型不包含任何采集或写入能力。
"""

from dataclasses import dataclass, field
from typing import Iterator

from .provenance import Completeness, Provenance


UART_TX = "uart_tx"
UART_RX = "uart_rx"
UART_FUNCTIONS = frozenset({UART_TX, UART_RX})


@dataclass(frozen=True)
class Pin:
    number: str
    name: str
    functions: tuple[str, ...] = ()
    net: str | None = None
    provenance: Provenance = field(default_factory=lambda: Provenance(kind="fixture", source=""))
    completeness: Completeness = field(default_factory=Completeness)

    @property
    def is_uart(self) -> bool:
        return bool(UART_FUNCTIONS.intersection(self.functions))

    @property
    def declared_uart_direction(self) -> str | None:
        for function in self.functions:
            if function in UART_FUNCTIONS:
                return function
        return None

    def label(self) -> str:
        return f"引脚 {self.number}（{self.name}）"


@dataclass(frozen=True)
class NetEndpoint:
    component: str
    pin: str

    def label(self) -> str:
        return f"{self.component}.{self.pin}"


@dataclass(frozen=True)
class Net:
    name: str
    endpoints: tuple[NetEndpoint, ...] = ()
    provenance: Provenance = field(default_factory=lambda: Provenance(kind="fixture", source=""))
    completeness: Completeness = field(default_factory=Completeness)

    def peers_of(self, endpoint: NetEndpoint) -> tuple[NetEndpoint, ...]:
        return tuple(item for item in self.endpoints if item != endpoint)


@dataclass(frozen=True)
class Sheet:
    id: str
    name: str
    index: int
    component_refs: tuple[str, ...] = ()
    provenance: Provenance = field(default_factory=lambda: Provenance(kind="fixture", source=""))
    completeness: Completeness = field(default_factory=Completeness)


@dataclass(frozen=True)
class Component:
    ref: str
    kind: str
    attributes: dict[str, str] = field(default_factory=dict)
    pins: tuple[Pin, ...] = ()
    sheet_id: str | None = None
    provenance: Provenance = field(default_factory=lambda: Provenance(kind="fixture", source=""))
    completeness: Completeness = field(default_factory=Completeness)

    @property
    def is_ic(self) -> bool:
        return self.kind == "ic"

    def pin(self, number: str) -> Pin | None:
        for pin in self.pins:
            if pin.number == number:
                return pin
        return None

    def attribute(self, key: str) -> str | None:
        value = self.attributes.get(key)
        return value if value else None


@dataclass(frozen=True)
class FrozenInputs:
    """外部输入的冻结状态。K1 不读取真实手册与贴装清单。"""

    mpn_authority: dict[str, str] = field(default_factory=dict)
    frozen: bool = False
    note: str = ""
    provenance: Provenance = field(
        default_factory=lambda: Provenance(kind="frozen_input", source="snapshot:frozen_inputs")
    )


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    sheets: tuple[Sheet, ...] = ()
    components: tuple[Component, ...] = ()
    nets: tuple[Net, ...] = ()
    frozen_inputs: FrozenInputs = field(default_factory=FrozenInputs)
    provenance: Provenance = field(default_factory=lambda: Provenance(kind="fixture", source=""))
    completeness: Completeness = field(default_factory=Completeness)

    def component(self, ref: str) -> Component | None:
        for component in self.components:
            if component.ref == ref:
                return component
        return None

    def net(self, name: str) -> Net | None:
        for net in self.nets:
            if net.name == name:
                return net
        return None

    def pin(self, ref: str, number: str) -> Pin | None:
        component = self.component(ref)
        return component.pin(number) if component else None

    def iter_pins(self) -> Iterator[tuple[Component, Pin]]:
        for component in self.components:
            for pin in component.pins:
                yield component, pin
