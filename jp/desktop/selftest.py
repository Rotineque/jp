"""JP.exe --self-test: does this installed copy work on this PC? Opens the real window off-screen, makes a PDF with Edge, seals
a key, and writes self-test.json next to the data. No network, no model. Used by installer/test_install.ps1 and for support."""

from __future__ import annotations

import json
import sys
import threading
import time
import traceback

from jp import DATA, SECRETS


def need(ok, what: str = "wrong result") -> None:
    """Not `assert`: the shipped code is compiled without them."""
    if not ok:
        raise RuntimeError(what)


def run() -> int:
    out: dict = {"python": sys.version.split()[0], "frozen": bool(getattr(sys, "frozen", False)), "data": str(DATA)}

    def step(name, fn):
        try:
            out[name] = fn() or "ok"
        except Exception:
            out[name] = "FAILED: " + traceback.format_exc()[-1500:]

    def seal():
        from jp.desktop import keys

        probe = keys._dpapi("CryptProtectData", b"self-test")
        need(keys._dpapi("CryptUnprotectData", probe) == b"self-test")

    def pdf():
        from jp import pdfs
        from jp.cv import Printer

        with Printer() as p:
            data = p.pdf("<p>Zażółć gęślą jaźń</p>")
        need(pdfs.page_count(data) == 1 and "gęślą" in pdfs.text(data))

    def imports():
        import anthropic  # noqa: F401
        import certifi

        from jp import apply_assist, research, score, tailor  # noqa: F401
        from jp.intake import ats, himalayas, manual, rwfa  # noqa: F401
        from jp.desktop import setup

        need(open(certifi.where()).read(20) and len(setup.CATALOG.read_text(encoding="utf-8")) > 500)

    def notes():
        from jp.desktop import interviews

        return str(interviews.exe() or "not installed")

    def window():
        import webview

        from jp.desktop.api import Api
        from pathlib import Path

        api = Api()
        w = webview.create_window("JP self-test", str(Path(__file__).parent / "ui" / "index.html"), js_api=api, x=-3000, y=-3000, focus=False)
        api._window = w
        seen = {}

        def look():
            started = time.monotonic()
            try:
                seen["loaded"] = w.events.loaded.wait(120)   # the first WebView2 start on a PC can take most of a minute
                seen["seconds"] = round(time.monotonic() - started)
                for _ in range(60):
                    seen["text"] = w.evaluate_js("document.body.innerText") or ""
                    if "Anthropic API key" in seen["text"] or "Jobs" in seen["text"]:
                        break
                    threading.Event().wait(0.5)
            except Exception as e:
                seen["error"] = f"{type(e).__name__}: {e}"
            finally:
                w.destroy()

        webview.start(look, gui="edgechromium", private_mode=True)
        need("Anthropic API key" in seen.get("text", "") or "Jobs" in seen.get("text", ""), f"the page did not draw: {seen}")
        return f"drew after {seen['seconds']} s: " + seen["text"].split("\n\n")[0].replace("\n", " ")[:80]

    for name, fn in (("imports", imports), ("seal", seal), ("pdf", pdf), ("notes", notes), ("window", window)):
        step(name, fn)
    out["ok"] = not any(str(v).startswith("FAILED") for v in out.values())
    SECRETS.parent.mkdir(parents=True, exist_ok=True)
    (SECRETS.parent / "self-test.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if out["ok"] else 1
