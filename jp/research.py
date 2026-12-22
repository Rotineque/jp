"""One-page company brief with cited links (handover §5.2).

Inputs gathered by jp itself (polite fetching through jp.http):
  - the company's own public pages (home, about, newsroom/press, investors) when its website is known
    (`website:` in target_companies.yaml, or the domain of a non-ATS apply link);
  - its other open roles from its public ATS feed, which hint at the programme behind the hire.
Recent news (last 12 months) comes from the model's web search; every bullet must cite a URL.

A brief is reused for the same company for 14 days (out/companies/<slug>.md).
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from jp import OUT, db, http, llm, persona
from jp.intake import ats as ats_mod
from jp.intake import html_to_text
from jp.paths import job_dir, slug

COMPANIES = OUT / "companies"
REUSE_DAYS = 14
SITE_PATHS = ["", "/about", "/about-us", "/company", "/newsroom", "/news", "/press", "/investors"]
ATS_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com", "myworkdayjobs.com",
             "teamtailor.com", "personio", "linkedin.com", "workable.com", "recruitee.com", "himalayas.app",
             "realworkfromanywhere.com")


class Cited(BaseModel):
    text: str
    sources: list[str] = Field(description="URLs that support this bullet; at least one")


class Brief(BaseModel):
    summary: str = Field(description="one sentence: what the company is")
    what_they_are_doing: list[Cited] = Field(description="exactly 5 bullets: strategy, acquisitions, migrations, incidents, new regions, leadership changes — last 12 months first")
    why_hiring_this_role: list[Cited] = Field(description="exactly 3 bullets; inferences must say they are inferences")
    talking_points: list[str] = Field(description="exactly 3: link the candidate's real experience (from the claims given) to what they are doing")
    questions_to_ask: list[str] = Field(description="exactly 2 sharp questions for the interviewer")


def website_for(job: dict, targets: dict) -> str | None:
    for c in targets.get("companies", []):
        if c["name"].lower() == (job["company"] or "").lower() and c.get("website"):
            return c["website"].rstrip("/")
    for u in (job.get("apply_url"), job.get("url")):
        if u and not any(h in urlsplit(u).netloc for h in ATS_HOSTS):
            p = urlsplit(u)
            return f"{p.scheme}://{p.netloc}"
    return None


def site_pages(website: str, budget_chars: int = 12000) -> list[tuple[str, str]]:
    out, used = [], 0
    for path in SITE_PATHS:
        url = website + path
        try:
            r = http.fetch(url, accept="text/html")
        except Exception:
            continue
        text = html_to_text(r.text)[:4000]
        out.append((str(r.url), text))
        used += len(text)
        if used > budget_chars:
            break
    return out


def other_roles(job: dict, targets: dict) -> list[str]:
    for c in targets.get("companies", []):
        if c["name"].lower() == (job["company"] or "").lower():
            try:
                kwargs = {"region": c["region"]} if c.get("region") else {}
                return [f"{p.role} — {p.location or ''}" for p in ats_mod.FETCHERS[c["ats"]](c["token"], **kwargs)]
            except Exception:
                return []
    return []


def render(job: dict, b: Brief, roles: list[str]) -> str:
    def cites(c: Cited) -> str:
        return " " + " ".join(f"[{i + 1}]({u})" for i, u in enumerate(c.sources)) if c.sources else ""

    lines = [f"# {job['company']} — company brief", "", f"_{b.summary}_", "",
             f"Prepared {date.today().isoformat()}" + (f" for: {job['role']} (job #{job['job_id']})" if job.get("job_id") else ""), "",
             "## What they are doing", *[f"- {c.text}{cites(c)}" for c in b.what_they_are_doing], "",
             "## Why they are hiring this role", *[f"- {c.text}{cites(c)}" for c in b.why_hiring_this_role], "",
             "## Talking points", *[f"- {t}" for t in b.talking_points], "",
             "## Questions to ask", *[f"- {q}" for q in b.questions_to_ask], ""]
    if roles:
        lines += [f"<details><summary>Other open roles ({len(roles)})</summary>", "",
                  *[f"- {r}" for r in roles[:60]], "", "</details>", ""]
    return "\n".join(lines)


def brief(con: sqlite3.Connection, job_id: int, *, refresh: bool = False, resume: str | None = None) -> Path:
    job = dict(db.get_job(con, job_id))
    target = job_dir(con, db.get_job(con, job_id)) / "company_brief.md"
    md = company_brief(job, refresh=refresh, resume=resume)
    target.write_text(md, encoding="utf-8")
    return target


def company_brief(job: dict, *, refresh: bool = False, resume: str | None = None, website: str | None = None) -> str:
    """Brief for `job` (a jobs row as a dict; company-only research passes a minimal dict)."""
    COMPANIES.mkdir(parents=True, exist_ok=True)
    cached = COMPANIES / f"{slug(job['company'])}.md"
    fresh = cached.exists() and datetime.fromtimestamp(cached.stat().st_mtime) > datetime.now() - timedelta(days=REUSE_DAYS)
    if not job["company"]:
        fresh = False  # every nameless job would share one file
    if fresh and not refresh:
        return cached.read_text(encoding="utf-8")

    targets = ats_mod.load_targets()
    site = website or website_for(job, targets)
    pages = site_pages(site) if site else []
    roles = other_roles(job, targets)
    if resume is None:
        from jp.score import resume_context
        resume = resume_context()

    nl = "\n"
    parts = [
        f"<company name='{job['company']}' website='{site or 'unknown'}'/>",
        f"<role title='{job.get('role') or 'not specified'}' location='{job.get('location') or ''}'>{nl}"
        f"{(job.get('posting_text') or '')[:12000]}{nl}</role>",
        *[f"<page url='{u}'>{nl}{t}{nl}</page>" for u, t in pages],
        f"<other_open_roles>{nl}{nl.join(roles[:150])}{nl}</other_open_roles>" if roles else "",
        f"<candidate_claims>{nl}{resume}{nl}</candidate_claims>",
        "Search the web for this company's news from the last 12 months, then write the brief.",
    ]
    prompt = (nl + nl).join(x for x in parts if x)
    b = llm.structured(persona.prompt("research", today=date.today().isoformat()), prompt, Brief, web=True,
                       model=llm.FAST_MODEL)
    md = render(job, b, roles)
    if job["company"]:
        cached.write_text(md, encoding="utf-8")
    return md
