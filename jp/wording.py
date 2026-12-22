"""Wording and confidentiality rules, applied to text. The rules themselves are in data/persona.yaml (`wording`).

`problems(text, ...)` returns human-readable violations; empty list = clean.
Used by the resume.yaml tests, by tailor.py on every rephrased line, and by `jp check`.
"""

from __future__ import annotations

import re

from jp import persona


def problems(text: str, *, section: str | None = None, confidential: bool = False) -> list[str]:
    w = persona.get()["wording"]
    out = [msg for pat, msg in w["banned"] if re.search(pat, text, re.I)]
    if section == "education":
        out += [msg for pat, msg in w["degree"] if re.search(pat, text, re.I)]
    langs = w["programming_languages"]
    if section == "skills" and langs and re.search(langs, text):
        out.append("programming language in a skills line")
    if confidential and section != "skills":
        if w["confidential_vendors"]:
            for m in re.finditer(w["confidential_vendors"], text, re.I):
                out.append(f"NDA: vendor product '{m.group(0)}' in a confidential bullet (skills only)")
        allowed = {str(n) for n in w["confidential_allowed_numbers"]}
        for n in re.findall(r"\d[\d,.]*", text):
            if n.rstrip(".,").replace(",", "") not in allowed:
                out.append(f"NDA: number '{n}' in a confidential bullet — use a band")
    return out
