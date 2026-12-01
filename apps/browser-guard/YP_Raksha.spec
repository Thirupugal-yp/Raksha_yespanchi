# -*- mode: python ; coding: utf-8 -*-
import shutil
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve()
AGENT = ROOT / "agent" / "guard_bootstrap.py"
PROXY_PARTS = ROOT / "proxy" / "gateway_proxy_parts"
if (PROXY_PARTS / "gateway_proxy_parts").is_dir():
    PROXY_PARTS = PROXY_PARTS / "gateway_proxy_parts"
CONFIG = ROOT / "config" / "gateway_guard_config.json"
CODE_ENC = ROOT / "proxy" / "gateway_guard_code.enc"
STUB_DIR = ROOT / "installer" / "frozen_stub"
STUB_DIR.mkdir(parents=True, exist_ok=True)
shutil.copyfile(ROOT / "installer" / "proxy_stub.py", STUB_DIR / "browser_ai_proxy.py")

import sys
sys.path.insert(0, str(PROXY_PARTS))
import bundle_crypto
bundle_crypto.encrypt_parts_bundle(PROXY_PARTS, PROXY_PARTS / "gateway_proxy_parts.enc")
bundle_crypto.encrypt_guard_code_bundle(ROOT, CODE_ENC)

AGENT_MODULES = [
    p.stem for p in (ROOT / "agent").glob("*.py")
    if p.name != "guard_bootstrap.py" and not p.name.startswith("_")
]

datas = [
    (str(STUB_DIR / "browser_ai_proxy.py"), "."),
    (str(CODE_ENC), "."),
    (str(PROXY_PARTS / "gateway_proxy_parts.enc"), "gateway_proxy_parts"),
    (str(PROXY_PARTS / "MANIFEST.txt"), "gateway_proxy_parts"),
    (str(CONFIG), "."),
]
binaries = []

# Offline speech-to-text model for audio/video files (faster-whisper tiny). Best effort fetch.
import sys as _sys
_sys.path.insert(0, str(ROOT / "scripts"))
try:
    from fetch_stt_model import ensure_model

    _stt_dir = ensure_model(ROOT)
except Exception:
    _stt_dir = None
if _stt_dir:
    for _f in Path(_stt_dir).iterdir():
        if _f.is_file():
            datas.append((str(_f), "models/faster-whisper-tiny"))
else:
    print("WARNING: STT model not bundled; audio/video speech falls back to System.Speech / labels.")

hiddenimports = [
    "faster_whisper", "ctranslate2", "av", "onnxruntime", "tokenizers", "huggingface_hub", "olefile", "xlrd",
    "pillow_heif", "psd_tools", "py7zr", "cramjam",
    "pypdf",
    "PIL",
    "PIL.Image",
    "winrt",
    "winrt.windows.foundation",
    "winrt.windows.foundation.collections",
    "winrt.windows.media.ocr",
    "winrt.windows.globalization",
    "winrt.windows.graphics.imaging",
    "winrt.windows.storage.streams",
    "bundle_crypto",
    "baked_uninstall_keys",
    "shlex", "runpy", "csv", "difflib", "glob", "fnmatch", "queue", "secrets", "hmac",
    "gzip", "tarfile", "plistlib", "sqlite3", "xml.etree.ElementTree", "http.server",
    "concurrent.futures", "ctypes.wintypes", "winreg",
    # Search Logs SERP link index (frozen EXE must keep stdlib html.parser).
    "html", "html.parser", "html.entities",
    # Redact-and-send: Office masking (xml.sax) + PDF true redaction (PyMuPDF).
    "xml.sax", "xml.sax.saxutils", "pymupdf", "fitz",
]

for pkg in ("pypdf", "PIL", "winrt", "mitmproxy", "mitmproxy_windows", "pymupdf", "re2", "faster_whisper", "ctranslate2", "av", "onnxruntime", "tokenizers", "pillow_heif", "psd_tools", "py7zr", "cramjam"):
    try:
        tmp_ret = collect_all(pkg)
    except Exception:
        if pkg == "re2":  # optional: rule engine falls back to Python re (time-boxed)
            continue
        raise
    datas += [item for item in tmp_ret[0] if not str(item[0]).lower().endswith((".py", ".pyi"))]
    binaries += tmp_ret[1]
    hiddenimports += tmp_ret[2]

a = Analysis(
    [str(AGENT)],
    pathex=[str(ROOT / "agent"), str(PROXY_PARTS)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=AGENT_MODULES,
    noarchive=False,
    optimize=2,
)
pyz = PYZ(a.pure)

icon_path = str(ROOT / "yp_raksha.ico") if (ROOT / "yp_raksha.ico").exists() else str(ROOT / "gateway_guard.ico")

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="YP_Raksha",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_path,
)
