"""CHK-UART-DIR：UART 方向与交叉（K1 仅实现缺失资料分支）。

决策表：

| 行 | 情形 | 结论 |
|---|---|---|
| U1 | 引脚声明 UART 收发功能但未连接网络 | 资料不足 |
| U2 | 引脚声明的网络不在快照中 | 资料不足 |
| U3 | 网络没有对端端点 | 资料不足 |
| U4 | 对端引脚没有功能定义 | 资料不足 |
| U5 | 对端引脚有功能但没有声明 UART 收发方向 | 资料不足 |
| U6 | 对端已声明收发方向 | 不产生结论（K1 不做方向判定） |

方向判定（直连 / 交叉）需要已冻结的对端定义与手册复用表，属于 K2 范围。
K1 只负责“资料不足”，任何情况下都不输出明确冲突或可疑连接。
"""

from ..contracts.enums import CHK, CLASS
from ..contracts.models import NetEndpoint, Project
from ..contracts.provenance import Provenance
from ..contracts.rule import Evidence, Rule, Verdict

RULE = Rule(
    id=CHK.UART_DIR,
    name="UART 方向与交叉",
    version="0.1.0",
    scope="声明 uart_tx / uart_rx 功能的引脚及其所在网络",
    inputs=(
        "components[].pins[].functions",
        "components[].pins[].net",
        "nets[].endpoints",
    ),
    preconditions=(
        "引脚声明 UART 收发功能",
        "对端器件存在且对端引脚声明了功能",
        "对端引脚声明 UART 收发方向",
        "手册 UART 复用表已冻结",
    ),
    predicate=(
        "任一变现所需资料缺失 → 资料不足；资料齐全 → K1 不判定方向，不产生结论"
    ),
    evidence_requirements=(
        "本端引脚号、功能与网络名",
        "网络端点列表",
        "对端引脚功能定义或缺失说明",
        "命中决策表行号",
    ),
    conclusions=frozenset({CLASS.INSUFFICIENT}),
    enabled=True,
    references=(
        Provenance(
            kind="doc",
            source="docs/审查缺陷类型目录.md",
            reference="CHK-UART-DIR",
            frozen=True,
        ),
    ),
    counterexamples=(
        "对端已声明 uart_tx / uart_rx 时不产生结论，K1 不据此判定交叉",
        "网络没有对端时只输出资料不足，不得升级为明确冲突",
    ),
)


def check(project: Project) -> tuple[Verdict, ...]:
    verdicts: list[Verdict] = []
    for component, pin in project.iter_pins():
        if not pin.is_uart:
            continue
        subject = f"{component.ref}.{pin.number}"
        pin_evidence = Evidence(
            kind="pin",
            subject=f"{component.ref}.pins[{pin.number}]",
            value=f"{pin.name} / {', '.join(pin.functions) or '（未声明功能）'}",
            source=component.provenance.describe(),
        )

        if pin.net is None:
            verdicts.append(
                _verdict(
                    subject=subject,
                    decision="U1 UART 引脚未连接网络",
                    summary=(
                        f"器件 {component.ref} 的 UART 引脚 {pin.number} 未连接到任何网络，"
                        "缺少对端资料。"
                    ),
                    evidence=(pin_evidence,),
                    missing=("该 UART 引脚连接的网络", "对端引脚定义"),
                )
            )
            continue

        net = project.net(pin.net)
        if net is None:
            verdicts.append(
                _verdict(
                    subject=subject,
                    decision="U2 网络不在快照中",
                    summary=(
                        f"器件 {component.ref} 的 UART 引脚 {pin.number} 引用了网络 {pin.net}，"
                        "但快照中没有该网络。"
                    ),
                    evidence=(pin_evidence,),
                    missing=(f"网络 {pin.net} 的连接信息",),
                )
            )
            continue

        net_evidence = Evidence(
            kind="net",
            subject=f"nets[{net.name}]",
            value=", ".join(endpoint.label() for endpoint in net.endpoints) or "（无端点）",
            source=net.provenance.describe(),
        )
        peers = net.peers_of(NetEndpoint(component.ref, pin.number))
        if not peers:
            verdicts.append(
                _verdict(
                    subject=subject,
                    decision="U3 网络无对端端点",
                    summary=(
                        f"网络 {net.name} 只有器件 {component.ref} 的引脚 {pin.number} 一个端点，"
                        "无法确定对端收发方向。"
                    ),
                    evidence=(pin_evidence, net_evidence),
                    missing=("对端器件与引脚定义",),
                )
            )
            continue

        missing: list[str] = []
        peer_evidence: list[Evidence] = []
        for endpoint in peers:
            peer_pin = project.pin(endpoint.component, endpoint.pin)
            if peer_pin is None or not peer_pin.functions:
                missing.append(f"对端 {endpoint.label()} 的引脚功能定义")
                peer_evidence.append(
                    Evidence(
                        kind="pin",
                        subject=f"{endpoint.component}.pins[{endpoint.pin}]",
                        value="（未声明功能）",
                        source="snapshot:components",
                    )
                )
                continue
            peer_evidence.append(
                Evidence(
                    kind="pin",
                    subject=f"{endpoint.component}.pins[{endpoint.pin}]",
                    value=f"{peer_pin.name} / {', '.join(peer_pin.functions)}",
                    source="snapshot:components",
                )
            )
            if peer_pin.declared_uart_direction is None:
                missing.append(f"对端 {endpoint.label()} 的 UART 收发方向定义")

        if missing:
            missing.append("手册 UART 复用表（已冻结）")
            verdicts.append(
                _verdict(
                    subject=subject,
                    decision="U4/U5 对端方向资料缺失",
                    summary=(
                        f"器件 {component.ref} 的 UART 引脚 {pin.number} 经由网络 {net.name} "
                        "连接到对端，但对端收发方向资料不完整，无法判定连接是否正确。"
                    ),
                    evidence=(pin_evidence, net_evidence, *peer_evidence),
                    missing=tuple(missing),
                )
            )
            continue

    return tuple(verdicts)


def _verdict(
    *,
    subject: str,
    decision: str,
    summary: str,
    evidence: tuple[Evidence, ...],
    missing: tuple[str, ...],
) -> Verdict:
    return Verdict(
        finding_id="",
        rule_id=CHK.UART_DIR,
        conclusion=CLASS.INSUFFICIENT,
        subject=subject,
        summary=summary,
        decision=decision,
        evidence=evidence,
        missing=missing,
        provenance=Provenance(kind="fixture", source="snapshot", reference=subject),
    )
