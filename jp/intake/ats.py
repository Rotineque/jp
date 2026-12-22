"""Public ATS job-board APIs (documented, unauthenticated JSON). All requests go through jp.http.

data/target_companies.yaml lists the companies to watch; `title_filter` keeps only roles worth
scoring, so a 600-job board does not flood the tracker. Endpoints:

  greenhouse      https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true
  lever           https://api.lever.co/v0/postings/{token}?mode=json   (EU: api.eu.lever.co)
  ashby           https://api.ashbyhq.com/posting-api/job-board/{token}
  smartrecruiters https://api.smartrecruiters.com/v1/companies/{token}/postings (+ one GET per kept posting)
                  - its robots.txt disallows non-LinkedIn bots, so in practice every call is refused
  workday         POST https://{tenant}.wdN.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs (the JSON search
                  the careers page itself uses; one search per `workday_queries` term, then one GET per kept
                  posting for the description). token = "tenant.wdN/Site", e.g. "equinix.wd1/External".
                  Each tenant's robots.txt is checked; some disallow their HTML pages but not this API.
  personio        https://{token}.jobs.personio.de/xml?language=en   (documented XML feed)
  workable        https://apply.workable.com/api/v1/widget/accounts/{token}?details=true
  recruitee       https://{token}.recruitee.com/api/offers/
  teamtailor      https://{host}/jobs.rss   (token = subdomain, or the full careers host)

Travel roles: a title in `title_filter.travel_titles`, or posting text that asks for extensive /
international travel, passes the location filter - for people who take on-site assignments worldwide.
"""

from __future__ import annotations

import html
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import yaml

from jp import DATA, DESKTOP, db, http
from jp.intake import html_to_text

TARGETS = DATA / "target_companies.yaml"


@dataclass
class Posting:
    ref: str
    role: str
    location: str | None
    url: str
    text: str | None  # None = fetch lazily with DETAILS[ats] (SmartRecruiters, Workday)
    apply_url: str | None = None
    detail: str | None = None  # what DETAILS[ats] needs to fetch the text
    posted: str | None = None  # ISO date first published, when the board reports it


class Postings(list):
    """Postings of one board, plus what went wrong with single items; one bad item must not lose the board."""

    def __init__(self, items=(), problems=()):
        super().__init__(items)
        self.problems: list[str] = list(problems)


def _each(items, make) -> Postings:
    out = Postings()
    for j in items:
        try:
            out.append(make(j))
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            out.problems.append(f"unreadable posting ({type(e).__name__}: {e})")
    return out


def _ms_date(ms) -> str | None:
    return date.fromtimestamp(ms / 1000).isoformat() if isinstance(ms, (int, float)) else None


def greenhouse(token: str) -> list[Posting]:
    data = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true")
    return _each(data.get("jobs", []), lambda j: Posting(f"gh:{token}:{j['id']}", j["title"], (j.get("location") or {}).get("name"),
                    j["absolute_url"], html_to_text(html.unescape(j.get("content") or "")),
                    posted=(j.get("first_published") or "")[:10] or None))


def lever(token: str, region: str = "") -> list[Posting]:
    host = "api.eu.lever.co" if region == "eu" else "api.lever.co"

    def make(j: dict) -> Posting:
        parts = [j.get("descriptionPlain") or ""]
        for lst in j.get("lists", []):
            parts.append(f"\n{lst.get('text', '')}\n" + html_to_text(lst.get("content", "")))
        parts.append(j.get("additionalPlain") or "")
        cats = j.get("categories") or {}
        where = "; ".join(dict.fromkeys(x for x in [cats.get("location"), *(cats.get("allLocations") or [])] if x))
        return Posting(f"lever:{token}:{j['id']}", j["text"], where or None, j["hostedUrl"],
                       "\n".join(p for p in parts if p).strip(), j.get("applyUrl"), posted=_ms_date(j.get("createdAt")))

    return _each(http.get_json(f"https://{host}/v0/postings/{token}?mode=json"), make)


def ashby(token: str) -> list[Posting]:
    data = http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true")

    def make(j: dict) -> Posting:
        more = [s.get("location") for s in j.get("secondaryLocations") or []]
        loc = "; ".join(dict.fromkeys(x for x in [j.get("location"), *more] if x))
        if j.get("isRemote"):
            loc = f"{loc} (remote)" if loc else "Remote"
        text = j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml") or "")
        return Posting(f"ashby:{token}:{j['id']}", j["title"], loc or None, j["jobUrl"], text, j.get("applyUrl"),
                       posted=(j.get("publishedAt") or "")[:10] or None)

    return _each([j for j in data.get("jobs", []) if j.get("isListed") is not False], make)


def smartrecruiters(token: str) -> list[Posting]:
    out, offset = [], 0
    while True:
        data = http.get_json(f"https://api.smartrecruiters.com/v1/companies/{token}/postings?limit=100&offset={offset}")
        for j in data.get("content", []):
            loc = j.get("location") or {}
            where = ", ".join(x for x in (loc.get("city"), loc.get("country")) if x)
            if loc.get("remote"):
                where = f"{where} (remote)" if where else "Remote"
            out.append(Posting(f"sr:{token}:{j['id']}", j["name"], where or None,
                               f"https://jobs.smartrecruiters.com/{token}/{j['id']}", None))
        offset += 100
        if offset >= data.get("totalFound", 0):
            return out


def smartrecruiters_text(token: str, posting_id: str) -> str:
    j = http.get_json(f"https://api.smartrecruiters.com/v1/companies/{token}/postings/{posting_id}")
    secs = (j.get("jobAd") or {}).get("sections") or {}
    return "\n\n".join(f"{s.get('title', '')}\n{html_to_text(s.get('text', ''))}"
                       for s in secs.values() if isinstance(s, dict) and s.get("text")).strip()


def _workday_parts(token: str) -> tuple[str, str, str]:
    host_part, site = token.split("/", 1)
    tenant = host_part.split(".", 1)[0]
    return f"https://{host_part}.myworkdayjobs.com", tenant, site


def workday_posted(label: str | None, today: date | None = None) -> str | None:
    """'Posted Today' / 'Posted Yesterday' / 'Posted 12 Days Ago' / 'Posted 30+ Days Ago' → ISO date
    (30+ gives the latest possible date, so the age is a lower bound)."""
    if not label:
        return None
    today = today or date.today()
    low = label.lower()
    if "today" in low:
        return today.isoformat()
    if "yesterday" in low:
        return (today - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+?\s*days?", low)
    return (today - timedelta(days=int(m.group(1)))).isoformat() if m else None


def workday(token: str, queries: list[str] | None = None, per_query: int = 20) -> list[Posting]:
    base, tenant, site = _workday_parts(token)
    out: dict[str, Posting] = {}
    errors: list[Exception] = []
    queries = queries or [""]
    for q in queries:
        try:
            data = http.post_json(f"{base}/wday/cxs/{tenant}/{site}/jobs",
                                  {"appliedFacets": {}, "limit": per_query, "offset": 0, "searchText": q})
        except Exception as e:  # e.g. 429 on the fourth search: keep what the first three found
            errors.append(e)
            if len(errors) > 1 or isinstance(e, http.Blocked):
                break  # the tenant is refusing (or shows a CAPTCHA page); stop asking
            continue
        for j in data.get("jobPostings", []):
            path = j.get("externalPath")
            if not path or path in out or not j.get("title"):
                continue
            out[path] = Posting(f"wd:{tenant}:{path.rsplit('_', 1)[-1]}", j["title"], j.get("locationsText"),
                                f"{base}/{site}{path}", None, detail=path, posted=workday_posted(j.get("postedOn")))
    if errors and not out:
        raise errors[0]
    return Postings(out.values(), [f"search failed ({type(e).__name__}: {str(e)[:80]})" for e in errors])


def workday_text(token: str, p: Posting) -> str:
    base, tenant, site = _workday_parts(token)
    info = http.get_json(f"{base}/wday/cxs/{tenant}/{site}{p.detail}").get("jobPostingInfo", {})
    where = ", ".join(x for x in [info.get("location"), *(info.get("additionalLocations") or [])] if x)
    country = (info.get("country") or {}).get("descriptor", "")
    if where:
        p.location = f"{where} ({country})" if country and country not in where else where
    head = " · ".join(x for x in [info.get("timeType"), info.get("remoteType"), country] if x)
    return f"{head}\n\n{html_to_text(info.get('jobDescription') or '')}".strip()


def personio(token: str) -> list[Posting]:
    from xml.etree import ElementTree

    r = http.fetch(f"https://{token}.jobs.personio.de/xml?language=en", accept="application/xml")
    out = []
    for pos in ElementTree.fromstring(r.content).findall("position"):
        jid = pos.findtext("id")
        sections = [f"{d.findtext('name') or ''}\n{html_to_text(d.findtext('value') or '')}"
                    for d in pos.iter("jobDescription")]
        where = ", ".join(x for x in [pos.findtext("office"), *[o.text for o in pos.iter("additionalOffice")]] if x)
        out.append(Posting(f"personio:{token}:{jid}", pos.findtext("name") or "", where or None,
                           f"https://{token}.jobs.personio.de/job/{jid}", "\n\n".join(sections).strip()))
    return out


def workable(token: str) -> list[Posting]:
    data = http.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{token}?details=true")
    out = []
    for j in data.get("jobs", []):
        locs = j.get("locations") or [{"city": j.get("city"), "country": j.get("country")}]
        where = "; ".join(", ".join(x for x in (l.get("city"), l.get("country")) if x) for l in locs)
        if j.get("telecommuting"):
            where = f"{where} (remote)" if where else "Remote"
        out.append(Posting(f"workable:{token}:{j.get('shortcode')}", j.get("title", ""), where or None,
                           j.get("url") or j.get("shortlink"), html_to_text(j.get("description") or ""),
                           j.get("application_url")))
    return out


def recruitee(token: str) -> list[Posting]:
    data = http.get_json(f"https://{token}.recruitee.com/api/offers/")
    out = []
    for j in data.get("offers", []):
        where = j.get("location") or ", ".join(x for x in (j.get("city"), j.get("country")) if x)
        if j.get("remote"):
            where = f"{where} (remote)" if where else "Remote"
        text = html_to_text((j.get("description") or "") + (j.get("requirements") or ""))
        out.append(Posting(f"recruitee:{token}:{j['id']}", j.get("title", ""), where or None,
                           j.get("careers_url"), text, j.get("careers_apply_url")))
    return out


def teamtailor(token: str) -> list[Posting]:
    from xml.etree import ElementTree

    host = token if "." in token else f"{token}.teamtailor.com"
    r = http.fetch(f"https://{host}/jobs.rss", accept="application/rss+xml")
    out = []
    for item in ElementTree.fromstring(r.content).iter("item"):
        link = item.findtext("link") or ""
        locs = [el.text for el in item.iter() if (el.tag.endswith("city") or el.tag.endswith("country")) and el.text]
        out.append(Posting(f"teamtailor:{host}:{link.rstrip('/').rsplit('/', 1)[-1]}", item.findtext("title") or "",
                           ", ".join(dict.fromkeys(locs)) or None, link,
                           html_to_text(item.findtext("description") or "")))
    return out


FETCHERS = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby, "smartrecruiters": smartrecruiters,
            "workday": workday, "personio": personio, "workable": workable, "recruitee": recruitee,
            "teamtailor": teamtailor}
DETAILS = {"smartrecruiters": lambda token, p: smartrecruiters_text(token, p.ref.rsplit(":", 1)[1]),
           "workday": workday_text}

TRAVEL_TEXT = re.compile(
    r"\b(?:[3-9]\d|100)\s?%\s*(?:of\s+(?:the\s+)?time\s+)?travel|travel(?:ling)?\s+(?:up\s+to\s+)?(?:[3-9]\d|100)\s?%"
    r"|extensive(?:ly)?\s+travel|international\s+travel|frequent\s+travel|travel\s+internationally"
    r"|willing(?:ness)?\s+to\s+travel\s+(?:extensively|globally|internationally|worldwide)"
    r"|on-?site\s+(?:deployments?|assignments?|rollouts?)|rotational\s+(?:assignment|schedule)|\bFIFO\b|\bexpat", re.I)


def travel_role(title: str, text: str | None, flt: dict) -> bool:
    if flt.get("travel") is False:  # someone who does not take travel roles
        return False
    t = title.lower()
    if any(re.search(rf"\b{re.escape(x.lower())}\b", t) for x in flt.get("travel_titles", [])):
        return True
    return bool(text and TRAVEL_TEXT.search(text))


def load_targets(path: Path = TARGETS) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def title_ok(title: str, flt: dict) -> bool:
    t = title.lower()
    if any(re.search(rf"\b{re.escape(x.lower())}\b", t) for x in flt.get("exclude", [])):
        return False
    inc = flt.get("include", [])
    return not inc or any(re.search(rf"\b{re.escape(x.lower())}\b", t) for x in inc)


def _has(loc: str, words: list[str]) -> bool:
    return any(re.search(rf"(?<![a-z]){re.escape(w.lower())}(?![a-z])", loc) for w in words)


def location_ok(location: str | None, flt: dict) -> bool:
    """Keep a posting that names an allowed region, or is remote without naming an excluded one.

    "Remote, Canada; Remote, United Kingdom" → kept (UK). "US - Remote", "San Francisco (remote)" → dropped.
    """
    allow = flt.get("locations", [])
    if not allow or not location:
        return True  # unknown location: let scoring decide
    loc = location.lower()
    if VAGUE.fullmatch(loc.strip()):
        return True  # Workday's "3 Locations": the details name them, see pull_company
    if _has(loc, allow):
        return True
    return "remote" in loc and not _has(loc, flt.get("exclude_locations", []))


VAGUE = re.compile(r"\d+ locations?")


def one_per_title(postings: list[Posting], flt: dict, tracked: set[str] = frozenset()) -> list[Posting]:
    """One posting per job title: big boards repeat a title per city (Palantir, Veeva). The best place wins, in the order
    `title_filter.locations` lists them (home first); at the same place one already in the tracker, then the oldest id."""
    allow = flt.get("locations", [])

    def rank(p: Posting):
        loc = (p.location or "").lower()
        place = next((i for i, w in enumerate(allow) if _has(loc, [w])), len(allow) + (not location_ok(p.location, flt)))
        return place, p.ref not in tracked, [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"(\d+)", p.ref) if x]

    best: dict[str, Posting] = {}
    for p in sorted(postings, key=rank):
        best.setdefault(_title_key(p.role), p)
    return [p for p in postings if best.get(_title_key(p.role)) is p]


def _title_key(role: str) -> str:
    return re.sub(r"\s+", " ", role.lower()).strip()


MAX_DETAILS_PER_RUN = 15  # lazy description fetches per company per run (3 s each)
MAX_TRAVEL_CHECKS = 5  # of those, for jobs in the wrong place whose details may ask for travel
DROPPED_FOR_DAYS = 30  # details showed the job out of scope: do not fetch them again for this long


def fetch_kwargs(company: dict, cfg: dict) -> dict:
    kwargs = {}
    if company.get("region"):
        kwargs["region"] = company["region"]
    if company["ats"] == "workday":
        kwargs["queries"] = company.get("queries") or cfg.get("workday_queries") or [""]
    return kwargs


class Pulled(tuple):
    """(on board, kept by filters, new in db), with `problems` for single postings that failed."""
    problems: list[str]

    def __new__(cls, total: int, kept: int, new: int, problems: list[str]):
        self = super().__new__(cls, (total, kept, new))
        self.problems = problems
        return self

    @property
    def note(self) -> str:
        return f"  [{len(self.problems)} problem(s), first: {self.problems[0][:120]}]" if self.problems else ""


def pull_company(con: sqlite3.Connection, company: dict, flt: dict, cfg: dict | None = None) -> Pulled:
    """Fetch one board and store what is new. A posting that fails is skipped and retried on the next run."""
    ats, token = company["ats"], company["token"]
    postings = FETCHERS[ats](token, **fetch_kwargs(company, cfg or {}))
    problems = list(getattr(postings, "problems", []))
    titled = [p for p in postings if title_ok(p.role, flt)]
    tracked = {r["source_ref"] for r in con.execute("SELECT source_ref FROM jobs WHERE source = ?", (ats,))}
    kept = one_per_title([p for p in titled if location_ok(p.location, flt) or travel_role(p.role, p.text, flt)], flt, tracked)
    # Without a text yet (Workday), only the details can tell whether a job elsewhere asks for travel
    maybe = []
    if ats in DETAILS and flt.get("travel") is not False:
        have = {_title_key(p.role) for p in kept}
        maybe = one_per_title([p for p in titled if p.text is None and _title_key(p.role) not in have], flt, tracked)
    copies: dict[str, int] = {}
    for p in postings:
        k = _title_key(p.role)
        copies[k] = copies.get(k, 0) + 1
    seen = db.now()
    for p in postings:  # still listed: keep the ghost-posting history current, for every city of a title
        if p.ref in tracked:
            con.execute("UPDATE jobs SET last_seen_at = ?, copies = ?, posted_at = COALESCE(posted_at, ?) WHERE source = ? AND source_ref = ?",
                        (seen, copies[_title_key(p.role)], p.posted, ats, p.ref))
    con.execute("DELETE FROM dropped_postings WHERE seen_at < ?", ((date.today() - timedelta(days=DROPPED_FOR_DAYS)).isoformat(),))
    con.commit()  # not held open during the fetches below: another jp process may want to write
    dropped = {r["ref"] for r in con.execute("SELECT ref FROM dropped_postings")}
    new = details = travel_checks = 0
    refused = False
    for p in [*kept, *maybe]:
        if p.ref in tracked or p.ref in dropped:
            continue
        in_scope = p in kept
        known = db.find_job(con, ats, p.ref, db.url_key(p.url))
        if known and known["full_text"] and known["posting_text"]:  # the same posting, added from elsewhere
            con.execute("UPDATE jobs SET last_seen_at = ?, posted_at = COALESCE(posted_at, ?) WHERE job_id = ?", (seen, p.posted, known["job_id"]))
            con.commit()
            continue
        try:
            if p.text is None and ats in DETAILS:
                if refused or details >= MAX_DETAILS_PER_RUN or (not in_scope and travel_checks >= MAX_TRAVEL_CHECKS):
                    continue  # picked up next run
                details += 1
                travel_checks += not in_scope
                p.text = DETAILS[ats](token, p)
                if not (location_ok(p.location, flt) or travel_role(p.role, p.text, flt)):
                    con.execute("INSERT OR REPLACE INTO dropped_postings (ref, seen_at) VALUES (?, ?)", (p.ref, seen))
                    con.commit()
                    continue
            _, created = db.add_job(con, source=ats, source_ref=p.ref, company=company["name"], role=p.role,
                                    location=p.location, url=p.url, apply_url=p.apply_url, ats=ats,
                                    posting_text=p.text, full_text=1, posted_at=p.posted, last_seen_at=seen,
                                    copies=copies[_title_key(p.role)])
            new += created
        except Exception as e:
            con.rollback()
            problems.append(f"{p.role[:40]}: {type(e).__name__}: {str(e)[:80]}")
            refused = isinstance(e, http.Blocked) or getattr(getattr(e, "response", None), "status_code", 0) == 429
    return Pulled(len(postings), len(kept), new, problems)


def pull_all(con: sqlite3.Connection, path: Path = TARGETS):
    cfg = load_targets(path)
    flt = cfg.get("title_filter", {})
    for company in cfg.get("companies", []):
        if company.get("enabled", True) is False:
            continue
        try:
            res = pull_company(con, company, flt, cfg)
            total, kept, new = res
            yield f"{company['ats']:<15} {company['name']:<28} {total:>4} on board, {kept:>3} match, {new:>3} new{res.note}"
        except http.Blocked as e:
            yield f"{company['ats']:<15} {company['name']:<28} blocked: {e}"
        except Exception as e:  # one dead board must not stop the run
            con.rollback()
            yield f"{company['ats']:<15} {company['name']:<28} ERROR {type(e).__name__}: {e}"
    # Boards found for connections' employers (`jp contacts`), polled daily like the targets. Not in the desktop app.
    extra = []
    if path == TARGETS and not DESKTOP:
        from jp import contacts

        extra = contacts.boards_to_pull(contacts.load_boards())
    for company in extra:
        try:
            res = pull_company(con, company, flt, cfg)
            total, kept, new = res
            yield f"{company['ats']:<15} {company['name'][:28]:<28} {total:>4} on board, {kept:>3} match, {new:>3} new (contact){res.note}"
        except Exception as e:
            con.rollback()
            yield f"{company['ats']:<15} {company['name'][:28]:<28} ERROR {type(e).__name__}: {e}"
    him = cfg.get("himalayas") or {}
    if him.get("enabled"):
        from jp.intake import himalayas

        try:
            seen, kept, new = himalayas.pull(con, him, flt)
            yield f"{'himalayas':<15} {'search (' + him.get('country', 'PL') + ', remote)':<28} {seen:>4} seen,     {kept:>3} match, {new:>3} new"
        except Exception as e:
            yield f"{'himalayas':<15} {'search':<28} ERROR {type(e).__name__}: {e}"
    rw = cfg.get("realworkfromanywhere") or {}
    if rw.get("enabled"):
        from jp.intake import rwfa

        try:
            seen, kept, new = rwfa.pull(con, rw, flt)
            yield f"{'rwfa':<15} {'RSS (worldwide remote)':<28} {seen:>4} seen,     {kept:>3} match, {new:>3} new"
        except Exception as e:
            yield f"{'rwfa':<15} {'RSS':<28} ERROR {type(e).__name__}: {e}"


def probe(ats: str, token: str) -> str:
    """Verify an endpoint once before adding it to target_companies.yaml."""
    try:
        postings = FETCHERS[ats](token, **({"queries": ["manager"]} if ats == "workday" else {}))
    except Exception as e:
        return f"FAIL {ats}:{token} — {type(e).__name__}: {str(e)[:120]}"
    return f"OK   {ats}:{token} — {len(postings)} postings, e.g. {postings[0].role if postings else '-'}"
