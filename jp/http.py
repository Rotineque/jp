"""The only way jp talks to the web (hard rule 4: polite fetching).

- robots.txt is checked per host and respected;
- at most one request per 3 s per host (sleep, not random jitter — no "human-like" delays);
- an honest User-Agent naming the tool;
- hosts we must never touch automatically are refused outright (LinkedIn, and job boards whose
  terms do not allow scraping: their jobs reach jp only through alert emails or a paste).
"""

from __future__ import annotations

import time
import urllib.robotparser
from urllib.parse import urljoin, urlsplit

import httpx

USER_AGENT = "jp-job-pipeline/1.0 (personal job-application assistant)"
MIN_INTERVAL = 3.0

BLOCKED_HOSTS = (
    "linkedin.com", "lnkd.in",
    "nofluffjobs.com", "justjoin.it", "indeed.com", "glassdoor.", "pracuj.pl", "bulldogjob.pl",
)


class Blocked(RuntimeError):
    pass


_last: dict[str, float] = {}
_robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
_client: httpx.Client | None = None


def _http() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30)  # redirects are followed by hand, see _send
    return _client


def _host(url: str) -> str:
    """Host name only: no port, no user:password@ part, no trailing dot."""
    return (urlsplit(url).hostname or "").rstrip(".").lower()


def blocked(url: str) -> bool:
    host = _host(url)
    return any(host == b or host.endswith("." + b) or (b.endswith(".") and b in host) for b in BLOCKED_HOSTS)


def _wait(host: str) -> None:
    gap = time.monotonic() - _last.get(host, 0.0)
    if gap < MIN_INTERVAL:
        time.sleep(MIN_INTERVAL - gap)
    _last[host] = time.monotonic()


def _allowed_by_robots(url: str) -> bool:
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    if origin not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        _wait(_host(url))
        try:
            r = _http().get(origin + "/robots.txt")
            for _ in range(MAX_REDIRECTS):
                target = _redirect(r)
                if not target:
                    break
                if blocked(target):
                    raise Blocked(f"robots.txt of {parts.netloc} redirects to {_host(target)}")
                _wait(_host(target))
                r = _http().get(target)
            # RFC 9309 §2.3.1: 4xx = no robots.txt (allow); 5xx = unreachable (assume disallow).
            if r.status_code >= 500:
                rp.disallow_all = True
            elif r.status_code >= 400:
                rp.allow_all = True
            else:
                rp.parse(r.text.splitlines())
        except httpx.HTTPError:
            rp = None  # unreachable robots.txt: treat as allowed, the request itself will tell
        _robots[origin] = rp
    rp = _robots[origin]
    return rp is None or rp.can_fetch(USER_AGENT, url)


_challenged: set[str] = set()  # hosts that answered with a CAPTCHA page: left alone for the rest of the run
MAX_RETRY_AFTER = 60


MAX_REDIRECTS = 5


def _redirect(r: httpx.Response) -> str | None:
    """Where a 3xx answer points, as an absolute URL."""
    to = r.headers.get("location") if r.status_code in (301, 302, 303, 307, 308) else None
    return urljoin(str(r.url), to) if to else None


def _guard(url: str) -> None:
    """Every request passes here, redirect targets included: block list, CAPTCHA hosts, robots.txt, rate limit."""
    host = _host(url)
    if urlsplit(url).scheme not in ("http", "https"):
        raise Blocked(f"not a web address: {url[:80]}")
    if blocked(url):
        raise Blocked(f"{host} is never fetched automatically (CLAUDE.md rule 1/4)")
    if host in _challenged:
        raise Blocked(f"{host} asked for a CAPTCHA earlier in this run")
    if not _allowed_by_robots(url):
        raise Blocked(f"robots.txt disallows {url}")
    _wait(host)


def _send(method: str, url: str, **kw) -> httpx.Response:
    """One polite request. A bot-check page ends the matter (rule 4: never solved, never retried); a plain
    429 with a short Retry-After is honoured once."""
    waited = False
    for _ in range(MAX_REDIRECTS + 2):
        _guard(url)
        r = _http().request(method, url, **kw)
        if r.headers.get("cf-mitigated") == "challenge":
            _challenged.add(_host(url))
            raise Blocked(f"{_host(url)} asks for a CAPTCHA; not retried in this run")
        after = r.headers.get("retry-after", "")
        if r.status_code == 429 and not waited and after.isdigit() and int(after) <= MAX_RETRY_AFTER:
            waited = True
            time.sleep(int(after))
            continue
        target = _redirect(r)
        if not target:
            r.raise_for_status()
            return r
        url = target
        if r.status_code in (301, 302, 303) and method != "GET":
            method = "GET"
            kw.pop("json", None)
    raise httpx.TooManyRedirects(f"too many redirects, last {url[:200]}", request=r.request)


def fetch(url: str, *, accept: str = "application/json") -> httpx.Response:
    """GET one URL politely. Raises Blocked if the rules forbid it, httpx errors otherwise."""
    return _send("GET", url, headers={"Accept": accept})


def get_json(url: str):
    return fetch(url).json()


def post_json(url: str, payload: dict):
    """POST for read-only search APIs that take a JSON body (Workday careers search). Same rules as fetch."""
    return _send("POST", url, json=payload, headers={"Accept": "application/json"}).json()
