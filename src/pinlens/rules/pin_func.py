"""CHK-PIN-FUNC：引脚复用功能（K3 仅实现触发集合与资料不足分支）。

范围冻结：只检查位号 ``U1`` 的四个 UART 相关引脚，触发键为引脚名
``TXD0`` / ``RXD0`` / ``IO17`` / ``IO18``（去首尾空格、忽略大小写）。
仓库内没有 U1 的真实引脚号与手册页码，因此规则不绑定引脚号，也不猜测
任一引脚的复用功能或外围定义。

决策表：

| 行 | 情形 | 结论 |
|---|---|---|
| P1 | 位号不是 U1 | 不触发 |
| P2 | U1 引脚名不在触发集合 | 不触发 |
| P3 | 命中触发集合，手册复用资料未冻结 | 资料不足 |
| P4 | 命中触发集合，手册复用资料已冻结但 v0.1 未实现判定分支 | 资料不足 |

依赖手册的判定分支（复用功能与外围连接是否匹配）不在 v0.1 范围内，
因此本规则只声明 ``INSUFFICIENT``，不会输出明确冲突或可疑连接。
``frozen_inputs.frozen`` 是快照级的粗粒度标记，不构成引脚复用表的权威来源；
即使它为真，缺少手册复用数据与判定分支时仍只能输出资料不足。
"""

from ..contracts.enums import CHK, CLASS
from ..contracts.models import Component, Net, NetEndpoint, Pin, Project
from ..contracts.provenance import Provenance
from ..contracts.rule import Evidence, Rule, Verdict

TRIGGER_COMPONENT_REF = "U1"
TRIGGER_PIN_NAMES: tuple[str, ...] = ("TXD0", "RXD0", "IO17", "IO18")
_TRIGGER_PIN_NAME_SET = frozenset(TRIGGER_PIN_NAMES)

RULE = Rule(
    id=CHK.PIN_FUNC,
    name="引脚复用功能",
    version="0.1.0",
    scope=(
        "位号 U1 且引脚名属于 TXD0 / RXD0 / IO17 / IO18 的引脚"
        "（去首尾空格、忽略大小写）；其他位号与其他引脚不触发"
    ),
    inputs=(
        "components[].ref",
        "components[].pins[].number",
        "components[].pins[].name",
        "components[].pins[].functions",
        "components[].pins[].net",
        "nets[].endpoints",
        "frozen_inputs.frozen",
    ),
    preconditions=(
        "位号为 U1",
        "引脚名命中四个 UART 相关引脚触发集合",
        "已冻结的 U1 完整型号、手册版本与引脚复用表",
        "复用功能判定分支已实现",
    ),
    predicate=(
        "命中触发集合且手册复用资料未冻结 → 资料不足；"
        "手册标记为已冻结但 v0.1 未实现复用判定分支 → 资料不足；范围外不触发"
    ),
    evidence_requirements=(
        "位号、引脚号、引脚名与已声明功能",
        "引脚所在网络与端点",
        "缺失资料清单",
        "命中决策表行号",
    ),
    conclusions=frozenset({CLASS.INSUFFICIENT}),
    enabled=True,
    references=(
        Provenance(
            kind="doc",
            source="docs/审查缺陷类型目录.md",
            reference="CHK-PIN-FUNC",
            frozen=True,
        ),
    ),
    counterexamples=(
        "引脚名不在触发集合的 U1 引脚不触发",
        "其他位号即使引脚同名也不触发",
        "手册未冻结时不得猜测复用功能，也不得升级为明确冲突",
    ),
)


def check(project: Project) -> tuple[Verdict, ...]:
    component = project.component(TRIGGER_COMPONENT_REF)
    if component is None:
        return ()
    verdicts = [
        _verdict(project, component, pin)
        for pin in component.pins
        if _trigger_key(pin.name) in _TRIGGER_PIN_NAME_SET
    ]
    return tuple(verdicts)


def _trigger_key(name: str) -> str:
    return name.strip().upper()


def _verdict(project: Project, component: Component, pin: Pin) -> Verdict:
    net = project.net(pin.net) if pin.net is not None else None
    missing = [
        "U1 完整型号与手册版本",
        "U1 手册引脚复用表（已冻结）",
        "复用功能判定分支（v0.1 未实现）",
    ]
    if net is None:
        missing.append("该引脚连接的网络与对端器件")
    elif not net.peers_of(NetEndpoint(component.ref, pin.number)):
        missing.append("对端器件与引脚定义")

    if project.frozen_inputs.frozen:
        decision = "P4 手册已冻结但 v0.1 未实现复用判定分支"
        summary = (
            f"器件 {component.ref} 的引脚 {pin.number}（{pin.name}）命中 v0.1 触发集合；"
            "手册复用资料标记为已冻结，但 v0.1 未实现复用功能判定分支，"
            "无法核对复用配置与外围连接是否匹配。"
        )
    else:
        decision = "P3 命中触发集合但手册复用资料未冻结"
        summary = (
            f"器件 {component.ref} 的引脚 {pin.number}（{pin.name}）命中 v0.1 触发集合；"
            "判定复用功能与外围连接是否匹配需要已冻结的 U1 完整型号、手册版本与引脚复用表，"
            "当前未冻结，只能输出资料不足。"
        )

    evidence = [
        Evidence(
            kind="pin",
            subject=f"{component.ref}.pins[{pin.number}]",
            value=f"{pin.name} / {', '.join(pin.functions) or '（未声明功能）'}",
            source=component.provenance.describe(),
        )
    ]
    if net is not None:
        evidence.append(_net_evidence(net))

    return Verdict(
        finding_id="",
        rule_id=CHK.PIN_FUNC,
        conclusion=CLASS.INSUFFICIENT,
        subject=f"{component.ref}.{pin.number}",
        summary=summary,
        decision=decision,
        evidence=tuple(evidence),
        missing=tuple(missing),
        provenance=component.provenance,
    )


def _net_evidence(net: Net) -> Evidence:
    return Evidence(
        kind="net",
        subject=f"nets[{net.name}]",
        value=", ".join(endpoint.label() for endpoint in net.endpoints) or "（无端点）",
        source=net.provenance.describe(),
    )
