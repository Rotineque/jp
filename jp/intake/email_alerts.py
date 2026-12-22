"""Parse job-alert emails into job dicts for db.add_job.

LinkedIn alert digests (jobalerts-noreply@linkedin.com) have a stable plain-text part:

    Your job alert for <query> in <place>
    <title>
    <company>
    <location>
    [badge lines: "Fast growing", "Top applicant", "This company is actively hiring" …]
    View job: https://www.linkedin.com/comm/jobs/view/<id>/?<tracking…>
    ---------------------------------------------------------

A digest of several alerts instead opens with "Hi <name>," and a sentence naming the first job, and later
repeats the cards of the other alerts under "<strong>query</strong> jobs in EMEA" headings.

They carry no job description: posting_text is the alert card only, and the person pastes the full text
(`jp add --paste --url <linkedin url>`) for the ones worth scoring properly. Tracking query strings
(they include one-click login tokens) are dropped; only the canonical job URL is stored.

Other boards (NoFluffJobs, JustJoin.it, Indeed): no sample emails existed on 2026-11-02, so they
go through `generic_links`, which keeps links to job pages with their anchor text. Tighten it when
real samples arrive.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

LINKEDIN_SENDERS = ("jobalerts-noreply@linkedin.com", "jobs-noreply@linkedin.com")
BADGES = re.compile(
    r"^(fast growing|top applicant|actively recruiting|this company is actively hiring|"
    r"apply with resume.*|easy apply|promoted|be an early applicant|\d+ (school )?alumni.*|"
    r"\d+ connections?.*|in your network)$", re.I)


def linkedin_job_url(url: str) -> str | None:
    m = re.search(r"linkedin\.com/(?:comm/)?jobs/view/(?:[^/?]*?-)?(\d{6,})", url)
    return f"https://www.linkedin.com/jobs/view/{m.group(1)}/" if m else None


# Lines that can sit above a card in the same paragraph: greeting, reason, alert headings, section links.
NOT_CARD = re.compile(
    r"^(hi|hello) .{1,60},$|^your job alert for\b|this is based on your alert for|^new jobs from your other alerts|"
    r"^(see all jobs|edit alert|manage your job alerts)\b|^<strong\b|</strong>|https?://", re.I)


def _card(before_link: str) -> list[str]:
    """The card's own lines (role, company, location, sometimes pay). It is the last paragraph above
    "View job:" once badges are gone; a digest puts greetings and further alert headings above it."""
    for para in reversed(re.split(r"\n\s*\n", before_link)):
        lines = [l.strip() for l in para.splitlines() if l.strip()]
        lines = [l for l in lines if not BADGES.match(l) and not NOT_CARD.search(l)]
        if len(lines) >= 2:
            return lines
    return []


def parse_linkedin_alert(text: str) -> list[dict]:
    head = re.search(r"Your job alert for (.+)|based on your alert for [“\"](.+?)[”\"]", text)
    alert = (head.group(1) or head.group(2)).strip() if head else None
    jobs = []
    for block in re.split(r"\n-{10,}\n", text):
        m = re.search(r"View job:\s*(\S+)", block)
        if not m:
            continue
        url = linkedin_job_url(m.group(1))
        if not url:
            continue
        card = _card(block[: m.start()])
        if len(card) < 2:
            continue
        role, company = card[0], card[1]
        location = card[2] if len(card) > 2 else None
        job_id = url.rstrip("/").rsplit("/", 1)[1]
        jobs.append({
            "source": "gmail:linkedin",
            "source_ref": f"linkedin:{job_id}",
            "company": company,
            "role": role,
            "location": location,
            "url": url,
            "ats": "linkedin",
            "full_text": 0,
            "posting_text": "\n".join(
                [f"{role}", f"{company}", location or "", f"(LinkedIn alert: {alert})" if alert else "",
                 "Full description not in the alert email — paste it with `jp add --paste --url ...`."]
            ).strip(),
        })
    return jobs


JOB_PATH = re.compile(r"/(job|jobs|offer|oferta|praca|viewjob|position|careers?)\b", re.I)


def generic_links(html: str, source: str) -> list[dict]:
    """Fallback for boards without a dedicated parser: one job per link that looks like a posting."""
    soup = BeautifulSoup(html, "lxml")
    seen, jobs = set(), []
    for a in soup.find_all("a", href=True):
        href, label = a["href"], " ".join(a.get_text(" ").split())
        parts = urlsplit(href)
        # Indeed keeps the job id in the query (viewjob?jk=…, rc/clk?jk=…), not in the path
        jk = parse_qs(parts.query).get("jk") if "indeed." in (parts.hostname or "") else None
        if not label or len(label) < 6 or not (jk or JOB_PATH.search(parts.path)):
            continue
        clean = f"https://{parts.hostname}/viewjob?jk={jk[0]}" if jk else href.split("?")[0]
        if clean in seen:
            continue
        seen.add(clean)
        jobs.append({"source": source, "source_ref": clean, "role": label, "url": clean,
                     "posting_text": label, "full_text": 0})
    return jobs


def parse(sender: str, subject: str, text: str | None, html: str | None) -> list[dict]:
    sender = sender.lower()
    if any(s in sender for s in LINKEDIN_SENDERS) and text and "View job:" in text:
        return parse_linkedin_alert(text)
    for board in ("nofluffjobs", "justjoin", "indeed", "pracuj"):
        if board in sender and html:
            return generic_links(html, f"gmail:{board}")
    return []
