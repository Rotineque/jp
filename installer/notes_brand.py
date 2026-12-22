"""Turn a copy of our Yogurt source into "JP Notes": its own name, icon, profile folder and Windows identity.

    python installer/notes_brand.py <copy of the yogurt repo> <folder with the icons from make_icons.py>

Why: the MIT licence lets us ship a modified Yogurt, not call it Yogurt. A separate identity also keeps it from sharing a
profile, single-instance lock or updater with an official Yogurt on the same PC. Run on a copy only: installer/build.ps1
makes one. Every replacement must be found, so an upstream change that moves something stops the build.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

NAME = "JP Notes"
APP_ID = "jp-desktop.notes"
# a speech bubble with two lines, on the 100-unit canvas the original mark is fitted to
MARK = ("M22 14H78A14 14 0 0 1 92 28V60A14 14 0 0 1 78 74H50L31 91V74H22A14 14 0 0 1 8 60V28A14 14 0 0 1 22 14Z"
        "M27 32V40H73V32ZM27 49V57H57V49Z")

ABOUT = """import { t } from '../../../shared/i18n'
import { projectRepository } from '../../../shared/project'

/** JP Notes: says plainly what this is built from. Not passed through t(), which renames the app. */
export function AboutYogurt() {
  return <section aria-labelledby="about-yogurt">
    <h2 id="about-yogurt" className="settings-section-heading">{t('About Yogurt')}</h2>
    <div className="settings-group settings-backup">
      <p className="settings-label" data-settings-skip>
        JP Notes is a modified version of Yogurt, © 2026 Frigade, used under the MIT licence. It is not made, checked or supported by Frigade.
      </p>
      <div className="settings-backup-actions settings-about-actions">
        <a className="workspace-button" href={projectRepository} target="_blank" rel="noopener noreferrer">The original Yogurt on GitHub</a>
      </div>
    </div>
  </section>
}
"""


def main(repo: Path, icons: Path) -> None:
    app = repo / "app"
    if "build" not in repo.resolve().parts:
        raise SystemExit("run this on the copy in build/, never on a working Yogurt repository")

    def edit(name: str, *pairs) -> None:
        p = app / name
        s = p.read_bytes().decode("utf-8").replace("\r\n", "\n")
        for old, new, *n in pairs:
            want = n[0] if n else 1
            if s.count(old) != want:
                raise SystemExit(f"{name}: expected {want}x, found {s.count(old)}x: {old[:80]!r}")
            s = s.replace(old, new)
        p.write_bytes(s.encode("utf-8"))

    edit("src/main/paths.ts", ("join(electron.app.getPath('appData'), 'Yogurt')", f"join(electron.app.getPath('appData'), '{NAME}')"))
    edit("src/main/index.ts", ("app.setName('Yogurt')", f"app.setName('{NAME}')"), ("setAppUserModelId('so.yogurt.app')", f"setAppUserModelId('{APP_ID}')"),
         ("    title: 'Yogurt',", f"    title: '{NAME}',"))
    edit("src/main/detect.ts", ("win32: ['yogurt-audio.exe', 'yogurt.exe']", f"win32: ['yogurt-audio.exe', 'yogurt.exe', '{NAME.lower()}.exe']"))
    edit("src/main/engine.ts", ("serviceName: 'Yogurt Notes'", f"serviceName: '{NAME}'"))
    edit("src/main/granolaMcp.ts", ("clientInfo:{ name:'Yogurt'", f"clientInfo:{{ name:'{NAME}'"))
    edit("src/main/granolaOAuth.ts", ("client_name: 'Yogurt'", f"client_name: '{NAME}'"))
    edit("src/main/companion/index.ts", ("name: `Yogurt ${", f"name: `{NAME} ${{"))
    edit("src/renderer/index.html", ("<title>Yogurt</title>", f"<title>{NAME}</title>"))
    # every sentence of the interface, in every language, goes through t()
    edit("src/shared/i18n.ts", ("export const t = (text: string, vars?: Vars) => translate(tables, current, text, vars)",
                                f"export const t = (text: string, vars?: Vars) => translate(tables, current, text, vars).replaceAll('Yogurt', '{NAME}')"))
    for f in sorted((app / "src/main/mcp").glob("*.ts")):  # what AI apps are told
        s = f.read_text(encoding="utf-8")
        f.write_text(re.sub(r"\bYogurt\b", NAME, s), encoding="utf-8", newline="\n")
    edit("src/shared/exportNotes.ts", ('style="color:inherit">Yogurt</a>', f'style="color:inherit">{NAME}</a>'), ("`[Yogurt](${projectWebsite})`", f"'{NAME}'"))
    # news, stars, chat and feedback belong to the people who made the original: those rows go
    edit("src/renderer/src/components/cornerMenuModel.ts",
         ("['news', 'github', 'discord', 'shortcuts', 'feedback', 'settings', 'trash'] as const", "['shortcuts', 'settings', 'trash'] as ReadonlyArray<'news' | 'github' | 'discord' | 'shortcuts' | 'feedback' | 'settings' | 'trash'>"))
    edit("src/shared/project.ts", ("'https://yogurt.so'", "'https://github.com/FrigadeHQ/yogurt'"))
    # JP's green instead of Yogurt's purple
    edit("src/renderer/src/styles.css", ("--accent: #6F00FF;", "--accent: #0C6B62;"), ("--primary: #6F00FF;", "--primary: #0C6B62;"), ("--accent: #B780FF;", "--accent: #5CC4B5;"))
    # A fix of ours: Parakeet gives the space before a number as a piece of its own ("▁", "1", "2"). It was dropped, and
    # "have 12 people" came out as "have12 people" (heard in a test recording, 2026-12-22).
    edit("src/main/asr/parakeet.ts",
         ("  for (const t of tokens) {\n    // control pieces", "  let space = false\n  for (const t of tokens) {\n    // control pieces"),
         ("if (last && !text.startsWith(' ')) {", "if (last && !text.startsWith(' ') && !space) {"),
         ("    if (!text.trim()) continue\n    words.push(", "    if (!text.trim()) { space = true; continue }\n    space = false\n    words.push("))
    (app / "src/renderer/src/components/AboutYogurt.tsx").write_text(ABOUT, encoding="utf-8", newline="\n")
    edit("native/yogurt-mcp-relay/src/main.rs", ('PathBuf::from(a).join("Yogurt")', f'PathBuf::from(a).join("{NAME}")'))

    # the mark and the name beside it
    p = app / "src/shared/logo.ts"
    s = p.read_text(encoding="utf-8")
    s, n = re.subn(r"export const MARK = '[^']+'", f"export const MARK = '{MARK}'", s)
    s, m = re.subn(r"export const MARK_FIT = '[^']+'", "export const MARK_FIT = 'translate(0 0)'", s)
    if (n, m) != (1, 1):
        raise SystemExit("logo.ts changed")
    p.write_text(s, encoding="utf-8", newline="\n")
    p = app / "src/renderer/src/components/Logo.tsx"
    s = p.read_text(encoding="utf-8")
    a, b = s.index("/** The mark with the name next to it"), s.index("/** The app tile used by")
    s = s[:a] + f"""/** The mark with the name next to it. Sized by its height. */
export function Wordmark({{ height = 32 }}: {{ height?: number }}) {{
  return (
    <svg data-testid="wordmark" role="img" aria-label="{NAME}" height={{height}} width={{height * 4.6}} viewBox="0 0 460 100" className="shrink-0">
      <path fill="var(--accent)" fillRule="evenodd" d={{MARK}} />
      <text x="112" y="70" fontSize="66" fontWeight="700" fontFamily="'Segoe UI Variable Display', 'Segoe UI', sans-serif" className="fill-[#1C1C1E] dark:fill-[#F2F2F3]">{NAME}</text>
    </svg>
  )
}}

""" + s[b:]
    s = s.replace("import { MARK, MARK_FIT, WORD }", "import { MARK, MARK_FIT }").replace('aria-label="Yogurt"', f'aria-label="{NAME}"')
    p.write_text(s, encoding="utf-8", newline="\n")

    copies = {f"build/icons/{n}x{n}.png": f"notes-{n}.png" for n in (16, 24, 32, 48, 64, 128, 256, 512, 1024)}
    copies |= {"build/icon.png": "notes-1024.png", "src/renderer/public/favicon.png": "notes-64.png",
               "src/renderer/public/favicon-dark.png": "notes-128.png", "src/renderer/public/prompt-icon-dark.png": "notes-128.png"}
    for dark in ("", "-dark"):
        for x, n in (("", 16), ("@2x", 32)):
            copies[f"resources/tray-color{dark}{x}.png"] = f"notes-{n}.png"
            copies[f"resources/tray-recording{dark}{x}.png"] = f"notes-rec-{n}.png"
    for dest, src in copies.items():
        if not (app / dest).exists():
            raise SystemExit(f"{dest} is gone upstream")
        shutil.copyfile(icons / src, app / dest)
    print(f"branded {repo} as {NAME}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
