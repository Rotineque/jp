"""Which browser Playwright drives.

Development uses the Chromium that Playwright downloads. The desktop app uses Microsoft Edge, which every supported Windows
has, so the installer carries no browser (JP_BROWSER overrides, e.g. chrome)."""

from __future__ import annotations

import os

from jp import DESKTOP


def options() -> dict:
    channel = os.environ.get("JP_BROWSER") or ("msedge" if DESKTOP else None)
    return {"channel": channel} if channel else {}
