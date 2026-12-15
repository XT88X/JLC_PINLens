"""mock provider：离线、确定性，用于测试与本地演示。

输出明确标注 ``mock``，不得冒充任何真实厂商调用。
"""

from typing import Any, Mapping

from ...contracts.enums import CLASS

_LABELS = {
    CLASS.CONFLICT.value: "明确冲突",
    CLASS.SUSPECT.value: "可疑连接",
    CLASS.INSUFFICIENT.value: "资料不足",
}


class MockProvider:
    name = "mock"
    model = "mock-1"
    endpoint = "mock://local"

    def complete(self, payload: Mapping[str, Any], timeout: float | None = None) -> Mapping[str, Any]:
        items = list(payload.get("verdicts", []))
        counts = {conclusion.value: 0 for conclusion in CLASS}
        for item in items:
            value = item.get("class")
            if value in counts:
                counts[value] += 1
        text = (
            f"【mock】本次审查共 {len(items)} 条规则结论："
            f"明确冲突 {counts[CLASS.CONFLICT.value]} 条、"
            f"可疑连接 {counts[CLASS.SUSPECT.value]} 条、"
            f"资料不足 {counts[CLASS.INSUFFICIENT.value]} 条。"
            "本段由离线 mock provider 生成，仅用于验证网关契约，不代表真实厂商输出。"
        )
        return {
            "text": text,
            "cited_verdict_ids": [item["verdict_id"] for item in items],
        }
