"""Render a CV from data/resume.yaml + a rac build profile.

rac supplies the model, validation and claim ranking (`rac.profile.apply_profile`).
Rendering is ours: rac's built-in template has no skill groups, results section,
languages or Polish headings, and its PDF path needs WeasyPrint (GTK on Windows).
HTML is printed to PDF by Playwright's Chromium; claims are trimmed lowest-score
first until the PDF fits the profile's page limit.

Every rendered line is a claim's text verbatim (or layout labels from cv_layout.yaml),
so the claims guard in tailor.py can check output against resume.yaml line by line.
`look="rac"` renders the same selection with rac's own HTML template, for comparison.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
from pathlib import Path

import yaml
from rac.graph import ResumeGraph
from rac.model import Claim, ConfidenceLevel, ResumeDocument, Visibility
from rac.profile import BuildProfile, apply_profile, load_build_profile

from jp import DATA, browser

RESUME = DATA / "resume.yaml"
LAYOUT = DATA / "cv_layout.yaml"
PROFILES = DATA / "profiles"

# Blocks that are part of every CV and never trimmed for length.
STRUCTURAL = {"headline", "header", "profile", "skills", "note", "education", "languages", "footer"}
SINGLE = {"headline", "header", "profile"}  # first match wins


def load_graph(path: Path = RESUME) -> ResumeGraph:
    # Not YamlStorageAdapter.load: it reads with the locale codepage (cp1252 on Windows) and mangles UTF-8.
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return ResumeGraph.build(ResumeDocument.model_validate(raw))


def load_profile(name_or_path: str | Path) -> BuildProfile:
    p = Path(name_or_path)
    if not p.suffix:
        p = PROFILES / f"{name_or_path}.yaml"
    return load_build_profile(p)


def section_of(claim: Claim) -> str:
    for t in claim.tags:
        if t.startswith("section:"):
            return t.split(":", 1)[1]
    return "experience" if claim.position_id else "independent"


def renderable(claim: Claim) -> bool:
    return claim.visibility == Visibility.PUBLIC and claim.confidence == ConfidenceLevel.VERIFIED


def employers(graph: ResumeGraph, claims) -> list[str]:
    """Names of the employers the given claims belong to: true facts a letter citing them may state."""
    by_pos = {p.id: p.organization_id for p in graph.document.positions}
    return sorted({graph.organizations_by_id[by_pos[c.position_id]].name for c in claims if c.position_id in by_pos})


def lang_of(profile: BuildProfile) -> str:
    return "pl" if "lang:en" in profile.filters.exclude_tags else "en"


def variant_of(profile: BuildProfile) -> str:
    for t in profile.filters.include_tags:
        if t.startswith("v:"):
            return t[2:]
    return profile.name


@dataclass
class Selection:
    """Claims chosen for one CV, in resume.yaml order, plus their rank scores."""
    graph: ResumeGraph
    profile: BuildProfile
    claims: list[Claim]
    scores: dict[str, float]
    dropped: list[Claim] = field(default_factory=list)
    order: dict[str, int] = field(default_factory=dict)  # display order: claim id -> position

    @property
    def lang(self) -> str:
        return lang_of(self.profile)

    @property
    def variant(self) -> str:
        return variant_of(self.profile)

    def by_section(self, section: str) -> list[Claim]:
        found = [c for c in self.claims if section_of(c) == section]
        return found[:1] if section in SINGLE else found

    def without(self, claim: Claim) -> "Selection":
        return Selection(self.graph, self.profile, [c for c in self.claims if c.id != claim.id],
                         self.scores, self.dropped + [claim], self.order)

    def with_back(self, claim: Claim) -> "Selection":
        claims = sorted(self.claims + [claim], key=lambda c: self.order[c.id])
        return Selection(self.graph, self.profile, claims, self.scores,
                         [c for c in self.dropped if c.id != claim.id], self.order)


def select(graph: ResumeGraph, profile: BuildProfile, overrides: dict[str, str] | None = None,
           *, by_score: bool = False, boost: dict[str, float] | None = None) -> Selection:
    """Profile filter + rank, keep only public+verified claims.

    `overrides` maps claim id → replacement text (tailor.py's rephrasings; already guard-checked).
    `by_score` orders bullets within each section/position by score (tailored CVs) instead of
    resume.yaml order; `boost` multiplies chosen claims' scores (tailor.py's emphasis picks).
    """
    ranked = apply_profile(graph, profile)
    scores = {c.id: s * (boost or {}).get(c.id, 1.0) for c, s in ranked}
    yaml_order = {c.id: i for i, c in enumerate(graph.document.claims)}
    if by_score:
        ids = sorted(yaml_order, key=lambda cid: (-scores.get(cid, 0.0), yaml_order[cid]))
        order = {cid: i for i, cid in enumerate(ids)}
    else:
        order = yaml_order
    chosen = sorted((c for c, _ in ranked if renderable(c)), key=lambda c: order[c.id])
    if overrides:
        chosen = [c.model_copy(update={"text": overrides[c.id]}) if c.id in overrides else c for c in chosen]
    return Selection(graph, profile, chosen, scores, order=order)


def trim_candidates(sel: Selection) -> list[Claim]:
    """Claims that may be dropped to fit the page limit, lowest score first.

    The best claim of every position is protected so no employer disappears from the history.
    """
    protected: set[str] = set()
    best: dict[str, Claim] = {}
    for c in sel.claims:
        if section_of(c) == "experience":
            cur = best.get(c.position_id)
            if cur is None or sel.scores.get(c.id, 0) > sel.scores.get(cur.id, 0):
                best[c.position_id] = c
    protected = {c.id for c in best.values()}
    pool = [c for c in sel.claims if section_of(c) not in STRUCTURAL and c.id not in protected]
    order = {c.id: i for i, c in enumerate(sel.claims)}
    # lowest score first; among equals drop the later (less prominent) bullet first
    return sorted(pool, key=lambda c: (sel.scores.get(c.id, 0), -order[c.id]))


# --------------------------------------------------------------------------- layout helpers

def _layout() -> dict:
    return yaml.safe_load(LAYOUT.read_text(encoding="utf-8"))


def _split_label(text: str) -> tuple[str | None, str]:
    head, sep, rest = text.partition(": ")
    if sep and len(head) <= 40:
        return head, rest
    return None, text


@dataclass
class Entry:
    org: str
    where: str
    dates: str
    title: str
    bullets: list[str]


def _entries(sel: Selection, lay: dict) -> tuple[list[Entry], Entry | None, str]:
    """Experience entries in layout order, the independent entry, and where it goes."""
    lang = sel.lang
    claims = sel.by_section("experience")
    entries: list[Entry] = []
    for pos_id, meta in lay["positions"].items():
        bullets = [c.text for c in claims if c.position_id == pos_id]
        if not bullets and not meta.get("always"):  # always: an employer without bullets still shows
            continue
        pos = next(p for p in sel.graph.document.positions if p.id == pos_id)
        org = sel.graph.organizations_by_id[pos.organization_id].name
        entries.append(Entry(
            org=meta.get("org_pl", org) if lang == "pl" else org,
            where=meta["where"][lang], dates=meta["dates"][lang],
            title=meta.get("title_pl", pos.title) if lang == "pl" else pos.title,
            bullets=bullets,
        ))
    ind = None
    ind_claims = sel.by_section("independent")
    if ind_claims:
        m = lay["independent"]
        ind = Entry(m["org"], m["where"], m["dates"], m["title"], [c.text for c in ind_claims])
    placement = lay["independent"]["placement"].get(sel.variant, lay["independent"]["placement"]["default"])
    return entries, ind, placement


def contact_line(sel: Selection, lay: dict, links: bool = True) -> list[str]:
    person = sel.graph.person
    bits = [lay["location_line"][sel.lang]] + [m.value for m in person.contact_methods]
    if links:
        shown = person.links if sel.variant in lay.get("all_links", ()) else person.links[:1]
        bits += [l.label for l in shown]
    return bits


# --------------------------------------------------------------------------- HTML (jp look)

CSS = """
@page { size: A4; margin: 13mm 15mm 12mm 15mm; }
* { box-sizing: border-box; }
body { font-family: Calibri, Carlito, 'Segoe UI', Arial, sans-serif; font-size: 10pt; line-height: 1.22;
       color: #111; margin: 0; }
h1 { font-size: 19pt; margin: 0; letter-spacing: 0.5px; }
.headline { font-size: 11pt; font-weight: bold; color: #1F3864; margin: 1px 0 3px; }
.contact { margin: 0; font-size: 9.5pt; }
h2 { font-size: 10.5pt; text-transform: uppercase; color: #1F3864; border-bottom: 1px solid #1F3864;
     margin: 9px 0 4px; padding-bottom: 1px; break-after: avoid; }
p { margin: 0 0 3px; }
ul { margin: 0 0 3px; padding-left: 14px; }
li { margin: 0 0 2px; break-inside: avoid; }
.entry { break-inside: avoid-page; }
.entry-head { display: flex; justify-content: space-between; font-weight: bold; margin-top: 5px; break-after: avoid; }
.entry-title { font-style: italic; margin: 0 0 1px; break-after: avoid; }
.note { font-style: italic; color: #333; }
.footer { font-size: 7.5pt; color: #555; margin-top: 8px; }
"""


def _label_html(text: str) -> str:
    label, rest = _split_label(text)
    return f"<b>{escape(label)}:</b> {escape(rest)}" if label else escape(text)


def head_left(org: str, where: str) -> str:
    """'Employer | Place', or just the employer when the CV gives no place."""
    return f"{org} | {where}" if where else org


def _entry_html(e: Entry) -> str:
    lis = "".join(f"<li>{escape(b)}</li>" for b in e.bullets)
    return (f'<div class="entry"><div class="entry-head"><span>{escape(head_left(e.org, e.where))}</span>'
            f'<span>{escape(e.dates)}</span></div><p class="entry-title">{escape(e.title)}</p>' + (f"<ul>{lis}</ul>" if lis else "") + "</div>")


def render_html(sel: Selection) -> str:
    lay = _layout()
    h = lay["headings"][sel.lang]
    person = sel.graph.person
    out = [f'<!doctype html><html lang="{sel.lang}"><head><meta charset="utf-8">'
           f"<title>{escape(person.name)} CV</title><style>{CSS}</style></head><body>",
           f"<h1>{escape(person.name.upper())}</h1>"]
    for c in sel.by_section("headline"):
        out.append(f'<p class="headline">{escape(c.text)}</p>')
    out.append(f'<p class="contact">{escape(" | ".join(contact_line(sel, lay)))}</p>')
    for c in sel.by_section("header"):
        out.append(f'<p class="contact">{escape(c.text)}</p>')
    for c in sel.by_section("profile"):
        out.append(f"<h2>{h['profile']}</h2><p>{escape(c.text)}</p>")
    if skills := sel.by_section("skills"):
        out.append(f"<h2>{h['skills']}</h2>" + "".join(f"<p>{_label_html(c.text)}</p>" for c in skills))
    if results := sel.by_section("result"):
        out.append(f"<h2>{h['result']}</h2><ul>" +
                   "".join(f"<li>{_label_html(c.text)}</li>" for c in results) + "</ul>")
    entries, ind, placement = _entries(sel, lay)
    if entries:
        out.append(f"<h2>{h['experience']}</h2>")
        for c in sel.by_section("note"):
            out.append(f'<p class="note">{escape(c.text)}</p>')
        for i, e in enumerate(entries):
            out.append(_entry_html(e))
            if ind and placement.startswith("after:") and i == 0:
                out.append(_entry_html(ind))
    if ind and placement == "section":
        out.append(f"<h2>{h['independent']}</h2>" + _entry_html(ind))
    if edu := sel.by_section("education"):
        out.append(f"<h2>{h['education']}</h2><ul>" + "".join(f"<li>{escape(c.text)}</li>" for c in edu) + "</ul>")
    if langs := sel.by_section("languages"):
        out.append(f"<h2>{h['languages']}</h2>" + "".join(f"<p>{escape(c.text)}</p>" for c in langs))
    for c in sel.by_section("footer"):
        out.append(f'<p class="footer">{escape(c.text)}</p>')
    out.append("</body></html>")
    return "\n".join(out)


def render_rac_html(sel: Selection) -> str:
    """Same claims through rac's built-in template (the 'rac look' for the trial)."""
    from rac.render.html import render_html as rac_html
    from rac.render.sections import build_resume_sections

    body = [c for c in sel.claims if section_of(c) not in ("headline", "header", "profile")]
    person = sel.graph.person.model_copy(update={
        "headline": next((c.text for c in sel.by_section("headline")), None),
        "summary": next((c.text for c in sel.by_section("profile")), None),
    })
    graph = ResumeGraph.build(sel.graph.document.model_copy(update={"person": person}))
    html = rac_html(build_resume_sections(graph, body))
    return html.replace("</style>", "@page { size: A4; margin: 14mm; } body { margin: 0 auto; font-size: 10pt; }</style>", 1)


# --------------------------------------------------------------------------- Markdown

def render_md(sel: Selection) -> str:
    lay = _layout()
    h = lay["headings"][sel.lang]
    person = sel.graph.person
    md = [f"# {person.name}", ""]
    md += [f"**{c.text}**" for c in sel.by_section("headline")] + [""]
    md += [" | ".join(contact_line(sel, lay)), ""]
    md += [c.text for c in sel.by_section("header")] + [""]
    for c in sel.by_section("profile"):
        md += [f"## {h['profile']}", "", c.text, ""]

    def labelled(text):
        label, rest = _split_label(text)
        return f"**{label}:** {rest}" if label else text

    if skills := sel.by_section("skills"):
        md += [f"## {h['skills']}", ""] + [labelled(c.text) + "\n" for c in skills]
    if results := sel.by_section("result"):
        md += [f"## {h['result']}", ""] + [f"- {labelled(c.text)}" for c in results] + [""]

    def entry(e: Entry):
        where = f" | {e.where}" if e.where else ""
        return [f"**{e.org}**{where} — **{e.dates}**", "", f"*{e.title}*", ""] + \
               [f"- {b}" for b in e.bullets] + [""]

    entries, ind, placement = _entries(sel, lay)
    if entries:
        md += [f"## {h['experience']}", ""] + [f"*{c.text}*\n" for c in sel.by_section("note")]
        for i, e in enumerate(entries):
            md += entry(e)
            if ind and placement.startswith("after:") and i == 0:
                md += entry(ind)
    if ind and placement == "section":
        md += [f"## {h['independent']}", ""] + entry(ind)
    if edu := sel.by_section("education"):
        md += [f"## {h['education']}", ""] + [f"- {c.text}" for c in edu] + [""]
    if langs := sel.by_section("languages"):
        md += [f"## {h['languages']}", ""] + [c.text for c in langs] + [""]
    md += [f"<sub>{c.text}</sub>" for c in sel.by_section("footer")]
    return "\n".join(md).rstrip() + "\n"


# --------------------------------------------------------------------------- PDF

class Printer:
    """One headless Chromium reused across the fit loop."""

    def __enter__(self):
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(**browser.options())
        self._page = self._browser.new_page()
        return self

    def pdf(self, html: str) -> bytes:
        self._page.set_content(html, wait_until="load")
        return self._page.pdf(format="A4", print_background=True, prefer_css_page_size=True)

    def __exit__(self, *exc):
        self._browser.close()
        self._pw.stop()


def page_count(pdf: bytes) -> int:
    from jp import pdfs

    return pdfs.page_count(pdf)


class PageLimitError(RuntimeError):
    pass


def fit(sel: Selection, printer: Printer, page_limit: int, look: str = "jp") -> tuple[Selection, bytes]:
    """Drop lowest-score claims until the PDF fits, then re-add any dropped claim that still fits.

    The back-fill matters because entries keep together across page breaks: one long drop can
    free half a page that a shorter, higher-scored bullet can use.
    """
    render = render_html if look == "jp" else render_rac_html
    while True:
        pdf = printer.pdf(render(sel))
        if page_count(pdf) <= page_limit:
            break
        pool = trim_candidates(sel)
        if not pool:
            raise PageLimitError(f"cannot fit {page_limit} page(s) even after trimming all optional claims")
        sel = sel.without(pool[0])
    for claim in sorted(sel.dropped, key=lambda c: -sel.scores.get(c.id, 0)):
        trial = sel.with_back(claim)
        trial_pdf = printer.pdf(render(trial))
        if page_count(trial_pdf) <= page_limit:
            sel, pdf = trial, trial_pdf
    return sel, pdf


@dataclass
class BuildResult:
    selection: Selection
    pages: int
    files: dict[str, Path]


def build(profile: BuildProfile | str | Path, out_dir: Path, *, graph: ResumeGraph | None = None,
          overrides: dict[str, str] | None = None, look: str = "jp", stem: str = "CV",
          by_score: bool = False, boost: dict[str, float] | None = None) -> BuildResult:
    graph = graph or load_graph()
    if not isinstance(profile, BuildProfile):
        profile = load_profile(profile)
    sel = select(graph, profile, overrides, by_score=by_score, boost=boost)
    out_dir.mkdir(parents=True, exist_ok=True)
    with Printer() as printer:
        sel, pdf = fit(sel, printer, profile.page_limit or 2, look)
    files = {"pdf": out_dir / f"{stem}.pdf", "md": out_dir / f"{stem}.md", "html": out_dir / f"{stem}.html"}
    files["pdf"].write_bytes(pdf)
    files["md"].write_text(render_md(sel), encoding="utf-8")
    files["html"].write_text(render_html(sel) if look == "jp" else render_rac_html(sel), encoding="utf-8")
    return BuildResult(sel, page_count(pdf), files)
