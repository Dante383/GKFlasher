# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = []
hiddenimports += collect_submodules('crcmod')
hiddenimports += collect_submodules('serial')
hiddenimports += collect_submodules('usb')
hiddenimports += collect_submodules('plyer')
hiddenimports += collect_submodules('can')


a = Analysis(
    ['..\\..\\gui.py'],
    pathex=[],
    binaries=[],
    datas=[('..\\..\\flasher\\gkflasher.ui', 'flasher'),
           ('..\\..\\flasher\\gkflasher.qss', 'flasher'),
           ('..\\..\\assets\\Siemens_T_Logo.ico', 'assets'),
           ('..\\..\\build\\out\\assets', 'assets'),
           ('..\\..\\gkflasher.yml', '.')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'openc166', 'tools'],
    noarchive=False,
    #optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='gui',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['..\\..\\assets\\Siemens_T_Logo.ico'],
    contents_directory='.',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='gui',
)
