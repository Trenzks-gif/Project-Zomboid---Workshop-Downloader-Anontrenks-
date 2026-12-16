# PyInstaller spec - build with:  pyinstaller packaging/pzwd.spec --noconfirm
# Produces dist/PZWorkshopDownloader/ (folder build; fast start-up, fewer antivirus false positives).
# For a single file instead, see the comment at the bottom.
from pathlib import Path

root = Path(SPECPATH).parent

a = Analysis(
    [str(root / "run.py")],
    pathex=[str(root)],
    binaries=[],
    datas=[],
    hiddenimports=[],
    # QtWebEngine is needed for the embedded Steam Workshop page, so it is NOT excluded.
    excludes=["tkinter", "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtCharts"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PZWorkshopDownloader",
    console=False,            # no console window; set True to see tracebacks while debugging
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="PZWorkshopDownloader", upx=False)

# One-file variant: remove `exclude_binaries=True` from EXE(...), pass a.binaries and a.datas
# into EXE(...) after a.scripts, and delete the COLLECT(...) line. Start-up is slower because the
# bundle unpacks to a temp folder on every launch.
