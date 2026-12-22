"""job-pipeline: from job alert to a pre-filled application a human submits."""

import os
import sys
from pathlib import Path

# The desktop app keeps everything under one folder: JP_HOME, or %LOCALAPPDATA%/JP when packaged. It never reads the
# developer's ~/.jp. From a source checkout without JP_HOME, data/ and out/ sit next to the code as before.
def _installed_home() -> str:
    """%LOCALAPPDATA%/JP, or the package's own LocalState when installed from the Microsoft Store.

    Windows redirects what a Store app writes in AppData, so a PDF saved there could not be opened by any other program.
    LocalState is a real folder that every program sees; Windows removes it with the app."""
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    family = store_package()
    return str(base / "Packages" / family / "LocalState" if family else base / "JP")


def store_package() -> str | None:
    """Our package family name when installed from the Microsoft Store (MSIX), else None.

    A program started by some other Store app inherits that app's identity (Claude's desktop app does this), so a name alone is
    not enough: our own program must also lie inside the package's folder."""
    if sys.platform != "win32":
        return None
    import ctypes

    def ask(name: str) -> str | None:
        n, fn = ctypes.c_uint32(0), getattr(ctypes.windll.kernel32, name)
        if fn(ctypes.byref(n), None) != 122:  # ERROR_INSUFFICIENT_BUFFER: there is an answer; otherwise not packaged
            return None
        buf = ctypes.create_unicode_buffer(n.value)
        return buf.value if fn(ctypes.byref(n), buf) == 0 else None

    where = ask("GetCurrentPackagePath")
    if not where or not Path(sys.executable).resolve().is_relative_to(Path(where).resolve()):
        return None
    return ask("GetCurrentPackageFamilyName")


_home = os.environ.get("JP_HOME") or (_installed_home() if getattr(sys, "frozen", False) else None)
DESKTOP = _home is not None

ROOT = Path(_home) if _home else Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "out"
SECRETS = ROOT / "secrets" if _home else Path.home() / ".jp"  # OAuth client/token, API keys — never in git
