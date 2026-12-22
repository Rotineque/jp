"""Hard rule 3, enforced: nothing reaches a CV or letter that resume.yaml does not support.

- `check_rewrite(original, new)` — a tailored rephrasing of one claim may reorder, shorten and
  mirror posting wording, but may not add a number, a named tool/product/employer, or a banned verb.
- `check_cv_md(md, graph, rewrites)` — every content line of a rendered CV.md must be a renderable
  claim verbatim or an accepted rewrite; every other line must come from layout/person data.
- `check_letter(text, cited_claims, extra_allowed)` — the same token rules for free prose, against
  the claims the letter cites plus the company/role names.
"""

from __future__ import annotations

import re

import yaml
from rac.graph import ResumeGraph

from jp import persona, wording
from jp.cv import LAYOUT, head_left, renderable, section_of

NUM = re.compile(r"\d+(?:[.,]\d+)?")
# Words that name something: Capitalised (not sentence-initial), ALL-CAPS acronyms, CamelCase, words with digits.
NAMED = re.compile(r"\b([A-Z][a-zA-Z0-9&+./-]*[A-Za-z0-9]|[A-Z]{2,}[a-z]?s?)\b")
COMMON_CAPS = {"I", "AI", "IT", "EU", "UK", "US", "CV", "PM", "Polish", "English", "Remote", "Present",
               "December", "November", "January",
               # region words that state a location or work right, not a claim
               "Europe", "European", "EMEA", "APAC", "Poland"}
# Products, languages and certificates that count as a claim however they are written: lowercase, or as the first word of
# a sentence, where a capital proves nothing. Only words with no everyday meaning ("Teams", "Go", "Excel" are left out).
KNOWN = re.compile(
    r"(?<![\w-])(kubernetes|k8s|docker|openshift|ansible|terraform|servicenow|jira|confluence|salesforce|sap|s/4hana|workday|"
    r"splunk|datadog|zabbix|grafana|prometheus|kibana|elasticsearch|kafka|postgres(?:ql)?|mysql|mongodb|snowflake|databricks|"
    r"tableau|power ?bi|aws|azure|gcp|vmware|hyper-v|nutanix|citrix|okta|cyberark|sailpoint|crowdstrike|zscaler|netskope|"
    r"cisco|juniper|palo alto|pan-os|fortinet|fortigate|f5|cloudflare|akamai|tufin|algosec|meraki|infoblox|intune|jamf|sccm|"
    r"python|java|javascript|typescript|powershell|golang|c\+\+|c#|kotlin|langchain|langgraph|openai|pytorch|tensorflow|"
    r"jenkins|gitlab|github|sharepoint|sd-wan|prince2|pmp|cissp|cism|ccna|ccnp|ccie|itil|togaf|scrum|safe agilist|six sigma|"
    r"mba|phd)(?![\w+#])", re.I)
SENIORITY = re.compile(r"\b(director|head of|chief|vice president|vp|principal|executive|dyrektor\w*|kierownik\w*)\b", re.I)
_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
          "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
          "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
          "ninety": 90, "dwa": 2, "dwie": 2, "dwóch": 2, "trzy": 3, "trzech": 3, "cztery": 4, "czterech": 4, "pięć": 5,
          "pięciu": 5, "sześć": 6, "siedem": 7, "osiem": 8, "dziewięć": 9, "dziesięć": 10, "dwanaście": 12, "dwadzieścia": 20}
_SCALE = re.compile(r"\b(dozen|hundred|thousand|million|billion|doubl|tripl|kilkadziesiąt|set(?:ki|ek)\b|tysi[ąę]c|milion)", re.I)


def numbers(text: str) -> set[str]:
    """Numbers in the text, whether as digits or words ("twelve" = 12); scale words ("million", "doubled") as themselves."""
    out = {n.replace(",", "") for n in NUM.findall(text)}
    out |= {str(_WORDS[w]) for w in re.findall(r"[^\W\d_]+", text.lower()) if w in _WORDS}
    return out | {m.group(1).lower() for m in _SCALE.finditer(text)}


def known(text: str) -> set[str]:
    return {m.group(1).lower() for m in KNOWN.finditer(text)}


def _supported(term: str, corpus: str) -> bool:
    """`term` stands in `corpus` as whole words (plural or not); "SAP/Oracle" needs both parts."""
    def has(t: str) -> bool:
        stem = t[:-1] if t.endswith("s") and len(t) > 3 else t
        return bool(re.search(rf"(?<!\w){re.escape(stem)}s?(?!\w)", corpus))
    low = term.lower()
    parts = [p for p in re.split(r"[/&+-]", low) if p]
    return has(low) or (len(parts) > 1 and all(has(p) for p in parts))


def named(text: str, *, strict: bool = False) -> set[str]:
    """Capitalised terms, except each sentence's first word (`known` covers that one). `strict` also checks the word after
    a colon: in a "Label: item" CV line that is exactly where a skill stands."""
    out = set()
    caps = COMMON_CAPS | set(persona.get()["common_caps"])
    for sentence in re.split(r"(?<=[.!?])\s+|\n" if strict else r"(?<=[.!?:])\s+|\n", text):
        words = sentence.split()
        for m in NAMED.finditer(" ".join(words[1:])):
            out.add(m.group(1).strip(".,;:()"))
    def common(w: str) -> bool:  # "AI-enabled", "EU-wide": a common acronym plus lowercase parts
        head, *rest = w.split("-")
        return w in caps or (head in caps and all(r.islower() for r in rest))
    return {w for w in out if w and not common(w)}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def check_rewrite(original: str, new: str, *, confidential: bool = False, section: str | None = None) -> list[str]:
    problems = []
    if section in persona.rules()["frozen_sections"]:
        problems.append(f"{section} lines are never rephrased")
    extra_nums = numbers(new) - numbers(original)
    if extra_nums:
        problems.append(f"adds number(s) {sorted(extra_nums)}")
    orig_low = _norm(original)
    extra_names = {w for w in named(new, strict=True) | known(new) if not _supported(w, orig_low)}
    if section == "headline":  # a job title: its first word counts too
        extra_names |= {w for w in re.findall(r"[^\W\d_]{3,}", new) if w[0].isupper() and not _supported(w, orig_low)}
    extra_names |= {m.group(1) for m in SENIORITY.finditer(new) if not _supported(m.group(1), orig_low)}
    if extra_names:
        problems.append(f"adds named term(s) {sorted(extra_names)}")
    if len(new) > max(len(original) * 1.25, len(original) + 40):
        problems.append("much longer than the original claim")
    problems += wording.problems(new, section=section, confidential=confidential)
    return problems


# --------------------------------------------------------------------------- CV.md

def _strip_md(line: str) -> str:
    line = re.sub(r"^\s*(?:[-*]\s+|#+\s+)", "", line)
    line = re.sub(r"</?sub>", "", line)
    return line.replace("**", "").replace("*", "").strip()


def structural_lines(graph: ResumeGraph) -> set[str]:
    lay = yaml.safe_load(LAYOUT.read_text(encoding="utf-8"))
    allowed = {graph.person.name}
    for lang in ("en", "pl"):
        allowed |= set(lay["headings"][lang].values())
    orgs = {o.id: o.name for o in graph.document.organizations}
    for pos in graph.document.positions:
        meta = lay["positions"].get(pos.id, {})
        for lang in ("en", "pl"):
            org = meta.get("org_pl", orgs[pos.organization_id]) if lang == "pl" else orgs[pos.organization_id]
            allowed.add(f"{head_left(org, meta['where'][lang])} — {meta['dates'][lang]}")
        allowed |= {pos.title, meta.get("title_pl", pos.title)}
    ind = lay["independent"]
    allowed |= {f"{head_left(ind['org'], ind['where'])} — {ind['dates']}", ind["title"]}
    return {_norm(a) for a in allowed}


def check_cv_md(md: str, graph: ResumeGraph, rewrites: dict[str, str] | None = None) -> list[str]:
    allowed = {_norm(c.text) for c in graph.document.claims if renderable(c)}
    allowed |= {_norm(t) for t in (rewrites or {}).values()}
    structural = structural_lines(graph)
    person = graph.person
    places = {_norm(v) for v in yaml.safe_load(LAYOUT.read_text(encoding="utf-8"))["location_line"].values()}
    contact_bits = {_norm(m.value) for m in person.contact_methods} | {_norm(l.label) for l in person.links}
    problems = []
    for raw in md.splitlines():
        line = _strip_md(raw)
        if not line:
            continue
        n = _norm(line)
        if n in allowed or n in structural:
            continue
        bits = [b.strip() for b in n.split("|")]
        if len(bits) > 1 and all(b in contact_bits or b in places for b in bits):
            continue
        problems.append(f"line not traceable to resume.yaml: {line[:100]}")
    return problems


# --------------------------------------------------------------------------- letters / answers

# "I led", "I have delivered", "my experience with": a sentence about what the person has done
EXPERIENCE = re.compile(
    r"\bI(?:['’]ve|\s+have|\s+had|\s+also)*\s+(?:\w+ly\s+)?(?:led|ran|run|managed|delivered|used|held|hold|know|worked|"
    r"migrated|deployed|implemented|introduced|operated|oversaw|headed|owned|planned|coordinated|supported|handled|"
    r"designed|specified|tested|approved|put|moved|set up|built|completed|trained)\b|\bmy\s+(?:\w+\s+){0,3}(?:experience|"
    r"track record|background|tools|skills|certific\w+)\b|\b(?:prowadziłem|wdrożyłem|wdrażałem|zarządzałem|zrealizowałem|"
    r"kierowałem|odpowiadałem|moje doświadczenie|mam doświadczenie)\b", re.I)
LETTER_DEGREE = re.compile(
    r"\b(?:bachelor|master)(?:['’]?s)?\s+(?:degree|of|in)\b|\bdegree\s+in\b|\b(?:BSc|MSc|MBA|PhD)\b|\bgraduated\b|"
    r"\b(?:licencjat|magister|absolwent)\w*|\bukończyłem\s+studia", re.I)
NEGATED = re.compile(r"\b(?:no|not|without|never|nie|bez)\b|n['’]t\b", re.I)


def check_letter(text: str, cited: list[str], extra_allowed: list[str], *, max_words: int | None = 300,
                 context: list[str] | None = None) -> list[str]:
    """`cited` = claim texts the prose relies on; `extra_allowed` = company name, availability line and the like.

    `context` = words about the employer (job title, company brief). The prose may use them, but not in a sentence about the
    person's own experience: a job called "SAP Manager" does not make "I delivered SAP cutovers" true."""
    context = context or []
    own = _norm(" ".join(cited + extra_allowed))
    corpus = " ".join(cited + extra_allowed + context)
    problems = []
    extra_nums = numbers(text) - numbers(corpus)
    if extra_nums:
        problems.append(f"number(s) not in the cited claims: {sorted(extra_nums)}")
    low = _norm(corpus)
    extra_names = {w for w in named(text) | known(text) if not _supported(w, low)}
    if extra_names:
        problems.append(f"named term(s) not in the cited claims: {sorted(extra_names)}")
    sentences = re.split(r"(?<=[.!?])\s+|\n", text)
    for s in sentences if context else []:
        if not EXPERIENCE.search(s):
            continue
        for title in sorted((c for c in context if c and len(c) < 120), key=len, reverse=True):
            s = re.sub(re.escape(title), " ", s, flags=re.I)  # naming the job itself is fine
        borrowed = {w for w in named(s) | known(s) if not _supported(w, own)} | (numbers(s) - numbers(own))
        borrowed -= extra_names | extra_nums
        if borrowed:
            problems.append(f"claims experience with {sorted(borrowed)}, which only the job title or company brief mentions")
    w = persona.get()["wording"]
    if w["degree"] and any(LETTER_DEGREE.search(s) and not NEGATED.search(s) for s in sentences):
        problems.append("implies a degree")
    if w["confidential_employer"] and w["confidential_vendors"]:
        for para in re.split(r"\n\s*\n", text):
            if re.search(w["confidential_employer"], para, re.I) and (m := re.search(w["confidential_vendors"], para, re.I)):
                problems.append(f"NDA: '{m.group(0)}' named next to the confidential employer")
    if max_words and len(text.split()) > max_words:
        problems.append(f"{len(text.split())} words (limit {max_words})")
    problems += wording.problems(text)
    return problems


def check_frame(greeting: str, sign_off: str, name: str) -> list[str]:
    """The letter's first and last lines hold a salutation and a name, never a fact (a certificate after the name…)."""
    out = []
    for what, line in (("greeting", greeting), ("sign-off", re.sub(re.escape(name), " ", sign_off, flags=re.I))):
        if numbers(line) or known(line) or SENIORITY.search(line) and what == "sign-off" or len(line.split()) > 10:
            out.append(f"{what} must be a plain salutation without facts: {line.strip()[:60]!r}")
    return out + [f"{m} (greeting or sign-off)" for m in wording.problems(f"{greeting}\n{sign_off}")]
