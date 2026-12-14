"""报告生成：固定模板，不调用模型。"""

from ..contracts.report import Report
from .markdown import SECTION_TITLES, render_markdown

__all__ = ["SECTION_TITLES", "Report", "render_markdown"]
