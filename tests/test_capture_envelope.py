"""envelope：顶层 ok 与 value 业务结果必须分层校验。"""

import pytest

from pinlens.capture.envelope import (
    EnvelopeState,
    parse_envelope,
    require_list,
    require_mapping,
    require_value,
)
from pinlens.capture.errors import CaptureExit, CaptureError


def test_ok_true_with_list_value():
    envelope = parse_envelope('{"ok": true, "value": [1, 2]}')
    assert envelope.state is EnvelopeState.OK
    assert envelope.ok is True
    assert require_list(envelope) == [1, 2]


def test_top_level_ok_false_is_not_success():
    envelope = parse_envelope('{"ok": false, "value": null, "error": "not logged in"}')
    assert envelope.state is EnvelopeState.TOP_LEVEL_FAILURE
    with pytest.raises(CaptureError) as error:
        envelope.ensure_ok()
    assert error.value.code == "E-202"
    assert int(error.value.exit_code) == int(CaptureExit.CONTRACT_ERROR)
    assert "not logged in" in str(error.value)


def test_value_business_failure_is_rejected():
    envelope = parse_envelope('{"ok": true, "value": {"ok": false, "error": {"message": "denied"}}}')
    assert envelope.state is EnvelopeState.BUSINESS_FAILURE
    with pytest.raises(CaptureError) as error:
        envelope.ensure_ok()
    assert error.value.code == "E-203"
    assert "denied" in str(error.value)


def test_value_status_failed_is_business_failure():
    envelope = parse_envelope('{"ok": true, "value": {"status": "FAILED", "message": "bad param"}}')
    assert envelope.state is EnvelopeState.BUSINESS_FAILURE
    assert "bad param" in envelope.message


def test_empty_array_is_distinct_from_business_failure():
    envelope = parse_envelope('{"ok": true, "value": []}')
    assert envelope.state is EnvelopeState.EMPTY
    with pytest.raises(CaptureError) as error:
        require_list(envelope)
    assert error.value.code == "E-204"


def test_null_value_is_empty():
    envelope = parse_envelope('{"ok": true, "value": null}')
    assert envelope.state is EnvelopeState.EMPTY
    with pytest.raises(CaptureError) as error:
        require_value(envelope)
    assert error.value.code == "E-204"


def test_non_json_output_is_e201():
    with pytest.raises(CaptureError) as error:
        parse_envelope("lceda-pro: command finished\nSESSION ONLINE")
    assert error.value.code == "E-201"


def test_json_array_top_level_is_structure_error():
    with pytest.raises(CaptureError) as error:
        parse_envelope("[1, 2, 3]")
    assert error.value.code == "E-205"


def test_missing_ok_field_is_structure_error():
    with pytest.raises(CaptureError) as error:
        parse_envelope('{"value": []}')
    assert error.value.code == "E-205"


def test_non_boolean_ok_is_structure_error():
    with pytest.raises(CaptureError) as error:
        parse_envelope('{"ok": "true", "value": []}')
    assert error.value.code == "E-205"


def test_log_lines_around_json_are_tolerated():
    text = 'INFO start\n{"ok": true, "value": {"id": "s1"}}\nINFO end'
    envelope = parse_envelope(text)
    assert envelope.state is EnvelopeState.OK
    assert require_mapping(envelope) == {"id": "s1"}


def test_require_mapping_rejects_list_value():
    envelope = parse_envelope('{"ok": true, "value": [1]}')
    with pytest.raises(CaptureError) as error:
        require_mapping(envelope)
    assert error.value.code == "E-205"


def test_unknown_flag_response_is_top_level_failure():
    """真实事实：客户端没有 --version，返回 UNKNOWN_FLAG 信封。"""

    envelope = parse_envelope(
        '{"ok":false,"error":{"code":"UNKNOWN_FLAG","message":"Unknown global flag: --version"}}'
    )
    assert envelope.state is EnvelopeState.TOP_LEVEL_FAILURE
    with pytest.raises(CaptureError) as error:
        envelope.ensure_ok()
    assert error.value.code == "E-202"
    assert "Unknown global flag" in str(error.value)


def test_error_message_is_redacted():
    envelope = parse_envelope(
        '{"ok": false, "error": "failed at C:\\\\Users\\\\alice\\\\demo.eprj3 for alice@example.com"}'
    )
    assert "alice" not in envelope.message
    assert "<path>" in envelope.message
