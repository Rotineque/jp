"""Real Work From Anywhere (realworkfromanywhere.com) — public RSS feed of fully worldwide remote jobs.

One GET of https://www.realworkfromanywhere.com/rss.xml per run through jp.http (robots.txt allows it;
it disallows only /go/, the outbound apply redirects, which jp never touches). The job page on the site
is stored as both url and apply_url: the person opens it and clicks Apply there.

The feed is not well-formed XML (an unescaped "&" in <enclosure url=...>), so items are split with
regular expressions instead of an XML parser. Low-yield source (mostly startup support/design/engineering
roles); kept because it costs one request a day.
"""

from __future__ import annotations

import html
import re
import sqlite3
import time
from datetime import date
from email.utils import parsedate_to_datetime

from jp import db, http
from jp.intake import html_to_text
from jp.intake.ats import title_ok

FEED = "https://www.realworkfromanywhere.com/rss.xml"
_ITEM = re.compile(r"<item>(.*?)</item>", re.S)


def _field(item: str, tag: str) -> str:
    m = re.search(rf"<{tag}>(.*?)</{tag}>", item, re.S)
    if not m:
        return ""
    v = m.group(1).strip()
    if v.startswith("<![CDATA[") and v.endswith("]]>"):
        return v[9:-3].strip()
    return html.unescape(v)  # entity-escaped HTML or plain text


def parse(xml: str) -> list[dict]:
    out = []
    for item in _ITEM.findall(xml):
        link = _field(item, "link")
        title = _field(item, "title")
        company = _field(item, "author")
        if not link or not title:
            continue
        if company and title.endswith(f" at {company}"):
            title = title[: -len(f" at {company}")].strip()
        try:
            posted = parsedate_to_datetime(_field(item, "pubDate")).timestamp()
        except (TypeError, ValueError):
            posted = None
        out.append({"link": link, "guid": _field(item, "guid") or link, "title": title,
                    "company": company or None, "description": _field(item, "description"), "posted": posted})
    return out


def to_job(j: dict) -> dict:
    text = "\n\n".join(x for x in [
        "Source: Real Work From Anywhere (realworkfromanywhere.com) · remote, open worldwide",
        html_to_text(j["description"]),
    ] if x)
    return {
        "source": "rwfa", "source_ref": f"rwfa:{j['guid']}",
        "company": j["company"], "role": j["title"], "location": "Worldwide (remote)",
        "url": j["link"], "apply_url": j["link"], "ats": "rwfa",
        "posting_text": text, "full_text": 1,
        "posted_at": date.fromtimestamp(j["posted"]).isoformat() if j.get("posted") else None,
    }


def pull(con: sqlite3.Connection, cfg: dict, flt: dict, *, xml: str | None = None,
         now: float | None = None) -> tuple[int, int, int]:
    """Returns (seen, kept by title filter and age, new in db)."""
    now = now or time.time()
    if xml is None:
        xml = http.fetch(FEED, accept="application/rss+xml").text
    max_age = cfg.get("max_age_days", 30) * 86400
    jobs = parse(xml)
    kept = new = 0
    for j in jobs:
        if j["posted"] and now - j["posted"] > max_age:
            continue
        if not title_ok(j["title"], flt):
            continue
        kept += 1
        new += db.add_job(con, **to_job(j), last_seen_at=db.now())[1]
    return len(jobs), kept, new
