"""Entry point of JP.exe: one window (Edge WebView2) over jp.desktop.api."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

TITLE = "JP"


def _message(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x40)


def _already_running() -> bool:
    """One JP at a time: two would fight over the browser profile. Brings the open one forward."""
    global _mutex
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\JP-desktop-app")
    if ctypes.windll.kernel32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return False
    hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
    if hwnd:
        ctypes.windll.user32.ShowWindow(hwnd, 9)
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    return True


def main() -> int:
    if not getattr(sys, "frozen", False) and not os.environ.get("JP_HOME"):
        # from a checkout this would open the developer's own data
        print("Set JP_HOME to a scratch folder to run the desktop app from source.")
        return 2
    if "--self-test" in sys.argv:
        from jp.desktop.selftest import run

        return run()
    if "--self-test-notes" in sys.argv:  # opens JP Notes as the button does, notice included
        from jp.desktop import interviews

        interviews.start()
        return 0
    if _already_running():
        return 0
    import webview

    from jp import DATA
    from jp.desktop.api import Api

    api = Api()
    page = Path(__file__).parent / "ui" / "index.html"
    api._window = webview.create_window(TITLE, str(page), js_api=api, width=1180, height=800, min_size=(860, 600))
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    try:
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(DATA.parent / "webview"),
                      debug=bool(os.environ.get("JP_DEBUG")))
    except Exception as e:
        _message(f"JP could not open its window. It needs Microsoft Edge WebView2, which is part of Windows 11.\n\n{e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
