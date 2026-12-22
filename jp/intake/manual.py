"""`jp add`: one posting the person opened — pasted text or a saved HTML/PDF/TXT/EML file.

A saved LinkedIn alert email (.eml) is treated as an alert and may yield several jobs.
"""

from __future__ import annotations

import email
import re
from email import policy
from pathlib import Path

from jp.intake import email_alerts, html_to_text


def read_file(path: Path) -> tuple[str, dict]:
    """Return (text, hints). Hints may carry title/url found in the file."""
    suffix = path.suffix.lower()
    hints: dict = {}
    if suffix in (".html", ".htm", ".mhtml"):
        raw = path.read_text(encoding="utf-8", errors="replace")
        if suffix == ".mhtml":  # "Save as single file": a MIME message with the page inside, encoded
            msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
            part = next((p for p in msg.walk() if p.get_content_type() == "text/html"), None)
            raw = part.get_content() if part else raw
            hints["url"] = msg.get("Snapshot-Content-Location") or None
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(raw, "lxml")
        if soup.title and soup.title.string:
            hints["title"] = soup.title.string.strip()
        canon = soup.find("link", rel="canonical") or soup.find("meta", property="og:url")
        if canon:
            hints["url"] = canon.get("href") or canon.get("content")
        for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
            tag.decompose()
        return html_to_text(str(soup)), hints
    if suffix == ".pdf":
        from jp import pdfs

        return pdfs.text(path), hints
    if suffix == ".eml":
        msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
        hints["sender"] = str(msg.get("from", ""))
        hints["subject"] = str(msg.get("subject", ""))
        text_part = msg.get_body(preferencelist=("plain",))
        html_part = msg.get_body(preferencelist=("html",))
        hints["html"] = html_part.get_content() if html_part else None
        text = text_part.get_content() if text_part else html_to_text(hints["html"] or "")
        return text.replace("\r\n", "\n").strip(), hints  # CRLF made the alert parser see one card per email
    return path.read_text(encoding="utf-8", errors="replace").strip(), hints


def guess_role_company(text: str, hints: dict) -> tuple[str | None, str | None]:
    """Cheap first guess; the CLI asks the person to confirm. Handles 'Role at Company' / 'Role - Company' titles."""
    title = hints.get("title") or hints.get("subject") or ""
    m = re.match(r"(.+?)\s+(?:at|@|-|–|\|)\s+(.+?)(?:\s+[-|–].*)?$", title)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    first = next((l.strip() for l in text.splitlines() if l.strip()), None)
    return (first[:120] if first else None), None


def alert_jobs(text: str, hints: dict) -> list[dict]:
    """If the file is a saved alert email, parse it like Gmail intake would."""
    if "sender" not in hints:
        return []
    return email_alerts.parse(hints["sender"], hints.get("subject", ""), text, hints.get("html"))
