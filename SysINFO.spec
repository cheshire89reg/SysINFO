# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['computer_info.py'],
    pathex=[],
    binaries=[],
    datas=[('evglab.png', '.'), ('icon.ico', '.'),
           # Встроенный сенсорный агент (OWM-Lib, без WMI/админа).
           # Собирается отдельно MSBuild: owm\OwmAgent.csproj → owm\Bin\Release\.
           # Ring0-драйвер (WinRing0) встроен в EXE агента как ресурс —
           # агент извлекает сам, отдельно sys не бандлится.
           # RAMSPDToolkit.dll — чтение SPD5-хабов (температуры DIMM),
           # агенту нужна рядом с EXE (Private=true → выкладывается в Bin).
           ('owm/Bin/Release/OwmAgent.exe', '.'),
           ('owm/Bin/Release/RAMSPDToolkit.dll', '.'),
           # Искусственная нагрузка GPU (D3D11 compute-шадер, MSVC x64):
           # GPUStress.exe + stress.fxo (fxc cs_5_1). Запускается кнопкой
           # «Нагрузка» в карточке «Видеокарта», останавливается stop-файлом.
           ('gpustress/Bin/GPUStress.exe', '.'),
           ('gpustress/Bin/stress.fxo', '.')],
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
    icon=['icon.ico'],
)
