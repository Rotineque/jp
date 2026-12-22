"""Per-job CV (+ cover letter) from resume.yaml — handover §5.3.

1. Build a rac profile for the job: base variant (from scoring) + competency weights from the posting.
2. One LLM call proposes emphasis (which claims to lead with) and at most a few rephrasings that
   mirror the posting's exact terms. Each rephrasing must pass claims_guard.check_rewrite or it is
   dropped and the original claim text is used.
3. Render CV.pdf / CV.md (2 pages), then claims_guard.check_cv_md on the result — a failure stops prep.
4. Cover letter only when the posting/form asks (or --letter): ≤ 300 words, every sentence grounded in
   cited claims, checked by claims_guard.check_letter (one retry with the problems fed back).
"""

from __future__ import annotations

import json
import re
import sqlite3
import tempfile
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

from pydantic import BaseModel, Field
from rac.profile import BuildProfile

from jp import claims_guard, db, files, llm, persona
from jp.cv import build as build_cv
from jp.cv import employers, load_graph, load_profile, renderable, section_of
from jp.paths import job_dir
from jp.resume_rules import is_confidential
from jp.score import Assessment, applicant

MAX_REWRITES = 8
EMPHASIS_BOOST = 1.6
LANGUAGES = {"en": "English", "pl": "Polish", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian",
             "nl": "Dutch", "pt": "Portuguese"}


class GuardError(RuntimeError):
    pass


def profile_for_job(base: BuildProfile, posting: str, graph) -> tuple[BuildProfile, dict[str, float]]:
    """Weight competencies by how often their name/aliases appear in the posting."""
    low = posting.lower()
    weights = {}
    for comp in graph.document.competencies:
        hits = sum(len(re.findall(rf"(?<![a-z]){re.escape(t.lower())}(?![a-z])", low))
                   for t in (comp.name, *comp.aliases))
        if hits:
            weights[comp.name] = round(1.0 + 0.3 * min(hits, 4), 2)
    return base.model_copy(update={"name": f"{base.name}-job", "weights": weights}), weights


class Rewrite(BaseModel):
    claim_id: str
    text: str = Field(description="the rephrased claim; same facts, posting's wording where truthful")
    why: str


class Tailoring(BaseModel):
    emphasis: list[str] = Field(description="up to 6 claim ids that best answer this posting, best first")
    rewrites: list[Rewrite] = Field(description=f"at most {MAX_REWRITES} rephrasings; empty is fine")


class Letter(BaseModel):
    greeting: str
    paragraphs: list[str] = Field(description="4-5 short paragraphs: role → strongest matching proof → honest gap framing → logistics → close")
    sign_off: str
    cited_claim_ids: list[str] = Field(description="every claim id the letter relies on")


@dataclass
class Prepared:
    out_dir: Path
    files: dict[str, Path]
    accepted: dict[str, str] = field(default_factory=dict)
    rejected: list[tuple[str, str, list[str]]] = field(default_factory=list)
    weights: dict[str, float] = field(default_factory=dict)
    letter_problems: list[str] = field(default_factory=list)


def load_assessment(out: Path) -> Assessment | None:
    p = out / "score.json"
    return Assessment.model_validate_json(p.read_text(encoding="utf-8")) if p.exists() else None


def _claims_block(claims) -> str:
    return "\n".join(f"[{c.id}] ({section_of(c)}) {c.text}" for c in claims)


def guard_rewrites(t: Tailoring, by_id: dict) -> tuple[dict[str, str], list[tuple[str, str, list[str]]]]:
    accepted, rejected = {}, []
    for r in t.rewrites[:MAX_REWRITES]:
        c = by_id.get(r.claim_id)
        if c is None:
            rejected.append((r.claim_id, r.text, ["unknown claim id"]))
            continue
        r.text = re.sub(r"\s+", " ", r.text.replace("**", "")).strip()  # one CV line; markdown would not match CV.md
        if r.text == c.text.strip():
            continue
        probs = claims_guard.check_rewrite(c.text, r.text, confidential=is_confidential(c.position_id),
                                           section=section_of(c))
        if probs:
            rejected.append((r.claim_id, r.text, probs))
        else:
            accepted[r.claim_id] = r.text
    return accepted, rejected


def write_letter(job: sqlite3.Row, a: Assessment | None, claims, app: dict, lang: str, out: Path) -> tuple[Path | None, list[str]]:
    by_id = {c.id: c for c in claims}
    availability = app["availability"]
    language = LANGUAGES.get(lang, "English")
    me = persona.get()
    feedback = ""
    for attempt in range(3):
        prompt = f"""<posting company="{job['company']}" role="{job['role']}">
{(job['posting_text'] or '')[:15000]}
</posting>
<claims>
{_claims_block(claims)}
</claims>
<availability>{availability}</availability>
<work_rights>{me['work_rights']}</work_rights>
<gaps_from_scoring>{', '.join(a.missing_must_haves) if a else 'unknown'}</gaps_from_scoring>
{feedback}"""
        letter = llm.structured(persona.prompt("letter", language=language), prompt, Letter)
        body = "\n\n".join(letter.paragraphs)
        cited = [by_id[i].text for i in letter.cited_claim_ids if i in by_id]
        extra = [job["company"] or "", job["location"] or "", availability,
                 me["name"], me["letter_words"] or me["work_rights"], letter.greeting,
                 *employers(load_graph(), [by_id[i] for i in letter.cited_claim_ids if i in by_id])]
        problems = (claims_guard.check_letter(body, cited, extra, context=[job["role"] or ""])
                    + claims_guard.check_frame(letter.greeting, letter.sign_off, me["name"]))
        if not problems:
            break
        feedback = "<previous_attempt_rejected>\n" + "\n".join(problems) + "\nFix these.\n</previous_attempt_rejected>"
    sign = letter.sign_off.strip()
    if me["name"].split()[0] not in sign:
        sign += "\n" + me["name"]
    md = f"{letter.greeting}\n\n{body}\n\n{sign}\n"
    (out / "cover_letter.md").write_text(md, encoding="utf-8")
    if problems:
        (out / "cover_letter.md").write_text("<!-- CLAIMS GUARD FAILED — do not send as is:\n" +
                                             "\n".join(problems) + "\n-->\n\n" + md, encoding="utf-8")
        return None, problems
    html = ("<!doctype html><html><head><meta charset='utf-8'><style>@page{size:A4;margin:25mm}"
            "body{font-family:Calibri,'Segoe UI',Arial,sans-serif;font-size:11pt;line-height:1.4}</style></head><body>"
            + "".join(f"<p>{escape(p)}</p>" for p in [letter.greeting, *letter.paragraphs])
            + f"<p>{escape(sign).replace(chr(10), '<br>')}</p></body></html>")
    from jp.cv import Printer

    with Printer() as pr:
        (out / "cover_letter.pdf").write_bytes(pr.pdf(html))
    return files.place(out / "cover_letter.pdf", out, "Cover letter", job["company"], job["role"]), []


def prepare(con: sqlite3.Connection, job_id: int, *, letter: bool | None = None, variant: str | None = None) -> Prepared:
    job = db.get_job(con, job_id)
    out = job_dir(con, job)
    a = load_assessment(out)
    lang = a.language if a else "en"
    if not variant:  # one the person asked for wins
        variant = persona.variant_for(lang, job["cv_variant"] or (a.cv_variant if a else persona.get()["default_variant"]))
    graph = load_graph()
    base = load_profile(variant)
    profile, weights = profile_for_job(base, job["posting_text"] or "", graph)

    from jp.cv import select
    base_sel = select(graph, profile, by_score=True)
    by_id = {c.id: c for c in base_sel.claims}
    prompt = f"""<posting company="{job['company']}" role="{job['role']}">
{(job['posting_text'] or '')[:20000]}
</posting>
<posting_terms>{', '.join(a.posting_keywords) if a else ''}</posting_terms>
<claims>
{_claims_block(base_sel.claims)}
</claims>"""
    t = llm.structured(persona.prompt("tailor"), prompt, Tailoring)
    accepted, rejected = guard_rewrites(t, by_id)
    boost = {cid: EMPHASIS_BOOST for cid in t.emphasis if cid in by_id}

    # Built aside and moved in only once the guard passes: a rejected CV must never sit where `jp apply` would attach it.
    with tempfile.TemporaryDirectory(dir=out, prefix="_build_", ignore_cleanup_errors=True) as tmp:
        res = build_cv(profile, Path(tmp), graph=graph, overrides=accepted, by_score=True, boost=boost)
        md = res.files["md"].read_text(encoding="utf-8")
        problems = claims_guard.check_cv_md(md, graph, accepted)
        if problems:
            raise GuardError("CV failed the claims guard:\n" + "\n".join(problems))
        res.files["md"] = res.files["md"].replace(out / "CV.md")
        res.files["pdf"] = files.place(res.files["pdf"], out, "CV", job["company"], job["role"])
    files.retire_letters(out)  # an earlier letter belongs to the earlier CV; if this one fails, none may be attached

    prepared = Prepared(out, {k: v for k, v in res.files.items() if k != "html"}, accepted, rejected, weights)
    want_letter = letter if letter is not None else bool(a and a.cover_letter_requested)
    if want_letter:
        pdf, probs = write_letter(job, a, res.selection.claims, applicant(), lang, out)
        prepared.letter_problems = probs
        if pdf:
            prepared.files["letter"] = pdf

    log = [f"# Tailoring log — job #{job_id}", "", f"- Base variant: {variant} ({lang})",
           f"- Pages: {res.pages}; claims rendered: {len(res.selection.claims)}; trimmed: "
           f"{', '.join(c.id for c in res.selection.dropped) or 'none'}",
           f"- Emphasis: {', '.join(boost) or 'none'}",
           f"- Posting weights: {json.dumps(weights, ensure_ascii=False)}", "",
           "## Accepted rephrasings", *([f"- `{k}`: {v}" for k, v in accepted.items()] or ["- none"]), "",
           "## Rejected by the claims guard", *([f"- `{k}`: {v}\n  - " + "; ".join(p) for k, v, p in rejected] or ["- none"]), "",
           f"## Claims guard on CV.md: PASS", ""]
    if want_letter:
        log += [f"## Cover letter: {'PASS' if not prepared.letter_problems else 'FAILED — ' + '; '.join(prepared.letter_problems)}", ""]
    (out / "tailor_log.md").write_text("\n".join(log), encoding="utf-8")
    db.update_job(con, job_id, cv_variant=variant)
    return prepared
