"""Himalayas remote-jobs search API (https://himalayas.app/api) — free, no key, JSON.

Terms (himalayas.app/terms, clauses 30A and 113) allow the public API and a "Personal Agent" acting
for one person. Conditions jp follows: applying goes through the `applicationLink` Himalayas supplies
(stored as apply_url; never swapped for the employer's own link), Himalayas is named as the source,
nothing is republished, expired jobs are skipped.

`country` filters to jobs open to candidates in that country (worldwide roles included). Each query
fetches up to `max_pages` pages of 20 through jp.http (≤1 request / 3 s).
"""

from __future__ import annotations

import sqlite3
import time
from datetime import date
from urllib.parse import urlencode

from jp import db, http
from jp.intake import html_to_text
from jp.intake.ats import title_ok

SEARCH = "https://himalayas.app/jobs/api/search"


def search(query: str, country: str, page: int = 1) -> list[dict]:
    params = {"q": query, "country": country, "sort": "recent", "page": page}
    return http.get_json(f"{SEARCH}?{urlencode(params)}").get("jobs", [])


def _day(ts) -> str | None:
    try:
        return date.fromtimestamp(float(ts)).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def to_job(j: dict, home: str = "Poland") -> dict:
    countries = j.get("locationRestrictions") or []
    where = (", ".join(countries) if len(countries) <= 4
             else f"{len(countries)} countries incl. {home}" if home in countries
             else f"{len(countries)} countries") if countries else "Worldwide"
    pay = ""
    if j.get("minSalary") or j.get("maxSalary"):
        pay = (f"Salary: {j.get('minSalary') or '?'}–{j.get('maxSalary') or '?'} "
               f"{j.get('currency') or ''} per {j.get('salaryPeriod') or 'year'}")
    text = "\n\n".join(x for x in [
        f"Source: Himalayas (himalayas.app) · {j.get('employmentType') or ''} · "
        f"seniority {', '.join(j.get('seniority') or []) or 'n/a'} · remote, open to: {where}",
        pay,
        html_to_text(j.get("description") or j.get("excerpt") or ""),
    ] if x)
    return {
        "source": "himalayas", "source_ref": f"himalayas:{j['guid']}",
        "company": j.get("companyName"), "role": j.get("title"), "location": f"{where} (remote)",
        "url": j["guid"], "apply_url": j.get("applicationLink") or j["guid"], "ats": "himalayas",
        "posting_text": text, "full_text": 1, "posted_at": _day(j.get("pubDate")),
    }


def pull(con: sqlite3.Connection, cfg: dict, flt: dict, *, now: float | None = None) -> tuple[int, int, int]:
    """Returns (seen, kept by title filter, new in db)."""
    now = now or time.time()
    seen_guids: set[str] = set()
    kept = new = 0
    errors: list[Exception] = []
    for q in cfg.get("queries", []):
        for page in range(1, cfg.get("max_pages", 2) + 1):
            try:
                jobs = search(q, cfg.get("country", "PL"), page)
            except Exception as e:  # one failed search must not lose the others
                errors.append(e)
                break
            for j in jobs:
                if j["guid"] in seen_guids:
                    continue
                seen_guids.add(j["guid"])
                if j.get("expiryDate") and float(j["expiryDate"]) < now:
                    continue
                if not title_ok(j.get("title") or "", flt):
                    continue
                kept += 1
                new += db.add_job(con, **to_job(j, cfg.get("country_name", "Poland")), last_seen_at=db.now())[1]
            if len(jobs) < 20:
                break
    if errors and not seen_guids:
        raise errors[0]
    return len(seen_guids), kept, new
