# -*- mode: python ; coding: utf-8 -*-
# Build on macOS:  pyinstaller YP_Raksha.macos.spec
# Output: dist/YP_Raksha.app
import shutil
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve()
AGENT = ROOT / "agent" / "guard_bootstrap.py"
PROXY_PARTS = ROOT / "proxy" / "gateway_proxy_parts"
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
sys.path.insert(0, str(ROOT / "scripts"))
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
    print("WARNING: STT model not bundled; audio/video speech will fall back to metadata labels.")

hiddenimports = [
    "faster_whisper", "ctranslate2", "av", "onnxruntime", "tokenizers", "huggingface_hub", "olefile", "xlrd",
    "pillow_heif", "psd_tools", "py7zr", "cramjam",
    "pypdf",
    "PIL",
    "PIL.Image",
    "bundle_crypto",
    "shlex", "runpy", "csv", "difflib", "glob", "fnmatch", "queue", "secrets", "hmac",
    "gzip", "tarfile", "plistlib", "sqlite3", "xml.etree.ElementTree", "http.server",
    "concurrent.futures", "fcntl",
    # PDF native text + scanned-PDF OCR render + true redaction (same as Windows spec).
    "pymupdf", "fitz",
    # Redact-and-send: Office masking.
    "xml.sax", "xml.sax.saxutils",
    # Apple Vision OCR (images / scanned PDFs) — macOS equivalent of Windows.Media.Ocr.
    "Vision", "Foundation",
]

for pkg in (
    "pypdf",
    "PIL",
    "mitmproxy",
    "mitmproxy_macos",
    "re2",  # google-re2: linear-time Guard rule regex (no catastrophic backtracking)
    "pymupdf",
    "pillow_heif",
    "psd_tools",
    "py7zr",
    "cramjam",
    "faster_whisper",
    "ctranslate2",
    "av",
    "onnxruntime",
    "tokenizers",
    "Vision",
    "Quartz",
    "Cocoa",
    "CoreFoundation",
    "Foundation",
    "AppKit",
    "ApplicationServices",
):
    try:
        tmp_ret = collect_all(pkg)
    except Exception:
        continue
    datas += [item for item in tmp_ret[0] if not str(item[0]).lower().endswith((".py", ".pyi"))]
    binaries += tmp_ret[1]
    hiddenimports += tmp_ret[2]
hiddenimports += [
    "Quartz",
    "Quartz.CoreGraphics",
    "Cocoa",
    "AppKit",
    "ApplicationServices",
    "objc",
]

a = Analysis(
    [str(AGENT)],
    pathex=[str(ROOT / "agent"), str(PROXY_PARTS)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["winrt", "mitmproxy_windows", *AGENT_MODULES],
    noarchive=False,
    optimize=2,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="YP_Raksha",
    debug=False,
    bootloader_ignore_signals=False,
    strip=True,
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
    name="YP_Raksha",
)

mac_icon = str(ROOT / "yp_raksha.icns") if (ROOT / "yp_raksha.icns").is_file() else (str(ROOT / "gateway_guard.icns") if (ROOT / "gateway_guard.icns").is_file() else None)

app = BUNDLE(
    coll,
    name="YP_Raksha.app",
    icon=mac_icon,
    bundle_identifier="com.yespanchi.raksha",
    info_plist={
        "CFBundleDisplayName": "YP Raksha",
        "CFBundleName": "YP Raksha",
        "CFBundleShortVersionString": "1.5.15",
        "CFBundleVersion": "1.5.15",
        "LSBackgroundOnly": False,
        "NSHighResolutionCapable": True,
        "NSAppleEventsUsageDescription": (
            "YP Raksha needs Apple Events to guard ChatGPT, Claude, and other AI apps "
            "before prompts are sent."
        ),
        "NSAccessibilityUsageDescription": (
            "YP Raksha needs Accessibility to read AI app composers and block restricted "
            "prompts before send (same role as Windows UI Automation)."
        ),
    },
)
