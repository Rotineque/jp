"""Ghost-posting risk: ads kept up to collect CVs and salary expectations rather than to hire.

There is no industry standard for spotting them; these are the common signals, each weak alone:
- a talent-pool / future-openings / general-application title (no vacancy by definition) → SKIP
- open a long time: first published 60+ days ago (90+ counts double, 365+ is high risk alone)
- reposted: the same title on the same board seen before under another posting id
- one title copied across many locations on the same board
- no pay figure on a Poland-based posting (Polish pay-transparency rules from 24 Dec 2025 expect one
  before the interview)
- a very short, generic description

Points: 0-1 low, 2 medium, 3+ high. High caps the decision at REVIEW, so no package is built before
a human has looked. Repost and age signals get stronger as daily intakes build up history.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date

from jp import db

TALENT_POOL = re.compile(
    r"talent\s+(?:pool|community|network|pipeline)|future\s+(?:openings|opportunities|roles|vacancies)"
    r"|general\s+application|open\s+application|speculative\s+application|expression\s+of\s+interest"
    r"|\bevergreen\b|join\s+our\s+(?:team|community)\s*$", re.I)
_AMOUNT = r"\d{1,3}(?:[\s.,]?\d{3})+|\d{2,3}\s?k\b|\d{2,4}"
PAY_FIGURE = re.compile(
    rf"(?:PLN|zł|zl|EUR|€|USD|\$|GBP|£)\s?(?:{_AMOUNT})(?![\d.,]*\d|\+?\s?(?:m|mn|mln|bn|b|mld|million|billion)\b)|(?:{_AMOUNT})\s?(?:PLN|zł|zl|EUR|€|USD|GBP|£)", re.I)
POLAND = re.compile(r"poland|polska|krak[oó]w|warsaw|warszawa|wroc[lł]aw|gda[nń]sk|pozna[nń]|[lł][oó]d[zź]|katowice", re.I)

OLD_DAYS, VERY_OLD_DAYS, STALE_DAYS = 60, 90, 365
MANY_COPIES = 8
SHORT_TEXT = 1500


@dataclass
class Ghost:
    points: int = 0
    signals: list[str] = field(default_factory=list)
    talent_pool: bool = False

    @property
    def level(self) -> str:
        return "high" if self.talent_pool or self.points >= 3 else "medium" if self.points == 2 else "low"


def _day(s: str | None) -> date | None:
    try:
        return date.fromisoformat(s[:10]) if s else None
    except ValueError:
        return None


def assess(con: sqlite3.Connection, job: sqlite3.Row, today: date | None = None) -> Ghost:
    today = today or date.today()
    g = Ghost()
    role, text = job["role"] or "", job["posting_text"] or ""

    if TALENT_POOL.search(role):
        g.talent_pool = True
        g.signals.append(f"title '{role}' is a talent pool / general application, not a vacancy")

    posted = _day(job["posted_at"])
    since = posted or _day(job["created_at"])
    if since:
        age = (today - since).days
        label = f"first published {posted.isoformat()}" if posted else f"first seen by jp {since.isoformat()}"
        if age >= STALE_DAYS:  # a year or more: high risk on its own
            g.points += 3
            g.signals.append(f"open {age} days ({label}), over a year")
        elif age >= VERY_OLD_DAYS:
            g.points += 2
            g.signals.append(f"open {age} days ({label})")
        elif age >= OLD_DAYS:
            g.points += 1
            g.signals.append(f"open {age} days ({label})")

    key = (db.norm_name(job["company"]), db.norm_name(role))
    # an earlier posting that was still listed when this one appeared is a second opening, not a repost;
    # so is one added the same day (one title per city)
    earlier = [r for r in con.execute(
        "SELECT job_id, company, role, created_at, last_seen_at FROM jobs"
        " WHERE source = ? AND job_id != ? AND substr(created_at, 1, 10) < substr(?, 1, 10)",
        (job["source"], job["job_id"], job["created_at"]))
        if (db.norm_name(r["company"]), db.norm_name(r["role"])) == key
        and not (r["last_seen_at"] and r["last_seen_at"][:10] >= job["created_at"][:10])]
    if earlier:
        g.points += 2
        g.signals.append(f"reposted: same title on this board before as job "
                         f"{', '.join('#' + str(r['job_id']) for r in earlier)} (first {earlier[0]['created_at'][:10]})")

    if (job["copies"] or 0) >= MANY_COPIES:
        g.points += 1
        g.signals.append(f"the same title is posted {job['copies']} times on this board (many locations)")

    loc = job["location"] or ""
    if POLAND.search(loc) and "countries" not in loc and job["full_text"] and not PAY_FIGURE.search(text):
        g.points += 1
        g.signals.append("Poland-based posting without a pay figure (pay-transparency rules expect a range)")

    if job["full_text"] and text and len(text) < SHORT_TEXT:
        g.points += 1
        g.signals.append(f"short, generic description ({len(text)} characters)")
    return g
