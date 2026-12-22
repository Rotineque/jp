"""Job intake: alert emails, public ATS feeds, and postings added by hand."""

from __future__ import annotations

import re

from markdownify import markdownify


def html_to_text(html: str) -> str:
    """Readable Markdown. (markdownify, not html2text: that one is GPL and jp also ships as an app.)"""
    html = re.sub(r"<(script|style)\b.*?</\1\s*>", " ", html or "", flags=re.S | re.I)  # "strip" below drops the tag, not its text
    text = markdownify(html, heading_style="ATX", bullets="*", strip=["img", "script", "style"], escape_asterisks=False,
                       escape_underscores=False).replace("\xa0", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
