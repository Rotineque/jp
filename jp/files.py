"""Names of the files that get sent out: "CV - <Name> - <Company> - <Role>.pdf".

Recruiters keep hundreds of files called CV.pdf; a descriptive name keeps packages apart. Only the PDFs that leave the machine get the long name — CV.md, the logs and
the scoring files keep their short names.
"""

from __future__ import annotations

import re
from pathlib import Path

from jp import persona

_ILLEGAL = re.compile(r'[<>:"\\|?*\x00-\x1f]')
_REQ_ID = re.compile(r"\b(?=[A-Z]*\d)[A-Z]{1,5}-?\d{4,}(?:-\d+)?\b")  # IRC308755, R0125643, JR-12345


def _clean(text: str | None, limit: int) -> str:
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text or "")  # jp's own notes, "(f/m/d)", "(Contract)"
    s = _REQ_ID.sub(" ", s)
    s = s.replace("/", ", ")
    s = _ILLEGAL.sub(" ", s)
    s = re.sub(r"\s+,", ",", re.sub(r"\s+", " ", s)).strip(" ,.-–—")
    s = re.sub(r",(\s*,)+", ",", s)
    if len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0].rstrip(" ,.-–—")
    return s


def deliverable(kind: str, company: str | None, role: str | None) -> str:
    """kind: 'CV' or 'Cover letter'. Returns a file name with .pdf."""
    parts = [kind, _clean(persona.name(), 60), _clean(company, 40), _clean(role, 70)]
    return " - ".join(p for p in parts if p) + ".pdf"


def _find(out: Path, kind: str, legacy: str) -> Path | None:
    named = sorted(out.glob(f"{kind} - {_clean(persona.name(), 60)} - *.pdf"), key=lambda p: p.stat().st_mtime, reverse=True)
    if named:
        return named[0]
    return out / legacy if (out / legacy).exists() else None


def cv_pdf(out: Path) -> Path | None:
    return _find(out, "CV", "CV.pdf")


def letter_pdf(out: Path) -> Path | None:
    return _find(out, "Cover letter", "cover_letter.pdf")


def retire_letters(out: Path) -> None:
    """Move letters of an earlier prep into superseded/, where `letter_pdf` (and so `jp apply`) does not look."""
    old = [*out.glob(f"Cover letter - {_clean(persona.name(), 60)} - *.pdf"), out / "cover_letter.pdf", out / "cover_letter.md"]
    for p in (p for p in old if p.exists()):
        (out / "superseded").mkdir(exist_ok=True)
        p.replace(out / "superseded" / p.name)


def place(src: Path, out: Path, kind: str, company: str | None, role: str | None) -> Path:
    """Move a freshly rendered PDF to its sendable name, removing earlier copies of that kind."""
    for old in out.glob(f"{kind} - {_clean(persona.name(), 60)} - *.pdf"):
        old.unlink()
    dest = out / deliverable(kind, company, role)
    src.replace(dest)
    return dest
