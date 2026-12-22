"""Pre-fill an application form in a visible browser and stop before Submit (hard rule 2).

- Headed Chromium, persistent profile in .browser-profile/ (ATS sign-ins survive), normal speed,
  no stealth, no randomised delays.
- Fields are matched by their label text and filled from data/applicant.yaml; the CV and cover letter PDFs
  are attached to file inputs labelled resume/CV/cover letter.
- Free-text questions get a draft answer (resume claims only, claims-guarded) written to answers.md,
  pasted in and highlighted yellow. Questions jp must not answer (EEO, salary when unset, anything
  unrecognised) are highlighted orange and left empty.
- jp never clicks submit/send/apply/next: every click goes through `safe_click`, which refuses them.
  While jp fills, the page's forms cannot submit themselves either (BLOCK_SUBMIT).
  Multi-page forms (Workday): the person clicks Next, then asks for the next page to be filled.
- CAPTCHA, a sign-in wall, or an unknown layout → stop and hand over.
- LinkedIn Easy Apply is never automated (hard rule 1).
"""

from __future__ import annotations

import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field

from jp import ROOT, browser, claims_guard, db, files, llm, persona
from jp.paths import job_dir
from jp.score import applicant

PROFILE_DIR = ROOT / ".browser-profile"
YELLOW = "outline: 3px solid #f5c400; background: #fff7c2;"
ORANGE = "outline: 3px solid #ff8c00; background: #ffe6cc;"

SUBMIT_WORDS = re.compile(r"\b(submit|send|apply|finish|complete|confirm|next|continue|save and continue|review|"
                          r"wyślij|aplikuj|zatwierdź|dalej)\b", re.I)
CAPTCHA = "iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile'], .g-recaptcha, .h-captcha, .cf-turnstile"
LOGIN = "input[type='password']"
SENSITIVE = re.compile(r"gender|\bsex\b|\brace\b|racial|ethnic|hispanic|latin[ox]|veteran|disabilit|pronoun|sexual|religio|birth|"
                       r"\bage\b(?! group of)|how old|marital|nationalit|citizenship|criminal|convict|health condition|pregnan|"
                       r"social security|\bssn\b|pesel|\bnip\b|tax id|passport|national id|bank (?:account|details)|iban|password|"
                       r"obywatelstw|narodowoś|stan cywilny|urodzeni|niepełnospraw|karaln", re.I)


class HandOver(RuntimeError):
    """Stop automation; the person takes over in the open browser."""


def detect_ats(url: str) -> str:
    host = url.lower()
    for key, name in (("greenhouse", "greenhouse"), ("lever.co", "lever"), ("ashbyhq", "ashby"),
                      ("myworkdayjobs", "workday"), ("workday", "workday"), ("smartrecruiters", "smartrecruiters"),
                      ("teamtailor", "teamtailor"), ("personio", "personio"), ("linkedin.com", "linkedin"),
                      ("himalayas.app", "himalayas"), ("realworkfromanywhere.com", "rwfa")):
        if key in host:
            return name
    return "unknown"


def application_url(job: sqlite3.Row) -> str:
    url = job["apply_url"] or job["url"]
    ref = (job["source_ref"] if "source_ref" in job.keys() else "") or ""
    if ref.startswith("gh:") and ref.count(":") == 2 and "greenhouse" not in (url or ""):
        # company career sites (e.g. careers.example.com) embed Greenhouse in an iframe; use the hosted form
        _, slug, gh_id = ref.split(":")
        url = f"https://job-boards.greenhouse.io/{slug}/jobs/{gh_id}"
    if not url:
        raise HandOver("no application URL stored for this job")
    if detect_ats(url) == "greenhouse" and "#app" not in url:
        url += "#app"
    return url


# --------------------------------------------------------------------------- field mapping

@dataclass
class Field_:
    label: str
    kind: str          # text, email, tel, textarea, file, select, checkbox, radio
    handle: object     # playwright ElementHandle
    required: bool = False


UNSET = object()  # recognised field whose answer applicant.yaml leaves empty → the person fills it

# "Referral email", "Name of current employer", "Country of citizenship": the same words, but not about the applicant's own contact data
NOT_OWN = re.compile(r"\breferr|referee|reference|manager|recruiter|emergency|employer|company|organi[sz]ation|school|universit|citizen|"
                     r"birth|previous|most recent|last job|experience|subscribe|newsletter|spouse|middle|extension|device|\bcode\b", re.I)
ESSAY = re.compile(r"^(?:do|does|did|have|has|are|is|can|could|would|will|describe|tell|explain|why|how (?:would|do|many)|czy)\b", re.I)


def standard_value(label: str, app: dict):
    """Value for a recognised standard field; UNSET if recognised but empty; None if not recognised."""
    l = label.lower().replace("_", " ").strip()  # "first_name" when the page has no label
    first, last = app["name"]["first"], app["name"]["last"]
    links = app["links"]

    def match(rules):
        for pat, val in rules:
            if re.search(pat, l):
                return val if val else UNSET
        return None

    found = match([(r"how did you (?:hear|find|learn)|where did you (?:hear|find|see)|^source$|skąd (?:wiesz|dowiedzia)",
                    app["answers"].get("how_did_you_hear"))])
    if found is not None:
        return found
    if NOT_OWN.search(l):
        return None
    if re.search(r"relocat", l):
        return None if re.search(r"assist|package|support|cost", l) else app["answers"].get("willing_to_relocate") or UNSET
    found = match([
        (r"when (?:can|could|would) you (?:be able to )?start|notice period|^(?:\w+ ){0,2}start date|^(?:your )?availability|"
         r"okres wypowiedzenia|^dostępność|data rozpoczęcia", app.get("notice_period")),
        (r"\b(?:salary|compensation|remuneration|wynagrodzeni\w*|stawk\w*)\b|oczekiwania finansowe|\bpay (?:expectation|range)|"
         r"\b(?:hourly|daily|day|desired|expected|contract) rate\b|^rate\b", app["pay"].get("expected_salary_answer")),
        (r"^where are you (?:currently )?(?:based|located|living)|in which city", f"{app['location']['city']}, {app['location']['country']}"),
    ])
    if found is not None:
        return found
    if ESSAY.search(l) or len(l.split()) > 9:  # a question, not a contact field ("experience with mobile apps?")
        return None
    return match([
        (r"first (?:and|&) last name|imię i nazwisko|\bfull (?:legal )?name", f"{first} {last}"),
        (r"\b(?:first|given|fore)[ -]?name|^imię\b", first),
        (r"\b(?:last|family|sur)[ -]?name|\bnazwisko\b", last),
        (r"^(?:legal |your |candidate )?name\b(?! of)|\byour name\b", f"{first} {last}"),
        (r"\be-?mail\b", app["email"]),
        (r"\bphone\b|\btelephone\b|^mobile\b|\bmobile (?:number|phone)|telefon", app["phone"]),
        (r"linkedin", links.get("linkedin")),
        (r"\bgithub\b", links.get("github")),
        (r"\bwebsite\b|\bportfolio\b", links.get("website") or links.get("github")),
        (r"\bcity\b|^(?:your |current )?location\b|^miasto|^lokalizacja", f"{app['location']['city']}, {app['location']['country']}"),
        (r"^country\b|country of residence|which country|^kraj\b", app["location"]["country"]),
    ])


def _regions(label: str) -> set[str]:
    """Regions a work-rights question names. "US" only in capitals: "eligible to work with us" is not about America."""
    l, out = label.lower(), set()
    if re.search(r"\b(?:eu|eea|european?|europe|poland|polish|polsce|polska|ue)\b", l):
        out.add("EU")
    if re.search(r"united states|\busa\b|\bamerica\b|\bu\.s\.", l) or (re.search(r"\bUS\b", label) and not label.isupper()):
        out.add("US")
    if re.search(r"\buk\b|united kingdom|britain|england|scotland|london", l):
        out.add("UK")
    if re.search(r"\b(?:canada|australia|switzerland|india|singapore|uae|japan)\b", l):
        out.add("other")
    return out


def authorisation_choice(label: str, options: list[str], app: dict) -> str | None:
    """Pick Yes/No for work-authorisation and sponsorship questions about the EU/Poland or the US.

    A wrong answer here is a false statement to an employer, so anything unusual returns None and the person answers:
    several regions at once, the UK (status there may be unconfirmed), clearance, citizenship, "restricted from"."""
    l = label.lower()
    regions = _regions(label)
    if len(regions) != 1 or re.search(r"clearance|citizen|restrict|prohibit|prevent|\bnot\b|unable", l) or (
            re.search(r"visa (?:type|status)", l) and "sponsor" not in l):
        return None
    needs = app["work_rights"]["needs_sponsorship"].get(regions.pop()) if regions <= {"EU", "US"} else None
    if needs is None:
        return None
    authorised = re.search(r"authori[sz]|right to work|eligible|legally|(?:can|able to) (?:you )?(?:legally )?work", l)
    if re.search(r"without\b.{0,40}\bsponsor", l):
        want = "no" if needs else "yes"
    elif "sponsor" in l:
        if authorised and not re.search(r"\b(?:requir|need)\w*\b.{0,60}sponsor", l) or re.match(r"are you (?:\w+ )?(?:authori|eligible)", l):
            return None  # two questions in one
        want = "yes" if needs else "no"
    elif authorised:
        want = "no" if needs else "yes"
    else:
        return None
    hits = [o for o in options if re.match(rf"\s*{want}\b", o, re.I)]
    return hits[0] if len(hits) == 1 else None  # "Yes, as a citizen" / "Yes, with a visa": the person picks


# --------------------------------------------------------------------------- free-text answers

class Answers(BaseModel):
    answers: list[str] = Field(description="one answer per question, same order; ≤ 150 words each")
    cited_claim_ids: list[str]


YOURS = "[Your answer]"  # what the model (or the guard) leaves for the person


def draft_answers(job: sqlite3.Row, questions: list[str], out: Path) -> list[str]:
    from jp.cv import employers, load_graph, renderable

    graph = load_graph()
    claims = [c for c in graph.document.claims if renderable(c) and "lang:pl" not in c.tags]
    by_id = {c.id: c for c in claims}
    brief = (out / "company_brief.md").read_text(encoding="utf-8") if (out / "company_brief.md").exists() else ""
    prompt = (f"<job company='{job['company']}' role='{job['role']}'>\n{(job['posting_text'] or '')[:8000]}\n</job>\n"
              f"<company_brief>\n{brief[:6000]}\n</company_brief>\n<claims>\n"
              + "\n".join(f"[{c.id}] {c.text}" for c in claims) + "\n</claims>\n<questions>\n"
              + "\n".join(f"{i + 1}. {q}" for i, q in enumerate(questions)) + "\n</questions>")
    res = llm.structured(persona.prompt("answers"), prompt, Answers, model=llm.FAST_MODEL)
    cited = [by_id[i].text for i in res.cited_claim_ids if i in by_id]
    extra = [job["company"] or "", applicant()["availability"],
             *employers(graph, [by_id[i] for i in res.cited_claim_ids if i in by_id])]
    context = [job["role"] or "", brief]
    target = out / "answers.md"  # `run` clears it at the start; later pages of the same form add to it
    md = [target.read_text(encoding="utf-8")] if target.exists() else [
        f"# Draft answers — {job['role']} at {job['company']}", "", "Pasted into the form and highlighted yellow. Edit before submitting.", ""]
    final = []
    for q, a in zip(questions, res.answers + [""] * len(questions)):
        problems = claims_guard.check_letter(a, cited, extra, max_words=200, context=context) if a and not a.startswith("[") else []
        if problems:
            a = YOURS
        final.append(a)
        md += [f"## {q}", "", a or YOURS, ""] + ([f"_guard rejected the draft: {'; '.join(problems)}_", ""] if problems else [])
    target.write_text("\n".join(md), encoding="utf-8")
    return final


# --------------------------------------------------------------------------- page work

def label_for(page, el) -> str:
    return page.evaluate("""el => {
        const byFor = el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (byFor) return byFor.innerText;
        const wrap = el.closest('label'); if (wrap) return wrap.innerText;
        const aria = el.getAttribute('aria-label'); if (aria) return aria;
        const lb = el.getAttribute('aria-labelledby');
        if (lb) return lb.split(' ').map(i => document.getElementById(i)?.innerText || '').join(' ');
        const fs = el.closest('fieldset'); if (fs && fs.querySelector('legend')) return fs.querySelector('legend').innerText;
        let p = el.parentElement;
        for (let i = 0; i < 4 && p; i++, p = p.parentElement) {
            // an ancestor with other fields in it: its label may be theirs
            if (el.type !== 'radio' && p.querySelectorAll('input:not([type=hidden]), textarea, select').length > 1) break;
            const t = p.querySelector('label, .label, .application-label, [class*="label"], legend');
            if (t && t.innerText.trim()) return t.innerText;
        }
        return el.getAttribute('placeholder') || el.name || '';
    }""", el).strip()


def highlight(page, el, style: str) -> None:
    page.evaluate("([el, s]) => { el.setAttribute('style', (el.getAttribute('style') || '') + ';' + s); }", [el, style])


def safe_click(page, el) -> None:
    text = page.evaluate("el => (el.innerText || el.value || el.getAttribute('aria-label') || '')", el)
    kind = page.evaluate("el => (el.type || '').toLowerCase()", el)  # the property: a <button> without a type submits
    if kind in ("submit", "image") or SUBMIT_WORDS.search(text or ""):
        raise PermissionError(f"refusing to click '{text.strip()[:40]}' — only a human submits")
    el.click()


# Some forms submit themselves when a file is attached or an option picked. While jp fills, no form in the page can submit.
BLOCK_SUBMIT = """() => {
    if (window.__jpBlock) return;
    const P = HTMLFormElement.prototype, was = {submit: P.submit, requestSubmit: P.requestSubmit};
    const stop = e => { e.preventDefault(); e.stopImmediatePropagation(); window.__jpBlock.hits++; };
    window.__jpBlock = {hits: 0, off: () => { Object.assign(P, was); window.removeEventListener('submit', stop, true); delete window.__jpBlock; }};
    P.submit = P.requestSubmit = () => { window.__jpBlock.hits++; };
    window.addEventListener('submit', stop, true);
}"""
UNBLOCK_SUBMIT = "() => { const b = window.__jpBlock; if (!b) return 0; b.off(); return b.hits; }"


def check_walls(page) -> None:
    for el in page.query_selector_all(CAPTCHA):
        # the invisible kind only shows a badge; it asks nothing until the person submits
        if not page.evaluate("""el => {
            const src = el.getAttribute('src') || '', r = el.getBoundingClientRect(), css = getComputedStyle(el);
            if (/size=invisible/.test(src) || el.dataset.size === 'invisible' || el.closest('.grecaptcha-badge')) return true;
            return el.tagName === 'IFRAME' && (css.visibility === 'hidden' || css.display === 'none' || r.width < 2 || r.height < 2);
        }""", el):
            raise HandOver("CAPTCHA on the page — solve it yourself, jp never does")
    if page.query_selector(LOGIN) and not page.query_selector("input[type='file']"):
        raise HandOver("sign-in wall — sign in (or create the ATS account) yourself, then let jp fill the page")


@dataclass
class FillReport:
    filled: list[str] = field(default_factory=list)
    attached: list[str] = field(default_factory=list)
    drafted: list[str] = field(default_factory=list)
    left_for_you: list[str] = field(default_factory=list)


FILE_CV = re.compile(r"resume|résumé|\bcv\b|curriculum|życiorys", re.I)
FILE_LETTER = re.compile(r"cover[ _-]?letter|motivation|list motywacyjny", re.I)
FILE_OTHER = re.compile(r"recommend|referenc|passport|certificat|transcript|photo|diploma|portfolio|work permit", re.I)
UNTYPABLE = ("date", "month", "week", "time", "datetime-local", "number", "range", "color")

FACTS = """el => {
    const r = el.getBoundingClientRect(), role = el.getAttribute('role') || '';
    return {
        kind: el.tagName === 'INPUT' ? (el.type || 'text').toLowerCase() : el.tagName.toLowerCase(),
        name: `${el.name || ''} ${el.id || ''}`,
        required: el.required || el.getAttribute('aria-required') === 'true',
        locked: el.disabled || el.readOnly || false,
        combobox: role === 'combobox' || el.getAttribute('aria-autocomplete') === 'list' || el.getAttribute('aria-haspopup') === 'listbox',
        // a field kept off the screen or out of the tab order is a trap for bots, or not meant for the person
        trap: r.right < 0 || r.bottom + window.scrollY < 0 || el.tabIndex < 0,
        chosen: el.tagName === 'SELECT' ? el.selectedIndex > 0 && !!el.value : el.files ? el.files.length > 0 : false,
        foreign: (() => {  // in another form than the CV upload (newsletter, site search)
            const main = document.querySelector("input[type='file']")?.closest('form');
            const own = el.closest('form');
            return !!(main && own && own !== main);
        })(),
    };
}"""

RADIO_GROUPS = """() => {
    const groups = new Map();
    for (const r of document.querySelectorAll("input[type='radio']")) {
        const box = r.closest("fieldset, [role='radiogroup']");
        const key = r.name ? (r.form ? [...document.forms].indexOf(r.form) : '') + '/' + r.name : box || r;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(r);
    }
    const text = n => (n?.innerText || '').trim();
    const ids = v => (v || '').split(' ').map(i => text(document.getElementById(i))).join(' ').trim();
    return [...groups.values()].map(radios => {
        let box = radios[0].closest("fieldset, [role='radiogroup']") || radios[0].parentElement;
        while (!radios.every(r => box.contains(r)) && box.parentElement) box = box.parentElement;
        let label = text(box.querySelector('legend')) || ids(box.getAttribute('aria-labelledby')) || box.getAttribute('aria-label') || '';
        const options = radios.map(r => text(r.closest('label')) || text(r.id && document.querySelector(`label[for="${CSS.escape(r.id)}"]`)) || r.value);
        for (let p = box, i = 0; !label && p && i < 4; p = p.parentElement, i++) {  // no legend: the text around the options
            let t = p.innerText || '';
            for (const o of options) t = t.replace(o, '');
            label = t.trim().split('\\n')[0].trim();
        }
        return {label, options, radios, box, done: radios.some(r => r.checked)};
    });
}"""


FIELDS = "input:not([type='hidden']), textarea, select"


def _embedded(page, selector: str) -> list:
    """Child frames that hold `selector`. Waits at most 2 s per frame: one that never loads would block a plain query."""
    out = []
    for f in page.frames[1:]:
        if f.is_detached() or f.url.startswith("about:blank") or re.search(r"captcha|turnstile|doubleclick|googletagmanager", f.url):
            continue
        try:
            if f.wait_for_selector(selector, state="attached", timeout=2000):
                out.append(f)
        except Exception:  # not there
            continue
    return out


def _frames(page) -> list:
    """The page, or the embedded frame that holds the application form (careers sites embed Greenhouse this way)."""
    if page.query_selector("input[type='file']"):
        return [page]
    own = len(page.query_selector_all(FIELDS))
    if upload := _embedded(page, "input[type='file']")[:1]:
        return upload
    return [page] if own > 1 else _embedded(page, FIELDS)[:1] or [page]  # a lone field beside a frame is the site's search box


def has_form(page) -> bool:
    return bool(page.query_selector(FIELDS)) or bool(_embedded(page, FIELDS))


def fill_page(page, job: sqlite3.Row, out: Path, app: dict, *, draft=draft_answers) -> FillReport:
    if detect_ats(page.url) == "linkedin":  # a form may lead there; the check on the first address is not enough
        raise HandOver("this is a LinkedIn page — jp never fills those")
    check_walls(page)
    rep = FillReport()
    for frame in _frames(page):
        if frame is not page:
            check_walls(frame)
        frame.evaluate(BLOCK_SUBMIT)
        try:
            _fill_frame(frame, job, out, app, draft, rep)
        finally:
            try:
                if frame.evaluate(UNBLOCK_SUBMIT):
                    rep.left_for_you.append("the form tried to submit itself while jp filled it; jp stopped that")
            except Exception:  # the page navigated or was closed
                pass
    return rep


def _attach_files(page, out: Path, rep: FillReport) -> None:
    cv, letter = files.cv_pdf(out), files.letter_pdf(out)
    for el in page.query_selector_all("input[type='file']"):
        label = "file"
        try:
            f = page.evaluate(FACTS, el)
            if f["chosen"] or f["foreign"] or f["locked"]:
                continue
            label = re.sub(r"\s+", " ", label_for(page, el)).strip(" *") or "file"
            what = f"{label} {f['name'].replace('_', ' ')}"  # Greenhouse labels both uploads just "Attach"
            target = None if FILE_OTHER.search(what) else cv if FILE_CV.search(what) else letter if FILE_LETTER.search(what) else None
            if target:
                el.set_input_files(str(target))
                rep.attached.append(f"{label} ← {target.name}")
            elif f["required"] or not (FILE_CV.search(what) or FILE_LETTER.search(what)):
                rep.left_for_you.append(f"{label} (file — attach it yourself if it is needed)")
        except Exception as e:
            rep.left_for_you.append(f"{label} (jp could not attach the file: {type(e).__name__})")
    if rep.attached:
        page.wait_for_timeout(700)  # many forms read the CV and redraw their fields


def _fill_frame(page, job, out: Path, app: dict, draft, rep: FillReport) -> None:
    def leave(el, text: str) -> None:
        rep.left_for_you.append(text)
        try:
            highlight(page, el, ORANGE)
        except Exception:
            pass

    _attach_files(page, out, rep)
    free_text: list[tuple[str, object]] = []
    for el in page.query_selector_all("input:not([type='file']):not([type='radio']), textarea, select"):
        label = "a field"
        try:
            if not el.is_visible():
                continue
            f = page.evaluate(FACTS, el)
            kind = f["kind"]
            if kind in ("hidden", "submit", "button", "image", "reset", "password", "search") or f["trap"] or f["foreign"] or f["locked"]:
                continue
            label = re.sub(r"\s+", " ", label_for(page, el)).strip(" *")
            if kind == "checkbox":
                if f["required"] and not el.is_checked():
                    leave(el, f"{label} (tick it yourself)")
                continue
            if SENSITIVE.search(label):
                leave(el, f"{label} (sensitive — yours to answer)")
                continue
            if kind == "select":
                if f["chosen"]:
                    continue  # already picked, by the person or the site
                options = page.evaluate("el => Array.from(el.options).map(o => o.text)", el)
                choice = authorisation_choice(label, options, app)
                if choice is None:
                    val = standard_value(label, app)
                    choice = next((o for o in options if isinstance(val, str) and o.strip().lower() == val.lower()), None)
                if choice:
                    el.select_option(label=choice, timeout=3000)
                    rep.filled.append(f"{label} = {choice}")
                elif f["required"]:
                    leave(el, label)
                continue
            if el.input_value():
                continue  # already filled (ATS resume parsing, or the person)
            val = standard_value(label, app)
            if f["combobox"] or kind in UNTYPABLE:  # typing is not choosing: such a field looks filled and sends nothing
                if val is not None or f["required"]:
                    leave(el, f"{label} (choose it yourself{f'; yours is {val}' if isinstance(val, str) else ''})")
            elif isinstance(val, str):
                el.fill(val, timeout=3000)
                rep.filled.append(f"{label} = {val}")
            elif val is UNSET:
                leave(el, f"{label} (you have not given JP an answer)")
            elif kind == "textarea" or (f["required"] and kind == "text"):
                free_text.append((label, el))
            elif f["required"]:
                leave(el, label)
        except Exception as e:  # one odd field must not close the browser on everything already typed
            leave(el, f"{label} (jp could not fill it: {type(e).__name__})")

    # yes/no radios (authorisation / sponsorship)
    groups = page.evaluate_handle(RADIO_GROUPS)
    for i, g in enumerate(page.evaluate("gs => gs.map(g => ({label: g.label, options: g.options, done: g.done}))", groups)):
        if g["done"]:
            continue
        label = re.sub(r"\s+", " ", g["label"]).strip(" *") or "a choice"
        el = page.evaluate_handle("([gs, i]) => gs[i].box", [groups, i]).as_element()
        choice = None if SENSITIVE.search(label) else authorisation_choice(label, g["options"], app)
        if not choice:
            leave(el, f"{label} (sensitive — yours to answer)" if SENSITIVE.search(label) else label)
            continue
        try:
            radio = page.evaluate_handle("([gs, i, j]) => gs[i].radios[j]", [groups, i, g["options"].index(choice)]).as_element()
            radio.check(timeout=3000)
            rep.filled.append(f"{label} = {choice}")
        except Exception as e:
            leave(el, f"{label} (jp could not pick it: {type(e).__name__})")

    if free_text:
        try:
            answers = draft(job, [q for q, _ in free_text], out)
        except llm.LLMError as e:  # the rest of the form is still worth filling
            answers = [""] * len(free_text)
            print(f"[jp.apply] no drafts: {e}", file=sys.stderr)
            rep.left_for_you.append("JP could not draft answers this time; the questions are below")
        for (q, el), a in zip(free_text, answers):
            try:
                if el.input_value():
                    continue  # the person typed an answer while the draft was being made
                if a and not a.startswith("["):
                    el.fill(a, timeout=3000)
                    highlight(page, el, YELLOW)
                    rep.drafted.append(q)
                else:
                    leave(el, q)
            except Exception as e:
                leave(el, f"{q} (jp could not fill it: {type(e).__name__}; the draft is in answers.md)")


def current_page(ctx):
    """The tab the person is looking at (not simply the newest: a privacy policy may have opened after the form)."""
    for p in reversed(ctx.pages):
        try:
            if p.evaluate("document.visibilityState") == "visible" and has_form(p):
                return p
        except Exception:
            continue
    return ctx.pages[-1]


def run(con: sqlite3.Connection, job_id: int, *, headless: bool = False, wait=input, url: str | None = None,
        hold=None) -> FillReport:
    """`url` overrides the stored link — used for the employer form reached from a job board's Apply button.

    `hold(page, report)` replaces the terminal prompts (desktop app): it returns "next" to fill the page now shown, anything
    else when the person has finished with the browser."""
    job = db.get_job(con, job_id)
    url = url or application_url(job)
    ats = detect_ats(url)
    if ats == "linkedin":
        raise HandOver("LinkedIn Easy Apply is never automated — use the package in the job folder and click through it yourself")
    if ats in ("himalayas", "rwfa"):
        # Himalayas' terms: applying goes through their applicationLink. The person clicks Apply there.
        raise HandOver(f"open {url} and click Apply there; when the employer's form opens, run "
                       f"`jp apply {job_id} --url <that form's address>`")
    out = job_dir(con, job)
    if not files.cv_pdf(out):
        raise HandOver(f"no CV PDF yet — run `jp prep {job_id}` first")
    app = applicant()
    (out / "answers.md").unlink(missing_ok=True)
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(PROFILE_DIR), headless=headless, no_viewport=True, **browser.options())
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url, wait_until="domcontentloaded")
        try:
            page.wait_for_load_state("networkidle", timeout=20000)
        except Exception:  # pages with endless analytics traffic never go idle; the form is there after "load"
            page.wait_for_load_state("load")
        total = FillReport()
        try:
            while True:
                try:
                    if not has_form(page):
                        raise HandOver(f"no form found on {page.url} — unknown layout ({ats})")
                    rep = fill_page(page, job, out, app)
                except HandOver as e:
                    if not hold:
                        if headless:
                            raise
                        print(f"handing over to you: {e}")  # keep the browser open, or there is nothing to sign in to
                        if wait("Do that in the browser, then press Enter to let jp fill the page (or type 'done' to stop): "
                                ).strip().lower() == "done":
                            raise
                        page = current_page(ctx)
                        continue
                    rep = FillReport(left_for_you=[str(e)])  # keep the browser open: sign in, then fill this page
                for k in ("filled", "attached", "drafted", "left_for_you"):
                    getattr(total, k).extend(getattr(rep, k))
                if hold:
                    if hold(page, total) == "next":
                        page = current_page(ctx)  # the form may have opened a new tab
                        continue
                    return total
                if ats != "workday":
                    break
                print("Workday: check this page, click Next yourself, then press Enter here to fill the next one "
                      "(type 'done' at the review screen).")
                if wait().strip().lower() == "done":
                    break
            print("\n>>> Review and press Submit yourself. jp will not click it. <<<")
            if not headless:
                wait("Press Enter here when you have finished with the browser… ")
        finally:
            try:
                ctx.close()
            except Exception:  # the person closed the browser
                pass
    return total
