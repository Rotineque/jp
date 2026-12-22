"""SQLite tracker. One row per job; status changes are also logged to `events`."""

from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
from datetime import date, datetime
from pathlib import Path

from jp import DATA

DB_PATH = DATA / "jobs.db"

# Pipeline statuses, in rough order. `skip/review/apply` are score decisions;
# the rest are the application lifecycle.
STATUSES = (
    "new", "skip", "review", "apply", "prepped",
    "applied", "interview", "rejected", "offer", "withdrawn",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id        INTEGER PRIMARY KEY,
    source        TEXT NOT NULL,          -- gmail:linkedin, gmail:nofluffjobs, greenhouse, lever, ashby, manual …
    source_ref    TEXT NOT NULL,          -- stable id within the source (ATS job id, URL hash, message id)
    company       TEXT,
    role          TEXT,
    location      TEXT,
    url           TEXT,
    url_key       TEXT,                   -- normalised URL for cross-source dedup
    posting_text  TEXT,
    full_text     INTEGER NOT NULL DEFAULT 1,  -- 0 = only an alert card; full description still needed
    apply_url     TEXT,                   -- where to apply when it differs from url (e.g. ATS page for a LinkedIn alert)
    ats           TEXT,                   -- greenhouse/lever/ashby/workday/… (for apply_assist)
    score         INTEGER,
    decision      TEXT,                   -- SKIP / REVIEW / APPLY
    status        TEXT NOT NULL DEFAULT 'new',
    applied_on    TEXT,
    cv_variant    TEXT,
    contact       TEXT,
    follow_up_on  TEXT,
    out_dir       TEXT,
    notes         TEXT,
    posted_at     TEXT,                   -- first published, as the board reports it (ghost-posting age)
    last_seen_at  TEXT,                   -- last intake that still found it listed
    copies        INTEGER,                -- same title on the same board (one per location)
    dup_of        INTEGER,                -- same role as this job (agency repost, other board); see jp/dupes.py
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    UNIQUE (source, source_ref)
);
CREATE INDEX IF NOT EXISTS jobs_url_key ON jobs(url_key);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);

CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY,
    job_id   INTEGER NOT NULL REFERENCES jobs(job_id),
    at       TEXT NOT NULL,
    status   TEXT NOT NULL,
    note     TEXT
);

-- Other addresses of a known job: a LinkedIn alert that was completed from the employer's board keeps both ids here,
-- so the board's posting is recognised on the next run. key = "source|source_ref" or a url_key.
CREATE TABLE IF NOT EXISTS aliases (
    key    TEXT PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(job_id)
);

-- Board postings whose details showed them out of scope, so the next run does not fetch the details again.
CREATE TABLE IF NOT EXISTS dropped_postings (
    ref     TEXT PRIMARY KEY,
    seen_at TEXT NOT NULL
);

-- Gmail messages already parsed, so `jp intake` only reads new mail.
CREATE TABLE IF NOT EXISTS seen_messages (
    message_id TEXT PRIMARY KEY,
    seen_at    TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)  # the scheduled run and a session may write at the same time
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    have = {r["name"] for r in con.execute("PRAGMA table_info(jobs)")}
    for col, kind in (("posted_at", "TEXT"), ("last_seen_at", "TEXT"), ("copies", "INTEGER"), ("dup_of", "INTEGER")):
        if col not in have:  # databases created before the ghost-posting check
            con.execute(f"ALTER TABLE jobs ADD COLUMN {col} {kind}")
    if con.execute("PRAGMA user_version").fetchone()[0] < 1:
        _rebuild_keys(con)
    return con


def _rebuild_keys(con: sqlite3.Connection) -> None:
    """Once per database: recompute url_key with today's rules and note the employer address of completed alert cards."""
    for r in con.execute("SELECT job_id, source, url, apply_url, url_key FROM jobs").fetchall():
        k = url_key(r["url"])
        if k != r["url_key"]:
            con.execute("UPDATE jobs SET url_key = ? WHERE job_id = ?", (k, r["job_id"]))
        other = url_key(r["apply_url"])
        if other and other != k and (r["source"].startswith("gmail:") or r["source"] == "linkedin"):
            con.execute("INSERT OR IGNORE INTO aliases (key, job_id) VALUES (?, ?)", (other, r["job_id"]))
    con.execute("PRAGMA user_version = 1")
    con.commit()


# Whole names only: "reference" or "sourceId" may be the job's own id
_TRACKING_PARAMS = re.compile(r"^(utm_.*|ref|refid|referr?er|trk|trackingid|src|gh_src|lever-.*|source)$", re.I)


def url_key(url: str | None) -> str | None:
    """Normalise a job URL so the same posting from two sources dedups.

    LinkedIn job URLs collapse to their numeric id; other URLs drop scheme,
    `www.`, tracking query params, fragments (unless they are the page's own route, "#/jobs/1") and
    trailing slashes. Known boards with two addresses for one posting collapse to one.
    """
    if not url:
        return None
    from urllib.parse import parse_qsl, urlencode, urlsplit

    m = re.search(r"linkedin\.com/(?:comm/)?jobs/view/(?:[^/?]*?-)?(\d{6,})", url)
    if m:
        return f"linkedin:{m.group(1)}"
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    params = dict(parse_qsl(parts.query))
    if host.endswith("linkedin.com") and params.get("currentJobId", "").isdigit():
        return f"linkedin:{params['currentJobId']}"
    if host.endswith("greenhouse.io"):
        host = host.replace("job-boards.", "boards.", 1)
        if path.startswith("/embed/job_app") and params.get("for") and params.get("token"):
            return f"{host}/{params['for']}/jobs/{params['token']}"
    elif host.endswith("myworkdayjobs.com"):
        path = re.sub(r"^/[a-z]{2}-[A-Z]{2}(?=/)", "", path)
    if host.endswith(("lever.co", "ashbyhq.com", "myworkdayjobs.com")):
        path = re.sub(r"/(?:apply|application)$", "", path)
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if not _TRACKING_PARAMS.match(k)))
    route = "#" + parts.fragment if parts.fragment.startswith(("/", "!")) else ""
    return host + path + ("?" + query if query else "") + route


def text_ref(*parts: str | None) -> str:
    """Stable id for sources that have none (pasted text, files)."""
    h = hashlib.sha1("\n".join(p or "" for p in parts).encode("utf-8")).hexdigest()
    return h[:16]


def norm_name(s: str | None) -> str:
    """Company/role key for matching one posting across sources: case, punctuation, (m/f/d) tags."""
    s = re.sub(r"\((?:m|f|w|d|x|k|all)(?:/(?:m|f|w|d|x|k))*\)", "", (s or "").lower())
    s = re.sub(r"\b(inc|ltd|limited|gmbh|sp\. ?z ?o\.? ?o|s\.?a|plc|llc|ag|corp(oration)?)\b\.?", "", s)
    return re.sub(r"[^a-z0-9ąćęłńóśźż]+", " ", s).strip()


_CITY = {"warszawa": "warsaw", "cracow": "krakow", "polska": "poland", "wien": "vienna", "munchen": "munich", "praha": "prague"}


def same_place(a: str | None, b: str | None) -> bool:
    """False only when both locations are known and have no place in common ("Malmö, Sweden" vs "London")."""
    def words(s):
        s = unicodedata.normalize("NFKD", (s or "").lower().replace("ł", "l")).encode("ascii", "ignore").decode()
        return {_CITY.get(w, w) for w in re.findall(r"[a-z]{2,}", s)} - {"area", "hybrid", "on", "site", "onsite", "greater", "metropolitan"}
    wa, wb = words(a), words(b)
    if not wa or not wb or (wa | wb) & {"remote", "worldwide", "global", "anywhere", "emea", "europe", "eu", "locations"}:
        return True
    return bool(wa & wb)


def skipped_by_hand(con: sqlite3.Connection, job_id: int) -> bool:
    """Scoring writes no event, so a last event of "skip" is the person's own decision."""
    last = con.execute("SELECT status FROM events WHERE job_id = ? ORDER BY id DESC LIMIT 1", (job_id,)).fetchone()
    return bool(last and last["status"] == "skip")


def _upgrade(con: sqlite3.Connection, row: sqlite3.Row, job: dict) -> None:
    """Fill an alert-card row with the full posting that just arrived from elsewhere. A score made from the card alone is
    dropped, so the job is scored again on the full text."""
    has_full = row["full_text"] and row["posting_text"]
    if has_full or not job.get("posting_text") or not job.get("full_text", 1):
        return
    fields = {"posting_text": job["posting_text"], "full_text": 1}
    if job.get("url") and job.get("url_key") != row["url_key"]:
        fields["apply_url"] = job["url"]
    if job.get("ats") and job["ats"] != "linkedin":
        fields["ats"] = job["ats"]
    for k in ("location", "company", "role", "posted_at", "last_seen_at", "copies"):
        if job.get(k) and not row[k]:
            fields[k] = job[k]
    if row["score"] is not None and row["status"] in ("skip", "review", "apply") and not skipped_by_hand(con, row["job_id"]):
        fields.update(score=None, decision=None, status="new")
    for key in {f"{job['source']}|{job['source_ref']}", job.get("url_key")} - {None, row["url_key"]}:
        con.execute("INSERT OR IGNORE INTO aliases (key, job_id) VALUES (?, ?)", (key, row["job_id"]))
    update_job(con, row["job_id"], **fields)


def find_job(con: sqlite3.Connection, source: str, source_ref: str, key: str | None) -> sqlite3.Row | None:
    """The known job with this board id or this normalised address (`url_key`), directly or through an alias."""
    row = con.execute("SELECT * FROM jobs WHERE source = ? AND source_ref = ?", (source, source_ref)).fetchone()
    if row is None and key:
        row = con.execute("SELECT * FROM jobs WHERE url_key = ?", (key,)).fetchone()
    if row is None:
        row = con.execute("SELECT j.* FROM aliases a JOIN jobs j USING (job_id) WHERE a.key IN (?, ?)",
                          (f"{source}|{source_ref}", key)).fetchone()
    return row


def add_job(con: sqlite3.Connection, **job) -> tuple[int, bool]:
    """Insert a job unless it is already known. Returns (job_id, created).

    Known = same (source, source_ref); or same normalised URL from any source; or an alert-card
    row (full_text = 0) with the same normalised company + role. A known alert-card row is
    upgraded with the full posting text when the new one has it.
    """
    job.setdefault("url_key", url_key(job.get("url")))
    row = find_job(con, job["source"], job["source_ref"], job["url_key"])
    if row is None and job.get("company") and job.get("role") and job.get("full_text", 1):
        key = (norm_name(job["company"]), norm_name(job["role"]))
        for cand in con.execute("SELECT * FROM jobs WHERE full_text = 0"):
            if (norm_name(cand["company"]), norm_name(cand["role"])) == key and same_place(cand["location"], job.get("location")):
                row = cand
                break
    if row is not None:
        _upgrade(con, row, job)
        if job.get("last_seen_at"):  # still listed
            con.execute("UPDATE jobs SET last_seen_at = ?, posted_at = COALESCE(posted_at, ?) WHERE job_id = ?",
                        (job["last_seen_at"], job.get("posted_at"), row["job_id"]))
            con.commit()
        return row["job_id"], False

    ts = now()
    job.update(created_at=ts, updated_at=ts)
    job.setdefault("status", "new")
    cols = ", ".join(job)
    marks = ", ".join("?" for _ in job)
    cur = con.execute(f"INSERT INTO jobs ({cols}) VALUES ({marks})", tuple(job.values()))
    job_id = cur.lastrowid
    con.execute(
        "INSERT INTO events (job_id, at, status, note) VALUES (?, ?, ?, ?)",
        (job_id, ts, job["status"], f"added from {job['source']}"),
    )
    con.commit()
    return job_id, True


def get_job(con: sqlite3.Connection, job_id: int) -> sqlite3.Row:
    row = con.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
    if row is None:
        raise KeyError(f"no job with id {job_id}")
    return row


def update_job(con: sqlite3.Connection, job_id: int, **fields) -> None:
    fields["updated_at"] = now()
    sets = ", ".join(f"{k} = ?" for k in fields)
    con.execute(f"UPDATE jobs SET {sets} WHERE job_id = ?", (*fields.values(), job_id))
    con.commit()


def set_status(con: sqlite3.Connection, job_id: int, status: str, note: str | None = None,
               on: date | None = None) -> None:
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}; one of {', '.join(STATUSES)}")
    job = get_job(con, job_id)
    fields: dict = {"status": status}
    if status == "applied":
        from datetime import timedelta

        # set again (to add a note or a contact, or after a wrong "interview"): the application date stays
        day = on or (date.fromisoformat(job["applied_on"]) if job["applied_on"] else date.today())
        fields["applied_on"] = day.isoformat()
        fields["follow_up_on"] = (day + timedelta(days=7)).isoformat()
    elif status in ("interview", "rejected", "offer", "withdrawn"):
        fields["follow_up_on"] = None  # a reply arrived; nothing to chase
    elif status == "skip":
        fields["follow_up_on"] = None
    else:  # back before the application: it was marked applied by mistake
        fields["applied_on"] = fields["follow_up_on"] = None
    update_job(con, job_id, **fields)
    con.execute(
        "INSERT INTO events (job_id, at, status, note) VALUES (?, ?, ?, ?)",
        (job_id, now(), status, note),
    )
    con.commit()
