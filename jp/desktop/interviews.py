"""The bundled meeting-notes app (JP Notes, a modified Yogurt) and the notes it saves for JP.

JP starts it only after the person confirmed how recording works. JP Notes writes each finished meeting as Markdown into
JP's meetings folder; JP reads those files and copies the one the person picks into the job's folder. Nothing here records.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

from jp import DATA, ROOT, store_package

FOLDER = ROOT / "meetings"
LINKS = DATA / "meetings.json"
CONSENT = DATA / "recording_consent.json"
NAME = "JP Notes"


def exe() -> Path | None:
    """Next to JP.exe when that component was installed; JP_NOTES_EXE points at a build during development."""
    env = os.environ.get("JP_NOTES_EXE")
    p = Path(env) if env else Path(sys.executable).parent / "notes" / f"{NAME}.exe"
    return p if p.exists() else None


def profile() -> Path:
    """JP Notes' own folder. In the Store version it sits next to JP's data: a real folder, where AppData is redirected."""
    return ROOT / "notes" if store_package() else Path(os.environ.get("APPDATA") or Path.home()) / NAME


def consented() -> bool:
    return CONSENT.exists()


def consent() -> None:
    CONSENT.parent.mkdir(parents=True, exist_ok=True)
    CONSENT.write_text(json.dumps({"confirmed_on": date.today().isoformat()}), encoding="utf-8")


def _prepare_profile() -> None:
    """Point JP Notes at JP's folder, without touching anything else the person set there."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    f = profile() / "settings.json"
    if f.exists():
        s = json.loads(f.read_text(encoding="utf-8"))
        if s.get("autoExportFolder"):
            return
    else:
        s = {"reminderOnboarding": "pending", "recordingReminder": True, "includeRecordingCredit": False, "spoken": "multi"}
    s.update(autoExport=True, autoExportFolder=str(FOLDER))
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".jp-tmp")
    tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
    tmp.replace(f)


def start() -> None:
    app = exe()
    if not app:
        raise ValueError("Meeting notes are not installed. Run the JP installer again and tick 'Meeting notes'.")
    if not consented():
        raise ValueError("Read and confirm the recording notice first.")
    _prepare_profile()
    env = {**os.environ, "YOGURT_USER_DATA": str(profile())} if store_package() else None
    subprocess.Popen([str(app)], cwd=str(app.parent), close_fds=True, env=env,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def _links() -> dict:
    try:
        return json.loads(LINKS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def listing() -> list[dict]:
    links, out = _links(), []
    for f in sorted(FOLDER.glob("*.md"), reverse=True) if FOLDER.exists() else []:
        m = re.match(r"(\d{4}-\d{2}-\d{2}) (\d{2})(\d{2}) (.+)", f.stem)
        out.append({"file": f.name, "date": m[1] if m else "", "time": f"{m[2]}:{m[3]}" if m else "",
                    "title": m[4] if m else f.stem, "job_id": (links.get(f.name) or {}).get("job")})
    return out


def link(name: str, job_id: int, job_folder: Path) -> Path:
    src = FOLDER / Path(name).name
    if not src.is_file():
        raise ValueError("That meeting file is gone.")
    day = src.name[:10] if re.match(r"\d{4}-\d{2}-\d{2}", src.name) else date.today().isoformat()
    links = _links()
    old = links.get(src.name) or {}
    if old.get("job") == job_id:  # linked before: refresh that copy, whatever else happened the same day
        dest = job_folder / old["as"]
    else:
        n, dest = 1, job_folder / f"meeting_{day}.md"
        while dest.exists():
            n += 1
            dest = job_folder / f"meeting_{day}_{n}.md"
    shutil.copyfile(src, dest)
    LINKS.write_text(json.dumps({**links, src.name: {"job": job_id, "as": dest.name}}), encoding="utf-8")
    return dest
