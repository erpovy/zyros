# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

ROOT = Path(SPECPATH)

datas = [
    (str(ROOT / "zyros" / "hud"), "zyros/hud"),
]
for asset in (ROOT / "zyros" / "builtin_skills").glob("*/*"):
    if asset.name in {"skill.py", "meta.json"}:
        datas.append((str(asset), str(asset.parent.relative_to(ROOT))))
datas += collect_data_files("docx") + collect_data_files("pypdfium2_raw") + collect_data_files("pypdfium2")
binaries = collect_dynamic_libs("pypdfium2_raw")
hiddenimports = [
    "zyros.skill_runner",
    "zyros.setup_deps",
    "zyros.updater",
    "zyros.fastpath",
    "zyros.attachments",
    "zyros.selection",
    "zyros.watchers",
    "zyros.mcp_client",
    "zyros.voice.ducking",
    "keyring.backends.Windows",
    "win32ctypes.pywin32",
    "comtypes.stream",
    "pycaw.pycaw",
    "pyperclip",
    "pygetwindow",
    "pyautogui",
    "keyboard",
    "psutil",
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageOps",
    "PIL.ImageFilter",
    "PIL.ImageEnhance",
    "PIL.ImageFont",
    "PIL.ImageGrab",
    "pypdf",
    "openpyxl",
    "openpyxl.chart",
    "openpyxl.formula.tokenizer",
    "lxml.etree",
    "imaplib",
    "av",
    "av.audio.resampler",
    "av.video.reformatter",
    "email.message",
    "email.policy",
    "email.parser",
    "wave",
    "webbrowser",
    "ast",
    "statistics",
    "ipaddress",
    "html.parser",
    "xml.etree.ElementTree",
    "qrcode",
    "yaml",
    "anthropic",
    "httpx",
]

for pkg in ("webview", "ctranslate2", "onnxruntime", "pythonnet", "clr_loader", "ddgs"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += [
        m for m in h
        if "__pyinstaller" not in m
        and "_pyinstaller" not in m
        and not m.startswith(("onnxruntime.tools", "onnxruntime.transformers", "ctranslate2.converters"))
    ]

datas += collect_data_files("_sounddevice_data")
datas += collect_data_files("faster_whisper")

# Piper: yalnızca espeak-ng-data ve espeakbridge.pyd alınır (büyük hebrew/tashkeel modelleri hariç)
import piper as _piper
_piper_dir = Path(_piper.__file__).parent
if (_piper_dir / "espeak-ng-data").is_dir():
    datas.append((str(_piper_dir / "espeak-ng-data"), "piper/espeak-ng-data"))
if (_piper_dir / "espeakbridge.pyd").is_file():
    binaries.append((str(_piper_dir / "espeakbridge.pyd"), "piper"))

hiddenimports += [m for m in collect_submodules("piper") if not m.startswith("piper.train")]
hiddenimports += collect_submodules("keyring.backends")
hiddenimports += [m for m in collect_submodules("win32ctypes") if ".tests" not in m]
binaries += collect_dynamic_libs("sounddevice")

a = Analysis(
    [str(ROOT / "zyros" / "__main__.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "pytest",
        "_pytest",
        "tkinter",
        "pydoc_data",
        "PyInstaller",
        "webview.__pyinstaller",
        "pythonnet._pyinstaller",
        "onnxruntime.tools",
        "onnxruntime.transformers",
        "ctranslate2.converters",
        "piper.train",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Zyros",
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
    icon=str(ROOT / "zyros" / "hud" / "zyros.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Zyros",
)
