# -*- mode: python ; coding: utf-8 -*-
# Empaquetado de KOMODO con PyInstaller:  pyinstaller komodo.spec --noconfirm
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = [("komodo/assets", "komodo/assets")]
datas += collect_data_files("qfluentwidgets")
hiddenimports = collect_submodules("paramiko") + collect_submodules("qfluentwidgets")
# Windows: PSRP/WinRM (pypsrp + pyspnego) y SMB (smbprotocol/smbclient); smbclient se importa de forma diferida
for _pkg in ("pypsrp", "spnego", "smbprotocol", "smbclient"):
    hiddenimports += collect_submodules(_pkg)

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tools", "tests", "tkinter", "pkg_resources"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="KOMODO",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon="komodo/assets/komodo.ico" if sys.platform == "win32" else None,
)
