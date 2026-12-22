"""Fit score 0–100 + SKIP/REVIEW/APPLY, with the reasoning written to score.md.

Two stages:
1. `rules()` — deterministic deal-breakers switched on in persona.yaml `rules` (coding-as-main-job
   titles, mandatory degree without "or equivalent", clearance), pay below the floor, and flags
   (mandatory PRINCE2/PMP certificate). A hard deal-breaker → SKIP without spending an LLM call.
2. `assess()` — one LLM call with the posting + the renderable resume claims + preferences.
   The model may add deal-breakers the regexes can't see (e.g. "you will write Python daily").

Alert-card jobs (LinkedIn alerts without the description) are capped at REVIEW: the call is
made on title/company/location only and score.md says to paste the full text.
"""

from __future__ import annotations

import os
import re
import sqlite3
from typing import Literal

import yaml
from pydantic import BaseModel, Field, create_model

from jp import DATA, db, ghost, llm, persona, rate
from jp.cv import load_graph, renderable, section_of
from jp.paths import job_dir

APPLY_AT, REVIEW_AT = 70, 50

CODING_TITLE = re.compile(
    r"\b(software|backend|back-end|front-?end|full[- ]?stack|data|ml|machine learning|ai|devops|platform|"
    r"site reliability|sre|security|network|cloud|research|mobile|ios|android|qa|test|automation|infrastructure)\s+"
    r"engineer\b|\bdeveloper\b|\bprogrammer\b|\bengineer,\s|\bswe\b|\bmember of technical staff\b"
    r"|\bprogramist\w+|\binżynier\s+(?:oprogramowania|devops|sieci|danych)", re.I)
# "Technical Program Manager, Developer Platform" manages; it does not code
MANAGES = re.compile(r"\b(?:program(?:me)?|project|delivery|release|transition|implementation|rollout|portfolio)\s+"
                     r"(?:manager|management|lead|director)\b|\bbusiness developer\b|\bkierownik projekt", re.I)
_DEGREE = (r"(?:\bdegree\b(?!\s+of\b)|\bbachelor(?:['’]?s)?\b|\bmaster['’]?s\b|\bmaster\s+(?:degree|in)\b|\bBSc\b|\bMSc\b"
           r"|wykształceni\w+ wyższ\w+)")
DEGREE_REQUIRED = re.compile(
    rf"{_DEGREE}[^.\n]{{0,80}}\b(?:required|mandatory|must|wymagan\w+)"
    rf"|\b(?:required|must have|must hold|must possess|wymagan\w+)[^.\n]{{0,40}}{_DEGREE}", re.I)
DEGREE_OPTIONAL = re.compile(
    r"\b(?:no|not|isn['’]t|nie)\b[^.\n]{0,30}(?:degree|required|mandatory|necessary|needed|wymagan)|preferred|a plus|nice to have|"
    r"desirable|an asset|advantage|mile widzian|atutem", re.I)
EQUIVALENT = re.compile(r"or (?:an? |the )?(?:equivalent|comparable|similar)|equivalent (?:\w+ )?(?:experience|combination)|in lieu of|"
                        r"or (?:\w+ )?(?:relevant|work|professional|practical) experience|lub (?:równoważn|doświadczeni)", re.I)


def degree_required(text: str) -> bool:
    """A sentence demands a degree, and neither it nor the next one accepts experience instead. "Or equivalent" elsewhere in
    the posting (a certificate, a tool) says nothing about the degree."""
    parts = [p for p in re.split(r"(?<=[.;!?])\s+|\n+", text) if p.strip()]
    return any(DEGREE_REQUIRED.search(p) and not DEGREE_OPTIONAL.search(p) and not EQUIVALENT.search(p)
               and not (i + 1 < len(parts) and EQUIVALENT.search(parts[i + 1])) for i, p in enumerate(parts))


CERT_REQUIRED = re.compile(
    r"\b(PRINCE2|PMP)\b[^.\n]{0,60}\b(required|mandatory|must)|\b(required|must have|must hold)[^.\n]{0,40}\b(PRINCE2|PMP)", re.I)
CLEARANCE = r"(?:TS/SCI|Top Secret|Secret|SC|DV|security) clearance"
CLEARANCE_REQUIRED = re.compile(
    rf"\b(?:active|current)\s+(?:\w+\s+){{0,3}}{CLEARANCE}|{CLEARANCE}[^.\n]{{0,40}}\b(?:is\s+)?required|"
    rf"\bmust\s+(?:have|hold|possess)\s+(?:an?\s+)?(?:active\s+)?(?:\w+\s+){{0,2}}{CLEARANCE}", re.I)
CLEARANCE_NOT_NEEDED = re.compile(r"clearance[^.\n]{0,20}\bnot\b[^.\n]{0,12}(?:required|needed|necessary)|\bno\b[^.\n]{0,20}clearance", re.I)
ABLE_TO_OBTAIN = re.compile(r"(?:able|eligible|ability|eligibility)\s+(?:to\s+(?:obtain|get|hold)|for)", re.I)


def applicant() -> dict:
    path = DATA / "applicant.yaml"
    if not path.exists():
        path = DATA / "applicant.example.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _pay_problems(text: str, app: dict) -> list[str]:
    """Contract pay under the floor. One posting may state several rates (UoP and B2B, junior and senior): only when even
    the best one is under the floor is it a deal-breaker."""
    floor = app["pay"].get("contract_floor")
    best = None
    for r in rate.find_all(text) if floor else []:
        if r.employment or r.currency not in ("PLN", "EUR"):
            continue
        per_day = r.high * (rate.HOURS_PER_DAY if r.unit == "hour" else 1)
        need = floor["pln_per_hour"] * rate.HOURS_PER_DAY if r.currency == "PLN" else floor["eur_per_day"]
        if best is None or per_day / need > best[0]:
            best = (per_day / need, r)
    if best is None or best[0] >= 1:
        return []
    r = best[1]
    limit = f"{floor['pln_per_hour']} PLN/h" if r.currency == "PLN" else f"€{floor['eur_per_day']}/day"
    return [f"{'day' if r.unit == 'day' else 'contract'} rate {r.text} is under the {limit} floor"]


def _below_minimum(text: str, app: dict) -> tuple[bool, str] | None:
    """(certain, message) when stated pay misses `pay.minimum` {amount, currency, per}; None when it is fine or unknown."""
    want = app["pay"].get("minimum")
    pay = rate.find(text) if want and want.get("amount") else None
    ok = pay.meets(want["amount"], want["currency"], want["per"]) if pay else True
    if ok:
        return None
    return ok is False, f"stated pay '{pay.text}' looks lower than your minimum of {want['amount']:,.0f} {want['currency']} per {want['per']}"


def rules(role: str, text: str, app: dict) -> tuple[list[str], list[str], list[str]]:
    """Return (deal_breakers, flags, strong_signals_found)."""
    breakers, flags = [], []
    r = persona.rules()
    if r["coding_titles"] and CODING_TITLE.search(role or "") and not MANAGES.search(role):
        breakers.append(f"title '{role}' is a hands-on engineering/developer role")
    breakers += _pay_problems(text, app)
    low_pay = _below_minimum(text, app)
    if low_pay:
        (breakers if low_pay[0] else flags).append(low_pay[1])
    if r["degree"] and degree_required(text):
        breakers.append("requires a degree with no 'or equivalent experience'")
    if CERT_REQUIRED.search(text):
        flags.append(f"PRINCE2/PMP certificate stated as mandatory ({r['certificate_note']})")
    m = CLEARANCE_REQUIRED.search(text)
    if m and CLEARANCE_NOT_NEEDED.search(text[max(0, m.start() - 40): m.end() + 40]):
        m = None
    elif m:
        window = text[max(0, m.start() - 80): m.end() + 80]
        if ABLE_TO_OBTAIN.search(window):
            flags.append(f"security clearance must be obtainable ('{m.group(0)}') — {r['clearance_note']}")
        else:
            (breakers if r["clearance"] == "break" else flags).append(
                f"requires an active security clearance ('{m.group(0)}')")
    else:
        m = re.search(rf"{ABLE_TO_OBTAIN.pattern}[^.\n]{{0,40}}{CLEARANCE}", text, re.I)
        if m:
            flags.append(f"security clearance must be obtainable ('{m.group(0)}') — {r['clearance_note']}")
    low = text.lower()
    found = [s for s in r["signals"] if s.lower() in low]
    return breakers, flags, found


class Assessment(BaseModel):
    score: int = Field(description="0-100 honest fit for the candidate, see rubric")
    decision: Literal["APPLY", "REVIEW", "SKIP"]
    matched: list[str] = Field(description="posting requirements the candidate clearly meets, with the resume evidence in a few words")
    missing_must_haves: list[str] = Field(description="explicit must-haves the candidate does not meet or cannot evidence")
    deal_breakers: list[str] = Field(description="only true deal-breakers per the rules; empty if none")
    flags: list[str] = Field(description="things to check before applying (cert requirements, location, pay unknown…)")
    cv_variant: str = Field(description="best base CV")
    language: str = Field(description="language of the application (the posting's own language; en when unsure)")
    cover_letter_requested: bool
    posting_keywords: list[str] = Field(description="8-15 exact terms from the posting worth mirroring if truthful (ATS)")
    reasoning: str = Field(description="4-8 sentences: why this score, plainly")


def assessment_model() -> type[Assessment]:
    """Assessment limited to this person's CV variants and languages."""
    p = persona.get()
    f = Assessment.model_fields
    return create_model("Assessment", __base__=Assessment,
                        cv_variant=(Literal[tuple(p["variants"])], Field(description=f["cv_variant"].description)),
                        language=(Literal[tuple(p["languages"])], Field(description=f["language"].description)))


def resume_context() -> str:
    graph = load_graph()
    lines = []
    for c in graph.document.claims:
        if renderable(c) and "lang:pl" not in c.tags and section_of(c) not in ("footer", "header"):
            lines.append(f"- [{section_of(c)}] {c.text}")
    return "\n".join(lines)


def score_model() -> str:
    """JP_SCORE_MODEL overrides the scoring model (e.g. claude-sonnet-5-6 for a cheaper bulk pass)."""
    return os.environ.get("JP_SCORE_MODEL") or llm.MODEL


def assess(job: sqlite3.Row, app: dict, resume: str, rule_breakers, rule_flags) -> Assessment:
    prefs = yaml.safe_dump({k: app[k] for k in ("location", "work_rights", "work_mode", "contract_types", "travel", "pay")},
                           allow_unicode=True, sort_keys=False)
    note = "" if job["full_text"] else (
        "\nNOTE: only the alert card is available (title, company, location) — no description. "
        "Score on that alone, cap the decision at REVIEW, and say the full text is needed.")
    prompt = f"""<posting company="{job['company']}" role="{job['role']}" location="{job['location'] or ''}">
{(job['posting_text'] or '')[:30000]}
</posting>
{note}
<candidate_resume_claims>
{resume}
</candidate_resume_claims>

<candidate_preferences>
{prefs}</candidate_preferences>

Rule-based checks already found — deal-breakers: {rule_breakers or 'none'}; flags: {rule_flags or 'none'}.
Assess the fit."""
    return llm.structured(persona.prompt("score"), prompt, assessment_model(), model=score_model())


def decide(score: int, breakers: list[str], full_text: bool, ghost_high: bool = False, model: str | None = None) -> str:
    """High ghost-posting risk caps APPLY at REVIEW: a human looks before a package is built. So does a model that gave a
    high score but did not say APPLY (e.g. "REVIEW at most" for a permanent relocation)."""
    if breakers:
        return "SKIP"
    d = "APPLY" if score >= APPLY_AT else "REVIEW" if score >= REVIEW_AT else "SKIP"
    return "REVIEW" if d == "APPLY" and (not full_text or ghost_high or model in ("REVIEW", "SKIP")) else d


def write_score_md(path, job, a: Assessment | None, decision: str, score: int, breakers, flags, signals,
                   g: ghost.Ghost | None = None) -> None:
    lines = [f"# {decision} · {score}/100 — {job['role']} at {job['company']}", "",
             f"- Job #{job['job_id']} · {job['location'] or 'location n/a'} · source {job['source']}",
             f"- URL: {job['apply_url'] or job['url'] or 'n/a'}", ""]
    if not job["full_text"]:
        lines += ["> Only the alert card was available. Paste the full posting with "
                  f"`jp add --paste --url {job['url']}` and re-run `jp score {job['job_id']}`.", ""]
    if breakers:
        lines += ["## Deal-breakers", *[f"- {b}" for b in breakers], ""]
    if flags:
        lines += ["## Flags", *[f"- {f}" for f in flags], ""]
    if g and g.signals:
        lines += [f"## Ghost-posting risk: {g.level}", *[f"- {s}" for s in g.signals], ""]
    if a:
        lines += ["## Why", a.reasoning, "",
                  "## Matched", *[f"- {m}" for m in a.matched], "",
                  "## Missing must-haves", *([f"- {m}" for m in a.missing_must_haves] or ["- none"]), "",
                  f"## For prep\n- CV variant: **{a.cv_variant}** ({a.language})",
                  f"- Cover letter requested: {'yes' if a.cover_letter_requested else 'no'}",
                  f"- Posting terms to mirror (if true): {', '.join(a.posting_keywords)}", ""]
    else:
        lines += ["No LLM assessment: a rule deal-breaker already decided this.", ""]
    lines += [f"_Strong-fit signals in the text: {', '.join(signals) or 'none'}_", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def score_job(con: sqlite3.Connection, job_id: int, *, app=None, resume=None, force_llm=False) -> tuple[str, int]:
    job = db.get_job(con, job_id)
    app = app or applicant()
    breakers, flags, signals = rules(job["role"] or "", job["posting_text"] or "", app)
    g = ghost.assess(con, job)
    if g.talent_pool:
        breakers.append(g.signals[0])
    a = None
    if not breakers or force_llm:
        a = assess(job, app, resume or resume_context(), breakers, flags)
        breakers = breakers + a.deal_breakers
        flags = flags + [f for f in a.flags if f not in flags]
        score = a.score
    else:
        score = 10
    decision = decide(score, breakers, bool(job["full_text"]), g.level == "high", a.decision if a else None)
    out = job_dir(con, job)
    write_score_md(out / "score.md", job, a, decision, score, breakers, flags, signals, g)
    if a:
        (out / "score.json").write_text(a.model_dump_json(indent=2), encoding="utf-8")
    else:
        (out / "score.json").unlink(missing_ok=True)  # an older assessment would steer a later prep
    fields = {"score": score, "decision": decision}
    if a:
        fields["cv_variant"] = persona.variant_for(a.language, a.cv_variant)
    if job["status"] in ("new", "review", "apply") or job["status"] == "skip" and not db.skipped_by_hand(con, job_id):
        fields["status"] = decision.lower()
    db.update_job(con, job_id, **fields)
    return decision, score
