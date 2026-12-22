# PyInstaller: JP.exe as a folder app. Run by installer/build.ps1 with the clean venv in build/venv.
from pathlib import Path

root = Path(SPECPATH).parent
ui = root / "jp" / "desktop"

a = Analysis(
    [str(root / "installer" / "launch.py")],
    pathex=[str(root)],
    datas=[(str(ui / "ui"), "jp/desktop/ui"), (str(ui / "catalog.yaml"), "jp/desktop")],
    hiddenimports=["jp.desktop.selftest", "jp.apply_assist", "jp.research", "jp.tailor", "jp.score", "jp.dupes", "jp.rate",
                   "jp.intake.ats", "jp.intake.himalayas", "jp.intake.rwfa", "jp.intake.manual", "jp.intake.email_alerts"],
    # the developer's own tools never ship: LinkedIn exports, Gmail login, command line; nor rac's importers and renderers
    excludes=["jp.cli", "jp.contacts", "jp.inbox", "jp.intake.gmail_alerts", "rac.cli", "rac.ingest", "rac.render",
              "pymupdf", "fitz", "html2text", "tkinter", "pytest", "IPython", "numpy", "PIL", "setuptools", "pip"],
    optimize=2,  # no docstrings or asserts in the shipped code
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="JP", console=False, icon=str(root / "build" / "icons" / "jp.ico"),
          version=str(root / "build" / "version.txt"), upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="JP", upx=False)
