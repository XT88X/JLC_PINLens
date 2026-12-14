"""报告模板测试：七节结构、证据表、资料不足清单、可重放。"""

from dataclasses import replace

from pinlens.contracts.enums import CLASS
from pinlens.report import SECTION_TITLES, render_markdown
from pinlens.review import review_snapshot


def _report(snapshot_path):
    return review_snapshot(snapshot_path).report


def test_report_has_seven_sections_in_order(snapshot_path):
    markdown = render_markdown(_report(snapshot_path))
    positions = []
    for index, title in enumerate(SECTION_TITLES, start=1):
        heading = f"## {index}. {title}"
        assert heading in markdown, f"缺少章节：{heading}"
        positions.append(markdown.index(heading))
    assert positions == sorted(positions)


def test_report_contains_evidence_tables_and_insufficient_list(snapshot_path):
    report = _report(snapshot_path)
    markdown = render_markdown(report)
    assert markdown.count("| 证据 |") == len(report.verdicts)
    assert "### 资料不足清单" in markdown
    assert "| 结论编号 | 对象 | 规则 | 缺失资料 | 影响 |" in markdown
    assert "F-0001" in markdown and "F-0002" in markdown
    assert "SYNTH-8P-A" in markdown and "SYNTH-8P-B" in markdown
    assert "| 明确冲突 | 0 |" in markdown
    assert "| 可疑连接 | 1 |" in markdown
    assert "| 资料不足 | 1 |" in markdown


def test_report_is_byte_identical_across_runs(snapshot_path):
    first = render_markdown(_report(snapshot_path))
    second = render_markdown(_report(snapshot_path))
    assert first == second


def test_empty_report_states_no_findings(snapshot_path):
    report = replace(_report(snapshot_path), verdicts=())
    markdown = render_markdown(report)
    assert "本次运行未产生结论。" in markdown
    assert "本次运行未发现明确冲突。" in markdown
    assert "本次运行未发现可疑连接。" in markdown
    assert "本次运行没有资料不足项。" in markdown
    assert "| 证据 |" not in markdown
    assert report.counts()[CLASS.CONFLICT] == 0


def test_report_does_not_claim_real_project_or_model(snapshot_path):
    markdown = render_markdown(_report(snapshot_path))
    assert "已接入真实工程" not in markdown
    assert "未调用任何模型" in markdown
    assert "未连接嘉立创 EDA 客户端" in markdown
    assert "L2 合成夹具" in markdown
