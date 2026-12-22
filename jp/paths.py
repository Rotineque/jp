"""Per-job output folders: out/{date}_{company}_{role}/."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from datetime import date
from pathlib import Path

from jp import OUT, db


def slug(s: str | None, n: int = 40) -> str:
    s = unicodedata.normalize("NFKD", s or "x").encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-")[:n].strip("-") or "x"


def job_dir(con: sqlite3.Connection, job: sqlite3.Row) -> Path:
    """The job's folder, created on first use and remembered in jobs.out_dir."""
    if job["out_dir"]:
        p = Path(job["out_dir"])
    else:
        p = OUT / f"{date.today().isoformat()}_{slug(job['company'], 30)}_{slug(job['role'])}_{job['job_id']}"
        db.update_job(con, job["job_id"], out_dir=str(p))
    p.mkdir(parents=True, exist_ok=True)
    return p
