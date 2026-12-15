"""模型网关：mock 正常、C1 / C2 拦截、degraded 与响应契约。

全部用例只使用 mock 或注入 provider，不发起真实网络请求。
"""

import pytest

from pinlens.model import outbound_filter
from pinlens.model.gateway import run_gateway, select_provider
from pinlens.model.payload_builder import ExplainVerdict, build_payload

VERDICTS = (
    ExplainVerdict(
        verdict_id="F-0001",
        rule_id="CHK-MPN",
        class_value="SUSPECT",
        decision="D5 属性间型号不一致且无冻结清单",
        evidence_kinds=("attribute",),
        missing=("已冻结的贴装清单或手册出处",),
    ),
    ExplainVerdict(
        verdict_id="F-0002",
        rule_id="CHK-UART-DIR",
        class_value="INSUFFICIENT",
        decision="U3 网络无对端端点",
        evidence_kinds=("pin", "net"),
        missing=("对端器件与引脚定义",),
    ),
)


class CountingProvider:
    name = "counting"
    model = "counting-1"
    endpoint = "mock://counting"

    def __init__(self, response=None):
        self.calls = 0
        self._response = response

    def complete(self, payload, timeout=None):
        self.calls += 1
        if self._response is not None:
            return self._response
        return {
            "text": "计数 provider 的措辞。",
            "cited_verdict_ids": [item["verdict_id"] for item in payload["verdicts"]],
        }


def test_mock_provider_returns_ok_without_network():
    outcome = run_gateway(VERDICTS, env={"PINLENS_MODEL_PROVIDER": "mock"})

    assert outcome.status == "ok"
    assert outcome.source == "model"
    assert outcome.provider == "mock"
    assert outcome.text.startswith("【mock】")
    assert outcome.cited_verdict_ids == ("F-0001", "F-0002")
    assert outcome.gates["C1_payload_whitelist"] == "pass"
    assert outcome.gates["C2_outbound_filter"] == "pass"
    assert outcome.gates["C3_audit_record"] == "not_run"
    assert any("不代表真实厂商" in note for note in outcome.notes)


def test_mock_selection_does_not_require_api_key():
    selection = select_provider({"PINLENS_MODEL_PROVIDER": "mock"})
    assert selection.provider is not None
    assert selection.name == "mock"


def test_c1_blocks_extra_payload_field_before_provider_call():
    provider = CountingProvider()
    payload = build_payload(VERDICTS)
    payload["verdicts"][0]["mpn"] = "SYNTH-8P-A"

    outcome = run_gateway(VERDICTS, provider_override=provider, payload_override=payload)

    assert provider.calls == 0
    assert outcome.status == "blocked"
    assert outcome.gates["C1_payload_whitelist"] == "fail"
    assert outcome.gates["C2_outbound_filter"] == "not_run"
    assert any("C1 拦截" in note for note in outcome.notes)


def test_c1_blocks_refdes_pin_in_structured_field():
    provider = CountingProvider()
    payload = build_payload(VERDICTS)
    payload["verdicts"][1]["decision_code"] = "J1.1"

    outcome = run_gateway(VERDICTS, provider_override=provider, payload_override=payload)

    assert provider.calls == 0
    assert outcome.status == "blocked"
    assert outcome.gates["C1_payload_whitelist"] == "fail"
    assert outcome.gates["C2_outbound_filter"] == "not_run"
    assert any("位号+引脚" in note for note in outcome.notes)


def test_c1_blocks_raw_net_name_in_structured_field():
    provider = CountingProvider()
    payload = build_payload(VERDICTS)
    payload["verdicts"][1]["rule_id"] = "N_LINK_A"

    outcome = run_gateway(VERDICTS, provider_override=provider, payload_override=payload)

    assert provider.calls == 0
    assert outcome.status == "blocked"
    assert outcome.gates["C1_payload_whitelist"] == "fail"
    assert any("网络名原文" in note for note in outcome.notes)


def test_outbound_filter_blocks_refdes_pin_and_net_name():
    hits = outbound_filter.scan("对端 J1.1 与网络 N_LINK_A")

    names = {hit.name for hit in hits}
    assert {"refdes_pin", "net_name"} <= names
    assert all("J1.1" not in hit.description for hit in hits)


def test_outbound_filter_blocks_absolute_path_and_api_key():
    assert "posix_absolute_path" in {
        hit.name for hit in outbound_filter.scan("/" + "home/reviewer/private/board.eprj3")
    }
    assert "api_key_like" in {
        hit.name for hit in outbound_filter.scan("sk-" + "abcdefgh12345678")
    }


def test_degraded_when_provider_missing_api_key():
    outcome = run_gateway(
        VERDICTS,
        env={
            "PINLENS_MODEL_PROVIDER": "openai_compatible",
            "PINLENS_MODEL_BASE_URL": "https://api.example.invalid/v1",
            "PINLENS_MODEL_NAME": "demo-model",
        },
    )

    assert outcome.status == "degraded"
    assert outcome.source == "template"
    assert outcome.provider == "openai_compatible"
    assert outcome.endpoint == "https://api.example.invalid/v1"
    assert any("PINLENS_MODEL_API_KEY" in note for note in outcome.notes)
    assert "未调用模型" in outcome.text


def test_degraded_when_provider_unknown():
    outcome = run_gateway(VERDICTS, env={"PINLENS_MODEL_PROVIDER": "unknown-vendor"})

    assert outcome.status == "degraded"
    assert outcome.source == "template"
    assert outcome.gates["C1_payload_whitelist"] == "pass"
    assert outcome.gates["C2_outbound_filter"] == "pass"


def test_degraded_when_response_contains_extra_class():
    provider = CountingProvider(
        {"text": "试图改写等级。", "cited_verdict_ids": ["F-0001"], "class": "CONFLICT"}
    )
    outcome = run_gateway(VERDICTS, provider_override=provider)

    assert outcome.status == "degraded"
    assert outcome.source == "template"
    assert any("模型输出被拒" in note for note in outcome.notes)


def test_degraded_when_cited_ids_not_subset():
    provider = CountingProvider(
        {"text": "引用不存在的结论。", "cited_verdict_ids": ["F-9999"]}
    )
    outcome = run_gateway(VERDICTS, provider_override=provider)

    assert outcome.status == "degraded"
    assert any("子集" in note for note in outcome.notes)


def test_subset_citation_is_accepted():
    provider = CountingProvider({"text": "只引用第一条。", "cited_verdict_ids": ["F-0001"]})
    outcome = run_gateway(VERDICTS, provider_override=provider)

    assert outcome.status == "ok"
    assert outcome.cited_verdict_ids == ("F-0001",)


def test_response_text_with_absolute_path_is_discarded():
    provider = CountingProvider(
        {
            "text": "参考 " + "/" + "home/reviewer/board.eprj3",
            "cited_verdict_ids": ["F-0001"],
        }
    )
    outcome = run_gateway(VERDICTS, provider_override=provider)

    assert outcome.status == "degraded"
    assert outcome.source == "template"
    assert "reviewer" not in "".join(outcome.notes)


@pytest.mark.parametrize("leaked", ["对端 J1.1 缺少功能定义。", "网络 N_LINK_A 无对端。"])
def test_response_text_with_identifiers_is_discarded(leaked):
    provider = CountingProvider({"text": leaked, "cited_verdict_ids": ["F-0001"]})
    outcome = run_gateway(VERDICTS, provider_override=provider)

    assert outcome.status == "degraded"
    assert outcome.source == "template"
    assert leaked not in "".join(outcome.notes)


@pytest.mark.parametrize(
    "response",
    [
        {"text": "", "cited_verdict_ids": []},
        {"text": "缺少引用"},
        {"text": "重复引用", "cited_verdict_ids": ["F-0001", "F-0001"]},
        "not-a-mapping",
    ],
)
def test_malformed_responses_are_degraded(response):
    provider = CountingProvider(response)
    outcome = run_gateway(VERDICTS, provider_override=provider)

    assert outcome.status == "degraded"
    assert outcome.source == "template"
