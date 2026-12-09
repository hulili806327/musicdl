# -*- mode: python ; coding: utf-8 -*-
'''
MusicDL Server 打包配置（带控制台窗口，方便看访问地址）
用法: .venv/Scripts/pyinstaller.exe --noconfirm --clean apps/server/server.spec
'''
import os
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

ROOT = os.path.abspath(os.getcwd())

hiddenimports = []
for pkg in [
    'musicdl', 'curl_cffi', 'av', 'mutagen', 'm3u8', 'ytmusicapi',
    'fake_useragent', 'json_repair', 'orjson', 'filetype', 'emoji',
    'tinytag', 'prettytable', 'pathvalidate', 'bleach', 'bs4', 'lxml',
    'charset_normalizer', 'requests', 'urllib3', 'pycryptodome', 'Cryptodome',
    'flask', 'werkzeug', 'jinja2', 'click', 'itsdangerous', 'markupsafe',
]:
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass

datas = collect_data_files('musicdl') + collect_data_files('fake_useragent')

WEBPLAYER = os.path.join(ROOT, 'apps', 'server', 'webplayer')
datas += [
    (os.path.join(WEBPLAYER, 'app.py'), 'webplayer'),
    (os.path.join(WEBPLAYER, 'static'), 'webplayer/static'),
]

excludes = ['tkinter', 'matplotlib', 'numpy', 'scipy', 'pandas', 'IPython',
            'pytest', 'PIL', 'nodejs_wheel', 'nodejs_wheel_binaries', 'PyQt5']

a = Analysis(
    [os.path.join(ROOT, 'apps', 'server', 'server.py')],
    pathex=[ROOT],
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
    a.binaries,
    a.datas,
    [],
    name='MusicDL Server',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon=os.path.join(ROOT, 'apps', 'desktop', 'icon.ico'),
)
