# -*- mode: python ; coding: utf-8 -*-
'''
MusicDL Desktop 打包配置
用法: .venv/Scripts/pyinstaller.exe --noconfirm --clean apps/desktop/musicdl.spec
'''
import os
import sys
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

ROOT = os.path.abspath(os.path.join(os.getcwd()))

hiddenimports = []
for pkg in [
    'musicdl', 'curl_cffi', 'av', 'mutagen', 'm3u8', 'ytmusicapi',
    'fake_useragent', 'json_repair', 'orjson', 'filetype', 'emoji',
    'tinytag', 'prettytable', 'pathvalidate', 'bleach', 'bs4', 'lxml',
    'charset_normalizer', 'requests', 'urllib3', 'pycryptodome', 'Cryptodome',
]:
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass
hiddenimports += ['PyQt5.QtPrintSupport', 'PyQt5.sip']

datas = collect_data_files('musicdl') + collect_data_files('fake_useragent')

excludes = [
    'tkinter', 'matplotlib', 'numpy', 'scipy', 'pandas', 'IPython',
    'pytest', 'PIL', 'nodejs_wheel', 'nodejs_wheel_binaries',
    'PyQt5.QtWebEngineWidgets', 'PyQt5.QtQml', 'PyQt5.QtQuick',
    'PyQt5.QtBluetooth', 'PyQt5.QtMultimedia', 'PyQt5.QtDesigner',
    'PyQt5.QtNetworkAuth', 'PyQt5.QtNfc', 'PyQt5.QtPositioning',
    'PyQt5.QtSensors', 'PyQt5.QtSerialPort', 'PyQt5.QtTest',
]

a = Analysis(
    [os.path.join(ROOT, 'apps', 'desktop', 'app.py')],
    pathex=[ROOT, os.path.join(ROOT, 'apps', 'desktop')],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='MusicDL',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(ROOT, 'apps', 'desktop', 'icon.ico'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='MusicDL',
)
