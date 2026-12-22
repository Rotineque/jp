"""One role, many adverts: group the same job posted by several agencies or boards (no LLM).

`db.add_job` already stops exact repeats at intake (same source id, same URL, alert card → full posting).
This catches what slips past it:
- the same URL stored as `url` on one row and `apply_url` on another (LinkedIn card vs employer ATS);
- the same employer + title from two different sources (one board's repeats are separate requisitions);
- agency reposts: different "company" (the agency) but the same description, matched on shared 6-word
  shingles (Jaccard on the rarer shingles, so boilerplate like EEO text does not join unrelated jobs).

Each group gets a primary row: the one furthest along (applied > prepped > …), then the best score, then the
oldest. The others store `dup_of = <primary id>`. Nothing is deleted; `jp report` hides the copies from
"Ready to act on", and `jp status` warns before a second application to the same role.
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict

from jp import db

SHINGLE = 6
MIN_WORDS = 80          # shorter postings (alert cards) are matched on URL/title only
SIMILAR = 0.5           # Jaccard on shingles
COMMON = 8              # a shingle in more postings than this is boilerplate
SAME_TITLE = 0.8        # same employer: title word overlap needed on top of a similar description

_PROGRESS = {s: i for i, s in enumerate(("new", "skip", "review", "apply", "prepped", "withdrawn",
                                         "rejected", "applied", "interview", "offer"))}


def _title_sim(a: str | None, b: str | None) -> float:
    ta, tb = set(db.norm_name(a).split()), set(db.norm_name(b).split())
    return len(ta & tb) / (len(ta | tb) or 1)


def _shingles(text: str) -> set[str]:
    words = re.findall(r"[a-ząćęłńóśźż0-9]+", text.lower())
    if len(words) < MIN_WORDS:
        return set()
    return {" ".join(words[i:i + SHINGLE]) for i in range(len(words) - SHINGLE + 1)}


class _Groups:
    def __init__(self):
        self.parent: dict[int, int] = {}

    def find(self, a: int) -> int:
        self.parent.setdefault(a, a)
        while self.parent[a] != a:
            self.parent[a] = self.parent[self.parent[a]]
            a = self.parent[a]
        return a

    def join(self, a: int, b: int) -> None:
        self.parent[self.find(a)] = self.find(b)


def groups(con: sqlite3.Connection) -> list[list[sqlite3.Row]]:
    """Groups of two or more rows that are the same role, primary first."""
    rows = {r["job_id"]: r for r in con.execute("SELECT * FROM jobs")}
    g = _Groups()

    by_url: dict[str, list[int]] = defaultdict(list)
    by_title: dict[tuple[str, str], list[int]] = defaultdict(list)
    for jid, r in rows.items():
        for u in {db.url_key(r["url"]), db.url_key(r["apply_url"]), r["url_key"]} - {None}:
            by_url[u].append(jid)
        if r["company"] and r["role"]:
            by_title[(db.norm_name(r["company"]), db.norm_name(r["role"]))].append(jid)
    for ids in by_url.values():
        for other in ids[1:]:
            g.join(ids[0], other)
    for ids in by_title.values():  # same title from one source = separate requisitions (other teams/sites)
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                if rows[a]["source"].split(":")[0] != rows[b]["source"].split(":")[0] \
                        and db.same_place(rows[a]["location"], rows[b]["location"]):
                    g.join(a, b)

    sh = {jid: _shingles(r["posting_text"] or "") for jid, r in rows.items()}
    index: dict[str, list[int]] = defaultdict(list)
    for jid, s in sh.items():
        for x in s:
            index[x].append(jid)
    rare = {x for x, ids in index.items() if len(ids) <= COMMON}
    pairs: dict[tuple[int, int], int] = defaultdict(int)
    for x in rare:
        ids = index[x]
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                pairs[(a, b)] += 1
    def similar():
        for (a, b), shared in pairs.items():
            if shared / (len((sh[a] | sh[b]) & rare) or 1) >= SIMILAR:
                yield a, b
        same_text: dict[frozenset, list[int]] = defaultdict(list)  # more copies than COMMON: none of it counts as rare
        for jid, s in sh.items():
            if s:
                same_text[frozenset(s)].append(jid)
        for ids in same_text.values():
            for i, a in enumerate(ids):
                for b in ids[i + 1:]:
                    yield a, b

    for a, b in similar():
        # One employer's postings share boilerplate; there the titles must match too (other city or team = other job).
        # Across companies a near-identical description is an agency repost whatever the title says.
        same_co = db.norm_name(rows[a]["company"]) == db.norm_name(rows[b]["company"])
        if not same_co or _title_sim(rows[a]["role"], rows[b]["role"]) >= SAME_TITLE:
            g.join(a, b)

    members: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for jid in rows:
        members[g.find(jid)].append(rows[jid])
    out = []
    for ms in members.values():
        if len(ms) > 1:
            ms.sort(key=lambda r: (-_PROGRESS.get(r["status"], 0), -(r["score"] or -1), r["job_id"]))
            out.append(ms)
    return sorted(out, key=lambda ms: ms[0]["job_id"])


def mark(con: sqlite3.Connection) -> list[list[sqlite3.Row]]:
    """Recompute `dup_of` for every row. Returns the groups."""
    gs = groups(con)
    con.execute("UPDATE jobs SET dup_of = NULL")
    for ms in gs:
        for r in ms[1:]:
            con.execute("UPDATE jobs SET dup_of = ? WHERE job_id = ?", (ms[0]["job_id"], r["job_id"]))
    con.commit()
    return gs


def siblings(con: sqlite3.Connection, job_id: int) -> list[sqlite3.Row]:
    """Other rows in the same group as job_id (from the stored `dup_of`)."""
    j = db.get_job(con, job_id)
    head = j["dup_of"] or job_id
    return con.execute("SELECT * FROM jobs WHERE (job_id = ? OR dup_of = ?) AND job_id != ? ORDER BY job_id",
                       (head, head, job_id)).fetchall()
