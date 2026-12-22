"""Stop a build that carries something private or a licence we cannot ship under. build/venv/Scripts/python installer/check_build.py <JP folder>

1. Private: every file, and every string in the frozen Python code, is searched for the developer's name, contacts, employers,
   job companies and home folder. The terms come from data/*.yaml, so nothing private is written down here.
2. Licences: no GPL/AGPL Python package in the bundle, and none of the modules that must stay out.
Also writes licenses/THIRD_PARTY_PYTHON.txt with every bundled package's licence text.
"""

from __future__ import annotations

import marshal
import re
import sys
from importlib.metadata import distributions
from pathlib import Path

import yaml
from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_MODULES = ("jp.cli", "jp.contacts", "jp.inbox", "jp.intake.gmail_alerts", "pymupdf", "fitz", "html2text", "rac.ingest", "pytest")


RESUME = ROOT / "data" / "resume.yaml"   # the developer's own, when jp is also used privately from this checkout


def private_terms() -> list[str]:
    if not RESUME.exists():
        return [Path.home().name]
    r = yaml.safe_load(RESUME.read_text(encoding="utf-8"))
    terms = {*r["person"]["name"].split(), *(m["value"] for m in r["person"]["contact_methods"]), Path.home().name}
    terms |= {re.sub(r"\W+$", "", l["url"].rstrip("/").rsplit("/", 1)[-1]) for l in r["person"]["links"]}
    terms -= {"Rotineque"}  # the public name the app is published under: its support and privacy links carry it
    terms |= {w for o in r["organizations"] for w in [re.split(r"[ (]", o["name"])[0]] if len(w) >= 6}
    return sorted(t for t in terms if len(t) >= 5)


def strings(code) -> list[str]:
    out = [code.co_filename]
    for c in code.co_consts:
        out += strings(c) if hasattr(c, "co_consts") else [str(c)] if isinstance(c, (str, bytes, tuple, frozenset)) else []
    return out


def main(folder: Path, files_only: bool = False) -> int:
    terms = private_terms()
    bad = []
    # name parts can occur inside unrelated words (a common first name turns up in library credits): whole words, and
    # single first names only count in our own code and data
    word = {t: re.compile(rb"(?<![A-Za-z0-9])" + re.escape(t.encode("utf-8")) + rb"(?![A-Za-z0-9])", re.I) for t in terms}
    wide = {t: t.encode("utf-16-le") for t in terms}
    first = yaml.safe_load(RESUME.read_text(encoding="utf-8"))["person"]["name"].split()[0] if RESUME.exists() else None
    for f in folder.rglob("*"):
        if not f.is_file():
            continue
        data = f.read_bytes()
        for t in terms:
            if t == first and "jp" not in f.relative_to(folder).parts:
                continue
            if word[t].search(data) or wide[t] in data:
                bad.append(f"{t!r} in {f.relative_to(folder)}")
    if files_only:  # JP Notes: no Python inside
        print(f"checked the files of {folder.name}, {len(terms)} private terms")
        for b in bad:
            print("  BAD:", b)
        return 1 if bad else 0
    pyz = CArchiveReader(str(folder / "JP.exe")).open_embedded_archive("PYZ.pyz")
    names = list(pyz.toc)
    for n in names:
        if any(n == m or n.startswith(m + ".") for m in FORBIDDEN_MODULES):
            bad.append(f"module {n} must not ship")
        code = pyz.extract(n)
        if isinstance(code, bytes):
            code = marshal.loads(code)
        if not hasattr(code, "co_consts"):
            continue
        text = "\n".join(strings(code)).encode("utf-8", "replace")
        for t in terms:
            if (t != first or n == "jp" or n.startswith("jp.")) and word[t].search(text):
                bad.append(f"{t!r} in the code of {n}")
    own = [n for n in names if n == "jp" or n.startswith("jp.")]

    tops = {n.split(".")[0].lower() for n in names} | {p.name.split(".")[0].lower() for p in (folder / "_internal").iterdir()}
    texts, shipped = [], 0
    for d in sorted(distributions(), key=lambda d: d.name.lower()):
        files = d.files or []
        mine = {str(f).replace("\\", "/").split("/")[0].split(".")[0].lower() for f in files if not str(f).startswith("..")}
        mine = {m for m in mine if not m.endswith(("-info", "__pycache__")) and "-" not in m}
        if d.name.lower() in ("pip", "setuptools", "jp") or not mine & tops:
            continue
        shipped += 1
        lic = d.metadata.get("License-Expression") or d.metadata.get("License") or "; ".join(
            c.split("::")[-1].strip() for c in d.metadata.get_all("Classifier") or [] if c.startswith("License"))
        if re.search(r"\b(A?GPL|GNU (Affero )?General Public)", lic) and "pyinstaller" not in d.name.lower():
            bad.append(f"{d.name} is under {lic[:60]}")
        body = [Path(d.locate_file(f)).read_text(encoding="utf-8", errors="replace") for f in files
                if re.search(r"(^|/)(LICEN[CS]E|COPYING|NOTICE|AUTHORS)[^/]*$", str(f).replace("\\", "/"), re.I) and Path(d.locate_file(f)).is_file()
                and Path(d.locate_file(f)).suffix not in (".py", ".pyc")]
        texts.append(f"{'=' * 90}\n{d.name} {d.version}\n{lic.splitlines()[0] if lic else 'see the project page'}\n"
                     f"{d.metadata.get('Home-page') or '; '.join(d.metadata.get_all('Project-URL') or [])[:300]}\n\n" + "\n\n".join(body))
    out = folder / "licenses" / "THIRD_PARTY_PYTHON.txt"
    out.parent.mkdir(exist_ok=True)
    out.write_text("Python packages inside JP, with their licences.\n\n" + "\n".join(texts), encoding="utf-8")

    print(f"checked {len(names)} modules ({len(own)} of ours), {shipped} packages, {len(terms)} private terms")
    for b in bad:
        print("  BAD:", b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[-1]), "--files-only" in sys.argv))
