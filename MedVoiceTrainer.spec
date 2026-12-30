# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

atlas_datas, atlas_binaries, atlas_hiddenimports = collect_all('py_mini_racer')


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=atlas_binaries,
    # Bundle UI locale files so the i18n system finds them at <_MEIPASS>/locales.
    datas=[('app/i18n/locales', 'locales'), ('app/assets/pe-atlas', 'app/assets/pe-atlas')] + atlas_datas,
    hiddenimports=atlas_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # NOTE: 'http', 'urllib', 'email' are intentionally NOT excluded — the
    # anonymous telemetry sender (app/telemetry.py) posts via urllib.request,
    # which pulls in http.client and email. Excluding them breaks the frozen
    # build's telemetry (and any future stdlib HTTP use).
    # ``unittest.mock`` is imported at runtime by the spaced-review builder,
    # and asyncio/provider SDKs require ``concurrent.futures``.  Excluding
    # either creates a frozen-only crash even though source-mode tests pass.
    excludes=['tkinter.test', 'xmlrpc', 'html', 'multiprocessing', 'numpy.testing', 'matplotlib.tests', 'scipy'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='MedVoiceTrainer',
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
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='MedVoiceTrainer',
)
