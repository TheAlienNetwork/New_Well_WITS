# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_all

# Portable paths relative to this spec file (no hardcoded C:\... paths)
spec_dir = os.path.dirname(os.path.abspath(SPEC))
datas = []
for name in ('WITS Simulator logo.png', 'WITS Simulator logo.ico'):
    path = os.path.join(spec_dir, name)
    if os.path.isfile(path):
        datas.append((path, '.'))
icon_path = os.path.join(spec_dir, 'WITS Simulator logo.ico')
binaries = []
hiddenimports = ['PyQt6.QtCore', 'PyQt6.QtWidgets', 'PyQt6.QtGui', 'matplotlib.backends.backend_qtagg', 'mpl_toolkits.mplot3d', 'numpy']
tmp_ret = collect_all('matplotlib')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('numpy')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['wits-ScarSpace.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='NeuralDrill_WITS_Simulator_v1.11',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version='version_info.txt',
    icon=icon_path if os.path.isfile(icon_path) else 'NONE',
)
