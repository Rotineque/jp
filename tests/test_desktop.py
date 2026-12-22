"""The desktop app reads its folder from JP_HOME at import, so its tests run in their own process with a scratch one."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="the desktop app is Windows only")
def test_desktop_app(tmp_path):
    env = {**os.environ, "JP_HOME": str(tmp_path / "home"), "APPDATA": str(tmp_path / "appdata"), "PYTHONIOENCODING": "utf-8"}
    env.pop("JP_LLM", None)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", str(Path(__file__).parent / "desktop" / "flow.py")],
                       env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=Path(__file__).parent.parent)
    assert r.returncode == 0, r.stdout[-6000:] + r.stderr[-2000:]
