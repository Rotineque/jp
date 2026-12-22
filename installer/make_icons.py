"""Draw the JP and JP Notes icons: PNGs in every size and jp.ico. python installer/make_icons.py <out folder>"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent))
from notes_brand import MARK  # noqa: E402

SIZES = (16, 24, 32, 48, 64, 128, 256, 512, 1024)
# JP: a page with a tick. Notes: the speech bubble.
PAGE = "M26 10H60L78 28V84A6 6 0 0 1 72 90H26A6 6 0 0 1 20 84V16A6 6 0 0 1 26 10Z"
JP = (f'<rect width="100" height="100" rx="22" fill="#143c39"/><g transform="translate(9 9) scale(.82)"><path d="{PAGE}" fill="#fffefb"/>'
      '<path d="M34 54L46 66L66 40" fill="none" stroke="#0c8c7e" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/></g>')
NOTES = ('<rect width="100" height="100" rx="22" fill="{c}"/><g transform="translate(16 15) scale(.68)">'
         f'<path d="{MARK}" fill="#fffefb" fill-rule="evenodd"/></g>')


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    art = {"jp": JP, "notes": NOTES.format(c="#0c6b62"), "notes-rec": NOTES.format(c="#c0392b")}
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="msedge")
        for n in SIZES:
            page = b.new_page(viewport={"width": n, "height": n})
            for name, svg in art.items():
                page.set_content(f'<style>*{{margin:0}}svg{{display:block}}</style><svg width="{n}" height="{n}" viewBox="0 0 100 100">{svg}</svg>')
                page.screenshot(path=str(out / f"{name}-{n}.png"), omit_background=True)
            page.close()
        b.close()
    pngs = [(n, (out / f"jp-{n}.png").read_bytes()) for n in (16, 24, 32, 48, 64, 128, 256)]
    head, body, at = struct.pack("<HHH", 0, 1, len(pngs)), b"", 6 + 16 * len(pngs)
    for n, data in pngs:
        head += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data), at + len(body))
        body += data
    (out / "jp.ico").write_bytes(head + body)
    print("icons in", out)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
