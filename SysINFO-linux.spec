# -*- mode: python ; coding: utf-8 -*-
# Linux (Ubuntu) — один ELF, без Windows-артефактов (OwmAgent.exe,
# RAMSPDToolkit.dll, GPUStress.exe, stress.fxo): на Linux вентиляторы/
# температуры/напряжения читаются напрямую из /sys (hwmon/thermal),
# GPU-нагрузка через nvidia-smi.


a = Analysis(
    ['computer_info.py'],
    pathex=[],
    binaries=[],
    datas=[('evglab.png', '.'), ('icon.ico', '.')],
    hiddenimports=[],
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
    name='SysINFO',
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
)
