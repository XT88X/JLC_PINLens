"""CHK-MPN：器件型号一致性。

决策表（缺一不可，顺序即优先级）：

| 行 | 情形 | 结论 |
|---|---|---|
| D1 | ic 器件缺少 ``mpn`` 属性 | 资料不足 |
| D2 | 存在已冻结贴装清单，且 ``mpn`` 与清单不一致 | 明确冲突 |
| D3 | 存在贴装清单但不一致，且清单未冻结 | 可疑连接（降级） |
| D4 | 无贴装清单，且缺少 ``mpn_mounted`` 属性 | 资料不足 |
| D5 | 无贴装清单，``mpn`` 与 ``mpn_mounted`` 不一致 | 可疑连接 |
| D6 | 型号一致（无论有无清单） | 不产生结论 |

K1 合成快照没有已冻结清单，因此只覆盖 D1 / D4 / D5 / D6；D2 需要清单出处
``frozen=True`` 才能成立，由引擎再次校验，缺出处不会输出明确冲突。
"""

from ..contracts.enums import CHK, CLASS
from ..contracts.models import Component, FrozenInputs, Project
from ..contracts.provenance import Provenance
from ..contracts.rule import Evidence, Rule, Verdict

RULE = Rule(
    id=CHK.MPN,
    name="器件型号一致性",
    version="0.1.0",
    scope="kind=ic 的芯片器件；连接器与无源器件不检查",
    inputs=(
        "components[].attributes.mpn",
        "components[].attributes.mpn_mounted",
        "frozen_inputs.mpn_authority",
    ),
    preconditions=(
        "芯片器件声明 mpn 属性",
        "比对基准来自已冻结贴装清单，或来自同一器件的 mpn_mounted 属性",
        "输出明确冲突前，比对基准的 provenance 必须 frozen=True",
    ),
    predicate=(
        "型号缺失 → 资料不足；与冻结清单不一致 → 明确冲突；"
        "仅有属性间不一致且无冻结清单 → 可疑连接；一致 → 无结论"
    ),
    evidence_requirements=(
        "型号属性取值与属性路径",
        "比对基准取值与出处",
        "命中决策表行号",
    ),
    conclusions=frozenset({CLASS.CONFLICT, CLASS.SUSPECT, CLASS.INSUFFICIENT}),
    enabled=True,
    references=(
        Provenance(
            kind="doc",
            source="docs/审查缺陷类型目录.md",
            reference="CHK-MPN",
            frozen=True,
        ),
    ),
    counterexamples=(
        "mpn 与 mpn_mounted 一致时不产生任何结论",
        "缺少型号但有已冻结清单时只输出资料不足，不得猜测型号",
    ),
)

_FIXTURE_SOURCE = "snapshot:components"


def check(project: Project) -> tuple[Verdict, ...]:
    verdicts: list[Verdict] = []
    for component in project.components:
        if not component.is_ic:
            continue
        verdict = _check_component(component, project.frozen_inputs)
        if verdict is not None:
            verdicts.append(verdict)
    return tuple(verdicts)


def _check_component(component: Component, frozen_inputs: FrozenInputs) -> Verdict | None:
    mpn = component.attribute("mpn")
    mounted = component.attribute("mpn_mounted")
    authority = frozen_inputs.mpn_authority.get(component.ref)
    source = f"{_FIXTURE_SOURCE}[{component.ref}]"

    if mpn is None:
        return _verdict(
            component=component,
            conclusion=CLASS.INSUFFICIENT,
            decision="D1 缺少型号属性",
            summary=f"器件 {component.ref} 未声明型号属性，无法核对型号一致性。",
            evidence=(
                Evidence(
                    kind="attribute",
                    subject=f"{component.ref}.attributes.mpn",
                    value="（缺失）",
                    source=source,
                ),
            ),
            missing=("器件型号属性 mpn",),
        )

    if authority is not None:
        if mpn == authority:
            return None
        evidence = (
            Evidence(
                kind="attribute",
                subject=f"{component.ref}.attributes.mpn",
                value=mpn,
                source=source,
            ),
            Evidence(
                kind="frozen_input",
                subject=f"frozen_inputs.mpn_authority[{component.ref}]",
                value=authority,
                source=frozen_inputs.provenance.describe(),
                frozen=frozen_inputs.frozen,
            ),
        )
        if frozen_inputs.frozen:
            return _verdict(
                component=component,
                conclusion=CLASS.CONFLICT,
                decision="D2 与已冻结贴装清单不一致",
                summary=(
                    f"器件 {component.ref} 的型号属性与已冻结贴装清单不一致，"
                    "证据齐全，判定为明确冲突。"
                ),
                evidence=evidence,
                missing=(),
            )
        return _verdict(
            component=component,
            conclusion=CLASS.SUSPECT,
            decision="D3 与贴装清单不一致且清单未冻结",
            summary=(
                f"器件 {component.ref} 的型号属性与贴装清单不一致，"
                "但清单未冻结，无法确认哪一侧是权威值，判定为可疑连接。"
            ),
            evidence=evidence,
            missing=("已冻结的贴装清单出处",),
        )

    if mounted is None:
        return _verdict(
            component=component,
            conclusion=CLASS.INSUFFICIENT,
            decision="D4 缺少比对基准",
            summary=(
                f"器件 {component.ref} 只有型号属性，缺少贴装型号属性或已冻结清单，"
                "没有可比对的基准。"
            ),
            evidence=(
                Evidence(
                    kind="attribute",
                    subject=f"{component.ref}.attributes.mpn",
                    value=mpn,
                    source=source,
                ),
            ),
            missing=("器件贴装型号属性 mpn_mounted", "已冻结的贴装清单或手册出处"),
        )

    if mpn != mounted:
        return _verdict(
            component=component,
            conclusion=CLASS.SUSPECT,
            decision="D5 属性间型号不一致且无冻结清单",
            summary=(
                f"器件 {component.ref} 的型号属性与贴装型号属性不一致，"
                "且没有已冻结清单可裁定，判定为可疑连接。"
            ),
            evidence=(
                Evidence(
                    kind="attribute",
                    subject=f"{component.ref}.attributes.mpn",
                    value=mpn,
                    source=source,
                ),
                Evidence(
                    kind="attribute",
                    subject=f"{component.ref}.attributes.mpn_mounted",
                    value=mounted,
                    source=source,
                ),
            ),
            missing=("已冻结的贴装清单或手册出处",),
        )

    return None


def _verdict(
    *,
    component: Component,
    conclusion: CLASS,
    decision: str,
    summary: str,
    evidence: tuple[Evidence, ...],
    missing: tuple[str, ...],
) -> Verdict:
    return Verdict(
        finding_id="",
        rule_id=CHK.MPN,
        conclusion=conclusion,
        subject=component.ref,
        summary=summary,
        decision=decision,
        evidence=evidence,
        missing=missing,
        provenance=component.provenance,
        completeness=component.completeness,
    )
