# Part of Gateway browser_ai_proxy — do not import directly.
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import sys
import threading
import time
import urllib
import urllib.parse
import zipfile

try:
    from mitmproxy import http  # noqa: F401 — annotations + flow helpers
except Exception:  # pragma: no cover — unit tests / offline classify
    class _HttpStub:  # type: ignore
        HTTPFlow = object
    http = _HttpStub()  # type: ignore



_FAKE_UPLOAD_NAMES = frozenset()

# Generic media stems are no longer blacklisted — if a user uploads screenshot.png, photo.jpg,
# or presentation.pptx, that is their real filename and must be preserved as-is.
_GENERIC_VENDOR_MEDIA_STEMS = frozenset()

# Only match anonymous numbered attachment/document/image placeholders synthesized by the proxy itself
_GENERATED_UPLOAD_NAME_RE = re.compile(
    r"^(?:attachment|document|image)(?:[-\s]\d+)?$",
    re.I,
)

_UPLOAD_NAME_EXTS = frozenset({
    # 1. Documents and Office Files
    ".pdf", ".doc", ".docx", ".dot", ".dotx", ".dotm", ".odt", ".rtf", ".txt",
    ".md", ".markdown", ".mdown", ".tex", ".latex", ".xls", ".xlsx", ".xlsm",
    ".xlsb", ".xlt", ".xltx", ".xltm", ".csv", ".tsv", ".ods", ".numbers",
    ".ppt", ".pptx", ".pptm", ".pot", ".potx", ".potm", ".odp", ".key", ".pub",
    ".vsd", ".vsdx", ".xps", ".oxps", ".epub", ".azw", ".azw3", ".kfx", ".fb2",
    ".mobi", ".djvu", ".djv", ".ps", ".eps", ".cbz", ".cbr",
    # 2. Programming and Source Code Files
    ".py", ".pyw", ".pyi", ".pyx", ".pyc", ".pyd", ".js", ".mjs", ".cjs",
    ".ts", ".tsx", ".mts", ".cts", ".html", ".htm", ".css", ".sass", ".scss",
    ".less", ".java", ".class", ".jar", ".war", ".c", ".h", ".cpp", ".cc",
    ".cxx", ".hpp", ".hh", ".hxx", ".cs", ".csx", ".fs", ".fsi", ".fsx",
    ".go", ".rs", ".rlib", ".php", ".phtml", ".phar", ".rb", ".rake", ".gemspec",
    ".swift", ".kt", ".kts", ".dart", ".r", ".rmd", ".rds", ".rdata",
    ".m", ".mlx", ".mat", ".jl", ".scala", ".sc", ".pl", ".pm", ".t",
    ".lua", ".sh", ".bash", ".zsh", ".fish", ".bat", ".cmd", ".ps1", ".psm1",
    ".psd1", ".asm", ".s", ".f", ".for", ".f90", ".f95", ".cbl", ".cob",
    ".cpy", ".mm", ".ex", ".exs", ".erl", ".hrl", ".hs", ".lhs", ".clj",
    ".cljs", ".cljc", ".edn", ".lisp", ".lsp", ".cl", ".pro", ".sol", ".sql",
    ".graphql", ".gql", ".proto", ".wasm", ".wat", ".ipynb", ".jsx",
    # 3. Web Development, Configuration and Project Files
    ".json", ".jsonl", ".ndjson", ".jsonc", ".xml", ".yaml", ".yml", ".toml", ".ini",
    ".conf", ".config", ".cfg", ".env", ".properties", ".editorconfig", ".map",
    ".vue", ".svelte", ".aspx", ".ascx", ".cshtml", ".razor", ".manifest",
    ".webmanifest", ".tf", ".tfvars", ".tfstate", ".j2", ".jinja", ".jinja2",
    ".cmake", ".gradle", ".pom", ".sln", ".slnx", ".csproj", ".vcxproj",
    ".fsproj", ".lock", ".diff", ".patch", ".log", ".dockerfile", ".makefile",
    ".gitignore", ".npmrc",
    # 4. Images and Graphics
    ".jpg", ".jpeg", ".jpe", ".png", ".gif", ".webp", ".avif", ".heif", ".heic",
    ".bmp", ".dib", ".tif", ".tiff", ".svg", ".ico", ".cur", ".psd", ".psb",
    ".ai", ".indd", ".idml", ".cdr", ".xcf", ".kra", ".afphoto", ".afdesign",
    ".raw", ".dng", ".cr2", ".cr3", ".nef", ".arw", ".orf", ".rw2", ".raf",
    ".jp2", ".j2k", ".pbm", ".pgm", ".ppm", ".pnm", ".exr", ".hdr", ".tga",
    ".dds", ".ktx", ".ktx2", ".blend", ".ora", ".wmf", ".emf", ".jxl",
    # 5. Audio Files
    ".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg", ".opus", ".wma", ".aiff",
    ".aif", ".mid", ".midi", ".amr", ".ra", ".ram", ".au", ".caf", ".ape",
    ".ac3", ".dts", ".weba", ".pcm", ".sf2", ".sfz", ".aup3", ".band", ".als",
    ".flp", ".logicx", ".ptx",
    # 6. Video and Animation
    ".mp4", ".m4v", ".mpeg", ".mpg", ".mov", ".avi", ".mkv", ".webm", ".wmv",
    ".flv", ".3gp", ".3g2", ".mts", ".m2ts", ".vob", ".ogv", ".qtl", ".lottie",
    ".aep", ".aepx", ".prproj", ".drp", ".fcpxml", ".avp", ".srt", ".vtt",
    ".ass", ".ssa", ".ttml", ".dfxp", ".ts", ".m3u8", ".mpd", ".m4s",
    # 7. Compressed Files and Archives
    ".zip", ".rar", ".7z", ".tar", ".gz", ".gzip", ".tar.gz", ".tgz", ".bz2",
    ".tar.bz2", ".tbz2", ".xz", ".tar.xz", ".txz", ".zst", ".tar.zst", ".cab",
    ".iso", ".dmg", ".img", ".wim", ".msi", ".ear", ".apk", ".aab", ".deb",
    ".rpm", ".appimage", ".pkg", ".app", ".sfx", ".lzh", ".lha", ".z", ".par2",
    # 8. Database and Data Storage Files
    ".db", ".sqlite", ".sqlite3", ".dump", ".backup", ".mdb", ".accdb", ".bak",
    ".trn", ".dmp", ".exp", ".dat", ".duckdb", ".ldb", ".sst", ".parquet",
    ".orc", ".avro", ".feather", ".arrow", ".arrows", ".h5", ".hdf5", ".nc",
    ".pkl", ".pickle", ".joblib", ".pb", ".protobuf", ".msgpack", ".mpk",
    ".bson", ".cbor", ".sas7bdat", ".sas7bcat", ".xpt", ".sav", ".zsav",
    ".por", ".dta", ".wal", ".ibd",
    # 9. AI, Machine Learning and Deep Learning Files
    ".pt", ".pth", ".jit", ".tflite", ".keras", ".weights.h5", ".onnx",
    ".blob", ".engine", ".plan", ".mlmodel", ".mlpackage", ".gguf", ".ggml",
    ".safetensors", ".spm", ".ckpt", ".checkpoint", ".npz", ".npy", ".ubj",
    ".model", ".cbm", ".dvc", ".faiss", ".index", ".ann", ".lance",
    ".onnx_data",
    # 10. Executable, Installer and Binary Files
    ".exe", ".dll", ".sys", ".cpl", ".scr", ".msp", ".msix", ".appx",
    ".appxbundle", ".so", ".dylib", ".kext", ".dex", ".odex", ".vdex", ".elf",
    ".bin", ".hex", ".fw", ".obj", ".o", ".pdb", ".dsym", ".core",
    # 11. Security, Certificates and Cryptographic Files
    ".pem", ".crt", ".cer", ".cert", ".csr", ".der", ".p7b", ".p7c", ".p12",
    ".pfx", ".key", ".pub", ".asc", ".gpg", ".pgp", ".jks", ".keystore",
    ".pk8", ".p7s", ".sig", ".sha256", ".sha512", ".md5", ".sha1", ".hc",
    ".spdx",
    # 12. Email, Messaging and Contact Files
    ".eml", ".msg", ".pst", ".ost", ".mbox", ".emlx", ".vcf", ".ics", ".ical",
    # 13. Fonts and Typography
    ".ttf", ".otf", ".woff", ".woff2", ".eot", ".pfa", ".pfb", ".afm",
    ".pfm", ".ttc", ".otc", ".sfd",
    # 14. CAD, 3D Models, Engineering and Manufacturing
    ".dwg", ".dxf", ".step", ".stp", ".iges", ".igs", ".stl", ".obj",
    ".gltf", ".glb", ".fbx", ".3ds", ".sldprt", ".sldasm", ".slddrw", ".f3d",
    ".f3z", ".fcstd", ".skp", ".rvt", ".rfa", ".ifc", ".x_t", ".x_b",
    ".scad", ".gcode", ".nc", ".tap", ".kicad_sch", ".kicad_pcb", ".gbr",
    ".ger", ".gtl", ".gbl", ".brd", ".sch", ".pcbdoc", ".schdoc", ".vi",
    ".lvproj", ".slx", ".mdl", ".cnc", ".stpnc",
    # 15. GIS, Maps and Geographic Data
    ".shp", ".shx", ".dbf", ".prj", ".geojson", ".kml", ".kmz", ".gpkg",
    ".gpx", ".tab", ".mif", ".mid", ".fgb", ".topojson", ".las", ".laz",
    ".grib", ".grb", ".grb2", ".mbtiles", ".pmtiles", ".osm", ".pbf", ".wkt",
    # 16. Operating System and System Files
    ".lnk", ".reg", ".evtx", ".pf", ".service", ".socket", ".timer", ".cron",
    ".plist", ".crash", ".ips", ".swp", ".swo", ".vmdk", ".vdi", ".vhd",
    ".vhdx", ".qcow2", ".vmx", ".vbox", ".ovf", ".ova", ".rom", ".cap", ".fd",
    # 17. Scientific, Mathematical and Research Files
    ".bib", ".ris", ".enl", ".enlx", ".rdf", ".nb", ".wl", ".fits", ".fit",
    ".fts", ".dcm", ".nii", ".fa", ".fasta", ".fna", ".fq", ".fastq",
    ".bam", ".sam", ".pdb", ".cif", ".zarr", ".qmd",
    # 18. E-commerce, Payments and Business Data
    ".ofx", ".qfx", ".qif", ".qbb", ".qbm", ".qbw", ".edi", ".x12",
    # 19. Gaming, Virtual Reality and Digital Assets
    ".unity", ".prefab", ".asset", ".unitypackage", ".uproject", ".uasset",
    ".umap", ".godot", ".tscn", ".tres", ".mcworld", ".mca", ".save", ".pak",
    ".pck", ".bundle", ".wrl", ".x3d", ".x3db", ".x3dv", ".usd", ".usda",
    ".usdc", ".usdz", ".bvh", ".3mf", ".amf", ".shader", ".hlsl", ".glsl",
    # 20. Miscellaneous and Specialized Formats
    ".warc", ".wacz", ".mhtml", ".mht", ".har", ".po", ".pot", ".mo",
    ".xliff", ".xlf", ".strings", ".stringsdict", ".arb", ".rc", ".res",
    ".storyboard", ".xib", ".asice", ".asics",
})

_STANDALONE_UPLOAD_FILENAMES = frozenset({
    "dockerfile", ".dockerignore", "makefile", "jenkinsfile", "procfile",
    "gemfile", "rakefile", "justfile", "brewfile", "vagrantfile", "license",
    "license.txt", "licence", "readme", "readme.txt", "readme.md", "changelog",
    "contributing", "codeowners", "notice", ".gitignore", ".gitattributes",
    ".editorconfig", ".env", ".env.local", ".env.production", ".env.development",
    ".npmrc", ".pypirc", ".bashrc", ".zshrc", ".profile", ".nvmrc", ".node-version",
    "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    "requirements.txt", "pyproject.toml", "setup.py", "setup.cfg", "cargo.toml",
    "go.mod", "go.sum", "pom.xml", "cmakelists.txt", "config", "authorized_keys",
    "known_hosts", "id_rsa", "id_ed25519", "robots.txt", "sitemap.xml",
    "manifest.json", "site.webmanifest", "compose.yaml", "compose.yml",
    "docker-compose.yml", "chart.yaml", "values.yaml", "mlmodel",
})

# Upload metadata sometimes leaks the site host as a "filename". Any hostname, not a product list.
_HOSTNAME_LABEL_RE = re.compile(
    r"^(?:[a-z0-9-]+\.)+(?:com|ai|org|net|io|dev|app|co|info|me|gg)(?:\.[a-z]{2})?$",
    re.I,
)

# ChatGPT page/CDN JSON leaks script names (analytics.js) onto cached PDFs.
_WIRE_JUNK_NAME_EXTS = frozenset({
    ".map", ".woff", ".woff2", ".ttf", ".eot", ".ico",
})
_WIRE_JUNK_STEM_RE = re.compile(
    r"(?:^|[-_.])("
    r"analytics|gtag|gtm|googletag|pixel|tracking|beacon|rum|"
    r"webpack|chunk|polyfill|hot-update|vendorbundle|sentry|"
    r"datadog|newrelic|segment|mixpanel|hotjar|clarity|intercom"
    r")(?:[-_.]|$)",
    re.I,
)
_WIRE_JUNK_EXACT = frozenset({
    "analytics.js", "gtag.js", "gtm.js", "ga.js", "fbevents.js",
    "tag.js", "sdk.js", "beacon.js", "rum.js", "vendor.js",
    "chunk.js", "runtime.js", "polyfill.js", "hot-update.js",
})

# ChatGPT Desktop / Codex / Cursor / Claude IDE configs — never user uploads.
# Hydrating these from ~/.cursor or ~/.claude caused Prompt Log spam
# ("hii (cli-config.json)") and a File Policy block/retry loop on Send.
_DESKTOP_IDE_CONFIG_NAMES = frozenset({
    "cli-config.json",
    "argv.json",
    "keybindings.json",
    "tasks.json",
    "launch.json",
    "extensions.json",
})
_DESKTOP_IDE_PATH_MARKERS = (
    "/.cursor/",
    "/.claude/",
    "/.codex/",
    "/.chatgpt/",
    "/library/application support/codex/",
    "/library/application support/claude/",
    "/library/application support/cursor/",
    "/library/application support/openai/",
    "/library/application support/com.openai.",
)


# Names the site itself gave to a file it attached: the filename of a form part, a create-file
# request, an item of the Send's attachment list. The name filters below exist for names GUESSED
# from page traffic (analytics.js, launch.json …); a person may attach a file with any such name,
# and dropping it lost the file. Attached names skip every name filter.
_ATTACHED_NAMES: dict[str, float] = {}
_ATTACHED_NAMES_LOCK = threading.Lock()
_ATTACHED_NAME_TTL = 60 * 60.0
# What a script writes when it has no name ("blob" is the FormData default), never a user's file.
_NO_NAME_LABELS = frozenset({"blob", "file", "files", "upload", "attachment", "document", "image", "data", "unknown", "untitled"})


def _plain_base_name(name: str) -> str:
    n = urllib.parse.unquote((name or "").strip().strip('"'))
    return n.replace("\\", "/").rsplit("/", 1)[-1].strip()


def trust_attached_name(name: str) -> None:
    """Remember that a site attached a file under exactly this name."""
    n = _plain_base_name(name)
    low = n.lower()
    if not n or len(n) > 255 or low in _NO_NAME_LABELS or re.search(r"[\x00-\x1f]", n):
        return
    has_ext = bool(re.search(r"\.[A-Za-z][A-Za-z0-9_+-]{0,15}$", n))
    if not has_ext and (
        _GENERATED_UPLOAD_NAME_RE.fullmatch(low)
        or re.fullmatch(r"(?:file[-_])?[A-Za-z0-9_-]{20,}", n)          # storage id
        or re.fullmatch(r"[0-9a-f]{8,}(?:-[0-9a-f]{4,})+", low)         # uuid
    ):
        return
    now = time.time()
    with _ATTACHED_NAMES_LOCK:
        _ATTACHED_NAMES[low] = now
        if len(_ATTACHED_NAMES) > 20_000:
            for k in [k for k, ts in _ATTACHED_NAMES.items() if now - ts > _ATTACHED_NAME_TTL]:
                _ATTACHED_NAMES.pop(k, None)


def is_attached_name(name: str) -> bool:
    ts = _ATTACHED_NAMES.get(_plain_base_name(name).lower())
    return bool(ts) and time.time() - ts < _ATTACHED_NAME_TTL


def _is_desktop_ide_config_name(name: str) -> bool:
    """True for IDE/agent config basenames that must never be treated as ChatGPT uploads."""
    n = (name or "").strip().replace("\\", "/").rsplit("/", 1)[-1].lower()
    return bool(n) and n in _DESKTOP_IDE_CONFIG_NAMES and not is_attached_name(n)


def _is_desktop_ide_config_path(path: str) -> bool:
    """True when a local path is under Cursor/Claude/Codex/ChatGPT app config dirs."""
    p = (path or "").replace("\\", "/").lower()
    if not p:
        return False
    return any(m in p for m in _DESKTOP_IDE_PATH_MARKERS)


def _is_desktop_ide_config_noise(name: str = "", path: str = "") -> bool:
    """Reject IDE config files from upload cache / hydrate / Prompt Logs."""
    if _is_desktop_ide_config_name(name):
        return True
    if path and _is_desktop_ide_config_path(path):
        return True
    # Bare settings.json only from IDE config dirs (Downloads/settings.json stays valid).
    n = (name or "").strip().replace("\\", "/").rsplit("/", 1)[-1].lower()
    if n == "settings.json" and path and _is_desktop_ide_config_path(path):
        return True
    return False


def _is_generic_vendor_media_label(name: str) -> bool:
    """True only for completely empty or nameless placeholders."""
    n = (name or "").strip().lower()
    return not n or n in _FAKE_UPLOAD_NAMES


def _is_fake_upload_name(name: str) -> bool:
    n = (name or "").strip().lower()
    if is_attached_name(n):
        return False
    if not n or n in _FAKE_UPLOAD_NAMES:
        return True
    if _is_desktop_ide_config_name(n):
        return True
    if _GENERATED_UPLOAD_NAME_RE.fullmatch(n):
        return True
    if _is_generic_vendor_media_label(n):
        return True
    return False


def _is_wire_junk_filename(name: str) -> bool:
    """True for ChatGPT/Gemini page-asset names that must never become Prompt Log labels."""
    n = (name or "").strip().replace("\\", "/").rsplit("/", 1)[-1].lower()
    if not n:
        return True
    if is_attached_name(n):
        return False
    if n in _WIRE_JUNK_EXACT or n in _FAKE_UPLOAD_NAMES:
        return True
    if _is_desktop_ide_config_name(n):
        return True
    stem, ext = (n.rsplit(".", 1) + [""])[:2] if "." in n else (n, "")
    ext = f".{ext}" if ext else ""
    if ext in _WIRE_JUNK_NAME_EXTS:
        return True
    if ext in {".js", ".mjs", ".css", ".html", ".htm"} and _WIRE_JUNK_STEM_RE.search(stem):
        return True
    return False


def _name_fits_upload_bytes(name: str, raw: bytes = b"", content_type: str = "") -> bool:
    """False when a leaked script name is stamped onto a PDF/image/office body."""
    n = (name or "").strip().lower().rsplit("/", 1)[-1]
    if not n or _is_wire_junk_filename(n):
        return False
    data = raw or b""
    ct = (content_type or "").lower()
    ext = ""
    if "." in n:
        ext = "." + n.rsplit(".", 1)[-1]
    is_pdf = data[:5] == b"%PDF-" or "pdf" in ct
    is_img = (
        (len(data) >= 3 and data[0] == 0xFF and data[1] == 0xD8 and data[2] == 0xFF)
        or data.startswith(b"\x89PNG\r\n\x1a\n")
        or data.startswith(b"GIF87a") or data.startswith(b"GIF89a")
        or (data[:4] == b"RIFF" and len(data) >= 12 and data[8:12] == b"WEBP")
        or "image/" in ct
    )
    is_office = data[:2] == b"PK"
    if ext in {".js", ".mjs", ".css", ".map", ".html", ".htm", ".woff", ".woff2"}:
        if is_pdf or is_img or is_office:
            return False
    if is_pdf and ext in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".wav"}:
        return False
    if is_office and ext in {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".wav", ".txt"}:
        return False
    if is_img and ext in {".pdf", ".docx", ".xlsx", ".pptx", ".zip"}:
        return False
    return True


def _upload_name_quality(name: str, raw: bytes = b"", content_type: str = "") -> int:
    """Higher is a better user-picked name. 0 = fake/empty (do not bind)."""
    n = (name or "").strip()
    if not n or not _is_real_user_upload_name(n):
        return 0
    if raw and not _name_fits_upload_bytes(n, raw, content_type):
        return 0
    score = 2 if _has_any_file_extension(n) else 1
    # Document-style names (04-Feature-Buttons.pdf) beat generic leftovers.
    if re.search(r"[\d()]", n):
        score += 2
    if n.lower().endswith((".pdf", ".docx", ".xlsx", ".pptx", ".png", ".jpg", ".jpeg", ".zip")):
        score += 1
    return score


def _has_any_file_extension(name: str) -> bool:
    """True for ANY real file extension (pdf/docx/json/png/zip/code/… — not only a few)."""
    base = (name or "").strip().rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if not base:
        return False
    base_l = base.lower()
    if base_l in _STANDALONE_UPLOAD_FILENAMES:
        return True
    # Single-dot dotfiles (.env, .gitignore, etc.)
    if base.startswith(".") and base.count(".") == 1:
        return True
    if "." not in base:
        return False
    ext = "." + base.rsplit(".", 1)[-1].lower()
    # Reject pure numbers after a dot (e.g. .3, .0, .5 in "GLM 5.3", "GPT 4.0", "v2.0")
    if ext[1:].isdigit():
        return False
    # Real extensions start with a letter or digit
    if not re.fullmatch(r"\.[a-z0-9][a-z0-9_+-]{0,15}", ext):
        return False
    if ext in _UPLOAD_NAME_EXTS:
        return True
    return False


def _is_snake_case_wire_filename(name: str) -> bool:
    """True for ChatGPT JSON keys leaked as names: composer_rendered, asset_pointer.

    A real upload has an extension (UnifAI_Competitive_Position_and_Gaps.docx) or a
    human label (Gateway Product (1)). All-lowercase snake_case with no extension
    is a wire field, not the file the user picked.
    """
    n = (name or "").strip()
    if not n or _has_any_file_extension(n):
        return False
    return bool(re.fullmatch(r"[a-z][a-z0-9]*(_[a-z0-9]+)+", n))


def _looks_like_site_or_tab_label_not_file(name: str) -> bool:
    """Reject hostnames / AI site labels that ChatGPT sometimes leaks as file names."""
    n = (name or "").strip()
    if not n:
        return True
    base = n.replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
    if base in _STANDALONE_UPLOAD_FILENAMES:
        return False
    compact = n.replace(" ", "")
    if _HOSTNAME_LABEL_RE.fullmatch(compact):
        return True
    # Model / agent names like "GLM 5.3", "GPT-4", "Claude 3.5 Sonnet", "Mistral Large"
    if re.match(r"^(?:glm|gpt|claude|gemini|mistral|mixtral|llama|deepseek|qwen|grok|yi|command-r)\b", n.strip(), re.I):
        if not any(ext in n.lower() for ext in _UPLOAD_NAME_EXTS):
            return True
    # Extensionless chat-tab / product titles — not user file picks.
    # Keep Gemini-style extensionless names that include digits/parens (e.g. 'Gateway Product (1)').
    if not _has_any_file_extension(n):
        if _HOSTNAME_LABEL_RE.fullmatch(n.strip()):
            return True
        words = [w for w in re.split(r"\s+", n.strip()) if w]
        # Single brand/chat token ("Gateway", "Greeting") with no digits/parens.
        if (
            len(words) == 1
            and not re.search(r"[\d()_\-./\\]", n)
            and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,48}", words[0] or "")
        ):
            return True
        if (
            2 <= len(words) <= 6
            and not re.search(r"[\d()_\-./\\]", n)
            and all(re.fullmatch(r"[A-Za-z]+", w) for w in words)
        ):
            return True
    return False


def _json_name_field_ok(name: str, field: str = "") -> bool:
    """True when a JSON name/title value is safe as a user filename.

    ChatGPT often puts chat titles / product labels in bare name/title fields.
    Prefer file_name/filename; only accept name/title when file-like.
    """
    n = (name or "").strip()
    if not n or not _is_real_user_upload_name(n):
        return False
    field_l = (field or "").lower()
    if field_l in ("name", "title", "label", "model"):
        # Chat title / model picker. The original upload name is file_name or filename=.
        return _has_any_file_extension(n)
    return True


def _prefer_real_filenames(names: list[str]) -> list[str]:
    """Keep every real file name; prefer ANY extensioned name first, then extensionless."""
    real = [n for n in names if _is_real_user_upload_name(n)]
    with_ext = [n for n in real if _has_any_file_extension(n)]
    without = [n for n in real if not _has_any_file_extension(n)]
    # Stable de-dupe
    out: list[str] = []
    seen: set[str] = set()
    for n in with_ext + without:
        key = n.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(n)
    return out


def _is_real_user_upload_name(name: str) -> bool:
    """True when filename looks like a user-picked name (not Guard/site placeholder).

    Applies to ALL file types (office, images, audio, zip, code, config, …).
    Gemini/Google often send display names WITHOUT an extension (e.g. 'Gateway Product (1)').
    Those are still real user names — do not treat as fake — unless they look like
    a site host or chat-tab title leaked from ChatGPT wire.
    """
    n = (name or "").strip()
    # Copilot drive-item blobs: "SP0_HEX!sHEX Report.pdf" → "Report.pdf"
    try:
        from config_caches_rules import strip_sharepoint_drive_item_prefix

        stripped = strip_sharepoint_drive_item_prefix(n)
        if stripped != n:
            n = stripped
    except Exception:
        m = re.match(r"^SP[0-9]_[A-Za-z0-9._!-]{8,}\s+(.+)$", n)
        if m:
            n = (m.group(1) or "").strip()
        elif re.fullmatch(r"SP[0-9]_[A-Za-z0-9._!-]{8,}", n):
            return False
    if n and is_attached_name(n):
        return True
    if not n or _is_fake_upload_name(n):
        return False
    if _is_wire_junk_filename(n):
        return False
    if _looks_like_site_or_tab_label_not_file(n):
        return False
    # ChatGPT wire keys (composer_rendered) are not user-picked file names.
    if _is_snake_case_wire_filename(n):
        return False
    # CDN page assets cut out of a URL ("...%2Fen_badge_web_generic_3943bbffa169559934849.png"
    # leaves "2Fen_badge_..."): leading URL-escape remnant + long hash suffix. Never a user file.
    if re.match(r"^(?:2[Ff]|3[Aa]|5[Ff])[A-Za-z]", n) and re.search(r"[_-][0-9a-fA-F]{16,}(?:\.[A-Za-z0-9]{2,5})?$", n):
        return False
    # SharePoint / Copilot library item ids (never a user-picked filename).
    if re.fullmatch(r"SP[0-9]_[A-Za-z0-9._!-]{8,}", n):
        return False
    # Reject opaque ids mistaken for names
    if re.fullmatch(r"(?:file-)?[A-Za-z0-9_-]{20,}", n):
        return False
    if re.fullmatch(r"[0-9a-f]{8,}(?:-[0-9a-f]{4,})+", n, re.I):
        return False
    # Reject code snippets / Python syntax / invalid filesystem characters
    if any(c in n for c in (':', '<', '>', '"', '|', '?', '*', ';', '{', '}', '\n', '\r', '\t')):
        return False
    if n.startswith(('in ', 'or ', 'and ', 'if ', 'def ', 'return ', 'import ', 'from ', 'with ')):
        return False
    if n.endswith((' or', ' and', ' in', ' if')):
        return False
    if '[:' in n or '()]' in n or '.lower()' in n or '.strip()' in n or '==' in n or '!=' in n:
        return False

    low = n.lower()
    # Reject MIME types or URL-encoded MIME fragments mistaken for filenames
    if any(m in low for m in (
        "openxmlformats", "wordprocessingml", "spreadsheetml", "presentationml",
        "2fvnd.", "%2fvnd.", "vnd.openxml", "vnd.ms-", "application/vnd", "application%2f",
        "contrib_service", "/contrib_service", "upload_attachment",
    )):
        return False
    if low.startswith(("2f", "%2f")) and any(m in low for m in ("vnd", "application", "text", "image")):
        return False
    if "/contrib" in low or "contrib_service" in low:
        return False
    has_ext = bool(re.search(r"\.[A-Za-z0-9]{1,8}$", n))
    # Extensionless "Name 1.2" labels are UI chrome (model pickers, tabs), not uploads.
    if not has_ext:
        if re.search(r"\d+\.\d+", n):
            return False
        if any(
            term in low
            for term in (
                "microsoft 365",
                "copilot",
                "assign copilot",
                "office 365",
                "admin center",
                "plgenvironmentquery",
                "plsenvironmentquery",
                "productledgrowth",
                "query plg",
                "query pls",
            )
        ):
            return False
        if " -- " in n:
            return False
    # Reject AI model names only when the string is not an actual filename.
    if not has_ext and any(m in low for m in ("opus", "sonnet", "haiku", "fable", "dall-e", "gpt-", "gemini-", "claude-", "llama-", "mistral-")):
        return False
    # Reject language names (e.g. English (India), Chinese (Mandarin), Spanish (Latin America))
    if any(lang in low for lang in ("english", "chinese", "mandarin", "french", "german", "portuguese", "spanish", "japanese", "korean", "hindi", "tamil", "russian", "arabic")) and (
        "(" in low or ")" in low or any(c in low for c in ("brazil", "portugal", "austria", "canada", "india", "latin"))
    ):
        return False
    # Reject web server script endpoints
    if low.endswith((".aspx", ".ascx", ".php", ".jsp", ".cgi", ".axd", ".ashx", ".do", ".action")):
        return False
    return True


def _ensure_name_has_extension(name: str, raw: bytes = b"", content_type: str = "") -> str:
    """If a real display name has no extension, append one from magic/content-type."""
    n = (name or "").strip()
    if not n:
        return n
    if "." in n.rsplit("/", 1)[-1]:
        return n
    kind = ""
    try:
        kind = _classify_upload_kind(raw or b"", content_type, n)
    except Exception:
        kind = ""
    ext = {
        "pdf": ".pdf",
        "zip": ".zip",
        "image": ".png",
        "audio": ".m4a",
        "video": ".mp4",
        "docx": ".docx",
        "xlsx": ".xlsx",
        "pptx": ".pptx",
        "plain": ".txt",
    }.get(kind, "")
    if not ext and (raw or b"")[:5] == b"%PDF-":
        ext = ".pdf"
    return (n + ext) if ext else n


def _name_from_pdf_metadata(raw: bytes) -> str:
    """Last-resort label from PDF Title / metadata when the wire omits filename.

    PDF /Title is a *document* title (often a product brand like "Gateway"), NOT the
    user's picked filesystem name (01-User-Manual.pdf). Only accept metadata that
    already looks like a real filename with an extension.
    """
    if not raw or raw[:5] != b"%PDF-":
        return ""

    def _accept(raw_title: str) -> str:
        got = _sanitize_upload_filename((raw_title or "").strip())
        if not got or not _has_any_file_extension(got):
            return ""
        if not _is_real_user_upload_name(got):
            return ""
        return got

    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw), strict=False)
        meta = getattr(reader, "metadata", None) or {}
        for key in ("/Title", "Title", "/Subject"):
            try:
                val = meta.get(key) if hasattr(meta, "get") else None
            except Exception:
                val = None
            if not val:
                try:
                    val = getattr(meta, key.lstrip("/").lower(), None)
                except Exception:
                    val = None
            accepted = _accept(str(val or "").strip())
            if accepted:
                return accepted
    except Exception:
        pass
    # Lightweight /Title (....) scan without full parse
    try:
        sample = raw[: min(len(raw), 256 * 1024)]
        m = re.search(rb"/Title\s*\(([^\)]{3,120})\)", sample)
        if m:
            accepted = _accept(m.group(1).decode("latin-1", errors="ignore"))
            if accepted:
                return accepted
    except Exception:
        pass
    return ""


def _sanitize_upload_filename(name: str) -> str:
    name = urllib.parse.unquote((name or "").strip().strip("\"'"))
    name = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or _is_fake_upload_name(name):
        return ""
    if _is_wire_junk_filename(name):
        return ""
    # Reject path traversal / absurd lengths
    if ".." in name or len(name) > 180:
        return ""
    return name


def _is_default_generated_upload_name(name: str) -> bool:
    """True for Guard-invented placeholders (document.pdf / attachment / image.png)."""
    n = (name or "").strip()
    if not n:
        return True
    if _is_fake_upload_name(n):
        return True
    low = n.lower()
    if _GENERATED_UPLOAD_NAME_RE.fullmatch(low):
        return True
    # Type labels Guard stamps when the real create-file name is still pending.
    if _INVENTED_UPLOAD_NAME_RE.fullmatch(low):
        return True
    if low in {"archive.zip", "workbook.xlsx", "presentation.pptx", "document.json", "document.odt"}:
        return True
    return False


def _needs_real_upload_filename(name: str) -> bool:
    """True when Prompt Logs would show a useless default instead of the user file name."""
    n = (name or "").strip()
    if not n:
        return True
    if _is_default_generated_upload_name(n):
        return True
    return not _is_real_user_upload_name(n)


def _worth_binding_upload_bytes(stored: bytes) -> bool:
    """Only consume pending real names when we have real file bytes (not tiny probes)."""
    data = stored or b""
    if len(data) < 32:
        return False
    if data[:5] == b"%PDF-" or data[:2] == b"PK":
        return True
    if len(data) >= 3 and data[0] == 0xFF and data[1] == 0xD8 and data[2] == 0xFF:
        return True
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return True
    if data.startswith(b"RIFF") or data.startswith(b"ID3") or data[:4] == b"\x1a\x45\xdf\xa3":
        return True
    # Archives / compressed (RAR, 7z, gzip, xz, bz2)
    if data.startswith((b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c", b"\x1f\x8b", b"\xfd7zXZ\x00", b"BZh")):
        return True
    s = data.lstrip()
    if s[:1] in (b"{", b"["):
        low = data[:2048].lower()
        if any(k in low for k in (b'"base64"', b'"file_data"', b'"inline_data"', b'"bytes"', b'"content":')):
            return True
        # Tiny File-API create / library JSON — do not consume pending real names.
        # Real document JSON (config.json, etc.) is bindable at ≥64 bytes.
        if len(data) < 8 * 1024 and any(
            k in low
            for k in (
                b'"intended_use_case"',
                b'"target_refs"',
                b'"use_case"',
                b'"turn_analytics"',
                b'"client_event"',
                b'"file_size"',
            )
        ) and not any(
            k in low
            for k in (b'"base64"', b'"file_data"', b'"inline_data"', b'"extracted_content"')
        ):
            return False
        return len(data) >= 64
    if s.lower().startswith((b"<!doctype", b"<html", b"<?xml")):
        # Standalone HTML/XML upload is a real file; bind the pending name.
        return len(data) >= 64
    if b"=" in s[:64] and b"&" in s[:128] and b"\n" not in s[:64]:
        return False
    return len(data) >= 64


def _filename_from_url(url_or_path: str) -> str:
    """ChatGPT/Gemini signed URLs sometimes carry ?filename= / path basename."""
    raw = (url_or_path or "").strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlparse(raw if "://" in raw else ("https://x.invalid" + (raw if raw.startswith("/") else "/" + raw)))
        qs = urllib.parse.parse_qs(parsed.query or "")
        for key in (
            "filename", "file_name", "fileName", "original_filename", "originalFilename",
            "display_name", "displayName", "name", "file",
        ):
            for val in (qs.get(key) or []):
                got = _sanitize_upload_filename(val)
                if got and _is_real_user_upload_name(got):
                    return got
        seg = urllib.parse.unquote((parsed.path or "").rsplit("/", 1)[-1])
        if seg and "." in seg and not seg.startswith("."):
            got = _sanitize_upload_filename(seg)
            if got and _is_real_user_upload_name(got) and _has_any_file_extension(got):
                return got
    except Exception:
        return ""
    return ""


def upload_start_real_name_from_body(raw_text: str, raw_bytes: bytes = b"") -> str:
    """Real file name from Google resumable-upload START (form body ``File name=<name>``).

    Returns "" when the body is not that exact shape (never swallow real files / prompts).
    """
    try:
        if len(raw_bytes or b"") > 4096:
            return ""
        body = (raw_text or "").strip()
        if not body or not re.match(r"(?i)^file[ _+-]?name\s*[=:]", body):
            return ""
        name = ""
        for k, vals in urllib.parse.parse_qs(body, keep_blank_values=True).items():
            if re.sub(r"[ _+-]", "", k).lower() == "filename" and vals:
                name = vals[0]
                break
        if not name:
            name = urllib.parse.unquote_plus(re.split(r"[=:]", body, maxsplit=1)[1])
        name = (name or "").strip()
        if not name:
            return ""
        return name.splitlines()[0].strip()
    except Exception:
        return ""


def _filename_from_multipart_or_headers(raw: bytes = b"", headers=None, raw_text: str = "") -> str:
    """Pull a real user filename from multipart bytes, headers, or JSON text."""
    if headers is not None:
        try:
            cd = headers.get("content-disposition", "") or ""
        except Exception:
            cd = ""
        if "filename" in cd.lower():
            m = re.search(r"filename\*=(?:UTF-8''|utf-8'')([^;\r\n]+)|filename\*?=(?:UTF-8''|utf-8'')?\"?([^\";\r\n]+)\"?", cd, re.I)
            if m:
                got = _sanitize_upload_filename(m.group(1) or m.group(2) or "")
                if got:
                    return got
        for hk in (
            "x-file-name", "x-goog-upload-file-name", "x-goog-upload-header-content-disposition",
            "x-filename", "x-upload-filename",
            "x-ms-file-name", "openai-file-name", "file-name", "x-amz-meta-filename",
            "x-amz-meta-file-name", "x-amz-meta-name",
            # Extra vendor headers seen on ChatGPT/Gemini CDNs
            "x-amz-meta-original-filename", "x-original-file-name", "x-original-filename",
        ):
            try:
                val = headers.get(hk)
            except Exception:
                val = None
            if val:
                # Content-Disposition: attachment; filename="foo.pdf"
                raw_val = str(val)
                if "filename" in raw_val.lower():
                    m = re.search(
                        r'filename\*=(?:UTF-8\'\'|utf-8\'\')([^;\r\n]+)|filename\*?=(?:UTF-8\'\')?\"?([^\";\r\n]+)\"?',
                        raw_val,
                        re.I,
                    )
                    if m:
                        got = _sanitize_upload_filename(m.group(1) or m.group(2) or "")
                        if got:
                            return got
                got = _sanitize_upload_filename(raw_val)
                if got:
                    return got

    blob = raw or b""
    if blob:
        # Only trust filename= inside a multipart part header (Content-Disposition ...
        # blank line). Scanning the whole body picked up code/text INSIDE the uploaded
        # file (e.g. `b"filename=" in low_head or b"...` -> "in low_head or b.pdf").
        sample = blob[: min(len(blob), 96 * 1024)]
        # A multipart body always opens with a "--boundary" line; anything else is file
        # content (text/code/pdf) and must never be scanned for a filename.
        is_multipart_body = sample.lstrip()[:2] == b"--"
        for hdr_m in (
            re.finditer(rb"content-disposition:[^\r\n]*(?:\r?\n[ \t][^\r\n]*)*", sample[:16384], re.I)
            if is_multipart_body else ()
        ):
            hdr = hdr_m.group(0)
            for pat in (
                rb'filename\*=(?:UTF-8\'\'|utf-8\'\')([^;\r\n]+)',
                rb'filename="([^"]+)"',
                rb"filename='([^']+)'",
                rb'filename=([^;\r\n\s]+)',
            ):
                m = re.search(pat, hdr, re.I)
                if m:
                    try:
                        raw_name = m.group(1).decode("utf-8", errors="ignore")
                    except Exception:
                        raw_name = m.group(1).decode("latin-1", errors="ignore")
                    trust_attached_name(raw_name)
                    got = _sanitize_upload_filename(raw_name)
                    if got:
                        return got
        # No filename= on the file part: many sites send the name as a sibling text field.
        if is_multipart_body:
            for fm in re.finditer(
                rb'content-disposition:\s*form-data;\s*name="([^"]{1,64})"\s*\r?\n(?:[^\r\n]+\r?\n)*\r?\n([^\r\n]{1,255})\r?\n--',
                sample[:65536],
                re.I,
            ):
                field = fm.group(1).decode("latin-1", errors="ignore").lower().replace("-", "_")
                if field.replace("_", "") not in (
                    "filename", "name", "title", "originalname", "originalfilename",
                    "displayname", "documentname", "uploadname", "filetitle",
                ):
                    continue
                try:
                    val = fm.group(2).decode("utf-8", errors="ignore").strip()
                except Exception:
                    continue
                got = _sanitize_upload_filename(val)
                if got and "." in got and _is_real_user_upload_name(got):
                    return got

    text = raw_text or ""
    if text:
        for pat in (
            r'["\'](?:file_name|fileName|filename|original_name|originalName|original_filename|originalFilename|display_name|displayName|documentName|document_name)["\']\s*:\s*["\']([^"\']+)["\']',
            # filename=... only on a Content-Disposition line (not arbitrary text/code)
            r'content-disposition:[^\r\n]*?filename\s*=\s*["\']([^"\';\r\n]+)["\']',
        ):
            m = re.search(pat, text[:20000], re.I)
            if m:
                got = _sanitize_upload_filename(m.group(1))
                if got:
                    return got
    return ""


def _default_name_from_bytes(raw: bytes, content_type: str = "", idx: int = 0, total_count: int = 1) -> str:
    """Never invent fake filenames like document.pdf, image.png, or Voice Note.
    Returns empty string when no user filename is provided.
    """
    return ""


def _list_zip_member_basenames(data: bytes, max_names: int = 24) -> list[str]:
    if not data:
        return []
    zdata = data if data[:2] == b"PK" else (_office_zip_bytes(data) or b"")
    if not zdata or zdata[:2] != b"PK":
        return []
    out: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            for info in zf.infolist():
                if len(out) >= max_names:
                    break
                if info.is_dir():
                    continue
                name = (info.filename or "").replace("\\", "/")
                base = name.rsplit("/", 1)[-1]
                low = name.lower()
                if not base or base.startswith("."):
                    continue
                if "__macosx" in low or low.endswith(".ds_store"):
                    continue
                out.append(base)
    except Exception:
        return []
    return out


def _isolate_active_send_message(raw_text: str) -> str:
    """If payload contains conversation history (e.g. ChatGPT / Claude / Gemini messages array),
    isolate ONLY the active/latest user message being submitted in THIS turn.
    Prevents old attachments from previous turns in the chat history from being re-logged!"""
    if not raw_text or not isinstance(raw_text, str):
        return raw_text
    s = raw_text.strip()
    # Some wires prefix a few bytes before JSON; find the first object.
    if not s.startswith("{") and "{" in s[:64]:
        brace = s.find("{")
        if brace > 0:
            s = s[brace:]
    # OpenAI Responses API wire (/v1/responses, ChatGPT app Codex /backend-api/codex/responses,
    # any client on it): history rides in "input": [items]. Every agent step / retry / next turn
    # resends the whole list, so scanning it re-logged the same old attachments as a new Send
    # over and over (Prompt Log "loop"). Only a trailing user message is a real new Send.
    if s.startswith("{") and '"input"' in s:
        try:
            data = json.loads(s)
            items = data.get("input") if isinstance(data, dict) else None
            if (
                isinstance(items, list)
                and items
                and all(isinstance(it, dict) for it in items)
                and any(("role" in it) or ("type" in it) for it in items)
            ):
                from helpers_prompts import responses_turn_tail

                last = responses_turn_tail(items)
                role = str(last.get("role") or "").lower()
                ltype = str(last.get("type") or "message").lower()
                if role == "user" and ltype == "message":
                    return json.dumps(last)
                # Trailing tool output / assistant / reasoning item: a continuation of an
                # earlier turn, not a new user Send — it carries no new attachments.
                return json.dumps({"type": ltype, "role": role, "continuation": True})
        except Exception:
            pass
    if s.startswith("{") and ('"messages"' in s or '"conversation"' in s or '"contents"' in s):
        try:
            data = json.loads(s)
            if isinstance(data, dict):
                msgs = data.get("messages")
                if not msgs and isinstance(data.get("conversation"), dict):
                    msgs = data["conversation"].get("messages")
                if not msgs and isinstance(data.get("contents"), list):
                    msgs = data["contents"]
                # ChatGPT sometimes maps message-id → message object.
                if isinstance(msgs, dict) and msgs:
                    msgs = list(msgs.values())
                if isinstance(msgs, list) and msgs:
                    for m in reversed(msgs):
                        if isinstance(m, dict):
                            author = m.get("author") if isinstance(m.get("author"), dict) else {}
                            role = (author.get("role") or m.get("role") or "").lower()
                            if role in ("user", ""):
                                # Preserve top-level attachments ONLY when the active message
                                # itself has none. Blind merge pulled every prior chat file
                                # into THIS Send (1 attach → N old Prompt Log rows).
                                top_keys = (
                                    "files", "file_ids", "file_uuids", "attachments", "documents",
                                    "document_ids", "uploads", "uploaded_files", "media", "assets",
                                    "sources", "docs", "ref_file_ids", "file_list", "filelist",
                                    "input_files", "input_images",
                                )
                                combined = dict(m)
                                meta = combined.get("metadata") if isinstance(combined.get("metadata"), dict) else {}
                                msg_has_files = any(
                                    (tk in combined and combined.get(tk) not in (None, "", [], {}))
                                    or (tk in meta and meta.get(tk) not in (None, "", [], {}))
                                    for tk in top_keys
                                )
                                if not msg_has_files:
                                    # Also treat content parts with file/image pointers as "has files".
                                    content = combined.get("content")
                                    parts = content.get("parts") if isinstance(content, dict) else None
                                    if isinstance(parts, list):
                                        for p in parts:
                                            if isinstance(p, dict) and (
                                                p.get("content_type") in (
                                                    "audio_asset_pointer", "image_asset_pointer",
                                                    "asset_pointer", "file", "document", "input_file",
                                                    "input_image",
                                                )
                                                or "file-service://" in str(p.get("asset_pointer") or "")
                                                or p.get("type") in ("file", "image", "document", "input_file", "input_image")
                                            ):
                                                msg_has_files = True
                                                break
                                if not msg_has_files:
                                    for tk in top_keys:
                                        if tk in data and tk not in combined and data.get(tk) not in (None, "", [], {}):
                                            combined[tk] = data[tk]
                                return json.dumps(combined)
        except Exception:
            pass
    # Completion-turn bodies carry this turn's prompt plus attachments/files.
    # Message uuids and request ids in the same object are not file ids. Scanning
    # the whole object re-attached previous conversation files onto the next Send.
    if s.startswith("{"):
        try:
            data = json.loads(s)
        except Exception:
            data = None
        if isinstance(data, dict) and (
            isinstance(data.get("turn_message_uuids"), dict)
            or (data.get("completion_request_id") and isinstance(data.get("prompt"), str))
            or ("thinking_mode" in data and isinstance(data.get("prompt"), str) and "rendering_mode" in data)
        ):
            slim = {}
            for key in (
                "prompt", "text", "message", "attachments", "files", "file_ids", "file_uuids",
                "documents", "uploads", "uploaded_files", "media", "assets",
            ):
                if key in data and data.get(key) not in (None, ""):
                    slim[key] = data[key]
            if slim:
                return json.dumps(slim, ensure_ascii=False)
    return raw_text


def _extract_names_from_one_text(raw_text: str) -> list[str]:
    """All real filenames referenced on a chat Send (multi-file).

    Returns names for EVERY file type (not only pdf/pptx/json). Filters out
    ChatGPT site hosts / chat-tab titles that leak into title/name fields.
    """
    raw_text = _isolate_active_send_message(raw_text)
    if not raw_text:
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _add(got: str, *, field: str = "") -> None:
        name = _sanitize_upload_filename(got)
        if not name:
            return
        field_l = (field or "").lower()
        # Bare UI "title"/"name" without a file-like shape is almost never a real upload.
        if field_l in ("title", "name") and not _json_name_field_ok(name, field_l):
            return
        if not _is_real_user_upload_name(name):
            return
        key = name.lower()
        if key in seen:
            return
        seen.add(key)
        found.append(name)

    patterns = (
        (r'["\'](file_name|fileName|filename|original_name|originalName|original_filename|originalFilename|display_name|displayName)["\']\s*:\s*["\']([^"\']+)["\']', True),
        (r'["\'](name)["\']\s*:\s*["\']([^"\']+\.[A-Za-z][A-Za-z0-9]{0,7})["\']', True),
        (r'["\'](title)["\']\s*:\s*["\']([^"\']+\.[A-Za-z][A-Za-z0-9]{0,7})["\']', True),
    )
    for pat, _ in patterns:
        for m in re.finditer(pat, raw_text, re.I):
            _add(m.group(2), field=m.group(1))
    # Attachment objects: pull name fields inside attachments/files/parts arrays
    for arr_pat in (
        r'"(?:attachments|files|parts|documents|content|fileattachments|imageattachments|file_list|filelist|uploadedfiles|uploaded_files|uploadedFiles|referencedattachments|hiddenattachments|attachmentids|assets|sources|media|docs|messageinput)"\s*:\s*\[([\s\S]{0,80000}?)\]',
    ):
        for am in re.finditer(arr_pat, raw_text, re.I):
            block = am.group(1) or ""
            for m in re.finditer(
                r'["\'](file_name|fileName|filename|original_name|originalName|original_filename|originalFilename|display_name|displayName|document_name|documentName|doc_name|docName|name|title|file|path|label)["\']\s*:\s*["\']([^"\']+)["\']',
                block,
                re.I,
            ):
                _add(m.group(2), field=m.group(1))
    return _prefer_real_filenames(found)


_POSITIONAL_NAME_RE = re.compile(
    r"^[^\\/\r\n\"]{1,150}\.(?:pdf|docx?|xlsx?|xlsm|pptx?|csv|tsv|txt|md|rtf|json|zip|7z|rar|"
    r"png|jpe?g|gif|webp|bmp|tiff?|heic|svg|mp3|wav|m4a|aac|ogg|flac|webm|mp4|mov|py|ipynb)$",
    re.I,
)
_NESTED_NAME_KEYS = frozenset({
    "file_name", "filename", "original_name", "originalname", "original_filename",
    "originalfilename", "display_name", "displayname", "name", "title",
})


def _nested_json_send_names(raw_text: str) -> list[str]:
    """File names hidden inside JSON-in-JSON / form-encoded wires (Gemini batchexecute).

    STRUCTURAL parse only: a string is descended into only if it is itself valid JSON.
    Free text (the user's typed/pasted prompt, even one that mentions "filename": "x.pdf")
    never parses as JSON, so it can never produce a phantom name.
    """
    body = (raw_text or "").strip()
    if not body or len(body) > 2_000_000:
        return []
    roots: list = []
    if body[0] in "[{":
        try:
            roots.append(json.loads(body))
        except Exception:
            pass
    elif "=" in body[:64]:
        try:
            for _k, v in urllib.parse.parse_qsl(body, keep_blank_values=False):
                vv = (v or "").strip()
                if vv[:1] in "[{":
                    try:
                        roots.append(json.loads(vv))
                    except Exception:
                        continue
        except Exception:
            return []
    out: list[str] = []
    seen: set[str] = set()

    def _add(name: str, field: str = "") -> None:
        got = _sanitize_upload_filename(name or "")
        if not got or not _is_real_user_upload_name(got):
            return
        if field and not _json_name_field_ok(got, field):
            return
        if got.lower() not in seen:
            seen.add(got.lower())
            out.append(got)

    def _walk(obj, nested: bool, depth: int) -> None:
        if depth > 10:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                k_l = str(k).lower()
                if k_l in ("agent", "model", "assistant", "author", "user", "creator", "system_prompt"):
                    continue
                if nested and isinstance(v, str) and str(k).lower() in _NESTED_NAME_KEYS:
                    _add(v, str(k))
                _walk(v, nested, depth + 1)
        elif isinstance(obj, list):
            for v in obj:
                if nested and isinstance(v, str) and _POSITIONAL_NAME_RE.match(v.strip()):
                    _add(v.strip())
                _walk(v, nested, depth + 1)
        elif isinstance(obj, str):
            t = obj.strip()
            if len(t) >= 2 and t[0] in "[{" and t[-1] in "]}":
                try:
                    inner = json.loads(t)
                except Exception:
                    return
                _walk(inner, True, depth + 1)

    for root in roots:
        _walk(root, False, 0)
    return out


def _whole_names_in_send(raw_text: str) -> list[str]:
    """Names read from their own field, complete. The text patterns used afterwards stop at quotes,
    semicolons and spaces, so "Bob's notes; v2.txt" came out as "v2.txt"."""
    text = raw_text or ""
    found: list[str] = []
    if text.lstrip()[:2] == "--":
        for line in re.findall(r"content-disposition:[^\r\n]+", text, re.I):
            m = re.search(r'filename="([^"\r\n]+)"', line, re.I)
            if m:
                trust_attached_name(m.group(1))
                found.append(_plain_base_name(m.group(1)))
    elif text.lstrip()[:1] == "{":
        found = [x["name"] for x in send_file_items(text)]
        try:
            obj = json.loads(text)
            for k in ("file_name", "fileName", "filename"):
                if isinstance(obj.get(k), str):
                    found.append(_plain_base_name(obj[k]))
        except Exception:
            pass
    out: list[str] = []
    for n in found:
        if _is_real_user_upload_name(n) and n.lower() not in {x.lower() for x in out}:
            out.append(n)
    return out


def extract_all_attachment_filenames_from_send(raw_text: str) -> list[str]:
    """All real filenames referenced on a chat Send — any wire shape, any AI site."""
    raw_text = _isolate_active_send_message(raw_text)
    if not raw_text:
        return []
    # JSON "\uXXXX" escapes cut names apart: macOS screenshots have U+202F before AM/PM, so
    # "Screenshot … 11.40.10 PM.png" was read as "u202fPM.png". Decode them first.
    if "\\u" in raw_text and raw_text.lstrip()[:1] in ("{", "["):
        try:
            raw_text = json.dumps(json.loads(raw_text), ensure_ascii=False)
        except Exception:
            pass
    names = _whole_names_in_send(raw_text)
    names += [n for n in _extract_names_from_one_text(raw_text) if n.lower() not in {x.lower() for x in names}]
    # Combine nested / form-encoded wires
    try:
        for n in _nested_json_send_names(raw_text):
            if n and _is_real_user_upload_name(n) and n.lower() not in [x.lower() for x in names]:
                names.append(n)
    except Exception:
        pass
    # Protobuf / Connect-RPC payloads (Claude Web PerformAction, etc.)
    try:
        raw_b = raw_text.encode("latin-1", errors="ignore") if isinstance(raw_text, str) else raw_text
        if len(raw_b) >= 8:
            pb_strs = extract_protobuf_strings(raw_b)
            if not pb_strs and isinstance(raw_text, str):
                pb_strs = extract_protobuf_strings(raw_text.encode("utf-8", errors="surrogateescape"))
            if pb_strs:
                for s in pb_strs:
                    s_clean = (s or "").strip()
                    if _POSITIONAL_NAME_RE.match(s_clean) and _is_real_user_upload_name(s_clean):
                        if s_clean.lower() not in [n.lower() for n in names]:
                            names.append(s_clean)
    except Exception:
        pass
    # Names written with their path (desktop agents: "## a b.png: /Users/x/a b.png", @-mentions,
    # any "/abs/path/file.ext" on its own line). Keeps spaces / U+202F that the space-less regex
    # below cuts ("Screenshot … 11.40.10 PM.png" -> "PM.png", then never found on disk).
    try:
        for n in _path_line_attachment_names(raw_text):
            if _is_real_user_upload_name(n) and n.lower() not in [x.lower() for x in names]:
                names.append(n)
    except Exception:
        pass
    # Regex fallback for positional filenames in raw string (e.g. from decoded RPC / binary bodies).
    # Allow spaces so "RBI_QSAFE … - Copy - Copy.pdf" is not cut down to "Copy.pdf" (cache miss → VF).
    try:
        raw_str = raw_text if isinstance(raw_text, str) else raw_text.decode("utf-8", errors="ignore")
        if any(ext in raw_str.lower() for ext in (".pdf", ".docx", ".xlsx", ".pptx", ".csv", ".txt", ".png", ".jpg")):
            for m in re.finditer(
                # Optional Copilot drive-item prefix (ids use !s… — not hex-only).
                r"(?:SP[0-9]_[A-Za-z0-9._!-]{8,}\s+)?"
                r"[\w][\w\s.\-()']{0,180}\.(?:pdf|docx?|xlsx?|xlsm|pptx?|csv|tsv|txt|md|rtf|json|zip|png|jpe?g|gif|webp|mp3|wav|m4a|py)",
                raw_str,
                re.I,
            ):
                cand = m.group(0).strip()
                try:
                    from config_caches_rules import strip_sharepoint_drive_item_prefix

                    cand = strip_sharepoint_drive_item_prefix(cand) or cand
                except Exception:
                    pass
                if _is_real_user_upload_name(cand) and cand.lower() not in [x.lower() for x in names]:
                    names.append(cand)
    except Exception:
        pass
    # A name that is only the tail of another name in this request is NOT a second file:
    # the space-less regex cuts "Screenshot 2026-11-02 143157.png" to "143157.png", which
    # took the image bytes (Blocked) while the real name went out unscanned (Allowed).
    names = _drop_partial_names(names)
    return _prefer_real_filenames(names)


_HEADING_NAME_PATH_RE = re.compile(r"^\s*#{1,6}\s+(.+?\.[A-Za-z0-9]{1,8}):\s+((?:/|[A-Za-z]:[\\/]|~/).+?)\s*$")


def _path_line_attachment_names(raw_text: str) -> list[str]:
    """Filenames (spaces kept) from 'name: /path' headings and lines ending in an absolute path."""
    texts: list[str] = []
    try:
        _send_body_strings(json.loads(raw_text), texts)
    except Exception:
        texts = [raw_text or ""]
    out: list[str] = []
    for t in texts:
        if "/" not in t and "\\" not in t:
            continue
        for line in t.splitlines():
            m = _HEADING_NAME_PATH_RE.match(line)
            if m:
                name = m.group(1).strip()
                path_base = os.path.basename(m.group(2).replace("\\", "/").rstrip("/"))
                # Heading name and path basename agree → certain it is the attached file.
                if path_base and path_base.lower() == name.lower():
                    out.append(name)
            # A path typed inside a normal prompt ("read /x/a.py") is NOT an attachment.
    return out


def _drop_partial_names(names: list[str]) -> list[str]:
    low = [(n or "").strip().lower() for n in names]
    keep = []
    for i, n in enumerate(names):
        ni = low[i]
        partial = any(
            # only cuts the space-less regex makes (space / bracket), never "_"/"-":
            # "report.pdf" and "md_report.pdf" are two real files.
            # isspace(): macOS screenshot names use U+202F before "AM"/"PM" ("… 10.53.24\u202fAM.png").
            j != i and len(lj) > len(ni) and lj.endswith(ni)
            and (lj[-len(ni) - 1] in "([)]" or lj[-len(ni) - 1].isspace())
            for j, lj in enumerate(low)
        )
        if not partial:
            keep.append(n)
    return keep


# file_id → real filename (ChatGPT often nameless at upload).
_FILE_ID_NAME_REGISTRY: dict[str, str] = {}
_FILE_ID_NAME_REGISTRY_LOCK = threading.Lock()
_FILE_ID_NAME_REGISTRY_MAX = 20_000  # two keys per file; one Send may carry thousands


def remember_upload_filename(file_id: str, name: str) -> None:
    """Remember a real filename for a file_id so later nameless CDN uploads can bind."""
    fid = (file_id or "").strip()
    got = _sanitize_upload_filename(name or "")
    if not fid or not got or not _is_real_user_upload_name(got):
        return
    keys = {fid}
    if fid.startswith("file-"):
        keys.add(fid[5:])
    else:
        keys.add("file-" + fid)
    with _FILE_ID_NAME_REGISTRY_LOCK:
        for k in keys:
            _FILE_ID_NAME_REGISTRY[k] = got
        while len(_FILE_ID_NAME_REGISTRY) > _FILE_ID_NAME_REGISTRY_MAX:
            _FILE_ID_NAME_REGISTRY.pop(next(iter(_FILE_ID_NAME_REGISTRY)), None)


def lookup_upload_filename(file_id: str) -> str:
    fid = (file_id or "").strip()
    if not fid:
        return ""
    with _FILE_ID_NAME_REGISTRY_LOCK:
        got = _FILE_ID_NAME_REGISTRY.get(fid) or ""
        if not got and fid.startswith("file-"):
            got = _FILE_ID_NAME_REGISTRY.get(fid[5:]) or ""
        if not got and not fid.startswith("file-"):
            got = _FILE_ID_NAME_REGISTRY.get("file-" + fid) or ""
    return got if _is_real_user_upload_name(got) else ""


# Per-domain pending real names (ChatGPT create-file → nameless CDN PUT).
_DOMAIN_PENDING_NAMES: dict[str, list[str]] = {}
_DOMAIN_PENDING_NAMES_LOCK = threading.Lock()
_DOMAIN_PENDING_NAMES_MAX = 5_000
_DOMAIN_PENDING_TTL = 60 * 60.0  # = upload cache lifetime: a slow upload's name must survive until Send
_DOMAIN_PENDING_TS: dict[tuple[str, str], float] = {}


# create-file JSON carries {"file_name", "file_size"}. Multi-file uploads finish out of
# order, so binding names to CDN bytes by queue order swapped names between files
# (an invoice's bytes logged as "Logo Document.pdf"). The exact byte size pins each name.
_PENDING_NAME_SIZES: dict[str, tuple[int, float, str]] = {}
_PENDING_NAME_SIZES_LOCK = threading.Lock()
_PENDING_NAME_SIZE_TTL = 60 * 60.0
_SIZE_KEYS = ("file_size", "filesize", "fileSize", "size", "num_bytes", "byte_size", "byteSize", "content_length")
_NAME_KEYS = (
    "file_name", "filename", "fileName", "original_name", "originalName",
    "original_filename", "originalFilename", "display_name", "displayName", "name",
)


def _remember_name_size(name: str, size: int) -> None:
    n = (name or "").strip().lower()
    if not n or size <= 0:
        return
    now = time.time()
    with _PENDING_NAME_SIZES_LOCK:
        _PENDING_NAME_SIZES[n] = (int(size), now, (name or "").strip())
        if len(_PENDING_NAME_SIZES) > 10_000:
            for k, (_s, ts, _o) in list(_PENDING_NAME_SIZES.items()):
                if now - ts > _PENDING_NAME_SIZE_TTL:
                    _PENDING_NAME_SIZES.pop(k, None)


def _known_size_for_name(name: str) -> int:
    n = (name or "").strip().lower()
    if not n:
        return 0
    with _PENDING_NAME_SIZES_LOCK:
        got = _PENDING_NAME_SIZES.get(n)
    if not got or time.time() - got[1] > _PENDING_NAME_SIZE_TTL:
        return 0
    return got[0]


def _learn_name_sizes_from_json(raw_text: str, attached: bool = False) -> None:
    """Record (name, size) pairs that sit in the same JSON object of a create-file body."""
    try:
        data = json.loads(raw_text or "")
    except Exception:
        return

    def _walk(o, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(o, dict):
            name = next((o[k] for k in _NAME_KEYS if isinstance(o.get(k), str) and o.get(k)), "")
            size = 0
            for k in _SIZE_KEYS:
                v = o.get(k)
                try:
                    if v is not None and not isinstance(v, bool):
                        size = int(v)
                        break
                except (TypeError, ValueError):
                    continue
            if name and size > 0:
                if attached:
                    trust_attached_name(name)
                got = _sanitize_upload_filename(name)
                if got:
                    _remember_name_size(got, size)
            for v in o.values():
                if isinstance(v, (dict, list)):
                    _walk(v, depth + 1)
        elif isinstance(o, list):
            for v in o:
                _walk(v, depth + 1)

    _walk(data)


def _size_agrees(name: str, raw: bytes) -> bool | None:
    """True/False when create-file told us this name's size; None when unknown."""
    if not raw:
        return None
    want = _known_size_for_name(name)
    if want <= 0:
        return None
    return want == len(raw)


def _repair_names_by_size(entries: list[dict]) -> list[dict]:
    """Last check before a Send is judged/logged: every name must fit its bytes' size.

    When create-file told us "X.pdf is N bytes" and an entry named X.pdf holds M != N
    bytes, give it the name whose create-file size is M (swap within this Send, else the
    unique recently-announced name of that size). Content and name then always agree in
    Prompt Logs, the popup, and the rule verdict.
    """
    if not entries or len(entries) < 1:
        return entries
    try:
        def _raw(e: dict) -> bytes:
            r = e.get("raw_bytes") or b""
            return bytes(r) if isinstance(r, (bytes, bytearray)) else b""

        for e in entries:
            raw = _raw(e)
            name = (e.get("file_name") or "").strip()
            # A file written inside the Send carries its own name and bytes together: nothing to repair.
            # An older file's size announced under the same name renamed it after another file.
            if e.get("declared_row") or not raw or not name or _size_agrees(name, raw) is not False:
                continue
            # 1) swap with the entry in this Send that carries the right name
            swapped = False
            for other in entries:
                if other is e or other.get("declared_row"):
                    continue
                oname = (other.get("file_name") or "").strip()
                if oname and _size_agrees(oname, raw) is True:
                    oraw = _raw(other)
                    if _size_agrees(name, oraw) is not False:
                        e["file_name"], other["file_name"] = oname, name
                        print(f"[Gateway Proxy] FILE NAME size-fix | swapped '{name}' <-> '{oname}'")
                        swapped = True
                        break
            if swapped:
                continue
            # 2) a recently announced name with exactly this size (only if unique)
            with _PENDING_NAME_SIZES_LOCK:
                now = time.time()
                hits = [
                    orig for n, (s, ts, orig) in _PENDING_NAME_SIZES.items()
                    if s == len(raw) and now - ts <= _PENDING_NAME_SIZE_TTL
                ]
            in_use = {(x.get("file_name") or "").strip().lower() for x in entries}
            hits = [h for h in hits if h.lower() not in in_use]
            if len(hits) == 1:
                fixed = _sanitize_upload_filename(hits[0]) or hits[0]
                print(f"[Gateway Proxy] FILE NAME size-fix | '{name}' -> '{fixed}' ({len(raw)} bytes)")
                e["file_name"] = fixed
    except Exception:
        pass
    return entries


def _purge_pending_names_locked(now: float | None = None) -> None:
    """Drop expired pending names. Caller must hold _DOMAIN_PENDING_NAMES_LOCK."""
    now = now if now is not None else time.time()
    for d in list(_DOMAIN_PENDING_NAMES.keys()):
        keep = [
            n for n in (_DOMAIN_PENDING_NAMES.get(d) or [])
            if now - _DOMAIN_PENDING_TS.get((d, (n or "").lower()), now) <= _DOMAIN_PENDING_TTL
        ]
        if keep:
            _DOMAIN_PENDING_NAMES[d] = keep
        else:
            _DOMAIN_PENDING_NAMES.pop(d, None)
    for k in list(_DOMAIN_PENDING_TS.keys()):
        if now - _DOMAIN_PENDING_TS[k] > _DOMAIN_PENDING_TTL:
            _DOMAIN_PENDING_TS.pop(k, None)


def _upload_name_already_cached(domain: str, name: str, *, except_uid: str = "") -> bool:
    """True when this real filename is already on a different cached upload."""
    want = (name or "").strip().lower()
    if not want or not domain:
        return False
    skip = (except_uid or "").strip()
    aliases = []
    try:
        aliases = upload_domain_aliases(domain) or [(domain or "").strip().lower()]
    except Exception:
        aliases = [(domain or "").strip().lower()]
    aliases = [a for a in aliases if a]
    surface = _current_monitor_surface(domain)
    with _UPLOAD_FILE_CACHE_LOCK:
        seen: set[str] = set()
        for alias in aliases:
            for entry in list(_UPLOAD_FILE_QUEUES.get(_upload_queue_key(alias, surface), []) or []):
                if not _entry_matches_surface(entry, surface):
                    continue
                uid = str(entry.get("cache_uid") or id(entry))
                if uid in seen or (skip and uid == skip):
                    continue
                seen.add(uid)
                cur = (entry.get("file_name") or "").strip().lower()
                if cur == want and _is_real_user_upload_name(entry.get("file_name") or ""):
                    return True
            latest = _UPLOAD_FILE_CACHE.get(_upload_cache_key(alias, "latest", surface=surface))
            if latest and _entry_matches_surface(latest, surface):
                uid = str(latest.get("cache_uid") or id(latest))
                if uid not in seen and not (skip and uid == skip):
                    cur = (latest.get("file_name") or "").strip().lower()
                    if cur == want and _is_real_user_upload_name(latest.get("file_name") or ""):
                        return True
    return False


def _pending_name_key(domain: str) -> str:
    """Pending-name map key scoped by monitor surface (desktop vs browser)."""
    d = (domain or "").strip().lower()
    if not d:
        return ""
    return _upload_surface_prefix(d)


def remember_pending_upload_name_for_domain(domain: str, name: str) -> None:
    """Queue a real filename for this Target so the next nameless CDN cache can bind it."""
    d = _pending_name_key(domain)
    got = _sanitize_upload_filename(name or "")
    if not d or not got or not _is_real_user_upload_name(got):
        return
    with _DOMAIN_PENDING_NAMES_LOCK:
        _purge_pending_names_locked()
        q = _DOMAIN_PENDING_NAMES.setdefault(d, [])
        if any((x or "").strip().lower() == got.lower() for x in q):
            return
        q.append(got)
        _DOMAIN_PENDING_TS[(d, got.lower())] = time.time()
        if len(q) > _DOMAIN_PENDING_NAMES_MAX:
            _DOMAIN_PENDING_NAMES[d] = q[-_DOMAIN_PENDING_NAMES_MAX:]


def peek_pending_upload_name_for_domain(domain: str) -> str:
    """Latest pending real name for domain (do not consume)."""
    d = _pending_name_key(domain)
    if not d:
        return ""
    surface = _current_monitor_surface(domain)
    with _DOMAIN_PENDING_NAMES_LOCK:
        _purge_pending_names_locked()
        q = _DOMAIN_PENDING_NAMES.get(d) or []
        if not q:
            # Same-surface aliases only (never cross app↔browser).
            for alias in (upload_domain_aliases(domain) or []):
                key = _upload_surface_prefix(alias, surface)
                if key == d:
                    continue
                qq = _DOMAIN_PENDING_NAMES.get(key) or []
                if qq:
                    got = qq[-1]
                    return got if _is_real_user_upload_name(got) else ""
            return ""
        got = q[-1]
    return got if _is_real_user_upload_name(got) else ""


def _pending_name_fits(name: str, raw: bytes = b"", content_type: str = "") -> bool:
    """True when a queued real name may label these bytes (type family agrees)."""
    if not raw:
        return True
    # Guard placeholder labels (document.txt) must not block a later real name bind.
    if _is_default_generated_upload_name(name or ""):
        return True
    try:
        return _name_fits_upload_bytes(name or "", raw, content_type) and _name_matches_sniffed_type(
            name or "", raw, content_type
        )
    except Exception:
        return False


def _consume_pending_name(domain: str, name: str) -> None:
    """Remove this exact name from the domain's pending queue (not just the oldest one)."""
    d = _pending_name_key(domain)
    want = (name or "").strip().lower()
    if not d or not want:
        return
    surface = _current_monitor_surface(domain)
    alias_keys = {_upload_surface_prefix(a, surface) for a in (upload_domain_aliases(domain) or [])}
    alias_keys.add(d)
    with _DOMAIN_PENDING_NAMES_LOCK:
        for key in list(_DOMAIN_PENDING_NAMES.keys()):
            if key not in alias_keys:
                continue
            qq = _DOMAIN_PENDING_NAMES.get(key) or []
            for i, v in enumerate(qq):
                if (v or "").strip().lower() == want:
                    qq.pop(i)
                    break
            if qq:
                _DOMAIN_PENDING_NAMES[key] = qq
            else:
                _DOMAIN_PENDING_NAMES.pop(key, None)


def _pick_fitting_pending_index(qq: list, raw: bytes = b"", content_type: str = "") -> int:
    """Index of the oldest pending name that fits these bytes (FIFO among fitting names).

    Parallel uploads finish out of order: a PNG body must not take "report.pdf" just
    because that name was queued first. 0 when there are no bytes; -1 when nothing fits.
    """
    if not qq:
        return -1
    if not raw:
        return 0
    # Exact byte size from create-file wins over queue order.
    for i, val in enumerate(qq):
        if _size_agrees(str(val or ""), raw) is True:
            return i
    for i, val in enumerate(qq):
        if _size_agrees(str(val or ""), raw) is False:
            continue  # create-file said this name is a different size — never these bytes
        try:
            if _name_fits_upload_bytes(str(val or ""), raw, content_type) and _name_matches_sniffed_type(
                str(val or ""), raw, content_type
            ):
                return i
        except Exception:
            continue
    # Nothing fits these bytes: take NO name. A wrong name (an xlsx or a text file
    # labeled "TNPSC_Signature.jpg") is worse than a placeholder bound later on Send.
    return -1


def _name_matches_sniffed_type(name: str, raw: bytes, content_type: str = "") -> bool:
    """True when the name's extension family agrees with the bytes' magic (or bytes are untyped)."""
    n = (name or "").strip().lower().rsplit("/", 1)[-1]
    ext = n.rsplit(".", 1)[-1] if "." in n else ""
    d = raw[:16] if raw else b""
    if d[:5] == b"%PDF-":
        fam = {"pdf"}
    elif d[:3] == bytes((0xFF, 0xD8, 0xFF)):
        fam = {"jpg", "jpeg", "jfif", "jpe", "jif", "pjpeg", "pjp"}
    elif d[:4] == bytes((0x89, 0x50, 0x4E, 0x47)):
        fam = {"png", "apng"}
    elif d.startswith((b"GIF87a", b"GIF89a")):
        fam = {"gif"}
    elif d[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        fam = {"webp"}
    elif d[:2] == b"PK":
        fam = {"docx", "xlsx", "pptx", "zip", "odt", "ods", "odp", "odg", "jar", "apk", "epub", "xlsm", "docm", "pptm", "xlsb", "dotx", "xltx", "potx", "ppsx", "vsdx", "kmz", "ipa", "whl", "nupkg", "3mf", "sketch", "key", "pages", "numbers", "crx", "xpi", "aar", "msix", "appx", "cbz", "xps", "oxps", "usdz", "idml", "ora", "fig"}
    elif d[:4] == bytes((0xD0, 0xCF, 0x11, 0xE0)):
        fam = {"doc", "xls", "ppt", "msg", "msi", "pub", "vsd", "dot", "xlt", "pot", "pps", "mpp", "wps", "et", "dps", "hwp"}
    else:
        # No magic: plain text (csv/env/code/...) or an unknown binary. Plain text must
        # not take an image / pdf / office / archive name.
        if ext in _BINARY_ONLY_EXTS and raw and not _looks_binary_blob(raw):
            return False
        return True
    return not ext or ext in fam


_BINARY_ONLY_EXTS = frozenset({
    "jpg", "jpeg", "jfif", "png", "gif", "webp", "bmp", "tif", "tiff", "heic", "heif", "avif", "ico",
    "pdf", "docx", "xlsx", "pptx", "doc", "xls", "ppt", "odt", "ods", "odp", "epub",
    "zip", "rar", "7z", "gz", "tgz", "bz2", "xz", "jar", "apk", "exe", "dll", "msi",
    "mp3", "wav", "flac", "ogg", "m4a", "aac", "mp4", "mov", "avi", "mkv", "webm",
})


def take_pending_upload_name_for_domain(domain: str, raw: bytes = b"", content_type: str = "") -> str:
    """Consume one pending real name for this domain (oldest one that fits the bytes).

    Skip names already shown on a cached file so File A's name cannot label File B.
    """
    raw_d = (domain or "").strip().lower()
    d = _pending_name_key(domain)
    if not d:
        return ""
    surface = _current_monitor_surface(domain)
    alias_keys = [_upload_surface_prefix(a, surface) for a in (upload_domain_aliases(domain) or [])]
    got = ""
    with _DOMAIN_PENDING_NAMES_LOCK:
        _purge_pending_names_locked()

        def _pop_from(key: str) -> str:
            qq = _DOMAIN_PENDING_NAMES.get(key) or []
            if not qq:
                return ""
            pick = _pick_fitting_pending_index(qq, raw, content_type)
            if pick < 0:
                return ""  # no queued name fits these bytes: leave the queue untouched
            val = qq.pop(pick)
            if not qq:
                _DOMAIN_PENDING_NAMES.pop(key, None)
            else:
                _DOMAIN_PENDING_NAMES[key] = qq
            return val

        while True:
            val = _pop_from(d)
            if not val:
                for key in alias_keys:
                    if key != d:
                        val = _pop_from(key)
                        if val:
                            break
            if not val:
                break
            if _is_real_user_upload_name(val):
                got = val
                break
    # Iterative fallback — avoid RecursionError if _upload_name_already_cached
    # keeps returning True for every pending name (max 10 attempts).
    _attempts = 0
    while got and _upload_name_already_cached(raw_d, got) and _attempts < 10:
        _attempts += 1
        with _DOMAIN_PENDING_NAMES_LOCK:
            _purge_pending_names_locked()
            _next_val = ""
            qq = _DOMAIN_PENDING_NAMES.get(d) or []
            if qq:
                _pick = _pick_fitting_pending_index(qq, raw, content_type)
                _next_val = qq.pop(_pick) if _pick >= 0 else ""
                if not qq:
                    _DOMAIN_PENDING_NAMES.pop(d, None)
                else:
                    _DOMAIN_PENDING_NAMES[d] = qq
        if not _next_val or not _is_real_user_upload_name(_next_val):
            got = ""
            break
        got = _next_val
    return got if _is_real_user_upload_name(got) and not _upload_name_already_cached(raw_d, got) else ""


def list_pending_upload_names_for_domain(domain: str) -> list[str]:
    """Copy of pending real names (do not consume) — used to label multi-file Sends."""
    d = _pending_name_key(domain)
    if not d:
        return []
    surface = _current_monitor_surface(domain)
    out: list[str] = []
    with _DOMAIN_PENDING_NAMES_LOCK:
        _purge_pending_names_locked()
        keys = [d]
        for alias in (upload_domain_aliases(domain) or []):
            key = _upload_surface_prefix(alias, surface)
            if key not in keys:
                keys.append(key)
        seen: set[str] = set()
        for key in keys:
            for n in _DOMAIN_PENDING_NAMES.get(key) or []:
                if n and _is_real_user_upload_name(n) and n.lower() not in seen:
                    seen.add(n.lower())
                    out.append(n)
    return out


def rename_recent_nameless_caches(domain: str, name: str, file_id: str = "") -> int:
    """Stamp a learned real name onto recent nameless cached uploads (any Target).

    ChatGPT/Gemini often cache bytes first (CDN PUT) and only later return
    {id, filename} on the create-file response. Without this, Prompt Logs stay
    'attachment' even after the real name is on the wire.
    """
    got = _sanitize_upload_filename(name or "")
    if not got or not _is_real_user_upload_name(got):
        return 0
    fid = (file_id or "").strip()
    aliases = upload_domain_aliases(domain) or [((domain or "").strip().lower())]
    aliases = [a for a in aliases if a]
    if not aliases:
        return 0
    changed = 0
    surface = _current_monitor_surface(domain)
    with _UPLOAD_FILE_CACHE_LOCK:
        _purge_upload_file_cache()
        candidates: list[dict] = []
        seen: set[str] = set()
        for alias in aliases:
            for entry in list(_UPLOAD_FILE_QUEUES.get(_upload_queue_key(alias, surface), [])):
                if not _entry_matches_surface(entry, surface):
                    continue
                uid = str(entry.get("cache_uid") or id(entry))
                if uid in seen:
                    continue
                seen.add(uid)
                candidates.append(entry)
            latest = _UPLOAD_FILE_CACHE.get(_upload_cache_key(alias, "latest", surface=surface))
            if latest and _entry_matches_surface(latest, surface):
                uid = str(latest.get("cache_uid") or id(latest))
                if uid not in seen:
                    seen.add(uid)
                    candidates.append(latest)
        # Prefer file_id match; else match by name; else oldest nameless real-byte cache; else latest without id.
        targets: list[dict] = []
        if fid:
            for e in candidates:
                efid = (e.get("file_id") or "").strip()
                if efid and (efid == fid or efid == fid[5:] or ("file-" + efid) == fid):
                    targets.append(e)
        if not targets and got:
            for e in candidates:
                efid = (e.get("file_id") or "").strip()
                efname = (e.get("file_name") or "").strip().lower()
                if not efid and efname and (efname == got.lower() or efname == got.rsplit(".", 1)[0].lower()):
                    targets.append(e)
                    break
        if not targets:
            nameless = [
                e for e in candidates
                if not _is_real_user_upload_name((e.get("file_name") or "").strip())
                and isinstance(e.get("raw_bytes"), (bytes, bytearray))
                and len(e.get("raw_bytes") or b"") >= 64
                and _size_agrees(got, bytes(e.get("raw_bytes") or b"")) is not False
            ]
            # Exact create-file size first, then oldest.
            nameless.sort(key=lambda e: (
                0 if _size_agrees(got, bytes(e.get("raw_bytes") or b"")) else 1,
                float(e.get("ts") or 0),
            ))
            if nameless:
                targets = [nameless[0]]
        if not targets and candidates and fid:
            # Last resort for bytes that still have no name of their own. A file that already has
            # a different real name IS a different file: renaming it made an older clean upload
            # pass as the new attachment.
            no_fid = [
                e for e in candidates
                if not (e.get("file_id") or "").strip()
                and (
                    _send_name_key(e.get("file_name") or "") == _send_name_key(got)
                    or (not _has_own_upload_name(e) and e.get("upload_reason") != "retained_safe_file")
                )
            ]
            no_fid.sort(key=lambda e: float(e.get("ts") or 0), reverse=True)
            if no_fid:
                targets = [no_fid[0]]
        already = {
            (e.get("file_name") or "").strip().lower()
            for e in candidates
            if _is_real_user_upload_name((e.get("file_name") or "").strip())
        }
        for entry in targets:
            cur = (entry.get("file_name") or "").strip()
            raw = entry.get("raw_bytes") or b""
            if not isinstance(raw, (bytes, bytearray)):
                raw = b""
            raw_b = bytes(raw)
            ct = entry.get("content_type") or ""
            uid = str(entry.get("cache_uid") or id(entry))
            if got.lower() in already:
                # Name already belongs to another file — only keep if this IS that file.
                same = cur.lower() == got.lower()
                if not same:
                    continue
            if not _name_fits_upload_bytes(got, raw_b, ct):
                continue
            if _size_agrees(got, raw_b) is False:
                continue
            if _upload_name_quality(cur, raw_b, ct) < _upload_name_quality(got, raw_b, ct):
                entry["file_name"] = _ensure_name_has_extension(got, raw_b, ct)
            if fid:
                entry["file_id"] = fid
                entry_surface = str(entry.get("monitor") or "").strip().lower() or surface
                for alias in aliases:
                    _UPLOAD_FILE_CACHE[_upload_cache_key(alias, "id", fid, surface=entry_surface)] = entry
                    if fid.startswith("file-"):
                        _UPLOAD_FILE_CACHE[_upload_cache_key(alias, "id", fid[5:], surface=entry_surface)] = entry
                    else:
                        _UPLOAD_FILE_CACHE[_upload_cache_key(alias, "id", f"file-{fid}", surface=entry_surface)] = entry
            if raw:
                remember_upload_name_by_bytes(bytes(raw), entry["file_name"])
            if fid:
                remember_upload_filename(fid, entry["file_name"])
            changed += 1
            already.add(entry["file_name"].lower())
            print(
                f"[Gateway Proxy] FILE NAME retro-bound | {domain} | "
                f"{cur or 'attachment'} -> {entry['file_name']}"
            )
    return changed


# Content hash → filename for nameless re-uploads.
_CONTENT_HASH_NAME_REGISTRY: dict[str, str] = {}
_CONTENT_HASH_NAME_LOCK = threading.Lock()
_CONTENT_HASH_NAME_MAX = 10_000


def _bytes_name_fingerprint(raw: bytes) -> str:
    """Full-content fingerprint (head/tail-only hashing merged different files)."""
    if not raw:
        return ""
    return f"{len(raw)}|{hashlib.blake2b(raw, digest_size=16).hexdigest()}"


def remember_upload_name_by_bytes(raw: bytes, name: str) -> None:
    got = _sanitize_upload_filename(name or "")
    if not got or not _is_real_user_upload_name(got):
        return
    if raw and not _name_fits_upload_bytes(got, raw or b"", ""):
        return
    key = _bytes_name_fingerprint(raw or b"")
    if not key:
        return
    with _CONTENT_HASH_NAME_LOCK:
        _CONTENT_HASH_NAME_REGISTRY[key] = got
        while len(_CONTENT_HASH_NAME_REGISTRY) > _CONTENT_HASH_NAME_MAX:
            _CONTENT_HASH_NAME_REGISTRY.pop(next(iter(_CONTENT_HASH_NAME_REGISTRY)), None)


def lookup_upload_name_by_bytes(raw: bytes) -> str:
    key = _bytes_name_fingerprint(raw or b"")
    if not key:
        return ""
    with _CONTENT_HASH_NAME_LOCK:
        got = _CONTENT_HASH_NAME_REGISTRY.get(key) or ""
    return got if _is_real_user_upload_name(got) else ""


def ingest_upload_filenames_from_body(raw_text: str, domain: str = "", queue_pending: bool = True) -> None:
    """Learn file_id→name pairs from any Target's JSON (request OR response).

    queue_pending=False (page loads, chat history, search, file library): only the
    file_id→name registry is updated. Those bodies list OLD attachments; queueing them
    as pending names stamped an old file's name on the next new upload.
    """
    if not raw_text or len(raw_text) < 8:
        return
    if not queue_pending:
        domain = ""  # every pending-queue / rename step below is gated on domain
    id_map = extract_file_id_name_map(raw_text)
    for fid, name in id_map.items():
        remember_upload_filename(fid, name)
        if domain:
            remember_pending_upload_name_for_domain(domain, name)
            try:
                rename_recent_nameless_caches(domain, name, fid)
            except Exception:
                pass
    # Standalone create-file payloads without an id
    for m in re.finditer(
        r'["\'](?:file_name|fileName|filename|original_name|originalName|original_filename|originalFilename)["\']\s*:\s*["\']([^"\']+)["\']',
        raw_text,
        re.I,
    ):
        got = _sanitize_upload_filename(m.group(1))
        if got and _is_real_user_upload_name(got) and domain:
            remember_upload_filename(f"__pending__:{got.lower()}", got)
            if domain:
                remember_pending_upload_name_for_domain(domain, got)
                # No file_id: do NOT stamp the oldest nameless cache — that
                # reused File A's name on File B. Handshake pending is enough.
    # Deep JSON walk — ChatGPT/Gemini nest {id, filename} under data/file/attachment.
    stripped = (raw_text or "").lstrip()
    if stripped[:1] in ("{", "["):
        try:
            data = json.loads(raw_text)
        except Exception:
            data = None
        if data is not None:
            for fid, name in _walk_json_file_id_names(data).items():
                remember_upload_filename(fid, name)
                if domain:
                    remember_pending_upload_name_for_domain(domain, name)
                    try:
                        rename_recent_nameless_caches(domain, name, fid)
                    except Exception:
                        pass


def _walk_json_file_id_names(obj, out: dict[str, str] | None = None, depth: int = 0) -> dict[str, str]:
    """Recursively collect id↔filename pairs from any vendor JSON shape."""
    if out is None:
        out = {}
    if depth > 12 or obj is None:
        return out
    if isinstance(obj, dict):
        fid = ""
        for k in (
            "file_id", "fileId", "file_uuid", "fileUuid", "attachment_id",
            "attachmentId", "docId", "doc_id", "document_id", "documentId",
            "document_url", "documentUrl", "file_url", "fileUrl",
            "upload_id", "uploadId", "blob_id", "blobId", "asset_id", "assetId",
            "media_id", "mediaId", "storage_id", "storageId", "source_id", "sourceId",
            "kb_id", "dataset_id", "id",
        ):
            v = obj.get(k)
            if isinstance(v, str) and len(v.strip()) >= 6:
                fid = v.strip()
                break
        name = ""
        name_q = 0
        name_field = ""
        for k in (
            "filename", "file_name", "fileName", "original_filename", "originalFilename",
            "original_name", "originalName",
            "document_name", "documentName", "doc_name", "docName",
            "file", "path",
        ):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                cand = _sanitize_upload_filename(v)
                if not cand or not _is_real_user_upload_name(cand):
                    continue
                q = _upload_name_quality(cand)
                if q > name_q:
                    name = cand
                    name_q = q
                    name_field = k
        if fid and name and _json_name_field_ok(name, name_field):
            prev = out.get(fid)
            if not prev or _upload_name_quality(name) > _upload_name_quality(prev):
                out[fid] = name
                if fid.startswith("file-"):
                    out[fid[5:]] = name
                else:
                    out["file-" + fid] = name
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _walk_json_file_id_names(v, out, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            if isinstance(v, (dict, list)):
                _walk_json_file_id_names(v, out, depth + 1)
    return out


def extract_file_id_name_map(raw_text: str) -> dict[str, str]:
    """Map ChatGPT/Claude file_id → real filename when both appear near each other."""
    out: dict[str, str] = {}
    if not raw_text:
        return out

    def _put(fid: str, name: str) -> None:
        fid = (fid or "").strip()
        name = _sanitize_upload_filename(name or "")
        if not fid or not name or not _is_real_user_upload_name(name):
            return
        # Skip opaque ChatGPT ids mistaken for names
        if fid.lower() in ("file", "id", "name", "type", "role", "user"):
            return
        # Prefer file-like names; reject bare product/chat labels even if they slipped through.
        if not _has_any_file_extension(name) and not re.search(r"[\d()]", name):
            return
        prev = out.get(fid)
        # First real filename for this id wins. A later .pdf must not replace
        # notes.txt just because ".pdf" scores higher (that swapped names).
        if prev and _has_any_file_extension(prev):
            return
        if prev and _upload_name_quality(prev) >= _upload_name_quality(name):
            return
        out[fid] = name
        if fid.startswith("file-"):
            out[fid[5:]] = name
        else:
            out["file-" + fid] = name

    # Wider window — id/name may be far apart in JSON.
    # Prefer explicit file_* keys; bare name/title only when value has an extension.
    for m in re.finditer(
        r'(?:file_id|fileId)\s*"?\s*:\s*"((?:file-)?[A-Za-z0-9_-]{6,})"[^}]{0,800}?'
        r'(?:file_name|fileName|filename|original_name|originalName|original_filename|originalFilename)\s*"?\s*:\s*"([^"]+)"',
        raw_text,
        re.I,
    ):
        _put(m.group(1), m.group(2))
    for m in re.finditer(
        r'(?:file_name|fileName|filename|original_name|originalName|original_filename|originalFilename)\s*"?\s*:\s*"([^"]+)"[^}]{0,800}?'
        r'(?:file_id|fileId)\s*"?\s*:\s*"((?:file-)?[A-Za-z0-9_-]{6,})"',
        raw_text,
        re.I,
    ):
        _put(m.group(2), m.group(1))
    for m in re.finditer(
        r'(?:file_id|fileId|id)\s*"?\s*:\s*"((?:file-)?[A-Za-z0-9_-]{6,})"[^}]{0,800}?'
        r'(?:name|title)\s*"?\s*:\s*"([^"]+\.[A-Za-z0-9]{1,8})"',
        raw_text,
        re.I,
    ):
        _put(m.group(1), m.group(2))
    for m in re.finditer(
        r'(?:name|title)\s*"?\s*:\s*"([^"]+\.[A-Za-z0-9]{1,8})"[^}]{0,800}?'
        r'(?:file_id|fileId|id)\s*"?\s*:\s*"((?:file-)?[A-Za-z0-9_-]{6,})"',
        raw_text,
        re.I,
    ):
        _put(m.group(2), m.group(1))
    # ChatGPT file-service:// / sediment:// pointers next to a filename
    for m in re.finditer(
        r'(?:file-service://file-|sediment://file-)([A-Za-z0-9_-]{6,})[^\n]{0,2500}?'
        r'(?:file_name|fileName|filename)\s*"?\s*:\s*"([^"]+)"',
        raw_text,
        re.I,
    ):
        _put("file-" + m.group(1), m.group(2))
        _put(m.group(1), m.group(2))
    for m in re.finditer(
        r'(?:file_name|fileName|filename)\s*"?\s*:\s*"([^"]+)"[^\n]{0,2500}?'
        r'(?:file-service://file-|sediment://file-)([A-Za-z0-9_-]{6,})',
        raw_text,
        re.I,
    ):
        _put("file-" + m.group(2), m.group(1))
        _put(m.group(2), m.group(1))
    # Structured JSON wins over regex (avoids grabbing nearby "name":"screenshot").
    stripped = (raw_text or "").lstrip()
    if stripped[:1] in "{[":
        try:
            data = json.loads(raw_text)
        except Exception:
            data = None
        if data is not None:
            for fid, name in _walk_json_file_id_names(data).items():
                _put(fid, name)
    return out


def _upload_content_fingerprint(entry: dict) -> str:
    """Stable-ish fingerprint so the same PDF cached as real name + document.pdf merges.

    Distinct ChatGPT file_ids must never collapse together — even when extract_pdf
    truncates similar headers — or multi-file Prompt Logs lose names (Mac/Claude style).
    """
    raw = entry.get("raw_bytes") or b""
    if not isinstance(raw, (bytes, bytearray)):
        raw = b""
    raw = bytes(raw)
    fid = (entry.get("file_id") or "").strip().lower()
    if not raw:
        return f"empty|{fid or id(entry)}"
    body_fp = entry.get("_body_fp")
    if not body_fp or not str(body_fp).startswith(f"{len(raw)}|"):
        body_fp = _bytes_name_fingerprint(raw)
        entry["_body_fp"] = body_fp
    if fid:
        return f"id|{fid}|{body_fp}"
    return body_fp


def _prefer_named_upload(a: dict, b: dict) -> dict:
    """Keep the entry with the more user-real filename and more complete bytes."""
    an = (a.get("file_name") or "").strip()
    bn = (b.get("file_name") or "").strip()
    a_real = _is_real_user_upload_name(an)
    b_real = _is_real_user_upload_name(bn)

    ar = a.get("raw_bytes") or b""
    br = b.get("raw_bytes") or b""
    ar_len = len(ar) if isinstance(ar, (bytes, bytearray)) else 0
    br_len = len(br) if isinstance(br, (bytes, bytearray)) else 0

    if a_real and not b_real:
        if br_len > ar_len:
            a["raw_bytes"] = br
            if b.get("content_type"):
                a["content_type"] = b.get("content_type")
        return a
    if b_real and not a_real:
        if ar_len > br_len:
            b["raw_bytes"] = ar
            if a.get("content_type"):
                b["content_type"] = a.get("content_type")
        return b

    # Both real or both placeholder: prefer the one with more bytes
    if br_len > ar_len:
        return b
    if ar_len > br_len:
        return a

    # Same bytes: prefer longer name, or newer timestamp
    if len(bn) > len(an):
        return b
    if len(an) > len(bn):
        return a
    if float(b.get("ts") or 0) > float(a.get("ts") or 0):
        return b
    return a


def _dedupe_cached_uploads_by_bytes(cached_list: list[dict]) -> list[dict]:
    """One row per distinct file — deduplicates across chunks, file_id aliases, and duplicate caches."""
    if not cached_list or len(cached_list) <= 1:
        return cached_list

    # Step 1: Group by non-empty file_id (normalizing "file-" prefix)
    id_groups: dict[str, list[dict]] = {}
    remaining: list[dict] = []
    for e in cached_list:
        fid = (e.get("file_id") or "").strip().lower()
        if fid and fid not in ("null", "none", "undefined"):
            norm_fid = fid if not fid.startswith("file-") else fid[5:]
            id_groups.setdefault(norm_fid, []).append(e)
        else:
            remaining.append(e)

    collapsed_from_id: list[dict] = []
    for fid, members in id_groups.items():
        best = members[0]
        for m in members[1:]:
            best = _prefer_named_upload(best, m)
        collapsed_from_id.append(best)

    all_candidates = collapsed_from_id + remaining
    if len(all_candidates) <= 1:
        return all_candidates

    # Step 2: Group by identical content bytes
    bytes_groups: dict[str, list[dict]] = {}
    no_bytes: list[dict] = []
    for e in all_candidates:
        raw = e.get("raw_bytes") or b""
        if isinstance(raw, (bytes, bytearray)) and len(raw) >= 16:
            fp = _bytes_name_fingerprint(bytes(raw))
            bytes_groups.setdefault(fp, []).append(e)
        else:
            no_bytes.append(e)

    collapsed_from_bytes: list[dict] = []
    for fp, members in bytes_groups.items():
        named: dict[str, dict] = {}
        unnamed: list[dict] = []
        for e in members:
            n = (e.get("file_name") or "").strip()
            if _is_real_user_upload_name(n):
                k = n.lower()
                named[k] = e if k not in named else _prefer_named_upload(named[k], e)
            else:
                unnamed.append(e)
        if named and (len(named) > 1 or unnamed):
            # Same bytes under several names: a name whose type cannot be these bytes
            # (text labeled "photo.jpg") is a stale/borrowed label, not a second file.
            _b = members[0].get("raw_bytes") or b""
            _b = bytes(_b) if isinstance(_b, (bytes, bytearray)) else b""
            fitting = {
                k: e for k, e in named.items()
                if _pending_name_fits(e.get("file_name") or "", _b, e.get("content_type") or "")
            }
            if fitting:
                named = fitting
            elif unnamed:
                named = {}  # every name is borrowed: keep the file's own (placeholder) row
        if named:
            # One file attached twice: one row, but remember the copies (match_uploads_to_send).
            for i, (k, e) in enumerate(named.items()):
                same = {str(m.get("cache_uid") or id(m)): m for m in members
                        if (m.get("file_name") or "").strip().lower() == k or (i == 0 and m in unnamed)}
                if not same:
                    continue
                copies = len(same) - 1 + max(int(m.get("dup_n") or 0) for m in same.values())
                if copies > int(e.get("dup_n") or 0):
                    e["dup_n"] = copies
            collapsed_from_bytes.extend(named.values())
        else:
            best = unnamed[0]
            for e in unnamed[1:]:
                best = _prefer_named_upload(best, e)
            copies = len({str(m.get("cache_uid") or id(m)) for m in unnamed}) - 1
            if copies > int(best.get("dup_n") or 0):
                best["dup_n"] = copies
            collapsed_from_bytes.append(best)

    final_candidates = collapsed_from_bytes + no_bytes
    if len(final_candidates) <= 1:
        return final_candidates

    # Step 3: Group by identical real filename uploaded within the same 90-second burst
    # (merges chunk 1 and chunk 2 with different byte lengths into the complete file)
    # Same name is NOT the same file: two uploads named "report.docx" with different
    # content are two files and each gets predicted + logged. Merge only a name-only
    # placeholder, or an upload chunk that is part of the other entry's bytes.
    def _rb(x: dict) -> bytes:
        r = x.get("raw_bytes") or b""
        return bytes(r) if isinstance(r, (bytes, bytearray)) else b""

    def _same_file(a: dict, b: dict) -> bool:
        return _queue_rows_same_upload(_rb(a), _rb(b))

    out: list[dict] = []
    name_groups: dict[str, list[dict]] = {}
    for e in final_candidates:
        n = (e.get("file_name") or "").strip()
        if _is_real_user_upload_name(n):
            group = name_groups.setdefault(n.lower(), [])
            for gi, prev in enumerate(group):
                if _same_file(prev, e):
                    group[gi] = _prefer_named_upload(prev, e)
                    break
            else:
                group.append(e)
        else:
            out.append(e)
    for group in name_groups.values():
        out.extend(group)
    out.sort(key=lambda x: float(x.get("ts") or 0), reverse=True)
    return out


# Sibling files from the SAME attach gesture (multi-select) land close together.
# Do NOT use the full 15m cache TTL for "same Send" — that re-attached old files.
_UPLOAD_BURST_WINDOW = 12.0          # 1-file / unknown: only the newest gesture
_UPLOAD_MULTI_BURST_WINDOW = 900.0   # large multi-select (100+ files) can take many minutes
# Max gap between successive uploads in one multi-select batch (slow large PDFs).
_UPLOAD_CONTIGUOUS_GAP = 120.0


def newest_contiguous_upload_burst(
    entries: list[dict],
    *,
    gap_s: float | None = None,
    max_files: int = 0,
) -> list[dict]:
    """Keep every file from the newest attach batch; never silent-drop siblings.

    Walk newest→oldest. Stop only when the gap to the previous file exceeds ``gap_s``
    (a prior unrelated attach). Span may be many minutes for 100–1000 file batches.
    """
    if not entries:
        return []
    gap = float(_UPLOAD_CONTIGUOUS_GAP if gap_s is None else gap_s)
    cap = int(max_files) if max_files and max_files > 0 else int(_UPLOAD_FILE_QUEUE_MAX or 5000)
    items = sorted(entries, key=lambda e: float(e.get("ts") or 0), reverse=True)
    burst = [items[0]]
    for e in items[1:]:
        if len(burst) >= max(1, cap):
            break
        prev = float(burst[-1].get("ts") or 0)
        ts = float(e.get("ts") or 0)
        if prev - ts > gap:
            break
        burst.append(e)
    return burst


def retain_cached_uploads_for_send(
    cached_list: list[dict],
    expected_n: int,
    raw_text: str = "",
) -> list[dict]:
    """Decide which cached uploads belong to THIS Send — never drop multi-batch siblings.

    Historical bug: ``expected_n <= 1`` forced ``[:1]``, so when Send JSON under-counted
    attachments, 99/100 files vanished from extract/rule/log.
    """
    if not cached_list:
        return []
    declared = 0
    try:
        body = raw_text or ""
        names = [
            n for n in extract_all_attachment_filenames_from_send(body)
            if _is_real_user_upload_name(n)
        ]
        ids = _extract_file_ids_from_chat(body)
        declared = max(len(names), len(ids), int(expected_n or 0))
    except Exception:
        declared = int(expected_n or 0)

    def _substantial(e: dict) -> bool:
        # A tiny file ("pin 613002", a 10-byte .txt) is a REAL attachment: judge it by its
        # bytes OR its real name, never by the old 32-byte floor (that dropped every small
        # sibling whenever one bigger file was in the same Send -> only 1/N files checked).
        return (
            len(e.get("raw_bytes") or b"") >= 32
            or _is_real_user_upload_name((e.get("file_name") or "").strip())
        )

    real = [e for e in cached_list if _substantial(e)]
    pool = real if real else list(cached_list)
    # The Send names MORE files than we have substantial rows -> top up with the newest
    # remaining non-empty small uploads instead of silently skipping them.
    if declared > len(pool):
        _rest = [
            e for e in cached_list
            if e not in pool and len(e.get("raw_bytes") or b"") >= 1
        ]
        _rest.sort(key=lambda x: float(x.get("ts") or 0), reverse=True)
        pool = list(pool) + _rest[: declared - len(pool)]

    ordered = sorted(
        pool,
        key=lambda x: (_substantial(x), float(x.get("ts") or 0)),
        reverse=True,
    )

    # Desktop apps (ChatGPT/Claude/Gemini/Copilot): sequential CDN PUTs often sit
    # 45–180s apart. Use MULTI window (same as _drop_stale), not the 45s single gap.
    _multi_gap = float(_UPLOAD_MULTI_BURST_WINDOW)

    if declared == 1:
        # Send JSON often under-counts multi-select (1 id/name while 4 files uploaded).
        # If the newest contiguous burst has several substantial files, keep the whole
        # burst so every sibling is extracted/predicted — never silent-drop to [:1].
        burst = newest_contiguous_upload_burst(
            ordered,
            gap_s=_multi_gap,
            max_files=int(_UPLOAD_FILE_QUEUE_MAX or 5000),
        )
        substantial_burst = [e for e in burst if _substantial(e)]
        if len(substantial_burst) > 1:
            return substantial_burst
        return ordered[:1]

    if declared > 1:
        # Prefer contiguous newest burst, then hard-cap to declared.
        burst = newest_contiguous_upload_burst(
            ordered, gap_s=_multi_gap, max_files=declared
        )
        # Send JSON often under-counts. Extra substantial siblings in this attach
        # burst stay in the batch — never burst[:declared] when more files arrived.
        full_burst = newest_contiguous_upload_burst(
            ordered,
            gap_s=_multi_gap,
            max_files=int(_UPLOAD_FILE_QUEUE_MAX or 5000),
        )
        substantial_burst = [e for e in full_burst if _substantial(e)]
        if len(substantial_burst) > declared:
            return substantial_burst
        if len(burst) >= declared:
            return burst[:declared] if len(substantial_burst) <= declared else substantial_burst
        # Under-bound burst (slow uploads / gaps): still keep up to declared from pool.
        return ordered[:declared] if len(ordered) >= declared else ordered

    # Unknown count: keep the full newest contiguous batch (100+ files OK).
    burst = newest_contiguous_upload_burst(pool, gap_s=_multi_gap)
    return burst if burst else pool[:1]


def _has_known_file_magic(data: bytes) -> bool:
    d = data[:16] if data else b""
    return bool(
        d[:5] == b"%PDF-" or d[:2] == b"PK" or d[:3] == b"\xff\xd8\xff"
        or d.startswith((b"\x89PNG", b"GIF8", b"RIFF", b"ID3", b"OggS", b"\x1f\x8b",
                         b"\xd0\xcf\x11\xe0", b"7z\xbc\xaf", b"Rar!", b"fLaC", b"BM",
                         b"II*\x00", b"MM\x00*"))
        or d[4:8] == b"ftyp" or d[:4] == b"\x1aE\xdf\xa3"
        or (len(d) >= 4 and d[:4] == b"Rar!")
    )


def _looks_binary_blob(data: bytes) -> bool:
    head = (data or b"")[:1024]
    if not head:
        return False
    if b"\x00" in head:
        return True
    bad = sum(1 for b in head if b < 9 or (13 < b < 32) or b > 126)
    return bad / len(head) > 0.30


def _upload_evidence(e: dict) -> int:
    """3 = real user name, 2 = known file magic, 1 = readable text file, 0 = opaque blob."""
    raw = e.get("raw_bytes") or b""
    raw = bytes(raw) if isinstance(raw, (bytes, bytearray)) else b""
    if _is_real_user_upload_name((e.get("file_name") or "").strip()):
        return 3
    if len(raw) >= 12 and _has_known_file_magic(raw):
        return 2
    if len(raw) >= 256 and not _looks_binary_blob(raw) and raw.lstrip()[:1] not in (b"{", b"[", b"<"):
        return 1
    return 0


def _rank_uploads(cached_list: list[dict], keep: int) -> list[dict]:
    """Strongest evidence first (then newest); return at most `keep`, in upload order."""
    ranked = sorted(
        cached_list,
        key=lambda e: (_upload_evidence(e), float(e.get("ts") or 0)),
        reverse=True,
    )[: max(1, keep)]
    return sorted(ranked, key=lambda e: float(e.get("ts") or 0))


def _drop_stale_and_partial_uploads(cached_list: list[dict]) -> list[dict]:
    """Keep only the newest upload burst; drop headerless binary continuation chunks.

    Without this every abandoned attach / chunk since the last Send was logged as its
    own 'attachment (k/22)' row on the next Send.

    Multi-file (ChatGPT desktop Azure PUTs, etc.): successive siblings often span
    tens of seconds — NEVER flatten to a 12s window (that kept only the last file).
    Use contiguous-gap burst so all files from one attach gesture survive.
    """
    if not cached_list or len(cached_list) <= 1:
        return cached_list
    items = sorted(cached_list, key=lambda e: float(e.get("ts") or 0))

    def _raw(e: dict) -> bytes:
        r = e.get("raw_bytes") or b""
        return bytes(r) if isinstance(r, (bytes, bytearray)) else b""

    def _substantial(e: dict) -> bool:
        return (
            len(_raw(e)) >= 32
            or _is_real_user_upload_name((e.get("file_name") or "").strip())
            or _has_known_file_magic(_raw(e))
        )

    substantial = [e for e in items if _substantial(e)]
    if len(substantial) >= 2:
        # Multi-select batch: keep newest contiguous siblings (gap-based), not 12s flat.
        # Gemini Ask desktop uploads files one-after-another (resumable complete → next
        # picker file); gaps often exceed 45s while a large PDF uploads.
        burst = newest_contiguous_upload_burst(
            substantial,
            max_files=int(_UPLOAD_FILE_QUEUE_MAX or 5000),
            gap_s=_UPLOAD_MULTI_BURST_WINDOW,
        )
        # Also keep non-substantial siblings that sit inside the same time span
        # (tiny text next to big PDFs in one attach).
        if burst:
            lo = min(float(e.get("ts") or 0) for e in burst)
            hi = max(float(e.get("ts") or 0) for e in burst)
            burst_uids = {id(e) for e in burst}
            for e in items:
                if id(e) in burst_uids:
                    continue
                ts = float(e.get("ts") or 0)
                if lo - 0.5 <= ts <= hi + 0.5 and len(_raw(e)) >= 1:
                    burst.append(e)
            burst = sorted(burst, key=lambda e: float(e.get("ts") or 0))
    else:
        newest = float(items[-1].get("ts") or 0)
        burst = [e for e in items if newest - float(e.get("ts") or 0) <= _UPLOAD_BURST_WINDOW]

    with_magic = [e for e in burst if _has_known_file_magic(_raw(e))]
    if with_magic:
        keep = [
            e for e in burst
            if _has_known_file_magic(_raw(e))
            or _is_real_user_upload_name((e.get("file_name") or "").strip())
            or not _looks_binary_blob(_raw(e))     # plain-text files have no magic
            or len(_raw(e)) >= 32                  # nameless image/office sibling
        ]
    else:
        keep = burst
    if len(keep) != len(cached_list):
        print(
            f"[Gateway Proxy] FILE CACHE trimmed {len(cached_list)} -> {len(keep)} "
            f"(stale/partial dropped) | dropped="
            + ", ".join(
                f"{(e.get('file_name') or 'attachment')}:{len(_raw(e))}B:{_raw(e)[:4]!r}"
                for e in items if e not in keep
            )[:600]
        )
    return keep


def _cache_text(entry: dict) -> str:
    raw = entry.get("raw_bytes") or b""
    if not isinstance(raw, (bytes, bytearray)):
        return ""
    return bytes(raw).decode("utf-8", errors="ignore").strip()


def _is_prompt_echo_upload(entry: dict, caption: str) -> bool:
    """True when this cache row is the typed prompt, not a file.

    A real PDF/image/office body is never an echo. A row whose text is exactly
    the caption, or only "File name: …", is the prompt being logged as a second attachment.
    """
    raw = entry.get("raw_bytes") or b""
    if isinstance(raw, (bytes, bytearray)) and _has_known_file_magic(bytes(raw)):
        return False
    text = _cache_text(entry)
    if not text:
        return False
    if text.lower().startswith("file name:") and len(text) < 400:
        return True
    cap = (caption or "").strip()
    return bool(cap) and text == cap


def _drop_prompt_echo_uploads(cached_list: list[dict], caption: str) -> list[dict]:
    """Keep every real file. Drop a sibling row that is only the typed prompt."""
    if len(cached_list) <= 1:
        return cached_list
    echoes = [e for e in cached_list if _is_prompt_echo_upload(e, caption)]
    if not echoes or len(echoes) == len(cached_list):
        return cached_list
    kept = [e for e in cached_list if e not in echoes]
    return kept or cached_list


def _trim_phantom_upload_caches(
    cached_list: list[dict],
    raw_text: str = "",
    caption: str = "",
) -> list[dict]:
    """Drop caption phantoms / duplicate caches on ANY Target Website."""
    if not cached_list:
        return cached_list

    cached_list = _dedupe_cached_uploads_by_bytes(cached_list)
    cached_list = _drop_stale_and_partial_uploads(cached_list)

    # A Send that references NO file (no name/id/attachment object anywhere in the decoded
    # body) must not swallow opaque background blobs as 'attachment' rows (typed 'helo'
    # -> 4 phantom rows). Real files still bind: they carry a name or a known file magic.
    try:
        _ref_names = [
            n for n in extract_all_attachment_filenames_from_send(raw_text or "")
            if _is_real_user_upload_name(n)
        ]
        _ref_count = max(len(_ref_names), _expected_send_attachment_count(raw_text or ""))
    except Exception:
        _ref_count = 0
    if _ref_count == 0:
        strong = [e for e in cached_list if _upload_evidence(e) >= 2]
        if len(strong) != len(cached_list):
            print(
                f"[Gateway Proxy] FILE CACHE phantom blobs ignored: {len(cached_list) - len(strong)} "
                "(no file reference in Send, no file magic/name)"
            )
        cached_list = strong
        if not cached_list:
            return []
    if len(cached_list) <= 1:
        return cached_list

    send_names = [
        n for n in extract_all_attachment_filenames_from_send(raw_text or "")
        if _is_real_user_upload_name(n)
    ]
    expected = 0
    try:
        expected = _expected_send_attachment_count(raw_text or "")
    except Exception:
        expected = len(send_names)
    if len(cached_list) <= 1:
        return cached_list

    realish = [e for e in cached_list if _is_real_user_upload_name((e.get("file_name") or "").strip())]
    fakeish = [e for e in cached_list if not _is_real_user_upload_name((e.get("file_name") or "").strip())]

    # Multi-file Send: never drop nameless siblings just because one row already
    # has a real name — that was causing only 1/N files to predict.
    if expected > 1 and len(cached_list) <= max(expected + 2, expected):
        keep = [
            e for e in cached_list
            if len(e.get("raw_bytes") or b"") >= 64
            or _is_real_user_upload_name((e.get("file_name") or "").strip())
        ]
        if keep:
            keep = _drop_prompt_echo_uploads(keep, caption or "")
            return _dedupe_cached_uploads_by_bytes(keep)

    # Drop tiny caption/metadata phantoms next to a real file. Keep unnamed
    # rows that still look like real documents (multi-file: 1 named + 2 nameless).
    if realish and fakeish:
        tiny_named = [e for e in realish if len(e.get("raw_bytes") or b"") < 256]
        solid_named = [e for e in realish if e not in tiny_named]
        keep_fake = [
            e for e in fakeish
            if len(e.get("raw_bytes") or b"") >= 32
        ]
        # Gemini StreamGenerate logs two rows: a tiny "File name: X" field plus the
        # real bytes labeled "attachment". Move the real name onto the file and drop
        # the name-only phantom so one Send is one file.
        if tiny_named and keep_fake and not solid_named:
            for i, e in enumerate(keep_fake):
                if i < len(tiny_named):
                    moved = (tiny_named[i].get("file_name") or "").strip()
                    if moved and not _is_real_user_upload_name((e.get("file_name") or "").strip()):
                        e["file_name"] = moved
            return _dedupe_cached_uploads_by_bytes(keep_fake)
        if keep_fake:
            keep_fake = [e for e in keep_fake if not _is_prompt_echo_upload(e, caption or "")]
            tiny_named = [e for e in tiny_named if not _is_prompt_echo_upload(e, caption or "")]
            return _dedupe_cached_uploads_by_bytes(solid_named + tiny_named + keep_fake)
        # The site often reports 1 file when several were uploaded. Keep the
        # other byte rows; do not leave only the named one.
        return _dedupe_cached_uploads_by_bytes(realish + fakeish)

    if send_names or expected > 1:
        target = max(len(send_names), expected, 1)
        uniq_real: list[dict] = []
        seen_fp: set[str] = set()
        for e in realish:
            # Same display name must not drop a different file (5 uploads → 4 rows).
            fp = _upload_content_fingerprint(e) or str(e.get("cache_uid") or id(e))
            if fp in seen_fp:
                continue
            seen_fp.add(fp)
            uniq_real.append(e)
        extra = [e for e in fakeish if len(e.get("raw_bytes") or b"") >= 32]
        if uniq_real:
            return _dedupe_cached_uploads_by_bytes(uniq_real + extra)
        # Nameless rows are still separate files. Do not cut them down to the
        # count the site put in the request.
        return _dedupe_cached_uploads_by_bytes(cached_list)

    if (caption or "").strip() and len(cached_list) > 1 and expected <= 1:
        # Only drop small items if they are fake/nameless placeholders (attachment/document),
        # NEVER drop items with real filenames (budget.pdf, notes.csv) or strong evidence!
        real_or_strong = [
            e for e in cached_list
            if _is_real_user_upload_name((e.get("file_name") or "").strip())
            or _upload_evidence(e) >= 2
            or len(e.get("raw_bytes") or b"") >= 256
        ]
        if real_or_strong:
            return _dedupe_cached_uploads_by_bytes(real_or_strong)
    return cached_list


def _bind_real_filenames_to_cached_uploads(cached_list: list[dict], raw_text: str) -> list[dict]:
    """Attach real names from Send body / registries onto cached uploads (any Target)."""
    if not cached_list:
        return cached_list
    id_map = extract_file_id_name_map(raw_text or "")
    send_names = _prefer_real_filenames(
        n for n in extract_all_attachment_filenames_from_send(raw_text or "")
        if _is_real_user_upload_name(n)
    )
    used_names: set[str] = set()
    # If File A's name was stolen onto File B, keep it on the first distinct-bytes
    # row and clear the duplicate so we can bind B's real name.
    seen_name_uid: dict[str, str] = {}
    for entry in cached_list:
        cur = (entry.get("file_name") or "").strip()
        if not _is_real_user_upload_name(cur) or _needs_real_upload_filename(cur):
            continue
        key = cur.lower()
        uid = str(entry.get("cache_uid") or id(entry))
        if key in seen_name_uid and seen_name_uid[key] != uid:
            # Two different files must keep their own names. Blanking the
            # second one let the next file's name get assigned here.
            continue
        seen_name_uid[key] = uid
        used_names.add(key)
    # Domain pending FIFO (do not peek the same latest name onto every row).
    pending_pool: list[str] = []
    try:
        domains = []
        for e in cached_list:
            d = (e.get("domain") or "").strip()
            if d and d not in domains:
                domains.append(d)
        for d in domains:
            for n in list_pending_upload_names_for_domain(d):
                if n and n.lower() not in {x.lower() for x in pending_pool}:
                    pending_pool.append(n)
    except Exception:
        pending_pool = []
    pending_i = 0

    for entry in cached_list:
        cur = (entry.get("file_name") or "").strip()
        fid = (entry.get("file_id") or "").strip()
        raw = entry.get("raw_bytes") or b""
        if not isinstance(raw, (bytes, bytearray)):
            raw = b""
        _id_in_send = bool(fid) and (
            fid in id_map
            or (fid.startswith("file-") and fid[5:] in id_map)
            or (not fid.startswith("file-") and ("file-" + fid) in id_map)
        )
        # The file_id -> name written in THIS Send beats the bytes-hash memory
        # (same content re-uploaded under a new name must take the new name).
        if _needs_real_upload_filename(cur) and raw and not _id_in_send:
            by_bytes = lookup_upload_name_by_bytes(bytes(raw))
            if by_bytes and by_bytes.lower() not in used_names:
                entry["file_name"] = by_bytes
                cur = by_bytes
        if (
            fid and fid in id_map and _is_real_user_upload_name(id_map[fid])
            and _needs_real_upload_filename(cur)
        ):
            incoming = id_map[fid]
            if _name_fits_upload_bytes(incoming, bytes(raw), entry.get("content_type") or "") and (
                _needs_real_upload_filename(cur)
                or _upload_name_quality(incoming, bytes(raw), entry.get("content_type") or "")
                > _upload_name_quality(cur, bytes(raw), entry.get("content_type") or "")
            ):
                entry["file_name"] = incoming
                cur = incoming
                if raw:
                    remember_upload_name_by_bytes(bytes(raw), incoming)
            used_names.add((entry.get("file_name") or cur).lower())
            continue
        if (
            fid.startswith("file-") and fid[5:] in id_map and _is_real_user_upload_name(id_map[fid[5:]])
            and _needs_real_upload_filename(cur)
        ):
            incoming = id_map[fid[5:]]
            if _name_fits_upload_bytes(incoming, bytes(raw), entry.get("content_type") or "") and (
                _needs_real_upload_filename(cur)
                or _upload_name_quality(incoming, bytes(raw), entry.get("content_type") or "")
                > _upload_name_quality(cur, bytes(raw), entry.get("content_type") or "")
            ):
                entry["file_name"] = incoming
                cur = incoming
                if raw:
                    remember_upload_name_by_bytes(bytes(raw), incoming)
            used_names.add((entry.get("file_name") or cur).lower())
            continue
        if fid and _needs_real_upload_filename(cur):
            remembered = lookup_upload_filename(fid)
            if remembered:
                entry["file_name"] = remembered
                cur = remembered
                if raw:
                    remember_upload_name_by_bytes(bytes(raw), remembered)
        if _needs_real_upload_filename(cur):
            # First unused pending name whose type fits THESE bytes (never an old /
            # mismatched name: an xlsx or .env must not become "photo.jpg").
            pending = next(
                (
                    n for n in pending_pool
                    if n.lower() not in used_names
                    and _pending_name_fits(n, bytes(raw), entry.get("content_type") or "")
                ),
                "",
            )
            if pending:
                pending_pool.remove(pending)
                entry["file_name"] = pending
                cur = pending
                if raw:
                    remember_upload_name_by_bytes(bytes(raw), pending)
                try:
                    _consume_pending_name(entry.get("domain") or "", pending)
                except Exception:
                    pass
        if _is_real_user_upload_name(cur) and not _needs_real_upload_filename(cur):
            used_names.add(cur.lower())
            if raw:
                remember_upload_name_by_bytes(bytes(raw), cur)

    unused = [n for n in send_names if n.lower() not in used_names]
    ui = 0
    for i, entry in enumerate(cached_list):
        cur = (entry.get("file_name") or "").strip()
        if _is_real_user_upload_name(cur) and not _needs_real_upload_filename(cur):
            continue
        if ui < len(unused):
            entry["file_name"] = unused[ui]
            raw = entry.get("raw_bytes") or b""
            if isinstance(raw, (bytes, bytearray)) and raw:
                remember_upload_name_by_bytes(bytes(raw), unused[ui])
            used_names.add(unused[ui].lower())
            ui += 1
            continue
        if _is_fake_upload_name(cur) or not cur:
            entry["file_name"] = cur
    return _dedupe_cached_uploads_by_bytes(cached_list)


def _display_label_for_upload(name: str, raw: bytes, content_type: str = "") -> str:
    """Chat and Prompt Logs show the uploaded file name.

    Archive members are still extracted and checked. Their names stay out of the
    Send label so files inside a zip are not shown as separate chat uploads.
    """
    return (name or "").strip()


def is_confident_file_upload(
    *,
    fname: str,
    content_type: str,
    raw_bytes: bytes,
    raw_text: str,
    upload_reason: str = "",
    host: str = "",
    path: str = "",
) -> bool:
    """True only for a real user file pick/upload — not chat/telemetry noise.

    Used to CACHE bytes. Prompt Log + Block happen only later on chat Send.
    """
    name = (fname or "").strip()
    name_l = name.lower()
    ct = (content_type or "").lower()
    data = raw_bytes or b""
    reason = (upload_reason or "").lower()
    raw = raw_text or ""
    host_l = (host or "").lower()
    path_l = (path or "").lower().split("?", 1)[0]

    # Any file body on an upload URL is a file, whatever the extension or type.
    if detect_target(host_l)[0] and _path_looks_like_upload(path_l) and len(data) >= 32:
        return True

    # Signed cloud-blob / AI-CDN PUT is the user's file at ANY size (tiny .txt included).
    if reason.startswith("cloud blob storage upload") and len(data) >= 1:
        return True

    # Any host: JSON body that already carries extractable file/voice bytes.
    if data.lstrip()[:1] in (b"{", b"[") and len(data) >= 120:
        j_bytes, _, _ = _extract_bytes_from_json_upload(data, name)
        if j_bytes and len(j_bytes) >= 32:
            return True

    # Google resumable finalize/upload with bytes (tiny .txt attachments included)
    if "google resumable" in reason and len(data) >= 1:
        if any(x in reason for x in ("finalize", "upload", "append")):
            return True
        return False

    # Any extension counts: csv, py, zip, dwg, markdown, and the rest.
    if name and name_l not in _FAKE_UPLOAD_NAMES and "." in name and not _is_fake_upload_name(name):
        ext = name_l.rsplit(".", 1)[-1]
        if 1 <= len(ext) <= 12 and ext.replace("+", "").isalnum():
            return True

    # Magic bytes / known file shapes (strong evidence)
    if len(data) >= 64:
        if data[:5] == b"%PDF-" or b"%PDF-" in data[:4096]:
            return True
        if _looks_like_image(data, ct, name):
            return True
        if _looks_like_audio(data, ct, name):
            return True
        if data[:2] == b"PK" and len(data) >= 512:
            # OOXML / plain zip — CDN PUTs often omit zip CT and use opaque paths.
            if (
                "officedocument" in ct
                or "zip" in ct
                or "octet-stream" in ct
                or not ct
                or name_l.endswith((".zip", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".docm", ".xlsm", ".pptm"))
                or any(x in path_l for x in ("/upload", "/files", "/attachment", "/convert", "/blob", "/object"))
                or reason.startswith("cloud blob")
                or reason.startswith("binary/multipart")
            ):
                return True
        if data.startswith((b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c", b"\x1f\x8b")) and len(data) >= 64:
            return True
        # Plain JSON document body on CDN / upload (not tiny handshake).
        if data.lstrip()[:1] in (b"{", b"[") and len(data) >= 64:
            if (
                "json" in ct
                or name_l.endswith((".json", ".jsonl", ".geojson", ".ndjson", ".har", ".ipynb"))
                or reason.startswith("cloud blob")
                or reason.startswith("binary/multipart")
                or _path_looks_like_upload(path_l)
            ):
                return True

    # Multipart with non-empty real filename=
    if ("content-disposition" in raw[:4096].lower() and ("filename=" in raw[:4096].lower() or "filename*=" in raw[:4096].lower())):
        m = re.search(r'content-disposition:[^\r\n]*?filename\*?=(?:UTF-8\'\')?["\']?([^"\';\r\n]+)["\']?', raw[:16000], re.I)
        if m:
            got = (m.group(1) or "").strip().strip('"\'')
            if got and _is_real_user_upload_name(got):
                return True

    # Binary content-type alone is NOT enough (media-sync noise).
    # Require upload path + meaningful size + binary type.
    uploadish = _path_looks_like_upload(path_l) or "/media/" in path_l
    if uploadish and len(data) >= 2048 and any(
        x in ct
        for x in (
            "octet-stream", "application/pdf", "image/", "audio/", "video/",
            "msword", "officedocument", "application/zip", "application/json",
            "text/", "application/xml", "application/gzip", "application/x-7z",
            "application/vnd.",
        )
    ):
        return True

    return False


def extract_filename_from_upload(flow: http.HTTPFlow, raw_text: str = "") -> str:
    """Extract uploaded file name from headers, JSON body, multipart body, or URL path."""
    raw_bytes = b""
    try:
        raw_bytes = flow.request.content or b""
    except Exception:
        raw_bytes = b""
    got = _filename_from_multipart_or_headers(raw_bytes, flow.request.headers, raw_text or "")
    if got:
        return got

    # Query / signed URL filename (ChatGPT file-service, Gemini fife)
    try:
        url_name = _filename_from_url(getattr(flow.request, "url", "") or flow.request.path or "")
        if url_name:
            return url_name
    except Exception:
        pass

    # Path parameter if it ends with a file extension
    path_clean = (flow.request.path or "").split("?", 1)[0]
    last_seg = path_clean.rsplit("/", 1)[-1]
    if "." in last_seg:
        name = _sanitize_upload_filename(urllib.parse.unquote(last_seg))
        if name and any(name.lower().endswith(ext) for ext in _UPLOAD_NAME_EXTS):
            return name

    return ""


def extract_pdf_bytes(raw: bytes) -> bytes | None:
    """Return PDF payload if present in raw upload body (direct or multipart)."""
    if not raw:
        return None
    if raw.startswith(b"%PDF-"):
        data = raw
    else:
        # A file that does not start with %PDF- can only be a PDF if it is:
        # 1) multipart form-data (starts with b"--") containing a PDF part, or
        # 2) explicit application/pdf content type in multipart headers.
        # Plain text / code files (like .py containing "%PDF-" string literals) must NOT be treated as PDFs.
        stripped = raw.lstrip()
        if not (stripped.startswith(b"--") or b"application/pdf" in raw[:2048].lower()):
            return None
        idx = raw.find(b"%PDF-", 0, 64 * 1024)
        if idx < 0:
            return None
        data = raw[idx:]
    eof = data.rfind(b"%%EOF")
    if eof >= 0:
        end = eof + 5
        while end < len(data) and data[end] in (10, 13):
            end += 1
        data = data[:end]
    else:
        if not raw.startswith(b"%PDF-"):
            return None
    return data


def _sniff_upload_content_type(data: bytes, file_name: str = "", hint: str = "") -> str:
    """Predict Content-Type from magic + filename. Headers hint wins unless generic octet-stream."""
    hint = (hint or "").split(";")[0].strip().lower()
    if hint and hint not in ("application/octet-stream", "binary/octet-stream", "application/zip"):
        return hint
    if data.startswith(b"%PDF-") or b"%PDF-" in data[:4096]:
        return "application/pdf"
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        # Legacy OLE — refine via filename when present
        low = (file_name or "").lower()
        if low.endswith((".xls", ".xlt")):
            return "application/vnd.ms-excel"
        if low.endswith((".ppt", ".pot")):
            return "application/vnd.ms-powerpoint"
        return "application/msword"
    if len(data) >= 3 and data[0] == 0xFF and data[1] == 0xD8 and data[2] == 0xFF:
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM"):
        return "image/bmp"
    if data[:2] in (b"II", b"MM") and len(data) >= 4:
        return "image/tiff"
    if data[:2] == b"PK":
        low = (file_name or "").lower()
        # Prefer ZIP layout sniff over filename (renamed .zip → .docx bypass)
        try:
            from extract_office_backend import _sniff_zip_ooxml_kind
            kind = _sniff_zip_ooxml_kind(data)
            if kind == "docx":
                return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            if kind == "xlsx":
                return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            if kind == "pptx":
                return "application/vnd.openxmlformats-officedocument.presentationml.presentation"
            if kind == "odf":
                return "application/vnd.oasis.opendocument.text"
        except Exception:
            pass
        if low.endswith((".docx", ".docm")):
            return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if low.endswith((".xlsx", ".xlsm")):
            return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if low.endswith((".pptx", ".pptm")):
            return "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        if low.endswith((".odt", ".ods", ".odp")):
            return "application/vnd.oasis.opendocument.text"
        return "application/zip"
    ext = os.path.splitext(file_name or "")[1].lower()
    return {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".tif": "image/tiff",
        ".tiff": "image/tiff",
        ".txt": "text/plain",
        ".csv": "text/csv",
        ".tsv": "text/tab-separated-values",
        ".json": "application/json",
        ".doc": "application/msword",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xls": "application/vnd.ms-excel",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".ppt": "application/vnd.ms-powerpoint",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".zip": "application/zip",
        ".rar": "application/vnd.rar",
        ".7z": "application/x-7z-compressed",
    }.get(ext, hint if hint else "application/octet-stream")


def _extract_bytes_from_json_upload(raw: bytes, file_name: str = "") -> tuple[bytes | None, str, str]:
    """Pull real file/voice bytes from JSON wrappers (Claude/Gemini/DeepSeek/etc).

    ChatGPT often sends multipart/octet-stream; other AIs wrap base64 in JSON.
    Tiny metadata handshakes (file_id only, no payload) return (None, "", name).
    """
    if not raw:
        return None, "", file_name or ""
    stripped = raw.lstrip()
    if stripped[:1] not in (b"{", b"[") or raw[:2] == b"PK":
        return None, "", file_name or ""
    if len(raw) < 120:
        return None, "", file_name or ""
    # Fast path: real JSON data files without base64 wrappers skip regex scan in microseconds
    if not any(k in raw for k in (b"base64", b"inline_data", b"inlineData", b"fileData", b"file_data", b"extracted_content", b"extractedContent", b"data:", b'"source"')):
        return None, "", file_name or ""

    try:
        text = raw.decode("utf-8", errors="ignore")
    except Exception:
        return None, "", file_name or ""

    name = _sanitize_upload_filename(file_name) or (file_name or "").strip()
    for m in re.finditer(
        r'"(?:file_name|fileName|filename|original_name|originalName|display_name|displayName)"\s*:\s*"([^"]{1,240})"',
        text,
        re.I,
    ):
        got = _sanitize_upload_filename(m.group(1))
        if got and _is_real_user_upload_name(got):
            name = got
            break
    # Bare "name" only when it looks like a real filename (has extension).
    if _is_fake_upload_name(name) or not _is_real_user_upload_name(name):
        for m in re.finditer(
            r'"(?:name|title)"\s*:\s*"([^"]+\.[A-Za-z0-9]{1,8})"',
            text,
            re.I,
        ):
            got = _sanitize_upload_filename(m.group(1))
            if got and _is_real_user_upload_name(got):
                name = got
                break

    inlines = extract_all_inline_attachment_bytes(text)
    if inlines:
        data, mime, inline_name = inlines[0]
        if data and len(data) >= 1:
            out_name = name
            if _is_fake_upload_name(out_name) and inline_name and not _is_fake_upload_name(inline_name):
                out_name = inline_name
            ctype = mime or _sniff_upload_content_type(data, out_name)
            return data, ctype, out_name

    m_data_url = re.search(
        r'data:([a-zA-Z0-9.+/-]+);base64,([A-Za-z0-9+/=\s]{80,})',
        text,
        re.I,
    )
    if m_data_url:
        import base64
        mime = (m_data_url.group(1) or "").strip()
        blob = (m_data_url.group(2) or "").replace("\n", "").replace("\r", "").replace(" ", "")
        try:
            data = base64.b64decode(blob, validate=False)
        except Exception:
            data = b""
        if len(data) >= 32:
            ctype = mime or _sniff_upload_content_type(data, name)
            return data, ctype, name

    return None, "", name


def _multipart_boundary(raw: bytes, content_type: str = "") -> bytes:
    """The real part separator of a multipart body (from Content-Type, else the first line)."""
    m = re.search(r'boundary="?([^";\s]+)"?', content_type or "", re.I)
    if m:
        return m.group(1).strip().encode("latin-1", errors="ignore")
    head = (raw or b"").lstrip()[:512]
    if head[:2] != b"--":
        return b""
    line_end = head.find(b"\n")
    if line_end < 0:
        return b""
    first = head[2:line_end].rstrip(b"\r").strip()
    # A boundary is one token (RFC 2046: max 70 chars, no spaces).
    if not first or len(first) > 200 or b" " in first or b":" in first:
        return b""
    return first


def _multipart_part_end(body: bytes, boundary: bytes) -> int:
    """Index where this part's data ends: the next '\\r\\n--boundary' (never a '--' in the file)."""
    if boundary:
        for delim in (b"\r\n--" + boundary, b"\n--" + boundary):
            i = body.find(delim)
            if i >= 0:
                return i
        return len(body)
    # No known boundary: legacy heuristic.
    boundary_idx = body.find(b"\n--")
    if boundary_idx >= 0:
        return boundary_idx - 1 if boundary_idx > 0 and body[boundary_idx - 1] == 13 else boundary_idx
    return len(body)


def _multipart_part_is_file(hdr: str, body: bytes) -> bool:
    """True when a multipart part is a file, including nameless binary parts."""
    if re.search(r"filename\*?=", hdr or "", re.I):
        return True
    if re.search(r'name="(?:file|files|attachment|attachments|upload|blob|document|documents)s?"', hdr or "", re.I):
        return True
    cm = re.search(r"content-type:\s*([^\r\n;]+)", hdr or "", re.I)
    part_ct = (cm.group(1).strip().lower() if cm else "")
    if part_ct and not part_ct.startswith("text/") and "json" not in part_ct and "urlencoded" not in part_ct and "form-data" not in part_ct:
        return True
    if body and (_has_known_file_magic(body) or _looks_binary_blob(body)):
        return True
    return False


_DATA_URI_RE = re.compile(rb"\s*data:([\w.+-]+/[\w.+-]+)?(?:;[^,;]{1,80})*;base64,", re.I)


def _base64_form_field_file(hdr: str, body: bytes) -> tuple[bytes, str] | None:
    """(bytes, type) when a plain form field carries a file as base64 text (Copilot images).

    Read as text, the random letters and digits of the encoding match rules such as a PIN.
    """
    m = _DATA_URI_RE.match(body[:400])
    field = re.search(r'\bname="([^"]*)"', hdr or "", re.I)
    if not m and not (len(body) >= 200 and field and re.search(r"base64|file|image|photo|attachment", field.group(1), re.I)):
        return None
    text = b"".join(body[m.end() if m else 0:].split())
    try:
        data = base64.b64decode(text + b"=" * (-len(text) % 4), validate=True)
    except Exception:
        return None
    if not data or not (m or _has_known_file_magic(data)):
        return None
    return data, (m.group(1) or b"").decode("ascii", "ignore").lower() if m else ""


def iter_multipart_file_parts(raw: bytes, content_type: str = "", keep_empty: bool = False) -> list[tuple[str, bytes, str]]:
    """(name, bytes, part content-type) for every file part when one request carries 2+ parts.

    Every file part is returned, even when its filename is a placeholder: the name can be
    bound later (file_id / Send body), but dropping the part loses the file entirely.
    0-byte files count as parts but are returned only with keep_empty.
    """
    if not raw or len(raw) < 64:
        return []
    sample = raw[:4096].lower()
    is_multipart = (
        "multipart" in (content_type or "").lower()
        or (raw.lstrip()[:2] == b"--" and b"content-disposition:" in sample)
        or b"webkitformboundary" in sample
    )
    if not is_multipart:
        return []
    boundary = _multipart_boundary(raw, content_type)
    if not boundary:
        return [(n, b, "") for n, b in _iter_multipart_named_files_legacy(raw)]
    out: list[tuple[str, bytes, str]] = []
    n_parts = 0
    decoded: list[int] = []  # places in out of files that came as base64 text
    stated_name = ""
    delim = b"--" + boundary
    for seg in raw.split(delim)[1:]:
        if seg[:2] == b"--":  # closing delimiter
            break
        if seg[:2] == b"\r\n":
            seg = seg[2:]
        elif seg[:1] == b"\n":
            seg = seg[1:]
        hdr_end, sep_len = seg.find(b"\r\n\r\n"), 4
        if hdr_end < 0:
            hdr_end, sep_len = seg.find(b"\n\n"), 2
        if hdr_end < 0:
            continue
        hdr = seg[:hdr_end].decode("utf-8", errors="ignore")
        hm = re.search(r'filename\*=(?:UTF-8\'\')?["\']?([^"\';\r\n]+)["\']?', hdr, re.I) or re.search(
            r'filename="([^"\r\n]+)"', hdr, re.I  # quoted: "Bob's notes; v2.txt" is one name
        ) or re.search(
            r'filename=["\']?([^"\';\r\n]+)["\']?', hdr, re.I
        )
        name = ""
        if hm:
            trust_attached_name(hm.group(1))
            try:
                from urllib.parse import unquote as _unq
                name = _sanitize_upload_filename(_unq(hm.group(1)))
            except Exception:
                name = _sanitize_upload_filename(hm.group(1))
        if name and not _is_real_user_upload_name(name):
            name = ""
        cm = re.search(r"content-type:\s*([^\r\n;]+)", hdr, re.I)
        part_ct = cm.group(1).strip().lower() if cm else ""
        body = seg[hdr_end + sep_len:]
        if body.endswith(b"\r\n"):
            body = body[:-2]
        elif body.endswith(b"\n"):
            body = body[:-1]
        if not hm:
            as_file = _base64_form_field_file(hdr, body)
            if as_file:
                n_parts += 1
                decoded.append(len(out))
                out.append(("", as_file[0], as_file[1]))
                continue
            if len(body) < 300 and re.search(r'\bname="(?:original)?[ _-]?(?:file)?[ _-]?name"', hdr, re.I):
                label = _sanitize_upload_filename(body.decode("utf-8", errors="ignore").strip())
                if os.path.splitext(label)[1] and _is_real_user_upload_name(label):
                    stated_name = label
        if not _multipart_part_is_file(hdr, body):
            continue
        n_parts += 1
        if body or (keep_empty and name):
            out.append((name, body, part_ct))
    if decoded:
        if len(decoded) == 1 and stated_name:
            out[decoded[0]] = (stated_name, *out[decoded[0]][1:])
        return [p for i, p in enumerate(out) if p[0] or i in decoded]
    # A nameless JSON part next to the file is the request's own parameters (path, size …). Kept
    # as a "file" it took the real file's name and came back with every later Send.
    files = [p for p in out if p[0] or not is_json_api_metadata_body(p[1])]
    if files and len(files) < len(out):
        return files  # even a single one: the whole body would be read as its first part
    return out if n_parts >= 2 else []


def iter_multipart_named_files(raw: bytes) -> list[tuple[str, bytes]]:
    """Each file part when one request carries two or more files (Claude batch upload)."""
    return [(n, b) for n, b, _ct in iter_multipart_file_parts(raw)]


def _iter_multipart_named_files_legacy(raw: bytes) -> list[tuple[str, bytes]]:
    """Fallback splitter for bodies without a detectable boundary line."""
    out: list[tuple[str, bytes]] = []
    low = raw.lower()
    start = 0
    while True:
        idx = low.find(b"filename=", start)
        if idx < 0:
            break
        rest = raw[idx:]
        hdr_end = rest.find(b"\r\n\r\n")
        sep_len = 4
        if hdr_end < 0:
            hdr_end = rest.find(b"\n\n")
            sep_len = 2
        if hdr_end < 0:
            break
        hdr = rest[:hdr_end].decode("utf-8", errors="ignore")
        hm = re.search(r'filename\*?=(?:UTF-8\'\')?["\']?([^"\';\r\n]+)["\']?', hdr, re.I)
        name = _sanitize_upload_filename(hm.group(1)) if hm else ""
        body = rest[hdr_end + sep_len :]
        boundary_idx = body.find(b"\n--")
        if boundary_idx >= 0:
            end = boundary_idx - 1 if boundary_idx > 0 and body[boundary_idx - 1] == 13 else boundary_idx
        else:
            end = len(body)
        part = body[:end]
        if part:
            out.append((name if name and _is_real_user_upload_name(name) else "", part))
        start = idx + len(b"filename=")
    return out if len(out) >= 2 else []


def multipart_text_fields(raw: bytes, content_type: str = "") -> dict[str, str]:
    """Non-file form fields (name -> text) of a multipart body; file parts are skipped."""
    m = re.search(r'boundary="?([^";]+)"?', content_type or "", re.I)
    if not raw or not m:
        return {}
    out: dict[str, str] = {}
    for part in raw.split(b"--" + m.group(1).strip().encode("latin-1", errors="ignore")):
        sep = part.find(b"\r\n\r\n")
        sep_len = 4
        if sep < 0:
            sep, sep_len = part.find(b"\n\n"), 2
        if sep < 0:
            continue
        hdr = part[:sep].decode("utf-8", errors="ignore")
        if re.search(r"filename\*?=", hdr, re.I):
            continue
        nm = re.search(r'content-disposition:[^\r\n]*?\bname="([^"]*)"', hdr, re.I)
        if not nm:
            continue
        body = part[sep + sep_len:]
        if body.endswith(b"\r\n"):
            body = body[:-2]
        elif body.endswith(b"\n"):
            body = body[:-1]
        if len(body) > 64 * 1024 or b"\x00" in body[:1024]:
            continue
        out[nm.group(1)] = body.decode("utf-8", errors="ignore")
    return out


# Formats whose real bytes never start with "{" or "[": such a body is API metadata, not the file.
_BINARY_ONLY_EXTS = frozenset((
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif", ".ico",
    ".docx", ".xlsx", ".pptx", ".docm", ".xlsm", ".pptm", ".doc", ".xls", ".ppt", ".odt", ".ods", ".odp",
    ".pages", ".numbers", ".key", ".zip", ".rar", ".7z", ".gz", ".tgz", ".bz2", ".xz", ".tar", ".epub",
    ".exe", ".dll", ".msi", ".dmg", ".pkg", ".apk", ".jar", ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus",
    ".flac", ".mp4", ".mov", ".avi", ".mkv", ".webm", ".sqlite", ".db",
))


def _name_can_hold_text(name: str) -> bool:
    ext = os.path.splitext((name or "").strip().lower())[1]
    return bool(ext) and ext not in _BINARY_ONLY_EXTS and not _is_fake_upload_name(name)


def _is_text_file_not_json(raw: bytes, name: str) -> bool:
    """A .log ("[INFO] ..."), .ini ("[section]"), .rtf ("{\\rtf1") is a file, not API metadata.

    API bodies are valid JSON, as a whole or line by line, so anything that does not parse is
    the user's document.
    """
    if not raw or not _name_can_hold_text(name):
        return False
    text = raw.decode("utf-8", errors="replace").strip()
    for candidate in (text.split("\n", 1)[0], text):
        try:
            json.loads(candidate)
            return False
        except (ValueError, RecursionError):
            continue
    return True


def extract_upload_file_payload(raw: bytes, content_type: str = "", file_name: str = "") -> tuple[bytes | None, str, str]:
    """Best-effort file bytes from upload body. Returns (bytes, content_type, name)."""
    if not raw:
        return None, "", file_name or ""
    name = _sanitize_upload_filename(file_name) or (file_name or "").strip()
    # Prefer multipart / header filename ONLY when caller had no name or a placeholder.
    if _is_fake_upload_name(name) or not _is_real_user_upload_name(name):
        mp_name = _filename_from_multipart_or_headers(raw, None, "")
        if mp_name and _is_real_user_upload_name(mp_name):
            name = mp_name

    pdf = extract_pdf_bytes(raw)
    if pdf:
        # Do NOT invent document.pdf here — that became the Prompt Log label for
        # Gemini/ChatGPT when the real name arrives later on Send. Keep placeholder.
        if (name or "").lower().endswith(".pdf"):
            pass
        elif _is_fake_upload_name(name) or not name:
            name = ""
        elif not _has_any_file_extension(name) and _is_real_user_upload_name(name):
            name = f"{name}.pdf"
        return pdf, "application/pdf", name

    # JSON base64 file wrappers (Claude/Gemini/DeepSeek).
    # Extract embedded payload when present; plain .json document bytes are the file itself.
    stripped = raw.lstrip()
    if stripped[:1] in (b"{", b"[") and raw[:2] != b"PK":
        j_bytes, j_ct, j_name = _extract_bytes_from_json_upload(raw, name)
        if j_bytes:
            return j_bytes, j_ct or content_type or "application/octet-stream", j_name or name
        # Named / typed JSON document upload (not chat/API metadata stubs).
        fn_l = (name or "").lower()
        ct_l = (content_type or "").lower()
        is_json_doc = (
            fn_l.endswith((".json", ".jsonl", ".geojson", ".ndjson", ".har", ".ipynb"))
            or ("json" in ct_l and "json-rpc" not in ct_l)
        )
        if is_json_doc and len(raw) >= 32:
            return raw, (ct_l if "json" in ct_l else "application/json"), name
        if _is_text_file_not_json(raw, name):
            return raw, _sniff_upload_content_type(raw, name, content_type), name
        return None, "", name

    # Multipart: extract part after filename=
    low_prefix = raw[: min(len(raw), 64 * 1024)].lower()
    is_multipart = (
        "multipart" in (content_type or "").lower()
        or (raw.lstrip()[:2] == b"--" and b"content-disposition:" in low_prefix[:4096])
        or b"webkitformboundary" in low_prefix[:1024]
    )
    if is_multipart and (b"filename=" in low_prefix or b"webkitformboundary" in low_prefix or "multipart" in (content_type or "").lower()):
        idx = low_prefix.find(b"filename=")
        if idx < 0:
            # File part without filename=: the part that declares its own Content-Type.
            m_part = re.search(rb"content-disposition:[^\r\n]*\r?\ncontent-type:", low_prefix)
            if m_part:
                idx = m_part.start()
        part_ct = ""
        if idx >= 0:
            rest = raw[idx:]
            # Capture filename= value from this part header
            try:
                hdr_end = rest.find(b"\r\n\r\n")
                hdr = rest[: hdr_end if hdr_end >= 0 else 800].decode("utf-8", errors="ignore")
                hm = re.search(r'filename\*?=(?:UTF-8\'\')?["\']?([^"\';\r\n]+)["\']?', hdr, re.I)
                if hm:
                    got = _sanitize_upload_filename(hm.group(1))
                    if got and _is_real_user_upload_name(got):
                        if _is_fake_upload_name(name) or not _is_real_user_upload_name(name):
                            name = got
                cm = re.search(r"content-type:\s*([^\r\n;]+)", hdr, re.I)
                if cm:
                    part_ct = cm.group(1).strip().lower()
            except Exception:
                pass
            sep = b"\r\n\r\n"
            si = rest.find(sep)
            if si < 0:
                sep = b"\n\n"
                si = rest.find(sep)
            if si >= 0:
                body = rest[si + len(sep) :]
                # End at the real boundary — a "\n--" inside CSV/Markdown/code is file data.
                end = _multipart_part_end(body, _multipart_boundary(raw, content_type))
                part = body[:end]
                if part:
                    pdf2 = extract_pdf_bytes(part)
                    if pdf2:
                        if not name.lower().endswith(".pdf"):
                            if _is_fake_upload_name(name):
                                # Keep placeholder — Send/registry can still bind the real name.
                                name = name or ""
                            else:
                                name = f"{name}.pdf"
                        return pdf2, "application/pdf", name
                    ctype = _sniff_upload_content_type(part, name, part_ct or content_type)
                    # Do not invent document.pdf here — that becomes a fake "prompt" in logs.
                    return part, ctype, name

    # Direct binary body (resumable / octet-stream / plain files)
    if len(raw) >= 32 or (len(raw) >= 1 and (_has_any_file_extension(name) or (content_type or "").lower().startswith("text/"))):
        ctype = _sniff_upload_content_type(raw, name, content_type)
        # Skip tiny JSON metadata
        stripped = raw.lstrip()
        if stripped[:1] in (b"{", b"[") and len(raw) < 50_000 and ctype == "application/octet-stream":
            return None, "", name
        data = raw
        # Keep placeholder — inventing document.pdf creates fake Prompt Log rows
        # that never get replaced by the real name from create-file / Send.
        if _is_fake_upload_name(name):
            name = ""
        return data, ctype, name
    return None, "", name


def _purge_upload_file_cache(now: float | None = None) -> None:
    now = now if now is not None else time.time()
    dead = [k for k, v in _UPLOAD_FILE_CACHE.items() if now - float(v.get("ts") or 0) > _UPLOAD_FILE_CACHE_TTL]
    for k in dead:
        _UPLOAD_FILE_CACHE.pop(k, None)
    # Queue rows are the source of truth for files waiting for Send. Evict lookup
    # keys (latest first, then oldest name/id keys) so a large alias×file product
    # cannot drop queued uploads just because the dict hit _UPLOAD_FILE_CACHE_MAX.
    if len(_UPLOAD_FILE_CACHE) > _UPLOAD_FILE_CACHE_MAX:
        latest_keys = [k for k in _UPLOAD_FILE_CACHE if k.endswith("|latest")]
        for k in latest_keys:
            if len(_UPLOAD_FILE_CACHE) <= _UPLOAD_FILE_CACHE_MAX:
                break
            _UPLOAD_FILE_CACHE.pop(k, None)
        while len(_UPLOAD_FILE_CACHE) > _UPLOAD_FILE_CACHE_MAX:
            oldest = min(_UPLOAD_FILE_CACHE.items(), key=lambda kv: float(kv[1].get("ts") or 0))
            _UPLOAD_FILE_CACHE.pop(oldest[0], None)
    _purge_upload_queues(now)


def _current_monitor_surface(domain: str = "") -> str:
    """'app' or 'browser' — keeps desktop Copilot file state off browser Copilot sites."""
    d = (domain or "").strip().lower()
    if d.startswith("www."):
        d = d[4:]
    try:
        from extract_office_backend import classify_client_monitor

        m = str(classify_client_monitor(d) or "").strip().lower()
        if m == "app":
            return "app"
    except Exception:
        pass
    # Copilot desktop OneDrive/SharePoint PUTs often look like a browser UA on WebKit.
    # If Copilot sticky is active for this host family, force App so Send finds the bytes.
    try:
        from guard_platform import is_desktop_monitor_active

        _ms_cdn = (
            d.endswith("microsoftpersonalcontent.com")
            or d.endswith("-my.sharepoint.com")
            or d == "sharepoint.com"
            or d.endswith(".sharepoint.com")
        )
        if _ms_cdn and is_desktop_monitor_active(d):
            return "app"
    except Exception:
        pass
    return "browser"


def _upload_surface_prefix(alias: str, surface: str | None = None) -> str:
    """Cache/queue key host prefix scoped by monitor surface (never shared across app/browser)."""
    a = (alias or "").strip().lower()
    s = (surface or _current_monitor_surface(a)).strip().lower()
    if s not in ("app", "browser"):
        s = "browser"
    return f"{a}|{s}"


def _upload_cache_key(alias: str, kind: str, *parts: str, surface: str | None = None) -> str:
    """Build a surface-scoped upload cache key (latest / name / id)."""
    pref = _upload_surface_prefix(alias, surface)
    k = (kind or "").strip().lower()
    if k == "latest":
        return f"{pref}|latest"
    if not parts:
        return f"{pref}|{k}"
    return f"{pref}|{k}|" + "|".join(str(p) for p in parts)


def _upload_queue_key(alias: str, surface: str | None = None) -> str:
    return f"{_upload_surface_prefix(alias, surface)}::__queue__"


def _entry_matches_surface(entry: dict | None, surface: str) -> bool:
    if not entry:
        return False
    m = str((entry or {}).get("monitor") or "").strip().lower()
    if not m:
        # Legacy rows (pre-surface keys): treat as browser-only so desktop never inherits them.
        return surface == "browser"
    return m == surface


def _purge_upload_queues(now: float | None = None) -> None:
    now = now if now is not None else time.time()
    for qkey in list(_UPLOAD_FILE_QUEUES.keys()):
        q = _UPLOAD_FILE_QUEUES.get(qkey) or []
        alive = [e for e in q if now - float(e.get("ts") or 0) <= _UPLOAD_FILE_CACHE_TTL]
        if alive:
            _UPLOAD_FILE_QUEUES[qkey] = alive[-_UPLOAD_FILE_QUEUE_MAX:]
        else:
            _UPLOAD_FILE_QUEUES.pop(qkey, None)


def _remove_cache_keys_for_entry(entry: dict, aliases: list[str]) -> None:
    fname = (entry.get("file_name") or "attachment").lower()
    fid = entry.get("file_id") or ""
    uid = entry.get("cache_uid")
    surface = str(entry.get("monitor") or "").strip().lower() or _current_monitor_surface()
    for alias in aliases:
        _UPLOAD_FILE_CACHE.pop(_upload_cache_key(alias, "latest", surface=surface), None)
        _UPLOAD_FILE_CACHE.pop(_upload_cache_key(alias, "name", fname, surface=surface), None)
        extra_ids = [str(x).strip() for x in (entry.get("file_ids") or []) if str(x).strip()]
        for one_id in ([fid] if fid else []) + extra_ids:
            _UPLOAD_FILE_CACHE.pop(_upload_cache_key(alias, "id", one_id, surface=surface), None)
            alt = one_id[5:] if one_id.startswith("file-") else f"file-{one_id}"
            _UPLOAD_FILE_CACHE.pop(_upload_cache_key(alias, "id", alt, surface=surface), None)
        if uid:
            qkey = _upload_queue_key(alias, surface)
            if qkey in _UPLOAD_FILE_QUEUES:
                _UPLOAD_FILE_QUEUES[qkey] = [
                    e for e in _UPLOAD_FILE_QUEUES[qkey] if e.get("cache_uid") != uid
                ]


def upload_domain_aliases(domain: str) -> list[str]:
    """All admin-added Target Websites in the same family as `domain`.

    Built from /api/browser-ai/targets (platform_name + parent_id + subdomain).
    Upload may hit host A; chat Send hits host B — cache is shared across the family.
    Companion MitM hosts (substrate ↔ copilot.microsoft.com) share via same platform_name.
    """
    get_target_domains()
    d = _normalize_domain(domain or "")
    if not d:
        return []

    fam_set: set[str] = set()
    fam = _cached_families.get(d)
    if fam:
        fam_set.update(fam)

    # Longest-suffix match by walking labels: O(labels), not O(#targets).
    labels = d.split(".")
    for i in range(1, len(labels)):
        sfam = _cached_families.get(".".join(labels[i:]))
        if sfam:
            fam_set.update(sfam)

    # Companion hosts (Copilot substrate/sydney, Gemini APIs, …) share platform_name on
    # the MitM map but are not always in _cached_families (admin Target list only).
    try:
        plat = (_cached_domains.get(d) or "").strip().lower()
        if not plat:
            for h, p in list(_cached_domains.items()):
                hn = _normalize_domain(h)
                if hn and (d == hn or d.endswith("." + hn) or hn.endswith("." + d)):
                    plat = (p or "").strip().lower()
                    if plat:
                        fam_set.add(hn)
                        break
        if plat:
            for h, p in list(_cached_domains.items()):
                if (p or "").strip().lower() == plat:
                    hn = _normalize_domain(h)
                    if hn:
                        fam_set.add(hn)
    except Exception:
        pass

    # Target APPS (Apps Monitor ON, Browser Monitor OFF): the chat host (chatgpt.com) and its
    # CDN/API siblings (files.oaiusercontent.com, …) share one platform in the apps map but are
    # NOT Target Websites, so the families above never joined them. The bytes were cached under
    # the CDN host and the Send looked under the chat host -> "cache miss" -> bogus
    # "Security checking failed … content not captured" block on every desktop-app file Send.
    try:
        with _cache_lock:
            _aplats = dict(_cached_apps_platform)
        _ap = ""
        for _h, _p in _aplats.items():
            _hn = _normalize_domain(_h)
            if _hn and (d == _hn or d.endswith("." + _hn) or _hn.endswith("." + d)):
                _ap = (_p or "").strip().lower()
                if _ap:
                    break
        if _ap:
            for _h, _p in _aplats.items():
                if (_p or "").strip().lower() == _ap:
                    _hn = _normalize_domain(_h)
                    if _hn:
                        fam_set.add(_hn)
    except Exception:
        pass

    # Families come only from Target Websites cache (_cached_families) — no built-in sibling hardcode.
    fam_set.add(d)
    return sorted(fam_set)


def _is_file_metadata_handshake(raw_bytes: bytes = b"", raw_text: str = "", path: str = "") -> bool:
    """ChatGPT / Gemini / Copilot create-file JSON — real name, no document bytes."""
    raw = raw_bytes or b""
    text = raw_text or ""
    if not text and raw:
        try:
            text = raw.decode("utf-8", errors="ignore")
        except Exception:
            text = ""
    stripped = raw.lstrip() if raw else (text.encode("utf-8", errors="ignore") if text else b"")
    if stripped[:1] not in (b"{", b"["):
        return False
    if len(raw) >= 64 * 1024:
        return False
    if raw[:5] == b"%PDF-" or raw[:2] == b"PK":
        return False
    low = (text or "").lower()
    if not low:
        return False
    # Never treat a chat Send as create-file (Send also embeds file_name + file_size).
    path_l = (path or "").lower()
    if any(x in path_l for x in ("/completion", "/chat_conversations", "/conversation/", "/conversations/")):
        return False
    if any(
        k in low
        for k in (
            '"conversation_id"', '"parent_message_id"', '"messages"',
            '"contents"', '"action":"next"', '"author"',
            '"prompt"', '"extracted_content"', '"extractedcontent"',
        )
    ):
        return False
    if "base64" in low and len(raw) > 4000:
        return False
    has_name = bool(re.search(
        r'"(?:file_name|filename|fileName|original_name|originalName|original_filename|'
        r'originalFilename|display_name|displayName|documentName|document_name)"\s*:\s*"[^"]+"',
        low,
    ))
    has_meta = any(
        k in low
        for k in (
            "file_size", "filesize", "use_case", "upload_url", "reset_rate_limits",
            "timezone_offset", "num_bytes", '"purpose"',
            "mimetype", "mime_type", "sessionname", "uploadtype", "upload_type",
            "byte_size", "bytesize", "content_length",
        )
    )
    path_l = (path or "").lower()
    return bool(
        has_name
        and (
            has_meta
            or "/files" in path_l
            or "/upload" in path_l
            or "/fife" in path_l
            or "/file" in path_l
        )
    )


def remember_file_create_handshake(raw_text: str, domain: str, raw_bytes: bytes = b"", path: str = "") -> bool:
    """Learn real filename from create-file JSON. Never cache/log this step."""
    if not _is_file_metadata_handshake(raw_bytes or b"", raw_text or "", path):
        return False
    if domain:
        _learn_name_sizes_from_json(raw_text or "", attached=True)
        ingest_upload_filenames_from_body(raw_text or "", domain)
        for n in extract_all_attachment_filenames_from_send(raw_text or ""):
            remember_pending_upload_name_for_domain(domain, n)
            forget_file_send_block_name(domain, n)
            print(f"[Gateway Proxy] FILE NAME from create-file | {domain} | {n} (await Send)")
    return True


def _is_finished_user_file_send(
    path: str,
    raw_text: str,
    raw_bytes: bytes = b"",
    host: str = "",
    domain: str = "",
) -> bool:
    """True only for a finished chat Send that may carry a file — not attach/create-file."""
    path_l = (path or "").lower().split("?", 1)[0]
    body = raw_text or ""
    if _path_has_ignore_pattern(path_l) or is_noise(path_l, body):
        return False
    if _path_looks_like_upload(path_l):
        return False
    if _is_typing_or_draft_path(path_l, body):
        return False
    if _is_gateway_inject_frame(body):
        return False
    if _is_file_metadata_handshake(raw_bytes or b"", body, path):
        return False
    if _copilot_frame_is_user_send(body):
        return True
    if _is_persistent_chat_websocket(path) and ("\x1e" in body or '"target":' in body.lower() or '"invocationid"' in body.lower()):
        return False
    if is_batchexecute_chat_submit(path, body):
        return True
    if is_event_send_chat_submit(path, body):
        return True
    if _is_confident_chat_send(path, body, raw_bytes or b""):
        return True
    data = None
    stripped = body.lstrip()
    if stripped[:1] in "{[":
        try:
            data = json.loads(body)
        except Exception:
            data = None
    if isinstance(data, dict) and _body_has_user_send_payload(data):
        return True
    if isinstance(data, list) and any(
        isinstance(item, dict) and _body_has_user_send_payload(item) for item in data
    ):
        return True
    # File-only Send (no caption): user role + file pointer on a conversation path.
    has_pending = bool(domain and _domain_has_pending_upload_cache(domain))
    if chat_carries_attachment(body) or messages_parts_carries_file(body) or has_pending:
        low = body.lower()
        userish = bool(re.search(
            r'"author"\s*:\s*\{[^}]{0,240}"role"\s*:\s*"user"'
            r'|"role"\s*:\s*"user"'
            r'|"author"\s*:\s*"user"'
            r'|"messageinput"'
            r'|"chatid"'
            r'|"chat_id"'
            r'|"conversation_id"'
            r'|"conversationid"'
            r'|"session_id"'
            r'|"sessionid"'
            r'|"inputs"'
            r'|"model"'
            r'|"parent_message_uuid"'
            r'|"parentmessageuuid"'
            r'|"rendering_mode"'
            r'|"prompt"\s*:\s*"',
            low,
        ))
        if (userish or has_pending) and (
            _is_messages_conversation_path(path_l)
            or _path_has_chat_marker(path_l)
            or is_chat_path(path, host, body)
        ):
            return True
    return False


def wait_bind_real_upload_names(
    cached_list: list[dict],
    raw_text: str,
    domain: str,
    *,
    retries: int = 8,
    delay: float = 0.20,
) -> list[dict]:
    """On Send, wait briefly for create-file {id, filename} then stamp nameless caches."""
    if not cached_list:
        return cached_list
    try:
        # Learn file_id -> name only. Claude/Gemini Sends carry the whole chat history;
        # queueing its old attachment names labeled new uploads with old names.
        ingest_upload_filenames_from_body(raw_text or "", domain or "", queue_pending=False)
    except Exception:
        pass

    def _named(entry: dict) -> bool:
        cur = (entry.get("file_name") or "").strip()
        return _is_real_user_upload_name(cur) and not _needs_real_upload_filename(cur)

    def _stamp(entry: dict, got: str) -> None:
        raw = entry.get("raw_bytes") or b""
        if not isinstance(raw, (bytes, bytearray)):
            raw = b""
        new_name = _ensure_name_has_extension(got, bytes(raw), entry.get("content_type") or "")
        old = (entry.get("file_name") or "").strip()
        entry["file_name"] = new_name
        fid = (entry.get("file_id") or "").strip()
        if fid:
            remember_upload_filename(fid, new_name)
        if raw:
            remember_upload_name_by_bytes(bytes(raw), new_name)
        print(f"[Gateway Proxy] FILE NAME bound on Send | {domain} | {old} -> {new_name}")

    def _try_bind() -> None:
        try:
            _bind_real_filenames_to_cached_uploads(cached_list, raw_text or "")
        except Exception:
            pass
        send_names = [
            n for n in extract_all_attachment_filenames_from_send(raw_text or "")
            if _is_real_user_upload_name(n)
        ]
        pending = []
        try:
            pending = list_pending_upload_names_for_domain(domain)
        except Exception:
            pending = []
        unused = [n for n in (send_names + pending) if _is_real_user_upload_name(n)]
        used = {(e.get("file_name") or "").strip().lower() for e in cached_list if _named(e)}
        leftover = [n for n in unused if n.lower() not in used]
        for entry in cached_list:
            if _named(entry):
                continue
            fid = (entry.get("file_id") or "").strip()
            got = lookup_upload_filename(fid) if fid else ""
            if not got:
                raw = entry.get("raw_bytes") or b""
                if isinstance(raw, (bytes, bytearray)) and raw:
                    got = lookup_upload_name_by_bytes(bytes(raw))
            _eraw = entry.get("raw_bytes") or b""
            _eraw = bytes(_eraw) if isinstance(_eraw, (bytes, bytearray)) else b""
            _ect = entry.get("content_type") or ""
            if not got:
                pick = next((n for n in leftover if _pending_name_fits(n, _eraw, _ect)), "")
                if pick:
                    leftover.remove(pick)
                    got = pick
            if not got:
                peek = peek_pending_upload_name_for_domain(domain)
                if peek and _pending_name_fits(peek, _eraw, _ect):
                    got = peek
            if got and _is_real_user_upload_name(got):
                _stamp(entry, got)

    _try_bind()
    if all(_named(e) for e in cached_list):
        return cached_list
    # One short retry only when a file is attached and still nameless.
    # Plain prompts never reach this loop (empty cache returns above).
    for _ in range(1):
        time.sleep(0.05)
        try:
            ingest_upload_filenames_from_body(raw_text or "", domain or "", queue_pending=False)
        except Exception:
            pass
        _try_bind()
        if all(_named(e) for e in cached_list):
            break
    return cached_list


def _queue_rows_same_upload(a: bytes, b: bytes) -> bool:
    """True when two same-named queue rows are one upload (placeholder or chunk), not two files."""
    if not a or not b or a == b:
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) < 32:
        # "hi" and "hi there" are two small files; only a name-only field is a placeholder.
        return short.lstrip()[:10].lower() == b"file name:"
    return long_.startswith(short) or long_.endswith(short)


# ── Upload-time verdicts shared with the Guard EXE ──────────────────────────────
# Desktop apps (ChatGPT desktop) often hide which file was attached: no readable
# composer chips, nothing in Windows Recent. The proxy still sees every uploaded byte,
# so it judges each upload right away and writes the verdict here. The EXE reads it
# on the Send press and full-stops BEFORE the app shows the message as sent.
_UPLOAD_VERDICTS_LOCK = threading.Lock()
_UPLOAD_VERDICT_TTL = 60 * 60.0


def _upload_verdicts_path() -> str:
    import sys
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "Gateway", "Guard", "upload_verdicts.json")


def _rw_upload_verdicts(mutate) -> None:
    path = _upload_verdicts_path()
    with _UPLOAD_VERDICTS_LOCK:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                items = json.load(fh)
            if not isinstance(items, list):
                items = []
        except Exception:
            items = []
        now = time.time()
        items = [i for i in items if isinstance(i, dict) and now - float(i.get("ts") or 0) <= _UPLOAD_VERDICT_TTL]
        items = mutate(items) or []
        keep = max(60, int(_UPLOAD_FILE_QUEUE_MAX or 5000))
        if len(items) > keep:
            items = items[-keep:]
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(items, fh)
            os.replace(tmp, path)
        except Exception as exc:
            print(f"[Gateway Proxy] upload_verdicts write failed: {exc}")


def clear_upload_verdicts(domain: str) -> None:
    """A Send went through: those uploads left the composer — forget their verdicts."""
    aliases = {a for a in (upload_domain_aliases(domain) or []) if a} | {(domain or "").strip().lower()}
    _rw_upload_verdicts(lambda items: [i for i in items if str(i.get("domain") or "") not in aliases])


def _judge_upload_now(entry: dict) -> None:
    """Rule-check one fresh upload by its own bytes and publish the verdict for the EXE."""
    try:
        evt = entry.get("_extract_evt")
        if evt is not None:
            evt.wait()  # always set by the extract thread, however long the file takes
        raw = entry.get("raw_bytes") or b""
        raw = bytes(raw) if isinstance(raw, (bytes, bytearray)) else b""
        if len(raw) < 1:
            return
        try:
            _repair_names_by_size([entry])
        except Exception:
            pass
        domain = str(entry.get("domain") or "").strip().lower()
        name = str(entry.get("file_name") or "").strip()
        if not _is_real_user_upload_name(name):
            name = name or "attachment"
        _scanned, hit, rule_name, action, _ex, _imgs, evaluated, err = _scan_upload_for_rules(
            raw,
            str(entry.get("content_type") or ""),
            "",
            name,
            entry,
            platform=domain,
            domain=domain,
            skip_backend=True,
        )
        act = (action or "").upper()
        if hit and act == "BLOCK":
            verdict = "Blocked"
        elif hit and act == "REDACT":
            verdict = "Redacted"
        elif hit and act in ("WARN", "ALERT"):
            verdict = "Warned"
        elif not evaluated:
            verdict = "Unchecked"
        else:
            verdict = "Allowed"
        name = str(entry.get("file_name") or name).strip() or name
        uid = str(entry.get("cache_uid") or f"{entry.get('ts')}|{len(raw)}")
        sha = hashlib.sha256(raw).hexdigest()
        scanned_keep = (_scanned or "").strip()
        if scanned_keep and not scanned_keep.startswith("[UNSCANNED") and "[EXTRACT FAILED]" not in scanned_keep:
            remember_upload_extract(sha, scanned_keep)
        row = {
            "ts": time.time(),
            "domain": domain,
            "uid": uid,
            "sha256": sha,
            "size": len(raw),
            "name": name,
            "verdict": verdict,
            "rule": rule_name or "",
            "error": err or "",
        }

        def _put(items: list) -> list:
            items = [i for i in items if i.get("uid") != uid and i.get("sha256") != sha]
            items.append(row)
            keep = max(60, int(_UPLOAD_FILE_QUEUE_MAX or 5000))
            return items[-keep:]

        _rw_upload_verdicts(_put)
        print(f"[Gateway Proxy] UPLOAD VERDICT | {domain} | {name} | {len(raw)} bytes | {verdict}"
              + (f" ({rule_name})" if rule_name else ""))
        # Gemini/Copilot: Allowed Prompt Log must not wait for Send (Send often omits file bytes).
        # If upload-time row was HOLDed for incomplete extract, backfill once judge finishes.
        if verdict in ("Allowed", "Warned") and evaluated:
            try:
                from responses_addon import maybe_log_allowed_upload_after_judge as _log_allow

                _log_allow(
                    entry,
                    scanned=_scanned,
                    hit=bool(hit),
                    rule=rule_name or "",
                    action=act,
                    images=_imgs,
                    evaluated=bool(evaluated),
                    err=err or "",
                )
            except Exception as _log_ex:
                print(f"[Gateway Proxy WARNING] Allowed upload log backfill failed: {_log_ex}", flush=True)
    except Exception as exc:
        print(f"[Gateway Proxy WARNING] upload-time judge failed: {exc}")


_BG_EXTRACT_POOL = None
_BG_EXTRACT_POOL_LOCK = threading.Lock()


def _bg_extract_worker_count() -> int:
    try:
        from config_caches_rules import bulk_extract_workers as _bw
        return int(_bw(64, floor=4, ceiling=64) or 8)
    except Exception:
        return min(64, max(4, (os.cpu_count() or 4) * 2))


def _submit_bg_extract(job) -> None:
    """Queue one upload's extract on a shared pool sized for 1000-file attaches."""
    global _BG_EXTRACT_POOL
    try:
        with _BG_EXTRACT_POOL_LOCK:
            if _BG_EXTRACT_POOL is None:
                from concurrent.futures import ThreadPoolExecutor

                _BG_EXTRACT_POOL = ThreadPoolExecutor(
                    max_workers=_bg_extract_worker_count(), thread_name_prefix="upload-extract"
                )
            _BG_EXTRACT_POOL.submit(job)
    except RuntimeError:  # interpreter shutting down
        threading.Thread(target=job, daemon=True, name="upload-extract").start()


_BG_JUDGE_POOL = None
_BG_JUDGE_POOL_LOCK = threading.Lock()


def _submit_bg_judge(job) -> None:
    """Judge after extract on a small pool so 1000 verdicts cannot starve extract."""
    global _BG_JUDGE_POOL
    try:
        with _BG_JUDGE_POOL_LOCK:
            if _BG_JUDGE_POOL is None:
                from concurrent.futures import ThreadPoolExecutor

                _BG_JUDGE_POOL = ThreadPoolExecutor(
                    max_workers=min(8, max(2, (os.cpu_count() or 4))),
                    thread_name_prefix="upload-judge",
                )
            _BG_JUDGE_POOL.submit(job)
    except RuntimeError:
        threading.Thread(target=job, daemon=True, name="upload-judge").start()


def _upload_extract_dir() -> str:
    return os.path.join(os.path.dirname(_upload_verdicts_path()), "upload_extracts")


def remember_upload_extract(sha256_hex: str, text: str) -> None:
    """Sidecar extract so the extension agent can reuse MitM text for the same bytes."""
    digest = (sha256_hex or "").strip().lower()
    blob = (text or "").strip()
    if len(digest) != 64 or not blob:
        return
    try:
        folder = _upload_extract_dir()
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, digest + ".txt")
        if os.path.isfile(path):
            return
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8", errors="replace") as fh:
            fh.write(blob)
        os.replace(tmp, path)
    except Exception as exc:
        print(f"[Gateway Proxy] upload extract sidecar write failed: {exc}")


def lookup_upload_extract(sha256_hex: str) -> str:
    digest = (sha256_hex or "").strip().lower()
    if len(digest) != 64:
        return ""
    path = os.path.join(_upload_extract_dir(), digest + ".txt")
    try:
        if not os.path.isfile(path):
            return ""
        if time.time() - os.path.getmtime(path) > _UPLOAD_VERDICT_TTL:
            return ""
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return (fh.read() or "").strip()
    except Exception:
        return ""


def _collect_upload_file_ids(file_id: str = "", file_ids=None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in ([file_id] if file_id else []) + list(file_ids or []):
        val = str(raw or "").strip()
        if not val or val in seen:
            continue
        seen.add(val)
        out.append(val)
    return out


# One upload is cached under its CDN host and its chat site, and each copy used to run its own
# extract (two OCR passes per picture). Same bytes read as the same type = one extract, shared,
# also when the copies got different names.
_SHARED_EXTRACT_LOCK = threading.Lock()
_SHARED_EXTRACT_RUNNING: dict = {}  # key -> _ExtractRun
_SHARED_EXTRACT_DONE: dict = {}  # key -> (text, name it was read under), oldest first
_SHARED_EXTRACT_MAX_FILES = 1 << 31
_SHARED_EXTRACT_MAX_CHARS = 1 << 40


def _extract_failed_text(text: str) -> bool:
    t = (text or "").strip()
    return not t or any(m in t for m in ("[UNSCANNED", "[EXTRACT FAILED]"))


class _ExtractRun:
    """One running extract. Tells its waiters about the first Block match before it is done."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self._lock = threading.Lock()
        self._seen: list[str] = []
        self._listeners: list = []
        self._hit: tuple | None = None

    def listen(self, on_block) -> None:
        with self._lock:
            self._listeners.append(on_block)
            hit = self._hit
        if hit:
            on_block(*hit)

    def feed(self, text: str) -> None:
        if self._hit:
            return
        # Newlines stand in for the neighbouring pages, so "^" and "$" do not match at a cut.
        matched, rule, action = match_guard_rules_on_text(f"\n{text}\n")
        with self._lock:
            if self._hit:
                return
            self._seen.append(text.strip())
            if not matched or (action or "").upper() != "BLOCK":
                return
            self._hit = (rule, "\n".join(self._seen))
            listeners = list(self._listeners)
        for fn in listeners:
            fn(*self._hit)


def extract_upload_text_shared(raw: bytes, content_type: str, name: str, on_block=None) -> str:
    """extract_upload_text_for_rules, run once for identical uploads. Failures are not shared.

    on_block(rule, text so far) is called as soon as a Block rule matches; reading goes on.
    """
    from extract_office_backend import _classify_upload_kind

    kind = _classify_upload_kind(raw, content_type, name)
    key = (hashlib.sha256(raw).digest(), kind, os.path.splitext((name or "").lower())[1])
    # The name itself matches a rule: only the full check can tell name and content apart.
    if on_block is not None and name and match_guard_rules_on_text(name)[0]:
        on_block = None

    def _usable(done: tuple) -> bool:
        text, read_as = done  # text that quotes another copy's name is not this file's text
        return read_as == (name or "") or not read_as or read_as not in text

    while True:
        with _SHARED_EXTRACT_LOCK:
            if key in _SHARED_EXTRACT_DONE and _usable(_SHARED_EXTRACT_DONE[key]):
                return _SHARED_EXTRACT_DONE[key][0]
            running = _SHARED_EXTRACT_RUNNING.get(key)
            if running is None:
                mine = _SHARED_EXTRACT_RUNNING[key] = _ExtractRun()
                break
        if on_block is not None:
            running.listen(on_block)
        running.done.wait()
        with _SHARED_EXTRACT_LOCK:
            if key in _SHARED_EXTRACT_DONE and _usable(_SHARED_EXTRACT_DONE[key]):
                return _SHARED_EXTRACT_DONE[key][0]
    if on_block is not None:
        mine.listen(on_block)
    try:
        text = with_extract_progress(extract_upload_text_for_rules, mine.feed)(raw, content_type, "", name) or ""
        if not _extract_failed_text(text):
            with _SHARED_EXTRACT_LOCK:
                _SHARED_EXTRACT_DONE[key] = (text, name or "")
                total = sum(len(t) for t, _n in _SHARED_EXTRACT_DONE.values())
                while len(_SHARED_EXTRACT_DONE) > 1 and (
                    len(_SHARED_EXTRACT_DONE) > _SHARED_EXTRACT_MAX_FILES or total > _SHARED_EXTRACT_MAX_CHARS
                ):
                    total -= len(_SHARED_EXTRACT_DONE.pop(next(iter(_SHARED_EXTRACT_DONE)))[0])
        return text
    finally:
        with _SHARED_EXTRACT_LOCK:
            _SHARED_EXTRACT_RUNNING.pop(key, None)
        mine.done.set()


def _queue_entry_bg_extract(entry: dict) -> None:
    """Start (or restart) type-based extract for one cached upload."""
    stored = entry.get("raw_bytes") or b""
    if not stored:
        return
    _evt = threading.Event()
    entry["_extract_evt"] = _evt
    # Set at the first Block match or when the extract ends, whichever comes first.
    _wake = threading.Event()
    entry["_wake_evt"] = _wake
    entry["_early_rule"] = entry["_early_text"] = ""
    entry["extracted_text"] = entry.get("extracted_text") or ""
    entry["_extract_gen"] = int(entry.get("_extract_gen") or 0) + 1
    _gen = entry["_extract_gen"]

    def _on_block(rule: str, so_far: str, _e=entry, _gen=_gen) -> None:
        if int(_e.get("_extract_gen") or 0) == _gen and not _evt.is_set():
            _e["_early_text"] = so_far
            _e["_early_rule"] = rule
            _wake.set()

    def _bg_extract(_e=entry, _evt=_evt, _gen=_gen) -> None:
        try:
            text = extract_upload_text_shared(
                bytes(_e["raw_bytes"]), _e["content_type"], _e["file_name"] or "", on_block=_on_block
            )
            if int(_e.get("_extract_gen") or 0) != _gen:
                return
            _e["extracted_text"] = text
            scanned = str(text or "").strip()
            raw = _e.get("raw_bytes") or b""
            if scanned and raw and not scanned.startswith("[UNSCANNED") and "[EXTRACT FAILED]" not in scanned:
                remember_upload_extract(hashlib.sha256(bytes(raw)).hexdigest(), scanned)
        except Exception as _x:
            print(f"[Gateway Proxy] background extract failed (Send will retry): {_x}")
        finally:
            _evt.set()
            _wake.set()

    _submit_bg_extract(_bg_extract)


def cache_upload_file(
    domain: str,
    *,
    file_name: str,
    raw_bytes: bytes,
    content_type: str,
    upload_reason: str,
    rule_hit: bool = False,
    rule_name: str = "",
    rule_action: str = "",
    file_id: str = "",
    extracted_text: str = "",
    file_ids: list[str] | None = None,
    _split_ok: bool = True,
) -> None:
    """Remember file at upload-time; enforcement/log waits for chat Send."""
    # Never cache IDE/agent configs as ChatGPT Desktop "uploads".
    if _is_desktop_ide_config_noise(file_name or ""):
        return
    all_ids = _collect_upload_file_ids(file_id, file_ids)
    if all_ids and not file_id:
        file_id = all_ids[0]
    # One request may carry many sibling files (JSON inlines or multipart). Cache each.
    payloads: list[tuple[bytes, str, str]] = []
    parts: list[tuple[str, bytes, str]] = []
    if _split_ok and raw_bytes:
        try:
            stripped = raw_bytes.lstrip()
            if stripped[:1] in (b"{", b"["):
                payloads = [
                    (pbytes, pct, pname)
                    for pbytes, pct, pname in extract_all_inline_attachment_bytes(
                        raw_bytes.decode("utf-8", errors="ignore")
                    )
                    if pbytes
                ]
            parts = iter_multipart_file_parts(raw_bytes, content_type)
        except Exception as split_exc:
            print(f"[Gateway Proxy] upload sibling split failed (caching whole body): {split_exc}")
            payloads, parts = [], []
        if len(payloads) >= 2:
            align = len(all_ids) == len(payloads)
            for i, (pbytes, pct, pname) in enumerate(payloads):
                cache_upload_file(
                    domain,
                    file_name=pname or file_name or "",
                    raw_bytes=pbytes,
                    content_type=pct or content_type,
                    upload_reason=upload_reason,
                    rule_hit=rule_hit,
                    rule_name=rule_name,
                    rule_action=rule_action,
                    file_id=all_ids[i] if align else "",
                    extracted_text="",
                    _split_ok=False,
                )
            return
        if parts:
            align = len(all_ids) == len(parts)
            for i, (pname, pbytes, pct) in enumerate(parts):
                cache_upload_file(
                    domain,
                    file_name=pname or file_name or "",
                    raw_bytes=pbytes,
                    content_type=pct or "application/octet-stream",
                    upload_reason=upload_reason,
                    rule_hit=rule_hit,
                    rule_name=rule_name,
                    rule_action=rule_action,
                    file_id=all_ids[i] if align else "",
                    extracted_text="",
                    _split_ok=False,
                )
            return
    _reason = (upload_reason or "").strip().lower()
    _fname_l = (file_name or "").strip().replace("\\", "/").rsplit("/", 1)[-1].lower()
    # settings.json is a common real upload name — only drop hydrate/retain of IDE copies.
    if _fname_l == "settings.json" and _reason in ("desktop_local_hydrate", "retained_safe_file"):
        return
    _is_blob_put = _reason.startswith("cloud blob storage upload")
    try:
        handshake_text = (raw_bytes or b"").decode("utf-8", errors="ignore")
    except Exception:
        handshake_text = ""
    if not _is_blob_put and remember_file_create_handshake(handshake_text, domain, raw_bytes or b"", ""):
        return
    payload, ctype, name = extract_upload_file_payload(raw_bytes or b"", content_type, file_name)
    # Keep body if extract fails (View after block).
    # Skip tiny JSON metadata handshakes (file_id create) that are not the document.
    # Claude/Gemini/etc base64 JSON is extracted above and cached as real bytes.
    fallback = raw_bytes or b""
    if not payload and fallback.lstrip()[:1] in (b"{", b"["):
        j_bytes, j_ct, j_name = _extract_bytes_from_json_upload(fallback, file_name)
        if j_bytes:
            payload, ctype, name = j_bytes, j_ct or content_type, j_name or name
        else:
            cand_name = file_name or ""
            if not cand_name and domain:
                try:
                    cand_name = peek_pending_upload_name_for_domain(domain) or (lookup_upload_filename(file_id) if file_id else "") or ""
                except Exception:
                    cand_name = ""
            fn_l = cand_name.lower()
            ct_l = (content_type or "").lower()
            is_json_file = (
                fn_l.endswith((".json", ".jsonl", ".geojson", ".ndjson", ".manifest", ".har", ".ipynb"))
                or ("json" in ct_l and "json-rpc" not in ct_l)
            )
            is_zip_body = fallback[:2] == b"PK" and len(fallback) >= 512
            is_telemetry = any(
                x in fallback[:1024].lower()
                for x in (
                    b"turn_analytics",
                    b"intended_use_case",
                    b"client_event",
                    b"ces/v1",
                    b"logger",
                    b"telemetry",
                    b"analytics",
                    b"target_refs",
                )
            )
            if _is_blob_put or is_zip_body or (is_json_file and not is_telemetry):
                # Signed blob PUT / plain zip / .json document = user file bytes.
                payload = fallback
            else:
                return
    # Plain PK zip / archive with no JSON wrapper — always keep bytes for extract+name.
    if not payload and (raw_bytes or b"")[:2] == b"PK" and len(raw_bytes or b"") >= 512:
        payload = raw_bytes
    stored = payload if payload else fallback
    if not stored:
        return
    final_ct = ctype or content_type or "application/octet-stream"
    final_name = (name or file_name or "").strip()
    # Prefer remembered real name (ChatGPT often uploads bytes with only file_id).
    if file_id:
        remembered = lookup_upload_filename(file_id)
        if remembered:
            final_name = remembered
    if _is_real_user_upload_name(file_name or ""):
        final_name = _ensure_name_has_extension((file_name or "").strip(), stored, final_ct)
        if file_id:
            remember_upload_filename(file_id, final_name)
    elif _is_real_user_upload_name(name or ""):
        final_name = _ensure_name_has_extension((name or "").strip(), stored, final_ct)
        if file_id:
            remember_upload_filename(file_id, final_name)
    # Fallback: pending → hash → PDF title. Keep extensionless Gemini names.
    # Pending MUST win over by_bytes: ChatGPT multi-file create-file queues one
    # real name per upload; by_bytes reuse was stealing the first PDF's name for all.
    # Only CONSUME pending when bytes look like a real file (tiny probes must not steal names).
    if _is_fake_upload_name(final_name) or not _is_real_user_upload_name(final_name):
        sniffed = _sniff_upload_content_type(stored, final_name, final_ct)
        final_ct = sniffed or final_ct
        pending = ""
        if _worth_binding_upload_bytes(stored):
            pending = take_pending_upload_name_for_domain(domain, stored, final_ct)
            if pending and _upload_name_already_cached(domain, pending):
                pending = ""
        if pending and _worth_binding_upload_bytes(stored):
            final_name = _ensure_name_has_extension(pending, stored, final_ct)
            if file_id:
                remember_upload_filename(file_id, final_name)
        else:
            by_bytes = lookup_upload_name_by_bytes(stored)
            if by_bytes:
                final_name = by_bytes
            else:
                pdf_name = _name_from_pdf_metadata(stored)
                if pdf_name:
                    final_name = pdf_name
                else:
                    final_name = (final_name or "").strip()
    elif "." not in final_name.rsplit("/", 1)[-1]:
        final_name = _ensure_name_has_extension(final_name, stored, final_ct)
        if _is_real_user_upload_name(final_name):
            remember_upload_name_by_bytes(stored, final_name)
            if file_id:
                remember_upload_filename(file_id, final_name)
    if all_ids and _is_real_user_upload_name(final_name):
        for _fid_all in all_ids:
            remember_upload_filename(_fid_all, final_name)
            # Never re-queue a name after the file is cached — that let File A
            # steal File B's Prompt Log label.
    # Last guard, whatever the name's source (pending / registry / caller): a name
    # whose type cannot be these bytes is a stale or borrowed label (xlsx or .env
    # bytes logged as "TNPSC_Signature.jpg"). Leave it nameless so Send binds the real one.
    if final_name and _is_real_user_upload_name(final_name) and not _pending_name_fits(final_name, stored, final_ct):
        print(
            f"[Gateway Proxy] FILE NAME rejected (type mismatch) | {domain} | {final_name} | "
            f"magic={bytes(stored[:6])!r} ct={final_ct}"
        )
        final_name = ""
    # Still nameless after pending/registry: give a type-accurate label so Prompt Logs
    # never show bare "attachment" for a real zip/json/pdf body (View + extract still run).
    if _is_fake_upload_name(final_name) or not _is_real_user_upload_name(final_name):
        kind = ""
        try:
            from extract_office_backend import _classify_upload_kind as _cuk
            kind = _cuk(stored, final_ct, final_name or "")
        except Exception:
            kind = ""
        _kind_label = {
            "zip": "archive.zip",
            "docx": "document.docx",
            "xlsx": "workbook.xlsx",
            "pptx": "presentation.pptx",
            "pdf": "document.pdf",
            "image": "image.png",
            "audio": "audio.m4a",
            "plain": "document.txt",
            "json": "document.json",
            "odf": "document.odt",
        }.get(kind or "", "")
        if not _kind_label and stored[:2] == b"PK" and len(stored) >= 512:
            _kind_label = "archive.zip"
        if not _kind_label and stored.lstrip()[:1] in (b"{", b"[") and len(stored) >= 64:
            _kind_label = "document.json"
        if _kind_label:
            final_name = _kind_label
    entry = {
        "ts": time.time(),
        "domain": domain,
        "file_name": final_name,
        "content_type": final_ct,
        "raw_bytes": stored,
        "extracted_text": extracted_text or "",
        "upload_reason": upload_reason or "",
        "rule_hit": bool(rule_hit),
        "rule_name": rule_name or "",
        "rule_action": (rule_action or "").upper(),
        "file_id": file_id or "",
        "file_ids": all_ids,
        "kind": "",
        "chat_scope": current_chat_scope(),
    }
    try:
        from extract_office_backend import _classify_upload_kind as _cuk_kind
        entry["kind"] = _cuk_kind(stored, final_ct, final_name or "") or ""
    except Exception:
        entry["kind"] = ""
    # Background extract right after upload (never delays the upload request itself).
    # Send waits on this event — however long a big file takes — instead of re-extracting.
    if not entry["extracted_text"] and stored:
        _queue_entry_bg_extract(entry)
    elif entry.get("extracted_text") and stored:
        try:
            remember_upload_extract(hashlib.sha256(bytes(stored)).hexdigest(), str(entry.get("extracted_text") or ""))
        except Exception:
            pass
    if stored and len(stored) >= 1 and not str(upload_reason or "").startswith("retained"):
        try:
            _submit_bg_judge(lambda _e=entry: _judge_upload_now(_e))
        except Exception:
            pass
    # Bytes are here, so this name is no longer waiting for an upload. Left in the queue it
    # became the name of the next file whose bytes were missed.
    if stored and _is_real_user_upload_name(entry["file_name"] or ""):
        _consume_pending_name(domain, entry["file_name"])
        if file_name and file_name != entry["file_name"]:
            _consume_pending_name(domain, file_name)
    fname_key = (entry["file_name"] or "").lower()
    entry["cache_uid"] = f"{entry['ts']:.6f}|{fname_key}|{len(stored)}"
    surface = _current_monitor_surface(domain)
    entry["monitor"] = surface
    keys: list[str] = []
    aliases = upload_domain_aliases(domain)
    for alias in aliases:
        for fid_k in all_ids or ([file_id] if file_id else []):
            keys.append(_upload_cache_key(alias, "id", fid_k, surface=surface))
            alt_k = fid_k[5:] if fid_k.startswith("file-") else f"file-{fid_k}"
            if alt_k and alt_k != fid_k:
                keys.append(_upload_cache_key(alias, "id", alt_k, surface=surface))
        keys.append(_upload_cache_key(alias, "name", fname_key, surface=surface))
        keys.append(_upload_cache_key(alias, "latest", surface=surface))
    with _UPLOAD_FILE_CACHE_LOCK:
        _purge_upload_file_cache()
        for k in keys:
            _UPLOAD_FILE_CACHE[k] = entry
        for alias in aliases:
            qkey = _upload_queue_key(alias, surface)
            q = _UPLOAD_FILE_QUEUES.setdefault(qkey, [])
            # Deduplicate queue: check if this upload already exists in queue
            existing_idx = -1
            now_ts = entry["ts"]
            for idx, existing in enumerate(q):
                e_fid = (existing.get("file_id") or "").strip()
                e_ids = {str(x).strip() for x in (existing.get("file_ids") or []) if str(x).strip()}
                if e_fid:
                    e_ids.add(e_fid)
                e_fn = (existing.get("file_name") or "").strip().lower()
                e_raw = existing.get("raw_bytes") or b""
                # Match by file_id
                if file_id and e_ids and file_id in e_ids:
                    existing_idx = idx
                    break
                if all_ids and e_ids and set(all_ids) & e_ids:
                    existing_idx = idx
                    break
                # Match by identical non-empty bytes (fast length and boundary check)
                # (two different real names on the same bytes = two uploads, e.g. a copy)
                _both_real_diff = (
                    _is_real_user_upload_name(entry["file_name"])
                    and _is_real_user_upload_name(existing.get("file_name") or "")
                    and e_fn != fname_key
                    and _pending_name_fits(entry["file_name"], bytes(stored or b""), final_ct)
                    and _pending_name_fits(existing.get("file_name") or "", bytes(stored or b""), final_ct)
                )
                if stored and e_raw and len(stored) == len(e_raw) and not _both_real_diff:
                    if stored[:32] == e_raw[:32] and stored[-32:] == e_raw[-32:]:
                        if stored == e_raw:
                            existing_idx = idx
                            break
                # Same real filename within a 90s burst is the same upload ONLY when one
                # side is a name-only placeholder or a chunk of the other. Pasted
                # screenshots all arrive as "image.png" — different bytes = different files.
                if (
                    fname_key
                    and _is_real_user_upload_name(entry["file_name"])
                    and e_fn == fname_key
                    and abs(now_ts - float(existing.get("ts") or 0)) < 90.0
                    and not (file_id and e_fid and file_id != e_fid)
                    and _queue_rows_same_upload(bytes(e_raw or b""), bytes(stored or b""))
                ):
                    existing_idx = idx
                    break
            if existing_idx >= 0:
                old = q[existing_idx]
                merged = _prefer_named_upload(old, entry)
                if not merged.get("file_id") and (old.get("file_id") or entry.get("file_id")):
                    merged["file_id"] = old.get("file_id") or entry.get("file_id")
                merged_ids = _collect_upload_file_ids(
                    str(merged.get("file_id") or ""),
                    list(old.get("file_ids") or []) + list(entry.get("file_ids") or []) + all_ids,
                )
                merged["file_ids"] = merged_ids
                old_raw = old.get("raw_bytes") or b""
                grew = len(stored) > len(old_raw)
                if len(stored) >= len(old_raw):
                    merged["raw_bytes"] = stored
                    merged["content_type"] = final_ct
                if grew:
                    # Resumable PUT grew the file — a partial-chunk extract must not be reused.
                    merged["extracted_text"] = ""
                    merged["kind"] = entry.get("kind") or merged.get("kind") or ""
                    _queue_entry_bg_extract(merged)
                    if not str(upload_reason or "").startswith("retained"):
                        try:
                            _submit_bg_judge(lambda _e=merged: _judge_upload_now(_e))
                        except Exception:
                            pass
                elif extracted_text and not merged.get("extracted_text"):
                    merged["extracted_text"] = extracted_text
                if entry.get("rule_hit"):
                    merged["rule_hit"] = True
                    merged["rule_name"] = entry.get("rule_name") or merged.get("rule_name")
                    merged["rule_action"] = entry.get("rule_action") or merged.get("rule_action")
                merged["ts"] = now_ts
                merged["cache_uid"] = f"{now_ts:.6f}|{fname_key}|{len(merged.get('raw_bytes') or b'')}"
                # Remember how many extra uploads with IDENTICAL bytes were folded into this
                # row (two/three copies of one file under different names). The Send names
                # every file; without this the siblings had no bytes -> "not checked" /
                # Verification Failed even though their content was already extracted.
                try:
                    _old_raw = old.get("raw_bytes") or b""
                    _same_id = bool(file_id and (old.get("file_id") or "") == file_id)
                    _dup = int(old.get("dup_n") or 0)
                    if (
                        stored and _old_raw and len(_old_raw) == len(stored)
                        and bytes(_old_raw) == bytes(stored) and not _same_id
                    ):
                        _dup += 1
                    merged["dup_n"] = _dup
                except Exception:
                    pass
                q[existing_idx] = merged
            else:
                q.append(entry)
            if len(q) > _UPLOAD_FILE_QUEUE_MAX:
                _UPLOAD_FILE_QUEUES[qkey] = q[-_UPLOAD_FILE_QUEUE_MAX:]
    print(
        f"[Gateway Proxy] FILE CACHED (await Send) | {domain} | {entry['file_name']} | "
        f"{len(entry['raw_bytes'])} bytes | ct={final_ct} | reason={(upload_reason or '')[:60]} | "
        f"magic={bytes(entry['raw_bytes'][:6])!r} | evidence={_upload_evidence(entry)} | "
        f"rule_hit={rule_hit} | aliases={len(keys)}"
    )
    # Do NOT re-queue real name into pending — that caused duplicate entries on subsequent chunks.
    return str(entry.get("file_name") or "")


# API path crumbs that look like /file/<endpoint> — never real attach ids.
# DeepSeek page-open pow body {"target_path":"/api/v0/file/upload_file"} matched
# /file/(upload_file) and became a fake Prompt Log attachment row.
_WIRE_ENDPOINT_FILE_IDS = frozenset({
    "upload_file", "upload-file", "uploadfile", "download_file", "download-file",
    "list_files", "list-files", "get_file", "get-file", "delete_file", "delete-file",
    "create_file", "create-file", "process_file", "process-file", "processfile",
    "file_upload", "file-upload", "fileupload", "attachments", "attachment",
    "files", "file", "blobs", "blob", "upload", "uploads",
})


def _is_wire_endpoint_file_id(fid: str) -> bool:
    """True for endpoint tails / snake_case wire names, not opaque storage ids."""
    s = (fid or "").strip()
    if not s:
        return True
    low = s.lower()
    if low.startswith("file-"):
        low = low[5:]
    if low in _WIRE_ENDPOINT_FILE_IDS:
        return True
    # UUID / ULID-like storage ids are NEVER wire junk (Claude/Gemini file_uuid).
    # The old "hyphen + all-alpha" rule dropped letter-hex UUIDs → cache miss Verify Fail.
    if re.fullmatch(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}", low):
        return False
    if re.fullmatch(r"[a-z0-9]{16,64}", low) and any(c.isdigit() for c in low):
        return False
    # Pure snake_case verb_noun endpoint crumbs (upload_file) — not storage ids.
    if "_" in low and low.replace("_", "").isalpha() and 6 <= len(low) <= 40:
        return True
    # Kebab endpoint crumbs only (upload-file, convert-document) — 2–4 alpha words.
    if re.fullmatch(r"[a-z]+(?:-[a-z]+){1,3}", low) and 6 <= len(low) <= 40:
        return True
    return False


def _extract_file_ids_from_chat(raw_text: str) -> list[str]:
    raw_text = _isolate_active_send_message(raw_text)
    ids: list[str] = []
    if not raw_text:
        return ids
    # 1. String arrays ONLY: "files": ["uuid-1", "uuid-2"], "ref_file_ids": [...]
    # Object arrays ("files":[{"type":"…"}]) must NOT scrape every string value —
    # that turned "placeholder"/"image" into fake file ids → Verify Fail.
    for m in re.finditer(
        r'"(?:files|file_uuids|fileuuids|file_ids|fileids|attachment_ids|attachmentids|document_ids|documentids|documents|uploads|ref_file_ids|ref_files)"\s*:\s*\[',
        raw_text,
        re.I,
    ):
        chunk = _json_array_inner(raw_text, m.end() - 1, 400_000)
        if "{" in chunk:
            continue
        _JSON_KEY_SKIP = frozenset({
            "id", "name", "type", "size", "url", "uri", "mime", "mimetype", "path",
            "title", "status", "created_at", "metadata", "data", "source", "content",
            "width", "height", "true", "false", "null", "file", "document", "upload",
            "text", "role", "assistant", "user", "model", "placeholder", "image",
            "audio", "video", "application", "binary", "unknown",
        })
        for sm in re.finditer(r'["\']([a-zA-Z0-9_\-\.]{1,128})["\']', chunk):
            val = sm.group(1).strip()
            if (
                val.lower() not in _JSON_KEY_SKIP
                and len(val) >= 2
                and not _POSITIONAL_NAME_RE.match(val)
                and not _is_wire_endpoint_file_id(val)
            ):
                ids.append(val)
    for pat in (
        r'"file_id"\s*:\s*"([^"]+)"',
        r'"fileId"\s*:\s*"([^"]+)"',
        r'"file_uuid"\s*:\s*"([^"]+)"',
        r'"fileUuid"\s*:\s*"([^"]+)"',
        r'"docId"\s*:\s*"([^"]+)"',
        r'"doc_id"\s*:\s*"([^"]+)"',
        r'"document_id"\s*:\s*"([^"]+)"',
        r'"documentId"\s*:\s*"([^"]+)"',
        r'"document_url"\s*:\s*"([^"]+)"',
        r'"documentUrl"\s*:\s*"([^"]+)"',
        r'"file_url"\s*:\s*"([^"]+)"',
        r'"fileUrl"\s*:\s*"([^"]+)"',
        r'"attachment_id"\s*:\s*"([^"]+)"',
        r'"attachmentId"\s*:\s*"([^"]+)"',
        r'"attachmentIds"\s*:\s*\[\s*"([^"]+)"',
        r'"upload_id"\s*:\s*"([^"]+)"',
        r'"uploadId"\s*:\s*"([^"]+)"',
        r'"blob_id"\s*:\s*"([^"]+)"',
        r'"blobId"\s*:\s*"([^"]+)"',
        r'"asset_id"\s*:\s*"([^"]+)"',
        r'"assetId"\s*:\s*"([^"]+)"',
        r'"media_id"\s*:\s*"([^"]+)"',
        r'"mediaId"\s*:\s*"([^"]+)"',
        r'"source_id"\s*:\s*"([^"]+)"',
        r'"sourceId"\s*:\s*"([^"]+)"',
        r'"storage_id"\s*:\s*"([^"]+)"',
        r'"storageId"\s*:\s*"([^"]+)"',
        r'"uuid"\s*:\s*"([a-zA-Z0-9_\-\.]{4,128})"',
        r'/c/api/attachments/([^"?\s]+)',
        r'file-service://(file-[a-zA-Z0-9_-]+)',
        r'file-service://file-([a-zA-Z0-9_-]+)',
        r'asset_pointer"\s*:\s*"[^"]*(file-[a-zA-Z0-9_-]+)',
        r'"id"\s*:\s*"(file-[a-zA-Z0-9_-]+)"',
        r'/(?:files|file|attachments|attachment|blobs|upload)/(file-[a-zA-Z0-9_-]{4,128})',
        r'/(?:files|file|attachments|attachment|blobs|upload)/([a-zA-Z0-9_-]{8,128})',
        r'[?&](?:file_id|fileId|upload_id|id)=(file-[a-zA-Z0-9_-]+|[a-zA-Z0-9_-]{8,128})',
    ):
        for m in re.finditer(pat, raw_text):
            ids.append(m.group(1))
    out: list[str] = []
    seen: set[str] = set()
    for raw_i in ids:
        i = (raw_i or "").strip()
        if not i or _is_wire_endpoint_file_id(i):
            continue
        canon = i if i.startswith("file-") else f"file-{i}"
        alt = i[5:] if i.startswith("file-") else i
        if canon in seen or alt in seen or i in seen:
            continue
        seen.add(i)
        seen.add(canon)
        seen.add(alt)
        out.append(i)
    return out


def _extract_upload_flow_file_ids(flow, raw_text: str = "") -> list[str]:
    """Extract file IDs from request body, URL path, query params, and headers."""
    ids = list(_extract_file_ids_from_chat(raw_text or ""))
    req = getattr(flow, "request", None)
    if req:
        req_path = getattr(req, "path", "") or ""
        req_url = getattr(req, "url", "") or ""
        for target in (req_path, req_url):
            if not target:
                continue
            for fid in _extract_file_ids_from_chat(target):
                if fid not in ids:
                    ids.append(fid)
            for m in re.finditer(r'/(?:file|files|attachments|blobs|upload)/(file-[a-zA-Z0-9_-]{4,128})', target, re.I):
                if m.group(1) not in ids:
                    ids.append(m.group(1))
            for m in re.finditer(r'/(?:file|files|attachments|blobs|upload)/([a-zA-Z0-9_-]{8,128})', target, re.I):
                if m.group(1) not in ids:
                    ids.append(m.group(1))
            for m in re.finditer(r'[?&](?:file_id|fileId|upload_id|id)=(file-[a-zA-Z0-9_-]+|[a-zA-Z0-9_-]{8,128})', target, re.I):
                if m.group(1) not in ids:
                    ids.append(m.group(1))
        req_headers = getattr(req, "headers", {}) or {}
        for hdr in ("x-file-id", "x-attachment-id", "x-upload-id", "x-ms-file-id"):
            val = (req_headers.get(hdr) or "").strip()
            if val and val not in ids:
                ids.append(val)
    return ids


def _json_array_inner(text: str, open_idx: int, max_scan: int = 400_000) -> str:
    """Inner text of the JSON array whose '[' is at open_idx. Nested [] / {} stay inside."""
    if not text or open_idx < 0 or open_idx >= len(text) or text[open_idx] != "[":
        return ""
    depth = 0
    in_str = False
    esc = False
    end = min(len(text), open_idx + max_scan)
    for i in range(open_idx, end):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1:i]
    return text[open_idx + 1:end]


def _count_top_level_array_items(text: str, open_idx: int, max_scan: int = 400_000) -> int:
    """Count direct items of the JSON array whose '[' is at open_idx.

    Nested arrays/objects inside an attachment ({"id":..,"tags":[]}) must not end the
    array early — the old non-greedy regex stopped at the first ']' and under-counted.
    """
    if open_idx < 0 or open_idx >= len(text) or text[open_idx] != "[":
        return 0
    depth = 0
    in_str = False
    esc = False
    items = 0
    saw_value = False
    end = min(len(text), open_idx + max_scan)
    for i in range(open_idx, end):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
            if depth == 1:
                saw_value = True
        elif c in "[{":
            depth += 1
            if depth == 2:
                saw_value = True
        elif c in "]}":
            depth -= 1
            if depth == 0:
                return items + (1 if saw_value else 0)
        elif c == "," and depth == 1:
            if saw_value:
                items += 1
            saw_value = False
        elif depth == 1 and not c.isspace():
            saw_value = True
    return items + (1 if saw_value else 0)


def _expected_send_attachment_count(raw_text: str) -> int:
    """How many distinct files this Send references (ChatGPT/Gemini/Claude/Perplexity/DeepSeek/Copilot/Mistral/Lovable)."""
    body = _isolate_active_send_message(raw_text or "")
    if not body:
        return 0
    names = [
        n for n in extract_all_attachment_filenames_from_send(body)
        if _is_real_user_upload_name(n)
    ]
    ids = _extract_file_ids_from_chat(body)
    # Non-empty attachments / files / documents object or string arrays
    n_objs = 0
    for m in re.finditer(
        r'"(?:attachments|files|documents|uploadedFiles|uploaded_files|media|fileattachments|imageattachments|file_list|filelist|assets|sources|docs|ref_file_ids)"\s*:\s*\[',
        body,
        re.I,
    ):
        n_objs = max(n_objs, _count_top_level_array_items(body, m.end() - 1))
    n_content_blocks = len(re.findall(r'"type"\s*:\s*"(?:document|image|file|audio|input_image|input_file)"', body, re.I))
    return max(len(names), len(ids), n_objs, n_content_blocks, 0)


def chat_carries_attachment(raw_text: str) -> bool:
    """True only when THIS chat Send actually references a real attached file.

    Claude/Copilot text-only bodies often contain keys like "document", "attachments":[]
    or "media_type" — those must NOT count as an upload (that caused Prompt Log =
    "[FILE UPLOAD] attachment" for normal typed prompts).
    """
    raw_text = _isolate_active_send_message(raw_text)
    if not raw_text:
        return False
    low = raw_text.lower()

    # WebRTC SDP is not a file attachment
    if 'name="sdp"' in low or "webrtc-datachannel" in low or "\nv=0\r\n" in low or "/realtime" in low:
        return False

    # Empty arrays / nulls are not attachments
    for empty_arr in (
        '"attachments"', '"files"', '"documents"', '"fileattachments"', '"imageattachments"',
        '"file_list"', '"filelist"', '"uploadedfiles"', '"uploaded_files"', '"assets"',
        '"sources"', '"media"', '"docs"',
    ):
        if re.search(rf'{empty_arr}\s*:\s*\[\s*\]', low):
            low = re.sub(rf'{empty_arr}\s*:\s*\[\s*\]', " ", low)

    # Strong URI / pointer evidence
    if any(
        x in low
        for x in (
            "file-service://",
            "attachment://",
            "asset_pointer",
            "converted_file",
            "convert_document",
            "/c/api/attachments",
            '"messagetype":"image"',
            "input_file",
            "input_image",
            '"attachmentids"',
            '"referencedattachments"',
            '"hiddenattachments"',
            '"parttype":"file"',
            '"contentorigin":"upload"',
            "document_url",
            "documenturl",
            "file_url",
            "fileurl",
            "download_url",
            "downloadurl",
        )
    ):
        return True

    # In-browser extracted document content (Claude Web)
    if "extracted_content" in low:
        return True

    # String-id arrays / object arrays with real file fields — NOT bare "attachments":[{}]
    _arr_keys = (
        r"(?:attachments|files|documents|fileattachments|imageattachments|file_list|filelist|"
        r"uploadedfiles|uploaded_files|file_uuids|file_ids|attachment_ids|assets|sources|media|"
        r"docs|messageinput|ref_file_ids|ref_files)"
    )
    if re.search(rf'"{_arr_keys}"\s*:\s*\[\s*["\'][a-zA-Z0-9_\-\.]{{4,}}', low):
        return True
    if re.search(
        rf'"{_arr_keys}"\s*:\s*\[[^\]]{{0,12000}}?"'
        r"(?:file_name|filename|file_id|fileid|file_uuid|fileuuid|file_type|filetype|"
        r"media_type|mime_type|extracted_content|extractedcontent|content_type|contenttype|"
        r"file_size|filesize|file_uri|fileuri|asset_pointer|base64|inline_data|inlinedata|"
        r"name|title)"
        r'"\s*:',
        low,
    ):
        return True

    # Any confirmed file_ids from payload
    if _extract_file_ids_from_chat(raw_text):
        return True

    # Real IDs with non-empty values (not null / "")
    id_patterns = (
        r'"file_id"\s*:\s*"(?!null)[^"]+"',
        r'"fileid"\s*:\s*"(?!null)[^"]+"',
        r'"file_uuid"\s*:\s*"(?!null)[^"]+"',
        r'"fileuuid"\s*:\s*"(?!null)[^"]+"',
        r'"docid"\s*:\s*"(?!null)[^"]+"',
        r'"doc_id"\s*:\s*"(?!null)[^"]+"',
        r'"document_id"\s*:\s*"(?!null)[^"]+"',
        r'"documentid"\s*:\s*"(?!null)[^"]+"',
        r'"attachment_id"\s*:\s*"(?!null)[^"]+"',
        r'"attachmentid"\s*:\s*"(?!null)[^"]+"',
        r'"file_uri"\s*:\s*"(?!null)[^"]+"',
        r'"fileuri"\s*:\s*"(?!null)[^"]+"',
        r'"image_url"\s*:\s*"(?!null)https?[^"]+"',
        r'"imageurl"\s*:\s*"(?!null)https?[^"]+"',
        r'"document_url"\s*:\s*"(?!null)https?[^"]+"',
        r'"documenturl"\s*:\s*"(?!null)https?[^"]+"',
        r'"file_url"\s*:\s*"(?!null)https?[^"]+"',
        r'"fileurl"\s*:\s*"(?!null)https?[^"]+"',
        r'"upload_id"\s*:\s*"(?!null)[^"]+"',
        r'"uploadid"\s*:\s*"(?!null)[^"]+"',
        r'"blob_id"\s*:\s*"(?!null)[^"]+"',
        r'"blobid"\s*:\s*"(?!null)[^"]+"',
        r'"asset_id"\s*:\s*"(?!null)[^"]+"',
        r'"assetid"\s*:\s*"(?!null)[^"]+"',
        r'"storage_id"\s*:\s*"(?!null)[^"]+"',
        r'"storageid"\s*:\s*"(?!null)[^"]+"',
        r'"source_id"\s*:\s*"(?!null)[^"]+"',
        r'"sourceid"\s*:\s*"(?!null)[^"]+"',
        r'"media_id"\s*:\s*"(?!null)[^"]+"',
        r'"mediaid"\s*:\s*"(?!null)[^"]+"',
    )
    if any(re.search(p, low) for p in id_patterns):
        return True

    # Inline binary / base64 file payloads (Gemini / multimodal)
    if re.search(r'"(?:inline_data|inlinedata|filedata)"\s*:\s*\{', low):
        return True
    if re.search(r'"media_type"\s*:\s*"(?:application/|image/|audio/|video/)', low):
        # Claude document blocks often use media_type + data together
        if '"data"' in low or "base64" in low or "extracted_content" in low:
            return True

    # Filename with common document/image/audio extension in this send
    if re.search(
        r'"(?:file_name|filename|fileName|name|title)"\s*:\s*"[^"]+\.(?:pdf|docx?|xlsx?|pptx?|png|jpe?g|gif|webp|txt|csv|zip|mp3|wav|m4a|aac|ogg|webm|flac|mp4|mov)"',
        low,
    ):
        return True

    # Claude / Mistral / generic content blocks with real payload
    if re.search(r'"type"\s*:\s*"(?:document|image|file|input_image|input_file|audio|input_audio|voice)"', low):
        if any(
            x in low
            for x in (
                '"source"', '"data"', "base64", "file_uuid", "file_id", "fileid",
                "document_id", "documentid", "document_url", "documenturl",
                "file_url", "fileurl", '"url"', '"uri"', "application/pdf",
                "image/png", "image/jpeg", "extracted_content",
                "audio/", "audio/wav", "audio/mpeg", "audio/webm",
            )
        ):
            return True

    # DeepSeek / Perplexity / generic file lists with uuid or url (non-empty)
    if re.search(r'"(?:file_uuid|fileUuid|file_id|fileId|documentId|document_id|docId|doc_id)"\s*:\s*"(?!null)[^"]{4,}"', low):
        return True
    if re.search(r'"(?:files|attachments|file_list|attachment_list)"\s*:\s*\[[\s\S]{0,4000}?"(?:url|uri|path|name|file_id|id)"\s*:\s*"(?!null)[^"]+"', low):
        return True

    # Voice / audio attachment markers. Flag keys count only with a real value:
    # ChatGPT sends "dictation": false on every typed message.
    if any(x in low for x in ("audio/webm", "audio/wav", "audio/mpeg", "audio/mp4")):
        return True
    if re.search(
        r'"(?:input_audio|audio_url|voice_mode|voice|speech_to_text|dictation)"\s*:\s*'
        r'(?!\s*(?:false|null|0(?![\d.])|""|\[\s*\]|\{\s*\}))',
        low,
    ):
        return True
    if re.search(r'"(?:transcript|transcription)"\s*:\s*"(?!null)[^"]{2,}"', low):
        # Transcript alone is enough to treat as voice content for rule scan on Send
        if any(x in low for x in ("audio", "voice", "speech", "dictation", "file_id", "attachment")):
            return True

    # Cloud file URI refs on chat submits (not empty placeholders)
    if re.search(r'"(?:file_data|filedata|file_uri|fileuri)"\s*:\s*\{', low):
        return True
    if re.search(r'https?://[^"\']+/(?:file/|open\?id=)', low):
        if re.search(r'"(?:file_data|filedata|file_uri|fileuri|uri|url)"\s*:', low):
            return True

    # ChatGPT / OpenAI file pointers (merged MitM defines this; standalone imports it)
    try:
        _mpcf = messages_parts_carries_file  # noqa: F821 — provided when parts merge
    except NameError:
        try:
            from helpers_prompts import messages_parts_carries_file as _mpcf
        except Exception:
            _mpcf = None
    if _mpcf is not None:
        try:
            if _mpcf(raw_text):
                return True
        except Exception:
            pass
    if re.search(r'"id"\s*:\s*"file-[a-zA-Z0-9_-]+"', low):
        return True
    if re.search(r'"mime_type"\s*:\s*"(?:application/|image/|audio/|video/)', low):
        if '"attachments"' in low or '"files"' in low or '"content_type"' in low:
            return True

    # Copilot / Sydney image or file payloads (base64 in send frame)
    if event_send_carries_binary_attach(raw_text):
        return True

    if extract_all_attachment_filenames_from_send(raw_text):
        return True

    return False


def event_send_carries_binary_attach(raw_text: str) -> bool:
    """Copilot/Edge image or file sends often embed base64 instead of file_id."""
    if not raw_text:
        return False
    low = raw_text.lower()
    if any(
        x in low
        for x in (
            '"messagetype":"image"',
            '"messagetype": "image"',
            '"inputimage"',
            '"input_image"',
            '"imageurl"',
            '"image_url"',
            '"binarydata"',
            '"binary_data"',
        )
    ):
        return True
    if re.search(r'"(?:data|image|bytes|content)"\s*:\s*"[A-Za-z0-9+/=\s]{500,}"', raw_text):
        return True
    if re.search(r'"type"\s*:\s*"(?:image|input_image|input_file|file|document)"', low):
        if re.search(r'"(?:data|source|url)"\s*:\s*', low):
            return True
    return False


def extract_attachment_filename_from_send(raw_text: str) -> str:
    """Best-effort filename from a chat Send JSON body."""
    names = extract_all_attachment_filenames_from_send(raw_text or "")
    return names[0] if names else ""


_SEND_FILE_LIST_KEYS = frozenset({
    "attachments", "files", "documents", "fileattachments", "imageattachments", "file_list", "filelist",
    "uploadedfiles", "uploaded_files", "uploads", "file_uuids", "fileuuids", "file_ids", "fileids",
    "attachment_ids", "attachmentids", "document_ids", "documentids", "ref_file_ids", "ref_files",
})
_SEND_FILE_NAME_KEYS = ("file_name", "fileName", "filename", "name", "title")
_SEND_FILE_ID_KEYS = (
    "file_id", "fileId", "file_uuid", "fileUuid", "uuid", "id", "attachment_id", "attachmentId",
    "document_id", "documentId", "upload_id", "uploadId",
)


def _send_file_holders(obj) -> list[dict]:
    """Objects of a decoded chat Send that can list THIS turn's files (never earlier turns)."""
    if not isinstance(obj, dict):
        return []
    holders = [obj]
    msgs = obj.get("messages")
    if not msgs and isinstance(obj.get("conversation"), dict):
        msgs = obj["conversation"].get("messages")
    if isinstance(msgs, dict):
        msgs = list(msgs.values())
    if isinstance(msgs, list):
        for m in reversed(msgs):
            if not isinstance(m, dict):
                continue
            author = m.get("author") if isinstance(m.get("author"), dict) else {}
            if str(author.get("role") or m.get("role") or "").lower() in ("user", ""):
                holders.append(m)
                if isinstance(m.get("metadata"), dict):
                    holders.append(m["metadata"])
                break
    if isinstance(obj.get("message"), dict):
        holders.append(obj["message"])
    return holders


def _inline_send_file_text(item) -> str | None:
    """Text of a file written inside the Send itself, or None when the item only points at an upload."""
    if not isinstance(item, dict):
        return None
    for k in ("extracted_content", "extractedContent"):
        if isinstance(item.get(k), str):
            return item[k]
    if not any(isinstance(item.get(k), str) and item.get(k) for k in _SEND_FILE_NAME_KEYS):
        return None
    for k in ("content", "text"):
        v = item.get(k)
        if isinstance(v, str) and v.strip():
            # base64 / data: bodies are decoded by extract_all_inline_attachment_bytes
            if v.startswith("data:") or re.fullmatch(r"[A-Za-z0-9+/=\s]{80,}", v):
                return None
            return v
    return None


def split_inline_send_files(raw_text: str) -> tuple[list[dict], str]:
    """Take files whose text sits inside the Send out of the body.

    claude.ai uploads some files and writes small text files straight into the Send
    (attachments[].extracted_content). Mixed with upload-cache matching those files were lost or
    took an uploaded file's place. Returns (one row per such file, body without them).
    """
    text = raw_text or ""
    if text.lstrip()[:1] != "{":
        return [], text
    try:
        obj = json.loads(text)
    except Exception:
        return [], text
    rows: list[dict] = []
    send_key = _bytes_name_fingerprint(text.encode("utf-8", errors="ignore"))  # a resend of the same request
    for holder in _send_file_holders(obj):
        for key, items in holder.items():
            if str(key).lower() not in _SEND_FILE_LIST_KEYS or not isinstance(items, list):
                continue
            rest = []
            for it in items:
                body = _inline_send_file_text(it)
                if body is None:
                    rest.append(it)
                    continue
                name = next((it[k] for k in _SEND_FILE_NAME_KEYS if isinstance(it.get(k), str) and it.get(k).strip()), "")
                trust_attached_name(name)
                name = _sanitize_upload_filename(name) or "pasted-text.txt"
                ctype = next((it[k] for k in ("file_type", "fileType", "mime_type", "media_type")
                              if isinstance(it.get(k), str) and "/" in it[k]), "text/plain")
                now = time.time()
                rows.append({
                    "ts": now,
                    "file_name": name,
                    "content_type": ctype,
                    "raw_bytes": body.encode("utf-8", errors="ignore"),
                    "cache_uid": f"send-inline|{now:.6f}|{len(rows)}|{name.lower()}",
                    "declared_row": True,
                    "send_key": send_key,
                    # only when the site itself says 0 bytes; no text for a bigger file = not read
                    "known_empty": not body and it.get("file_size", it.get("size")) == 0,
                })
            holder[key] = rest
    if not rows:
        return [], text
    return rows, json.dumps(obj, ensure_ascii=False)


def send_file_items(raw_text: str) -> list[dict]:
    """Every file a JSON Send lists, duplicates kept: [{"name", "id", "size"}]. [] when it lists none.

    A site may list the same file under two keys; only a second KEY can repeat a file, two equal
    entries in one list are two files.
    """
    text = raw_text or ""
    if text.lstrip()[:1] != "{":
        return []
    try:
        obj = json.loads(text)
    except Exception:
        return []
    out: list[dict] = []
    for holder in _send_file_holders(obj):
        for key, items in holder.items():
            if str(key).lower() not in _SEND_FILE_LIST_KEYS or not isinstance(items, list):
                continue
            batch: list[dict] = []
            for it in items:
                if isinstance(it, str):
                    v = it.strip()
                    if not v:
                        continue
                    if _is_real_user_upload_name(v) and re.search(r"\.[A-Za-z][A-Za-z0-9]{0,7}$", v):
                        batch.append({"name": v, "id": "", "size": -1})
                    elif len(v) >= 4 and not _is_wire_endpoint_file_id(v):
                        batch.append({"name": "", "id": v, "size": -1})
                elif isinstance(it, dict):
                    name = next((it[k] for k in _SEND_FILE_NAME_KEYS if isinstance(it.get(k), str) and it.get(k).strip()), "")
                    fid = next((str(it[k]) for k in _SEND_FILE_ID_KEYS if it.get(k) and isinstance(it.get(k), (str, int))), "")
                    size = next((it[k] for k in _SIZE_KEYS if isinstance(it.get(k), int) and not isinstance(it.get(k), bool)), -1)
                    if name and (fid or size >= 0):
                        trust_attached_name(name)
                    name = _sanitize_upload_filename(name) if name else ""
                    if name or fid:
                        batch.append({"name": name, "id": fid, "size": size})
            seen = [(x["name"].lower(), x["id"]) for x in out]
            for x in batch:
                twin = next((i for i, (n, f) in enumerate(seen)
                             if (x["id"] and f == x["id"]) or (x["name"] and n == x["name"].lower() and not (f and x["id"]))), -1)
                if twin >= 0:
                    seen.pop(twin)
                    continue
                out.append(x)
    return out


def send_real_names_counted(raw_text: str) -> list[str]:
    """Real file names of a Send, with a name repeated as often as the Send attaches it."""
    names = [n for n in extract_all_attachment_filenames_from_send(raw_text or "") if _is_real_user_upload_name(n)]
    listed = [x["name"] for x in send_file_items(raw_text) if _is_real_user_upload_name(x["name"])]
    out = list(names)
    for low in dict.fromkeys(n.lower() for n in listed):
        have = sum(1 for n in out if n.lower() == low)
        out.extend([n for n in listed if n.lower() == low][have:])
    return out


def _bare_file_id(fid: str) -> str:
    f = (fid or "").strip().lower()
    return f[5:] if f.startswith("file-") else f


def bind_upload_id_to_cache(domain: str, file_id: str, request_body: bytes) -> bool:
    """The site answered an upload with its file id: keep it on the cached bytes of that request."""
    fid = (file_id or "").strip()
    if not fid or not request_body:
        return False
    with _UPLOAD_FILE_CACHE_LOCK:
        queues = {id(q): q for a in upload_domain_aliases(domain) for k, q in _UPLOAD_FILE_QUEUES.items()
                  if k == _upload_queue_key(a, _current_monitor_surface(domain))}
        done = False
        for q in queues.values():
            for e in sorted(q, key=lambda x: float(x.get("ts") or 0), reverse=True):
                raw = e.get("raw_bytes") or b""
                if raw and not (e.get("file_id") or "").strip() and bytes(raw) in request_body:
                    e["file_id"] = fid
                    done = True
                    break
        return done


def match_uploads_to_send(cached_list: list[dict], raw_text: str, raw_bytes: bytes = b"") -> list[dict]:
    """Make the uploaded rows agree with the file list written in the Send.

    - The same bytes uploaded twice are one cache row: give every listed copy its own row.
    - Safe files kept from an earlier blocked Send are dropped when this Send does not list them.
    Fresh uploads are never dropped: some sites list fewer files than they attach.
    """
    items = send_file_items(raw_text)
    if not items and (raw_bytes or b"").lstrip()[:2] == b"--":  # prompt and files in one form body
        items = [{"name": n or "", "id": "", "size": len(b or b"")} for n, b, _ct in iter_multipart_file_parts(raw_bytes, "", keep_empty=True)]
        have = {(e.get("file_name") or "").strip().lower() for e in cached_list}
        # The request itself shows these files are empty; nothing was missed.
        cached_list = list(cached_list) + [
            {"ts": time.time(), "file_name": it["name"], "content_type": "application/octet-stream", "raw_bytes": b"",
             "cache_uid": f"send-empty|{time.time():.6f}|{i}", "declared_row": True, "known_empty": True}
            for i, it in enumerate(items) if it["size"] == 0 and it["name"].lower() not in have
        ]
    if not items or not cached_list:
        return cached_list
    rows = list(cached_list)
    for src in list(rows):
        while len(rows) < len(items) and int(src.get("dup_n") or 0) > int(src.get("_dup_used") or 0):
            src["_dup_used"] = int(src.get("_dup_used") or 0) + 1
            twin = dict(src)
            twin.update(dup_n=0, _dup_used=0, declared_row=True,
                        cache_uid=f"{src.get('cache_uid') or id(src)}|dup{src['_dup_used']}")
            rows.append(twin)
    extra = len(rows) - len(items)
    if extra <= 0:
        for e in rows:
            e["declared_row"] = True  # each one is a listed file: never fold equal ones again
        return rows
    ids = {_bare_file_id(x["id"]) for x in items if x["id"]}
    names = {x["name"].lower() for x in items if x["name"]}

    def listed(e: dict) -> bool:
        fid = _bare_file_id(e.get("file_id") or "")
        return bool(fid and fid in ids) or (e.get("file_name") or "").strip().lower() in names

    stale = [e for e in rows if (e.get("upload_reason") or "") == "retained_safe_file" and not listed(e)]
    stale.sort(key=lambda e: float(e.get("ts") or 0))
    drop = {id(e) for e in stale[:extra]}
    if drop:
        print(f"[Gateway Proxy] FILE SEND ignores {len(drop)} file(s) kept from an earlier blocked Send", flush=True)
    return [e for e in rows if id(e) not in drop]


def extract_inline_attachment_bytes(raw_text: str) -> tuple[bytes, str, str]:
    """Pull the first inline base64 file/image from a chat Send body."""
    all_inlines = extract_all_inline_attachment_bytes(raw_text)
    if not all_inlines:
        return b"", "", ""
    return all_inlines[0]


def extract_all_inline_attachment_bytes(raw_text: str) -> list[tuple[bytes, str, str]]:
    """Pull ALL inline base64 file/image payloads (Gemini multi-image Send / Claude attachments)."""
    if not raw_text:
        return []
    import base64

    out: list[tuple[bytes, str, str]] = []
    seen: set[str] = set()
    fname_base = extract_attachment_filename_from_send(raw_text) or ""

    # Structured JSON inspection for Claude Web and Anthropic API attachments / content blocks
    try:
        s_data = json.loads(raw_text)
    except Exception:
        s_data = None

    if isinstance(s_data, dict):
        # 1. attachments array (Claude Web in-browser extracted files)
        for att in (s_data.get("attachments") or []):
            if isinstance(att, dict):
                txt = att.get("extracted_content") or att.get("extractedContent") or att.get("content") or att.get("text")
                if isinstance(txt, str) and txt.strip():
                    fname = att.get("file_name") or att.get("fileName") or att.get("name") or att.get("title") or fname_base or "attachment.txt"
                    ctype = att.get("file_type") or att.get("fileType") or att.get("media_type") or "text/plain"
                    doc_bytes = txt.encode("utf-8")
                    sig = f"{fname.lower()}|{len(doc_bytes)}"
                    if sig not in seen:
                        seen.add(sig)
                        out.append((doc_bytes, ctype, fname))

        # 2. files array of dicts (Claude Web / JSON wrappers with one object per file)
        for f in (s_data.get("files") or []):
            if isinstance(f, dict):
                txt = f.get("extracted_content") or f.get("extractedContent") or f.get("content") or f.get("text")
                if isinstance(txt, str) and txt.strip() and not re.fullmatch(r"[A-Za-z0-9+/=\s]{80,}", txt.strip()):
                    fname = f.get("file_name") or f.get("fileName") or f.get("name") or f.get("title") or fname_base or "attachment.txt"
                    ctype = f.get("file_type") or f.get("fileType") or f.get("media_type") or "text/plain"
                    doc_bytes = txt.encode("utf-8")
                    sig = f"{fname.lower()}|{len(doc_bytes)}"
                    if sig not in seen:
                        seen.add(sig)
                        out.append((doc_bytes, ctype, fname))
                blob = f.get("data") or f.get("base64") or f.get("file_data") or f.get("fileData") or ""
                if isinstance(blob, str) and len(blob.strip()) >= 8:
                    try:
                        raw_b64 = blob.split(",", 1)[1] if blob.startswith("data:") and "," in blob else blob
                        raw_b64 = raw_b64.replace("\n", "").replace("\r", "").replace(" ", "")
                        doc_bytes = base64.b64decode(raw_b64, validate=False)
                    except Exception:
                        doc_bytes = b""
                    if doc_bytes:
                        fname = f.get("file_name") or f.get("fileName") or f.get("name") or f.get("title") or fname_base or ""
                        ctype = f.get("file_type") or f.get("fileType") or f.get("media_type") or f.get("mime_type") or "application/octet-stream"
                        sig = _bytes_name_fingerprint(doc_bytes)
                        if sig not in seen:
                            seen.add(sig)
                            out.append((doc_bytes, ctype, fname))

        # 3. content blocks (type: document, image, file)
        blocks = s_data.get("content") or []
        if isinstance(blocks, list):
            for blk in blocks:
                if isinstance(blk, dict) and blk.get("type") in ("document", "file", "image"):
                    src = blk.get("source") or {}
                    stype = src.get("type") if isinstance(src, dict) else ""
                    fname = blk.get("title") or blk.get("name") or blk.get("file_name") or fname_base or "document"
                    if stype == "text" and src.get("data"):
                        doc_bytes = str(src["data"]).encode("utf-8")
                        sig = f"{fname.lower()}|{len(doc_bytes)}"
                        if sig not in seen:
                            seen.add(sig)
                            out.append((doc_bytes, src.get("media_type") or "text/plain", fname))
                    elif stype == "base64" and src.get("data"):
                        try:
                            blob = str(src["data"]).replace("\n", "").replace("\r", "").replace(" ", "")
                            doc_bytes = base64.b64decode(blob, validate=False)
                            sig = _bytes_name_fingerprint(doc_bytes)
                            if sig not in seen and len(doc_bytes) >= 16:
                                seen.add(sig)
                                out.append((doc_bytes, src.get("media_type") or "application/octet-stream", fname))
                        except Exception:
                            pass

    # 1. Claude in-browser extracted_content inside attachments array (regex fallback):
    # attachments: [{"file_name": "x.csv", "extracted_content": "...", "file_type": "text/csv"}]
    for m in re.finditer(
        r'\{[^{}]*?"(?:extracted_content|extractedContent)"\s*:\s*"((?:[^"\\]|\\.)+)"[^{}]*?\}',
        raw_text,
    ):
        block = m.group(0)
        try:
            content_str = json.loads(f'"{m.group(1)}"')
        except Exception:
            content_str = m.group(1).replace("\\n", "\n").replace('\\"', '"')
        if not content_str or len(content_str.strip()) < 2:
            continue
        nm = re.search(r'"(?:file_name|fileName|filename|name|title)"\s*:\s*"([^"]+)"', block)
        fname = _sanitize_upload_filename(nm.group(1).strip()) if nm else ""
        if not fname or not _is_real_user_upload_name(fname):
            fname = fname_base or ""
        tm = re.search(r'"(?:file_type|fileType|content_type|contentType|mime_type|media_type)"\s*:\s*"([^"]+)"', block)
        ctype = tm.group(1).strip() if tm else "text/plain"
        doc_bytes = content_str.encode("utf-8")
        sig = f"{fname.lower()}|{len(doc_bytes)}"
        if sig not in seen:
            seen.add(sig)
            out.append((doc_bytes, ctype, fname))

    # 2. Claude / Anthropic source base64 blocks:
    # {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "..."}, "title": "doc.pdf"}
    for m in re.finditer(
        r'"source"\s*:\s*\{[^{}]*?"(?:data|bytes)"\s*:\s*"([A-Za-z0-9+/=\s\\]{60,})"[^{}]*?\}',
        raw_text,
    ):
        block = m.group(0)
        blob = m.group(1).replace("\\n", "").replace("\\r", "").replace(" ", "")
        try:
            data = base64.b64decode(blob, validate=False)
        except Exception:
            continue
        if len(data) < 32:
            continue
        ctx = raw_text[max(0, m.start() - 150): min(len(raw_text), m.end() + 150)]
        mm = re.search(r'"(?:media_type|mime_type|mediaType)"\s*:\s*"([^"]+)"', block) or re.search(r'"(?:media_type|mime_type|mediaType)"\s*:\s*"([^"]+)"', ctx)
        mime = mm.group(1).strip() if mm else ""
        tm = re.search(r'"(?:title|name|file_name|filename)"\s*:\s*"([^"]+)"', ctx)
        fname = _sanitize_upload_filename(tm.group(1).strip()) if tm else ""
        if not mime:
            if data[:5] == b"%PDF-": mime = "application/pdf"
            elif data[:8] == b"\x89PNG\r\n\x1a\n": mime = "image/png"
            elif data[:3] == b"\xff\xd8\xff": mime = "image/jpeg"
            else: mime = "application/octet-stream"
        ext = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}.get(mime, "bin")
        if not fname or not _is_real_user_upload_name(fname):
            fname = fname_base or ""
            if fname and "." not in fname:
                fname = f"{fname}.{ext}"
            elif not fname:
                fname = ""
        sig = _bytes_name_fingerprint(data)
        if sig not in seen:
            seen.add(sig)
            out.append((data, mime, fname))

    # Prefer structured inline_data / fileData blocks, then generic large base64 fields.
    patterns = (
        r'"(?:inline_data|inlineData|fileData|file_data)"\s*:\s*\{[^}]{0,400}?"(?:mime_type|mimeType|media_type)"\s*:\s*"([^"]+)"[^}]{0,400}?"(?:data|bytes)"\s*:\s*"([A-Za-z0-9+/=\s\\]{80,})"',
        r'"(?:data|bytes|content|image|binary|base64)"\s*:\s*"([A-Za-z0-9+/=\s\\]{200,})"',
    )
    for pi, pat in enumerate(patterns):
        for mi, m in enumerate(re.finditer(pat, raw_text, re.I | re.DOTALL)):
            if pi == 0:
                mime = (m.group(1) or "").strip()
                blob = (m.group(2) or "")
            else:
                mime = ""
                blob = (m.group(1) or "")
                m_mime = re.search(
                    r'"(?:mime_type|mimeType|media_type|content_type)"\s*:\s*"([^"]+)"',
                    raw_text[max(0, m.start() - 180): m.start() + 40],
                    re.I,
                )
                if m_mime:
                    mime = (m_mime.group(1) or "").strip()
            blob = blob.replace("\\n", "").replace("\\r", "").replace(" ", "")
            if len(blob) < 80:
                continue
            # Dedup identical payloads (same image referenced twice).
            sig = blob[:64] + f"|{len(blob)}"
            if sig in seen:
                continue
            try:
                data = base64.b64decode(blob, validate=False)
            except Exception:
                continue
            if len(data) < 32:
                continue
            seen.add(sig)
            if not mime:
                if data[:5] == b"%PDF-":
                    mime = "application/pdf"
                elif data[:2] == b"PK":
                    mime = "application/vnd.openxmlformats-officedocument"
                elif data[:3] == b"\xff\xd8\xff":
                    mime = "image/jpeg"
                elif data[:8] == b"\x89PNG\r\n\x1a\n":
                    mime = "image/png"
                elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
                    mime = "image/webp"
                else:
                    mime = "application/octet-stream"
            ext = {
                "image/jpeg": "jpg",
                "image/png": "png",
                "image/webp": "webp",
                "image/gif": "gif",
                "application/pdf": "pdf",
            }.get(mime.lower().split(";")[0].strip(), "bin")
            fname = fname_base or ""
            if fname and "." not in fname:
                fname = f"{fname}.{ext}"
            out.append((data, mime, fname))
            if len(out) >= _UPLOAD_FILE_QUEUE_MAX:
                return out
        if out and pi == 0:
            # Structured blocks found — don't also re-scan generic fields (duplicates).
            return out
    if not out:
        # Protobuf / Connect-RPC payloads (Claude Web): document body text embedded in protobuf
        try:
            names = [
                n for n in extract_all_attachment_filenames_from_send(raw_text)
                if _is_real_user_upload_name(n)
            ]
            raw_b = raw_text.encode("latin-1", errors="ignore") if isinstance(raw_text, str) else raw_text
            if len(raw_b) >= 8:
                pb_strs = extract_protobuf_strings(raw_b)
                if not pb_strs and isinstance(raw_text, str):
                    pb_strs = extract_protobuf_strings(raw_text.encode("utf-8", errors="surrogateescape"))
                docs = []
                for s in pb_strs:
                    s_clean = (s or "").strip()
                    if _looks_like_document_body_dump(s_clean):
                        docs.append(s_clean)
                for i, s_clean in enumerate(docs):
                    one_name = names[i] if i < len(names) else ""
                    doc_bytes = s_clean.encode("utf-8")
                    ext = one_name.rsplit(".", 1)[-1].lower() if "." in one_name else "txt"
                    ct = "text/plain" if ext in ("txt", "md", "csv", "json", "py") else "application/octet-stream"
                    out.append((doc_bytes, ct, one_name))
        except Exception:
            pass
    return out


def _domain_has_pending_upload_cache(domain: str) -> bool:
    """True when a recent upload is cached for this Target Website family (peek only)."""
    aliases = upload_domain_aliases(domain)
    if not aliases:
        d = _normalize_domain(domain or "")
        aliases = [d] if d else []
    surface = _current_monitor_surface(domain)
    now = time.time()
    with _UPLOAD_FILE_CACHE_LOCK:
        _purge_upload_file_cache()
        for alias in aliases:
            latest = _UPLOAD_FILE_CACHE.get(_upload_cache_key(alias, "latest", surface=surface))
            if (
                latest
                and _entry_matches_surface(latest, surface)
                and (now - float(latest.get("ts") or 0)) <= _UPLOAD_LATEST_MATCH_TTL
            ):
                return True
            for entry in _UPLOAD_FILE_QUEUES.get(_upload_queue_key(alias, surface), []) or []:
                if (
                    _entry_matches_surface(entry, surface)
                    and (now - float(entry.get("ts") or 0)) <= _UPLOAD_LATEST_MATCH_TTL
                ):
                    return True
    return False


def _host_from_url_header(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    try:
        if "://" not in s:
            s = "https://" + s
        return _normalize_domain(urllib.parse.urlparse(s).hostname or "")
    except Exception:
        return ""


_DOMAIN_SET_MEMO: dict = {"key": None, "set": frozenset()}


def _monitored_domain_set():
    """Set view of _cached_domains so suffix lookups stay O(1) with 10k+ targets."""
    src = _cached_domains
    if isinstance(src, (set, frozenset, dict)):
        return src
    key = (id(src), len(src))
    if _DOMAIN_SET_MEMO["key"] != key:
        _DOMAIN_SET_MEMO["set"] = frozenset(src)
        _DOMAIN_SET_MEMO["key"] = key
    return _DOMAIN_SET_MEMO["set"]


def _origin_target(flow: http.HTTPFlow) -> tuple[str, str]:
    """(domain, platform) of the admin Target page that sent this request, via Origin/Referer."""
    for hdr in ("origin", "referer"):
        ref_host = _host_from_url_header(flow.request.headers.get(hdr, "") or "")
        if not ref_host:
            continue
        ok, domain, plat = detect_target(ref_host)
        if ok and domain:
            return domain, plat
    return "", ""


_FILE_STORE_HOST_TOKENS = (
    "usercontent", "blob.core", "storage.googleapis", "amazonaws", "cloudfront", "upload",
    "files", "file.", "cdn", "media", "attachment", "content.", "content-push", "s3.", "r2.", "storage",
    "microsoftpersonalcontent", "sharepoint.com",
)
_RPC_PATH_RE = re.compile(r"^/[a-z0-9_]+(?:\.[a-z0-9_]+)+/[A-Za-z]")


def _sticky_upload_bind_allowed(flow, upload_host: str) -> bool:
    """Only file-storage uploads without a page Referer may borrow the last Target domain."""
    try:
        hdrs = flow.request.headers
        # A Referer/Origin from a non-Target page = another site's upload, never ours.
        for hdr in ("Referer", "Origin", "referer", "origin"):
            if _host_from_url_header(hdrs.get(hdr, "") or ""):
                return False
        ct = (hdrs.get("content-type", "") or "").lower()
        if any(x in ct for x in ("proto", "grpc", "connect+", "x-thrift")):
            return False
        path = (flow.request.path or "").split("?", 1)[0]
        if _RPC_PATH_RE.match(path):
            return False  # gRPC / Connect RPC ("/package.Service/Method") is app traffic
    except Exception:
        return False
    h = (upload_host or "").lower()
    return any(tok in h for tok in _FILE_STORE_HOST_TOKENS)


def _resolve_upload_bind_domain(flow: http.HTTPFlow, upload_host: str) -> str:
    """Map a file-CDN / non-chat host upload to an admin Target Website.

    No product hostname hardcoding — uses Referer/Origin (chat page) or parent
    Target Website that covers this host as a subdomain. Falls back to sticky
    last-monitored domain for this client (CDN uploads often omit Referer).

    MitM map includes Browser Monitor, site Block, AND Apps Monitor domains
    (ChatGPT/Claude/Gemini/Copilot desktop via Guard PROXY) — detect_target hits all.
    """
    # Prefer the page the employee is chatting on.
    for hdr in ("Referer", "Origin", "referer", "origin"):
        ref_host = _host_from_url_header(flow.request.headers.get(hdr, "") or "")
        if not ref_host:
            continue
        ok, domain, _plat = detect_target(ref_host)
        if ok and domain:
            try:
                remember_client_target_domain(get_client_ip(flow), domain, flow=flow)
            except Exception:
                pass
            return domain

    # Copilot desktop: files go to OneDrive (graph createUploadSession → PUT on
    # my.microsoftpersonalcontent.com / <tenant>-my.sharepoint.com) — no Copilot Referer.
    # Bind to the Copilot Chathub Send domain so Send finds the bytes (was "cache miss").
    try:
        _h = _normalize_domain(upload_host or "")
        if _h and (
            _h == "microsoftpersonalcontent.com" or _h.endswith(".microsoftpersonalcontent.com")
            or _h.endswith("-my.sharepoint.com")
        ):
            for _cand in ("substrate.office.com", "copilot.microsoft.com", "copilot.cloud.microsoft"):
                ok_c, dom_c, _p = detect_target(_cand)
                if ok_c and dom_c:
                    remember_client_target_domain(get_client_ip(flow), dom_c, flow=flow)
                    return dom_c
    except Exception:
        pass

    # Upload host itself might be a monitored target or child of one.
    ok, domain, _plat = detect_target(upload_host)
    if ok and domain:
        try:
            remember_client_target_domain(get_client_ip(flow), domain, flow=flow)
        except Exception:
            pass
        return domain

    # Child of a monitored parent (admin added parent only).
    get_target_domains()
    h = _normalize_domain(upload_host or "")
    best = ""
    if h:
        dom_set = _monitored_domain_set()
        labels = h.split(".")
        for i in range(len(labels)):
            cand = ".".join(labels[i:])
            if cand in dom_set:
                best = cand
                break
    if best:
        try:
            remember_client_target_domain(get_client_ip(flow), best, flow=flow)
        except Exception:
            pass
        return best

    # File hosts (ChatGPT and Claude CDNs, or any other upload host) often omit
    # Referer. Bind the bytes to the Target Website this client just used — but only
    # for real file-storage uploads. On a laptop every app is 127.0.0.1, so without
    # this check other apps' traffic (IDE / agent snapshot hosts)
    # became a phantom "attachment" on the next ChatGPT Send (2 file rows, wrong scan).
    if not _sticky_upload_bind_allowed(flow, upload_host):
        return ""
    try:
        sticky = lookup_client_target_domain(get_client_ip(flow), flow=flow)
        if sticky:
            return sticky
    except Exception:
        pass
    return ""


def _sticky_flow_coords(flow) -> tuple[int, str]:
    """Client ephemeral port + mitm conn id for this flow (0 / '' when unknown)."""
    port = 0
    conn_id = ""
    if flow is None:
        return 0, ""
    try:
        peer = flow.client_conn.peername
        port = int(peer[1])
    except Exception:
        port = 0
    try:
        conn_id = str(getattr(flow.client_conn, "id", "") or "")
    except Exception:
        conn_id = ""
    if not conn_id:
        try:
            from extract_office_backend import _client_ua_tls
            conn_id = str(getattr(_client_ua_tls, "conn_id", "") or "")
            if not port:
                port = int(getattr(_client_ua_tls, "port", 0) or 0)
        except Exception:
            pass
    return port, conn_id


def _sticky_key_variants(client_ip: str, flow=None) -> list[str]:
    """Most-specific sticky keys first: conn → port → bare IP."""
    ip = (client_ip or "").strip()
    if not ip or ip in ("-", "unknown"):
        return []
    port, conn_id = _sticky_flow_coords(flow)
    keys: list[str] = []
    if conn_id:
        keys.append(f"{ip}|c:{conn_id}")
    if port > 0:
        keys.append(f"{ip}|p:{port}")
    keys.append(ip)
    return keys


def _sticky_prune_ring(ring: list, now: float) -> list:
    out = []
    for item in ring or []:
        if not isinstance(item, dict):
            continue
        try:
            ts = float(item.get("ts") or 0)
        except Exception:
            continue
        if now - ts > _CLIENT_TARGET_STICKY_TTL:
            continue
        d = _normalize_domain(str(item.get("domain") or ""))
        if not d:
            continue
        out.append({"domain": d, "ts": ts, "port": int(item.get("port") or 0), "conn_id": str(item.get("conn_id") or "")})
    if len(out) > _CLIENT_TARGET_STICKY_RING:
        out = out[-_CLIENT_TARGET_STICKY_RING:]
    return out


def remember_client_target_domain(client_ip: str, domain: str, flow=None) -> None:
    """Remember which Target Website this client is actively using (for CDN bind).

    Endpoint Guard (laptop) peers are almost always 127.0.0.1 / ::1 — sticky must
    still bind Referer-less CDN PUTs, but MUST NOT last-wins across parallel AI sites.
    Stores a per-key ring (conn / port / IP) so lookup can refuse ambiguous IP guesses.
    """
    ip = (client_ip or "").strip()
    d = _normalize_domain(domain or "")
    if not ip or not d or ip in ("-", "unknown"):
        return
    port, conn_id = _sticky_flow_coords(flow)
    now = time.time()
    entry = {"domain": d, "ts": now, "port": port, "conn_id": conn_id}
    keys = _sticky_key_variants(ip, flow)
    if not keys:
        return
    with _CLIENT_TARGET_STICKY_LOCK:
        for key in keys:
            ring = _sticky_prune_ring(list(_CLIENT_TARGET_STICKY.get(key) or []), now)
            if ring and str(ring[-1].get("domain") or "") == d:
                ring[-1] = entry
            else:
                ring.append(entry)
            _CLIENT_TARGET_STICKY[key] = _sticky_prune_ring(ring, now)
        if len(_CLIENT_TARGET_STICKY) > 4000:
            dead = [k for k, ring in _CLIENT_TARGET_STICKY.items() if not _sticky_prune_ring(list(ring or []), now)]
            for k in dead:
                _CLIENT_TARGET_STICKY.pop(k, None)


def lookup_client_target_domain(client_ip: str, flow=None) -> str:
    """Return sticky Target Website for this client, or ''.

    Prefer conn/port match. Bare-IP fallback only when a single Target family is
    active recently — parallel ChatGPT+Claude on 127.0.0.1 returns '' instead of
    cross-binding the wrong CDN upload.
    """
    ip = (client_ip or "").strip()
    if not ip:
        return ""
    keys = _sticky_key_variants(ip, flow)
    now = time.time()
    with _CLIENT_TARGET_STICKY_LOCK:
        # 1) Exact conn / port — unambiguous for this TCP client.
        for key in keys:
            if key == ip:
                continue
            ring = _sticky_prune_ring(list(_CLIENT_TARGET_STICKY.get(key) or []), now)
            _CLIENT_TARGET_STICKY[key] = ring
            if ring:
                return str(ring[-1].get("domain") or "")

        # 2) IP-level ring: safe only when not multi-site ambiguous.
        ring = _sticky_prune_ring(list(_CLIENT_TARGET_STICKY.get(ip) or []), now)
        _CLIENT_TARGET_STICKY[ip] = ring
        if not ring:
            return ""
        recent = [r for r in ring if now - float(r.get("ts") or 0) <= _CLIENT_TARGET_STICKY_AMBIGUOUS_S]
        if not recent:
            recent = ring[-1:]
        domains = []
        for r in recent:
            d = str(r.get("domain") or "")
            if d and d not in domains:
                domains.append(d)
        if len(domains) == 1:
            return domains[0]
        # Multiple Targets active on this laptop IP → do not guess.
        return ""


_FILE_SEND_BLOCK_LOCK = threading.Lock()
_FILE_SEND_BLOCKS: dict[str, dict] = {}
# A Blocked/Redacted file stays in the composer until the user removes it, and its bytes
# are not re-cached after a full stop. 90s let the same file go out on a later Send
# (pressing Send again after a while). Keep the memory for the whole composer session.
_FILE_SEND_BLOCK_TTL = 30 * 60.0


def _file_send_block_key(domain: str) -> str:
    d = (domain or "").strip().lower()
    if not d:
        return ""
    return f"{d}|{_current_monitor_surface(d)}"


def remember_file_send_block(
    domain: str,
    *,
    names: list[str] | tuple[str, ...] = (),
    ids: list[str] | tuple[str, ...] = (),
    message: str = "",
) -> None:
    """Remember a file-rule BLOCK so a second Copilot socket cannot retry the same Send.

    Keyed by domain + monitor surface so desktop Copilot blocks never replay on
    browser Copilot tabs (shared sydney/substrate hosts).
    """
    key = _file_send_block_key(domain)
    if not key:
        return
    with _FILE_SEND_BLOCK_LOCK:
        prev = _FILE_SEND_BLOCKS.get(key) or {}
        nset = set(prev.get("names") or [])
        iset = set(prev.get("ids") or [])
        for n in names:
            nn = (n or "").strip().lower()
            if nn and not _is_fake_upload_name(nn):
                nset.add(nn)
        for i in ids:
            ii = str(i or "").strip().lower()
            if ii:
                iset.add(ii)
        _FILE_SEND_BLOCKS[key] = {
            "ts": time.time(),
            "names": nset,
            "ids": iset,
            "msg": (message or prev.get("msg") or "").strip(),
        }


def forget_file_send_block_name(domain: str, name: str) -> None:
    """A fresh upload with this name is a new file: judge it on its own bytes."""
    key = _file_send_block_key(domain)
    n = (name or "").strip().lower()
    if not key or not n:
        return
    with _FILE_SEND_BLOCK_LOCK:
        rec = _FILE_SEND_BLOCKS.get(key)
        if rec and n in (rec.get("names") or set()):
            rec["names"] = {x for x in rec["names"] if x != n}
            print(f"[Gateway Proxy] FILE BLOCK MEMORY cleared for new upload | {key} | {name}")


def file_send_block_matches(domain: str, raw_text: str) -> str:
    """Block message if this Send retries files that just failed a Guard rule."""
    key = _file_send_block_key(domain)
    if not key:
        return ""
    now = time.time()
    with _FILE_SEND_BLOCK_LOCK:
        rec = _FILE_SEND_BLOCKS.get(key)
        if not rec:
            return ""
        if now - float(rec.get("ts") or 0) > _FILE_SEND_BLOCK_TTL:
            _FILE_SEND_BLOCKS.pop(key, None)
            return ""
        body = (raw_text or "").lower()
        if not body:
            return ""
        for fid in rec.get("ids") or []:
            if fid and fid in body:
                return rec.get("msg") or "This request was blocked by YP-Raksha."
        # Never by file NAME: every upload is judged fresh on its own bytes. Only the exact
        # same upload (same file id, still in the composer) is held without new bytes.
    return ""


def _file_policy_applies_on_send(
    path: str,
    raw_text: str,
    raw_bytes: bytes = b"",
    *,
    domain: str = "",
    host: str = "",
) -> bool:
    """File extract + Guard Rules on finished chat Send — ANY admin-monitored domain.

    Not ChatGPT-only: known platform shapes OR attachment markers OR pending upload
    cache for this Target Website family.
    """
    path_l = (path or "").lower().split("?", 1)[0]
    if _path_has_ignore_pattern(path_l) or is_noise(path_l, raw_text or ""):
        return False
    if "/realtime" in path_l:
        return False
    if _is_gateway_inject_frame(raw_text or ""):
        return False
    if _is_typing_or_draft_path(path_l, raw_text or ""):
        return False
    # Upload URLs are not chat Sends — skip file policy.
    if _path_looks_like_upload(path_l):
        return False

    body = raw_text or ""
    has_file = (
        _send_carries_attachment(body)
        or messages_parts_carries_file(body)
        or chat_carries_attachment(body)
        or event_send_carries_binary_attach(body)
    )
    confident = _is_confident_chat_send(path, raw_text, raw_bytes) or _copilot_frame_is_user_send(body)
    chatish = (
        confident
        or is_chat_path(path, host, body)
        or _path_has_chat_marker(path)
    )
    # Long-lived Copilot WS URL is always /c/api/chat — path chatish is not a Send.
    if _is_persistent_chat_websocket(path) and ("\x1e" in body or '"target":' in body.lower() or '"invocationid"' in body.lower()) and not confident:
        chatish = False

    # Pure file-API picks (/files, /upload, …) wait for a later chat Send.
    # Exception: custom AIs that POST file+prompt on the same upload URL.
    if _path_looks_like_upload(path) and not (confident or (has_file and chatish)):
        return False

    finished = _is_finished_user_file_send(path, raw_text, raw_bytes, host or domain)

    target_dom = domain or host or ""
    has_pending = bool(target_dom and _domain_has_pending_upload_cache(target_dom))

    # Attachment markers or pending upload cache → scan only on a finished Send. Attach/create-file wait.
    if (has_file or has_pending) and chatish:
        return finished

    # A pure text chat Send (has_file == False and no pending upload) MUST NEVER be treated as a file upload.
    return False


_SEND_COPY_SUFFIX_RE = re.compile(r"\s*(?:\(\d{1,3}\)|_\d{1,3}_)$")


def _send_name_key(name: str) -> tuple[str, str]:
    """(stem, extension) for comparing a cached name with a Send name ("X.pdf" == "X(4).pdf")."""
    n = " ".join((name or "").replace("\\", "/").rsplit("/", 1)[-1].split()).lower()
    stem, dot, ext = n.rpartition(".")
    if not dot:
        stem, ext = n, ""
    return _SEND_COPY_SUFFIX_RE.sub("", stem).strip(), ext


_INVENTED_UPLOAD_NAME_RE = re.compile(r"^(?:document|image|attachment|file|audio|video|photo|picture|upload)(?:\.\w{1,8})?$", re.I)


def _has_own_upload_name(entry: dict) -> bool:
    """True when the cached name came from the user, not from Guard ("document.txt", "image.png")."""
    name = (entry.get("file_name") or "").strip()
    return bool(name) and not _needs_real_upload_filename(name) and not _INVENTED_UPLOAD_NAME_RE.match(name)


def _send_declared_files(active_text: str) -> list[tuple[str, int]]:
    """(name, size) of every file this Send names; size 0 when the site does not send it."""
    out: dict[str, int] = {}
    try:
        for n in extract_all_attachment_filenames_from_send(active_text or ""):
            if n and _is_real_user_upload_name(n):
                out.setdefault(n, 0)
    except Exception:
        pass

    def _walk(o, depth: int = 0) -> None:
        if depth > 12:
            return
        if isinstance(o, dict):
            name = next((o[k] for k in _NAME_KEYS if isinstance(o.get(k), str) and o.get(k)), "")
            size = 0
            for k in _SIZE_KEYS:
                v = o.get(k)
                if isinstance(v, (int, str)) and not isinstance(v, bool) and str(v).isdigit():
                    size = int(v)
                    break
            if name and size > 0 and _is_real_user_upload_name(name):
                out[name] = size
            for v in o.values():
                if isinstance(v, (dict, list)):
                    _walk(v, depth + 1)
        elif isinstance(o, list):
            for v in o:
                _walk(v, depth + 1)

    try:
        _walk(json.loads(active_text or ""))
    except Exception:
        pass
    return list(out.items())


def _entry_is_other_file(entry: dict, declared: list[tuple[str, int]], send_fids: list[str]) -> bool:
    """True when cached bytes are provably NOT one of the files this Send names.

    "Newest cached upload" is only a fallback for nameless wires. Without this check a clean
    file held back from an earlier blocked Send was scanned in place of a new attachment whose
    upload was not captured, and the new file was logged Allowed without being read.
    """
    fid = (entry.get("file_id") or "").strip()
    bare = fid[5:] if fid.startswith("file-") else fid
    if bare and any(bare == (f[5:] if f.startswith("file-") else f) for f in send_fids or []):
        return False
    retained = (entry.get("upload_reason") or "") == "retained_safe_file"
    if not declared:
        return bool(retained and bare and send_fids)
    raw = entry.get("raw_bytes") or b""
    raw = bytes(raw) if isinstance(raw, (bytes, bytearray)) else b""
    name = (entry.get("file_name") or "").strip()
    real = _has_own_upload_name(entry)
    images = {"png", "jpg", "jpeg", "webp", "heic", "heif", "gif", "avif", "bmp", "tif", "tiff"}
    if name:
        stem, ext = _send_name_key(name)
        for dn, _size in declared:
            ds, de = _send_name_key(dn)
            if ds == stem and (de == ext or (de in images and ext in images)):
                return False
    # A held file from the previous Send must not join this Send just because
    # some other declared file happens to have the same byte size.
    if retained:
        return True
    if raw and any(size == len(raw) for _n, size in declared):
        return False
    if raw and not any(_name_matches_sniffed_type(dn, raw) for dn, _s in declared):
        # Sites re-encode pictures, so one image type standing in for another is fine.
        is_img = raw[:3] == b"\xff\xd8\xff" or raw[:4] in (b"\x89PNG", b"GIF8") or raw[8:12] == b"WEBP"
        return not (is_img and any(_send_name_key(dn)[1] in images for dn, _s in declared))
    return real and all(size > 0 for _n, size in declared)


def _entry_matches_send_identity(
    entry: dict,
    declared: list[tuple[str, int]],
    send_fids: list[str],
) -> bool:
    """True when this cache row is one of the files the Send named (id, name, or size)."""
    send_bares = {(f[5:] if str(f).startswith("file-") else str(f)) for f in (send_fids or []) if f}
    ids = [str(entry.get("file_id") or "").strip()]
    ids.extend(str(x).strip() for x in (entry.get("file_ids") or []) if str(x).strip())
    for fid in ids:
        if not fid:
            continue
        bare = fid[5:] if fid.startswith("file-") else fid
        if bare and bare in send_bares:
            return True
    name = (entry.get("file_name") or "").strip()
    images = {"png", "jpg", "jpeg", "webp", "heic", "heif", "gif", "avif", "bmp", "tif", "tiff"}
    if name and declared:
        stem, ext = _send_name_key(name)
        for dn, _size in declared:
            ds, de = _send_name_key(dn)
            if ds == stem and (de == ext or not de or not ext or (de in images and ext in images)):
                return True
    raw = entry.get("raw_bytes") or b""
    raw = bytes(raw) if isinstance(raw, (bytes, bytearray)) else b""
    retained = (entry.get("upload_reason") or "") == "retained_safe_file"
    # Size match re-binds a held file only when this Send is retrying that file.
    # A new upload on the next Send must not pull the previous held file by size.
    if raw and declared and any(size > 0 and size == len(raw) for _n, size in declared):
        if not retained or not declared_names_conflict_with_retained(entry, declared):
            return True
    return False


def declared_names_conflict_with_retained(entry: dict, declared: list[tuple[str, int]]) -> bool:
    """True when this Send names real files and none of those names is the held file."""
    held = (entry.get("file_name") or "").strip()
    if not held or not declared:
        return False
    held_stem, held_ext = _send_name_key(held)
    named = False
    for dn, _size in declared:
        if not _is_real_user_upload_name(dn):
            continue
        named = True
        ds, de = _send_name_key(dn)
        if ds == held_stem and (de == held_ext or not de or not held_ext):
            return False
    return named


def _current_send_burst_uids(
    entries: list[dict],
    declared: list[tuple[str, int]],
    send_fids: list[str],
    now: float | None = None,
) -> set[str]:
    """UIDs of the newest multi-file attach burst when THIS Send names one of those files.

    ChatGPT often lists only the first attachment. A PDF/ZIP/Office sibling in the same
    burst is still THIS Send's file and must stay in extract + Guard Rules.
    """
    now = time.time() if now is None else float(now)
    ttl = float(globals().get("_UPLOAD_LATEST_MATCH_TTL") or _UPLOAD_MULTI_BURST_WINDOW)
    recent = []
    for e in entries or []:
        age = now - float(e.get("ts") or 0)
        if age > ttl:
            continue
        raw = e.get("raw_bytes") or b""
        raw_n = len(raw) if isinstance(raw, (bytes, bytearray)) else 0
        if raw_n < 1 and not _is_real_user_upload_name((e.get("file_name") or "").strip()):
            continue
        recent.append(e)
    burst = newest_contiguous_upload_burst(
        recent,
        gap_s=_UPLOAD_MULTI_BURST_WINDOW,
        max_files=int(_UPLOAD_FILE_QUEUE_MAX or 5000),
    )
    substantial = [
        e for e in burst
        if len(e.get("raw_bytes") or b"") >= 1
        or _is_real_user_upload_name((e.get("file_name") or "").strip())
    ]
    if len(substantial) <= 1:
        return set()
    if declared or send_fids:
        if not any(_entry_matches_send_identity(e, declared, send_fids) for e in substantial):
            return set()
    return {str(e.get("cache_uid") or id(e)) for e in substantial}


def _keep_send_queue_entry(
    entry: dict,
    declared: list[tuple[str, int]],
    send_fids: list[str],
    burst_uids: set[str] | None = None,
) -> bool:
    """Keep THIS Send's queued upload, including mixed-type burst siblings.

    Type mismatch vs a single declared .txt must not drop a PDF/ZIP/image from the
    same attach. Retained leftovers from an earlier blocked Send still need an
    id/name/size match so a new file is never skipped.
    """
    uid = str(entry.get("cache_uid") or id(entry))
    in_burst = bool(burst_uids) and uid in burst_uids
    retained = (entry.get("upload_reason") or "") == "retained_safe_file"
    if retained:
        # Held leftovers join this Send only when the Send still names that file.
        # A later attach of different files must not inherit the previous Send.
        if declared or send_fids:
            return _entry_matches_send_identity(entry, declared, send_fids)
        return not in_burst
    if in_burst:
        return True
    return not _entry_is_other_file(entry, declared, send_fids)


# Which chat a request belongs to, read from its URL: /conversations/<id>/…, /chat/<id>/…
_CHAT_SCOPE_RE = re.compile(
    r"/[a-z_-]*(?:conversation|chat|thread)[a-z_-]*/([A-Za-z0-9][A-Za-z0-9_-]{15,})(?:[/?#]|$)", re.I
)
_request_scope = threading.local()


def chat_scope_from_path(path: str) -> str:
    for m in _CHAT_SCOPE_RE.finditer((path or "").split("?", 1)[0]):
        if any(c.isdigit() for c in m.group(1)):
            return m.group(1).lower()
    return ""


def set_request_chat_scope(path: str) -> None:
    """Remember the chat of the request this thread is handling ('' when its URL names none)."""
    _request_scope.chat = chat_scope_from_path(path)


def current_chat_scope() -> str:
    return str(getattr(_request_scope, "chat", "") or "")


def _drop_other_chat_uploads(found: list[dict], send_fids: list[str], expected_n: int) -> tuple[list[dict], list[dict]]:
    """(files of this Send, files attached in another chat).

    A file is moved out only when its own upload URL named a different chat, the Send does not
    list its id, and the files that stay still cover what the Send declares. Otherwise it is
    kept: checking one file too many is safe, missing one is not.
    """
    scope = current_chat_scope()
    if not scope or len(found) < 2:
        return found, []
    ids = {f.removeprefix("file-") for f in send_fids or []}

    def _other(e: dict) -> bool:
        theirs = str(e.get("chat_scope") or "")
        own = {str(i or "").removeprefix("file-") for i in [e.get("file_id"), *(e.get("file_ids") or [])]}
        return bool(theirs) and theirs != scope and not (own & ids)

    other = [e for e in found if _other(e)]
    mine = [e for e in found if not _other(e)]
    if not other or len(mine) < max(1, expected_n):
        return found, []
    return mine, other


def take_all_cached_uploads_for_send(
    domain: str,
    raw_text: str = "",
    *,
    allow_latest: bool = False,
) -> list[dict]:
    """Pop all matching cached uploads for this chat Send (one log row per file on Send)."""
    aliases = upload_domain_aliases(domain)
    surface = _current_monitor_surface(domain)
    found: list[dict] = []
    seen_uids: set[str] = set()

    def add_entry(entry: dict) -> None:
        if not _entry_matches_surface(entry, surface):
            return
        uid = entry.get("cache_uid") or str(id(entry))
        if uid in seen_uids:
            return
        # Prefer registry / pending name over cached "attachment" placeholder.
        # Do NOT peek the same latest pending onto every row (multi-file bug).
        cur = (entry.get("file_name") or "").strip()
        if _is_desktop_ide_config_noise(cur):
            return
        fid = (entry.get("file_id") or "").strip()
        if _needs_real_upload_filename(cur):
            remembered = lookup_upload_filename(fid) if fid else ""
            if not remembered:
                raw = entry.get("raw_bytes") or b""
                if isinstance(raw, (bytes, bytearray)) and raw:
                    remembered = lookup_upload_name_by_bytes(bytes(raw))
            if remembered:
                entry["file_name"] = remembered
        seen_uids.add(uid)
        found.append(entry)

    active_text = _isolate_active_send_message(raw_text or "")
    declared = _send_declared_files(active_text)

    with _UPLOAD_FILE_CACHE_LOCK:
        _purge_upload_file_cache()
        send_fids = _extract_file_ids_from_chat(active_text)
        for fid in send_fids:
            alt_fid = fid[5:] if fid.startswith("file-") else f"file-{fid}"
            for alias in aliases:
                matched_entry = None
                for key in (
                    _upload_cache_key(alias, "id", fid, surface=surface),
                    _upload_cache_key(alias, "id", alt_fid, surface=surface),
                ):
                    if key in _UPLOAD_FILE_CACHE:
                        matched_entry = _UPLOAD_FILE_CACHE.pop(key)
                        break
                if not matched_entry:
                    qkey = _upload_queue_key(alias, surface)
                    for qe in _UPLOAD_FILE_QUEUES.get(qkey, []):
                        q_fid = (qe.get("file_id") or "").strip()
                        if q_fid and (q_fid == fid or q_fid == alt_fid):
                            matched_entry = qe
                            break
                if matched_entry:
                    add_entry(matched_entry)
                    _remove_cache_keys_for_entry(matched_entry, aliases)

        # Fall back to recent queue entries only for unmatched THIS-Send file ids —
        # never dump every file uploaded in the last 2 minutes onto one Send.
        target_fids = len(send_fids) if send_fids else 0
        if target_fids > len(found):
            now = time.time()
            need = target_fids - len(found)
            anchor_ts = max((float(e.get("ts") or 0) for e in found), default=0.0)
            burst_w = _UPLOAD_MULTI_BURST_WINDOW if target_fids > 1 else _UPLOAD_BURST_WINDOW
            for alias in aliases:
                if len(found) >= target_fids:
                    break
                qkey = _upload_queue_key(alias, surface)
                q_entries = list(_UPLOAD_FILE_QUEUES.get(qkey, []))
                q_entries.sort(key=lambda x: float(x.get("ts") or 0), reverse=True)
                burst_uids = _current_send_burst_uids(list(found) + q_entries, declared, send_fids, now)
                for qe in q_entries:
                    if len(found) >= target_fids:
                        break
                    if not _keep_send_queue_entry(qe, declared, send_fids, burst_uids):
                        continue
                    age = now - float(qe.get("ts") or 0)
                    if age > _UPLOAD_LATEST_MATCH_TTL:
                        continue
                    ets = float(qe.get("ts") or 0)
                    if found and anchor_ts > 0 and abs(anchor_ts - ets) > burst_w:
                        continue
                    if not found and need <= 1:
                        # Under-counted Send (1 id) while several siblings uploaded: keep the burst.
                        burst = newest_contiguous_upload_burst(
                            q_entries, gap_s=_UPLOAD_MULTI_BURST_WINDOW,
                            max_files=int(_UPLOAD_FILE_QUEUE_MAX or 5000),
                        )
                        siblings = [
                            e for e in burst
                            if (e.get("cache_uid") or "") not in seen_uids
                            and _keep_send_queue_entry(e, declared, send_fids, burst_uids)
                            and (len(e.get("raw_bytes") or b"") >= 1 or _is_real_user_upload_name((e.get("file_name") or "").strip()))
                        ]
                        if len(siblings) > 1:
                            for be in siblings:
                                add_entry(be)
                                _remove_cache_keys_for_entry(be, aliases)
                            break
                        add_entry(qe)
                        _remove_cache_keys_for_entry(qe, aliases)
                        break
                    if found:
                        add_entry(qe)
                        _remove_cache_keys_for_entry(qe, aliases)
                    elif need > 1 and abs(float(q_entries[0].get("ts") or 0) - ets) <= burst_w:
                        add_entry(qe)
                        _remove_cache_keys_for_entry(qe, aliases)
        for m in re.finditer(
            r'["\'](?:file_name|fileName|filename|name|title)["\']\s*:\s*["\']([^"\']+)["\']',
            active_text or "",
        ):
            name = m.group(1).strip()
            name_l = name.lower()
            if (
                not name_l
                or name_l in ("attachment", "file", "document", "untitled")
                or _is_fake_upload_name(name)
                or not _is_real_user_upload_name(name)
            ):
                continue
            for alias in aliases:
                key = _upload_cache_key(alias, "name", name_l, surface=surface)
                if key in _UPLOAD_FILE_CACHE:
                    entry = _UPLOAD_FILE_CACHE.pop(key)
                    add_entry(entry)
                    _remove_cache_keys_for_entry(entry, aliases)

        for ext_name in extract_all_attachment_filenames_from_send(raw_text or ""):
            name_l = ext_name.strip().lower()
            if (
                not name_l
                or name_l in ("attachment", "file", "document", "untitled")
                or _is_fake_upload_name(ext_name)
                or not _is_real_user_upload_name(ext_name)
            ):
                continue
            for alias in aliases:
                key = _upload_cache_key(alias, "name", name_l, surface=surface)
                if key in _UPLOAD_FILE_CACHE:
                    entry = _UPLOAD_FILE_CACHE.pop(key)
                    add_entry(entry)
                    _remove_cache_keys_for_entry(entry, aliases)

        expected_n = 0
        try:
            expected_n = _expected_send_attachment_count(active_text)
        except Exception:
            expected_n = 0

        # How many files this Send already bound by id/name (before allow_latest).
        matched_before_latest = len(found)
        # Anchor burst around the newest already-matched file (same multi-select).
        anchor_ts = max((float(e.get("ts") or 0) for e in found), default=0.0)
        # Multi-file or unknown: use wider burst so all siblings from one attach land together.
        burst_w = (
            _UPLOAD_MULTI_BURST_WINDOW
            if expected_n > 1 or matched_before_latest > 1
            else _UPLOAD_BURST_WINDOW
        )

        # Enter latest/queue pull when under-filled OR when wire claims 0/1 file —
        # ChatGPT desktop often reports 1 id while N Azure PUTs are already queued.
        # True single-file: contiguous burst size stays 1 (no sibling add).
        if allow_latest and (
            expected_n == 0
            or expected_n <= 1
            or len(found) < expected_n
            or matched_before_latest == 0
        ):
            now = time.time()
            for alias in aliases:
                qkey = _upload_queue_key(alias, surface)
                q_raw = list(_UPLOAD_FILE_QUEUES.get(qkey, []))
                burst_uids = _current_send_burst_uids(list(found) + q_raw, declared, send_fids, now)
                q_entries = [
                    e for e in q_raw
                    if _keep_send_queue_entry(e, declared, send_fids, burst_uids)
                ]
                q_entries.sort(key=lambda x: float(x.get("ts") or 0), reverse=True)
                # ChatGPT desktop / CDN: Send often under-counts (expected_n=1 while N
                # Azure PUTs already queued). Peek contiguous high-evidence burst first
                # so we never hard-stop at expected_n and drop siblings.
                _peek_burst = newest_contiguous_upload_burst(
                    [
                        e for e in (list(found) + q_entries)
                        if (now - float(e.get("ts") or 0)) <= _UPLOAD_LATEST_MATCH_TTL
                        and (
                            _upload_evidence(e) >= 1
                            or len(e.get("raw_bytes") or b"") >= 1
                        )
                    ],
                    gap_s=_UPLOAD_MULTI_BURST_WINDOW,
                    max_files=int(_UPLOAD_FILE_QUEUE_MAX or 5000),
                )
                _burst_n = len(_peek_burst)
                for entry in q_entries:
                    # Prefer Send-declared count, but expand to full contiguous burst when
                    # wire under-reports (1 name/id vs many queued uploads).
                    if expected_n > 0:
                        limit = max(expected_n, matched_before_latest, _burst_n)
                    else:
                        limit = float("inf")
                    if len(found) >= max(limit, 1):
                        break
                    age = now - float(entry.get("ts") or 0)
                    ets = float(entry.get("ts") or 0)
                    if matched_before_latest > 0 and anchor_ts > 0:
                        # Only siblings from the same attach burst — NOT every file in 15m cache.
                        # Use multi window whenever queue already shows >1 files (under-count).
                        _sib_w = (
                            _UPLOAD_MULTI_BURST_WINDOW
                            if _burst_n > 1 or expected_n > 1 or matched_before_latest > 1
                            else burst_w
                        )
                        if abs(anchor_ts - ets) > _sib_w:
                            continue
                    else:
                        # No id/name hit: collect the newest attach burst (all siblings).
                        if age > _UPLOAD_LATEST_MATCH_TTL:
                            continue
                        if found and abs(float(found[0].get("ts") or 0) - ets) > _UPLOAD_MULTI_BURST_WINDOW:
                            continue
                        # Skip opaque empty/noise blobs when we already have real files
                        if found and _upload_evidence(entry) < 1:
                            continue
                    add_entry(entry)
                    _remove_cache_keys_for_entry(entry, aliases)
                    # Unknown count: keep collecting burst siblings (do NOT stop at 1).
                    if expected_n <= 0 and matched_before_latest == 0:
                        continue
                if qkey in _UPLOAD_FILE_QUEUES:
                    _UPLOAD_FILE_QUEUES[qkey] = [
                        e for e in _UPLOAD_FILE_QUEUES[qkey]
                        if e.get("cache_uid") not in seen_uids
                    ]
                if not found:
                    latest = _UPLOAD_FILE_CACHE.get(_upload_cache_key(alias, "latest", surface=surface))
                    if (
                        latest
                        and _entry_matches_surface(latest, surface)
                        and _keep_send_queue_entry(
                            latest,
                            declared,
                            send_fids,
                            _current_send_burst_uids(
                                list(found) + list(_UPLOAD_FILE_QUEUES.get(qkey, [])) + [latest],
                                declared,
                                send_fids,
                                now,
                            ),
                        )
                        and (now - float(latest.get("ts") or 0)) <= _UPLOAD_LATEST_MATCH_TTL
                    ):
                        add_entry(latest)
                        _remove_cache_keys_for_entry(latest, aliases)
        # Cap carefully: never drop high-evidence siblings when site under-counts.
        # Tiny files (csv/json/txt under 32 bytes) are real attachments. Cap by real
        # bytes in this attach burst, never by the old 32-byte floor.
        byte_found = [e for e in found if len(e.get("raw_bytes") or b"") >= 1]
        if expected_n > 0 and len(byte_found) > expected_n:
            byte_found.sort(key=lambda x: float(x.get("ts") or 0), reverse=True)
            newest = float(byte_found[0].get("ts") or 0)
            burst = [
                e for e in byte_found
                if newest - float(e.get("ts") or 0) <= _UPLOAD_MULTI_BURST_WINDOW
            ]
            found = sorted(burst if len(burst) > expected_n else byte_found[:expected_n], key=lambda x: float(x.get("ts") or 0))
        elif expected_n > 0 and len(found) > expected_n:
            found.sort(
                key=lambda x: (len(x.get("raw_bytes") or b"") >= 1, float(x.get("ts") or 0)),
                reverse=True,
            )
            found = found[:expected_n]
        elif expected_n <= 0 and matched_before_latest == 0 and len(found) > 1:
            # Unknown count: keep the newest attach burst of real files (not old cache dump).
            found.sort(key=lambda x: float(x.get("ts") or 0), reverse=True)
            newest = float(found[0].get("ts") or 0)
            burst = [
                e for e in found
                if newest - float(e.get("ts") or 0) <= _UPLOAD_MULTI_BURST_WINDOW
                and (_upload_evidence(e) >= 1 or len(e.get("raw_bytes") or b"") >= 32)
            ]
            found = burst if burst else found[:1]
        found, other_chat = _drop_other_chat_uploads(found, send_fids, expected_n)
        if other_chat:
            # Still attached over there: keep them for that chat's own Send.
            waiting = _UPLOAD_FILE_QUEUES.setdefault(_upload_queue_key(aliases[0] if aliases else domain, surface), [])
            have = {e.get("cache_uid") for e in waiting}
            waiting.extend(e for e in other_chat if e.get("cache_uid") not in have)
            print(
                f"[Gateway Proxy] FILE of another chat left out | {domain} | "
                + ", ".join(str(e.get("file_name") or "attachment") for e in other_chat)
            )
    return _dedupe_cached_uploads_by_bytes(found)



# Uploads whose body is still arriving at Guard: flow id -> (site, started). A Send waits for
# these however long they take (GB files, many files, slow links) instead of failing after 5 s.
_UPLOADS_IN_FLIGHT: dict[str, tuple[str, float]] = {}
_UPLOADS_IN_FLIGHT_LOCK = threading.Lock()
_UPLOAD_IN_FLIGHT_MAX_SEC = 6 * 3600.0  # only drops entries whose end was never reported


def note_upload_started(flow_id: str, domain: str) -> None:
    if flow_id and domain:
        with _UPLOADS_IN_FLIGHT_LOCK:
            _UPLOADS_IN_FLIGHT[flow_id] = (_host_key(domain), time.time())


def note_upload_finished(flow_id: str) -> None:
    with _UPLOADS_IN_FLIGHT_LOCK:
        _UPLOADS_IN_FLIGHT.pop(flow_id, None)


def uploads_in_flight(domain: str) -> int:
    with _UPLOADS_IN_FLIGHT_LOCK:
        if not _UPLOADS_IN_FLIGHT:
            return 0
        now = time.time()
        for k in [k for k, v in _UPLOADS_IN_FLIGHT.items() if now - v[1] > _UPLOAD_IN_FLIGHT_MAX_SEC]:
            _UPLOADS_IN_FLIGHT.pop(k, None)
        hosts = [v[0] for v in _UPLOADS_IN_FLIGHT.values()]
    family = {_host_key(a) for a in (upload_domain_aliases(domain) or [])} | {_host_key(domain)}
    return sum(1 for h in hosts if h in family)


def wait_for_cached_uploads_for_send(
    domain: str,
    raw_text: str = "",
    *,
    expected_n: int = 0,
    have: list[dict] | None = None,
    retries: int = 20,
    delay: float = 0.25,
) -> list[dict]:
    """Poll upload cache until THIS Send's bytes arrive (CDN race on any site/app).

    Large / multi-file PUTs often finish a beat after the chat Send. Waiting here
    keeps extract→rules→server order without false 'content not captured' VF.
    Does not pull sticky prior-Send leftovers (allow_latest fences still apply).
    """
    found = list(have or [])
    try:
        want = int(expected_n or 0)
    except Exception:
        want = 0
    if want <= 0:
        try:
            want = int(_expected_send_attachment_count(raw_text or "") or 0)
        except Exception:
            want = 0
    if want <= 0:
        try:
            names = [
                n for n in extract_all_attachment_filenames_from_send(raw_text or "")
                if _is_real_user_upload_name(n)
            ]
            ids = _extract_file_ids_from_chat(raw_text or "")
            want = max(len(names), len(ids), 1)
        except Exception:
            want = 1

    def _byte_n(rows: list[dict]) -> int:
        return sum(1 for e in rows if len(e.get("raw_bytes") or b"") >= 1)

    if _byte_n(found) >= want and want > 0:
        return found

    retries = max(1, min(int(retries or 20), 40))
    delay = max(0.05, min(float(delay or 0.25), 1.0))
    i = -1
    idle = 0  # polls with no upload running; only these count towards giving up
    announced = False
    while idle < retries:
        i += 1
        if i > 0:
            time.sleep(delay)
        # Read before looking in the cache: an upload that ends in between is found next poll.
        running = uploads_in_flight(domain)
        if running:
            idle = 0
            if not announced:
                announced = True
                print(
                    f"[Gateway Proxy] FILE SEND waiting for {running} upload(s) to finish | {domain} | "
                    f"have={_byte_n(found)}/{want}",
                    flush=True,
                )
        else:
            idle += 1
        try:
            more = take_all_cached_uploads_for_send(domain, raw_text or "", allow_latest=True)
        except Exception:
            more = []
        if more:
            seen = {str(e.get("cache_uid") or id(e)) for e in found}
            for e in more:
                uid = str(e.get("cache_uid") or id(e))
                if uid not in seen:
                    found.append(e)
                    seen.add(uid)
            try:
                found = _dedupe_cached_uploads_by_bytes(found)
            except Exception:
                pass
        if _byte_n(found) >= want:
            if i > 0:
                print(
                    f"[Gateway Proxy] FILE bytes ready after wait | {domain} | "
                    f"files={_byte_n(found)}/{want} | polls={i + 1}",
                    flush=True,
                )
            return found
        try:
            recent = take_recent_confident_caches_for_send(
                domain, max_files=max(want, 1), raw_text=raw_text or ""
            )
        except Exception:
            recent = []
        if recent:
            seen = {str(e.get("cache_uid") or id(e)) for e in found}
            for e in recent:
                uid = str(e.get("cache_uid") or id(e))
                if uid not in seen:
                    found.append(e)
                    seen.add(uid)
            try:
                found = _dedupe_cached_uploads_by_bytes(found)
            except Exception:
                pass
        if _byte_n(found) >= want:
            print(
                f"[Gateway Proxy] FILE bytes ready after wait | {domain} | "
                f"files={_byte_n(found)}/{want} | polls={i + 1}",
                flush=True,
            )
            return found
    print(
        f"[Gateway Proxy] FILE bytes wait exhausted | {domain} | "
        f"have={_byte_n(found)}/{want} | polls={i + 1}",
        flush=True,
    )
    return found


def _host_key(domain: str) -> str:
    """Normalize host for cache keys (works standalone or in the merged MitM module)."""
    try:
        return _normalize_domain(domain or "")  # noqa: F821 — provided when parts merge
    except Exception:
        h = (domain or "").strip().lower()
        if h.startswith("www."):
            h = h[4:]
        return h


def clear_desktop_upload_seeds_for_domain(domain: str) -> None:
    """Drop desktop-staged file seeds for this host (site/app closed)."""
    host = _host_key(domain)
    if not host:
        return
    try:
        aliases = set(upload_domain_aliases(host) or []) | {host}
    except Exception:
        aliases = {host}
    fp = _desktop_upload_seed_path()
    if not fp or not os.path.isfile(fp):
        return
    now = time.time()
    with _DESKTOP_UPLOAD_SEED_LOCK:
        try:
            with open(fp, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            rows = list(raw.get("entries") or []) if isinstance(raw, dict) else []
        except Exception:
            rows = []
        kept = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            if (now - float(r.get("ts") or 0)) > _DESKTOP_UPLOAD_SEED_TTL:
                continue
            sh = _host_key(str(r.get("host") or ""))
            drop = False
            if sh and sh in aliases:
                drop = True
            elif sh:
                try:
                    drop = any(_seed_host_matches(sh, a) for a in aliases)
                except Exception:
                    drop = False
            if drop:
                continue
            kept.append(r)
        try:
            tmp = fp + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"entries": kept}, fh)
            os.replace(tmp, fp)
        except Exception:
            pass


def clear_domain_upload_caches(domain: str, keep_other_chats: bool = False) -> None:
    """Clear pending upload caches/queues for this domain+surface after Send / site close.

    keep_other_chats: a finished Send must not drop a file still attached in another chat, or
    that chat's Send finds no bytes and is refused as "not checked".

    Surface-scoped: finishing a browser Copilot Send must not wipe desktop Copilot caches
    (and the reverse), even though both share sydney/substrate companion hosts.
    """
    aliases = upload_domain_aliases(domain)
    surface = _current_monitor_surface(domain)
    scope = current_chat_scope() if keep_other_chats else ""

    def _elsewhere(entry: dict) -> bool:
        return bool(scope) and str((entry or {}).get("chat_scope") or scope) != scope

    with _UPLOAD_FILE_CACHE_LOCK:
        for alias in aliases:
            pref = _upload_surface_prefix(alias, surface)
            queue = _UPLOAD_FILE_QUEUES.pop(_upload_queue_key(alias, surface), None) or []
            waiting = [e for e in queue if _elsewhere(e)]
            if waiting:
                _UPLOAD_FILE_QUEUES[_upload_queue_key(alias, surface)] = waiting
            keys_to_del = [k for k, e in _UPLOAD_FILE_CACHE.items() if k.startswith(pref + "|") and not _elsewhere(e)]
            for k in keys_to_del:
                _UPLOAD_FILE_CACHE.pop(k, None)
    with _DOMAIN_PENDING_NAMES_LOCK:
        for alias in aliases:
            pkey = _upload_surface_prefix(alias, surface)
            _DOMAIN_PENDING_NAMES.pop(pkey, None)
            # Also drop legacy unscoped keys from older builds.
            _DOMAIN_PENDING_NAMES.pop(alias, None)
            for k in list(_DOMAIN_PENDING_TS.keys()):
                if k[0] in (alias, pkey):
                    _DOMAIN_PENDING_TS.pop(k, None)
    try:
        clear_upload_verdicts(domain)
    except Exception:
        pass
    try:
        clear_desktop_upload_seeds_for_domain(domain)
    except Exception:
        pass


def drain_site_cache_clear_requests() -> list[str]:
    """Apply agent-queued site/app close clears (in-memory MitM caches).

    Agent writes ``clear_site_caches.json``; MitM drains it on the next request so
    previous prompts/files never survive a closed Target tab/app.
    """
    try:
        from guard_platform import data_dir

        path = os.path.join(data_dir(), "clear_site_caches.json")
    except Exception:
        return []
    if not path or not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        rows = list(raw.get("hosts") or []) if isinstance(raw, dict) else []
    except Exception:
        rows = []
    if not rows:
        return []
    # Claim the file immediately so a parallel request does not double-clear.
    try:
        os.remove(path)
    except Exception:
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"hosts": []}, fh)
        except Exception:
            pass
    cleared: list[str] = []
    now = time.time()
    for r in rows:
        if not isinstance(r, dict):
            continue
        if (now - float(r.get("ts") or 0)) > 120.0:
            continue
        host = _host_key(str(r.get("host") or ""))
        if not host or host in cleared:
            continue
        try:
            clear_domain_upload_caches(host)
        except Exception:
            pass
        try:
            clear_domain_prompt_caches(host)  # noqa: F821 — merged MitM module
        except Exception:
            try:
                from config_caches_rules import clear_domain_prompt_caches as _cdpc

                _cdpc(host)
            except Exception:
                pass
        cleared.append(host)
    return cleared


# Desktop apps (esp. Copilot) upload via OneDrive/Graph that often bypass MitM.
# Agent writes path seeds here; Send hydrate reads them so FILE SEND is not VF.
_DESKTOP_UPLOAD_SEED_FILE = "desktop_upload_seeds.json"
_DESKTOP_UPLOAD_SEED_TTL = 2 * 60 * 60.0
_DESKTOP_UPLOAD_SEED_LOCK = threading.Lock()
# Defined in config_caches_rules when parts load as one module; standalone import needs a floor.
try:
    _DESKTOP_UPLOAD_SEED_MAX = int(_UPLOAD_FILE_QUEUE_MAX or (1 << 31))  # noqa: F821
except NameError:
    _UPLOAD_FILE_QUEUE_MAX = 1 << 31
    _DESKTOP_UPLOAD_SEED_MAX = 1 << 31


def _desktop_upload_seed_path() -> str:
    try:
        from guard_platform import data_dir

        return os.path.join(data_dir(), _DESKTOP_UPLOAD_SEED_FILE)
    except Exception:
        return ""


def remember_desktop_upload_seed(domain: str, file_name: str, path: str) -> None:
    """Record a desktop-staged file path so MitM Send can load bytes on cache miss."""
    host = _normalize_domain(domain or "")
    name = (file_name or "").strip() or os.path.basename(path or "")
    path = (path or "").strip()
    if not host or not name or not path or not os.path.isfile(path):
        return
    if not _is_real_user_upload_name(name) or _is_desktop_ide_config_noise(name, path):
        return
    fp = _desktop_upload_seed_path()
    if not fp:
        return
    now = time.time()
    entry = {"host": host, "name": name, "path": path, "ts": now}
    with _DESKTOP_UPLOAD_SEED_LOCK:
        rows: list = []
        try:
            with open(fp, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            rows = list(raw.get("entries") or []) if isinstance(raw, dict) else []
        except Exception:
            rows = []
        name_l = name.lower()
        path_l = path.lower()
        rows = [
            r for r in rows
            if isinstance(r, dict)
            and (now - float(r.get("ts") or 0)) <= _DESKTOP_UPLOAD_SEED_TTL
            and not (
                str(r.get("name") or "").strip().lower() == name_l
                and _normalize_domain(str(r.get("host") or "")) == host
            )
            and str(r.get("path") or "").strip().lower() != path_l
        ]
        rows.append(entry)
        if len(rows) > _DESKTOP_UPLOAD_SEED_MAX:
            rows = sorted(rows, key=lambda r: float(r.get("ts") or 0))[-_DESKTOP_UPLOAD_SEED_MAX:]
        try:
            with open(fp, "w", encoding="utf-8") as fh:
                json.dump({"entries": rows}, fh)
        except Exception as exc:
            print(f"[Gateway Proxy WARNING] desktop upload seed write failed: {exc}")


def _seed_host_matches(seed_host: str, domain: str) -> bool:
    """True when a desktop seed host belongs to the Send domain's upload family."""
    sh = _normalize_domain(seed_host or "")
    dh = _normalize_domain(domain or "")
    if not sh or not dh:
        return True
    if sh == dh or sh.endswith("." + dh) or dh.endswith("." + sh):
        return True
    aliases = set(upload_domain_aliases(dh) or [])
    if sh in aliases:
        return True
    if any(sh == a or sh.endswith("." + a) or a.endswith("." + sh) for a in aliases):
        return True
    try:
        from guard_platform import _desktop_sticky_aliases

        sticky = set(_desktop_sticky_aliases(dh) or ()) | set(_desktop_sticky_aliases(sh) or ())
        if sh in sticky or dh in sticky:
            return True
    except Exception:
        pass
    return False


def _seed_rows_for_name(name: str, domain: str = "") -> list[dict]:
    name_l = (name or "").strip().lower()
    if not name_l:
        return []
    fp = _desktop_upload_seed_path()
    if not fp or not os.path.isfile(fp):
        return []
    now = time.time()
    out: list[dict] = []
    with _DESKTOP_UPLOAD_SEED_LOCK:
        try:
            with open(fp, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            rows = list(raw.get("entries") or []) if isinstance(raw, dict) else []
        except Exception:
            rows = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        if (now - float(r.get("ts") or 0)) > _DESKTOP_UPLOAD_SEED_TTL:
            continue
        if str(r.get("name") or "").strip().lower() != name_l:
            continue
        path = str(r.get("path") or "").strip()
        if not path or not os.path.isfile(path):
            continue
        host = _normalize_domain(str(r.get("host") or ""))
        if domain and host and not _seed_host_matches(host, domain):
            continue
        out.append(r)
    out.sort(key=lambda r: float(r.get("ts") or 0), reverse=True)
    return out


def _resolve_local_file_for_upload(name: str, domain: str = "", budget_s: float = float("inf")) -> str:
    """Find a readable path for an attached filename (desktop seed → common folders)."""
    base = os.path.basename((name or "").strip().strip('"').strip("'"))
    if not base or not _is_real_user_upload_name(base):
        return ""
    if _is_desktop_ide_config_noise(base):
        return ""
    for row in _seed_rows_for_name(base, domain):
        path = str(row.get("path") or "").strip()
        if path and os.path.isfile(path) and not _is_desktop_ide_config_noise(base, path):
            return path
    if os.path.isabs(base) and os.path.isfile(base) and not _is_desktop_ide_config_noise(base, base):
        return base
    home = os.path.expanduser("~")
    # Never scan $HOME one-level into .cursor/.claude — that hydrated IDE configs
    # as ChatGPT "uploads" and caused File Policy block loops.
    roots = [
        os.path.join(home, "Downloads"),
        os.path.join(home, "Desktop"),
        os.path.join(home, "Documents"),
        "/tmp",
    ]
    matches: list[tuple[float, str]] = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        try:
            direct = os.path.join(root, base)
            if os.path.isfile(direct) and not _is_desktop_ide_config_noise(base, direct):
                try:
                    matches.append((os.path.getmtime(direct), direct))
                except Exception:
                    matches.append((0.0, direct))
                continue
            # One level deep (Downloads/foo/3.pdf) — skip hidden/.app dirs.
            for entry in os.listdir(root):
                if entry.startswith("."):
                    continue
                sub = os.path.join(root, entry)
                if not os.path.isdir(sub):
                    continue
                cand = os.path.join(sub, base)
                if os.path.isfile(cand) and not _is_desktop_ide_config_noise(base, cand):
                    try:
                        matches.append((os.path.getmtime(cand), cand))
                    except Exception:
                        matches.append((0.0, cand))
        except Exception:
            continue
    if not matches:
        # The attach picker can read from ANYWHERE (project folders, Pictures, iCloud Drive,
        # external volumes, deep sub-folders). Only the 3 common roots above were searched, so
        # every other file got "bytes not captured" -> bogus Verification Failed block loop.
        try:
            found = _search_local_file_anywhere(base, home, budget_s=max(0.2, float(budget_s or float("inf"))))
        except Exception as _srch_exc:
            print(f"[Gateway Proxy WARNING] local file search failed | {base} | {_srch_exc}", flush=True)
            found = []
        for fp in found:
            try:
                matches.append((os.path.getmtime(fp), fp))
            except Exception:
                matches.append((0.0, fp))
    if not matches:
        return ""
    # Prefer newest mtime so a short name like 3.pdf is the file just attached.
    matches.sort(key=lambda x: x[0], reverse=True)
    return matches[0][1]


_LOCAL_SEARCH_SKIP_DIRS = frozenset({
    "library", "node_modules", "site-packages", "__pycache__", "venv", ".venv", "applications",
    "appdata", "$recycle.bin", "system volume information", "windows", "program files",
    "program files (x86)", "programdata", "trash",
})
_LOCAL_SEARCH_CACHE: dict = {}


def _search_local_file_anywhere(base: str, home: str, budget_s: float = float("inf")) -> list:
    """Locate an attached file by exact basename anywhere user-readable (bounded, cached)."""
    key = (base or "").lower()
    now = time.time()
    hit = _LOCAL_SEARCH_CACHE.get(key)
    if hit and now - hit[0] < 60.0 and all(os.path.isfile(p) for p in hit[1]):
        return list(hit[1])
    found: list = []
    t_end = now + max(0.5, budget_s)

    def _ok(path: str) -> bool:
        return (
            os.path.isfile(path)
            and os.path.basename(path) == base
            and not _is_desktop_ide_config_noise(base, path)
        )

    # 1) macOS Spotlight: instant across the whole disk when indexed.
    if sys.platform == "darwin":
        try:
            import subprocess

            out = subprocess.run(
                ["/usr/bin/mdfind", "-onlyin", home, "-name", base],
                capture_output=True, text=True, timeout=None,
            ).stdout
            for line in (out or "").splitlines():
                line = line.strip()
                if line and _ok(line) and "/Library/" not in line and line not in found:
                    found.append(line)
        except Exception:
            pass
    # 2) Bounded directory walk (every OS; also when Spotlight is off / not indexed yet).
    if not found:
        roots = [home]
        if sys.platform == "darwin":
            try:
                roots += [
                    os.path.join("/Volumes", v) for v in os.listdir("/Volumes")
                    if os.path.isdir(os.path.join("/Volumes", v)) and not os.path.islink(os.path.join("/Volumes", v))
                ]
            except Exception:
                pass
        max_depth = 7
        for root in roots:
            base_depth = root.rstrip(os.sep).count(os.sep)
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                if time.time() > t_end:
                    break
                depth = dirpath.count(os.sep) - base_depth
                if depth >= max_depth:
                    dirnames[:] = []
                else:
                    dirnames[:] = [
                        d for d in dirnames
                        if not d.startswith(".")
                        and d.lower() not in _LOCAL_SEARCH_SKIP_DIRS
                        and not d.lower().endswith((".photoslibrary", ".app"))
                    ]
                if base in filenames:
                    cand = os.path.join(dirpath, base)
                    if _ok(cand):
                        found.append(cand)
            if time.time() > t_end:
                break
    _LOCAL_SEARCH_CACHE[key] = (time.time(), list(found))
    return found


_SEND_ABS_PATH_RE = re.compile(
    r'(?:file://)?((?:/|[A-Za-z]:[\\/]|\\\\)[^\n\r"<>|*?]{1,1024})'
)
_IMG_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".heif", ".bmp", ".tif", ".tiff")


def _send_body_strings(node, out: list[str], depth: int = 0) -> None:
    if depth > 40:
        return
    if isinstance(node, str):
        out.append(node)
    elif isinstance(node, dict):
        for v in node.values():
            _send_body_strings(v, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _send_body_strings(v, out, depth + 1)


def _explicit_send_paths(active_text: str, names: list[str]) -> dict[str, str]:
    """name(lower) -> absolute path, for attachments whose path is written in the Send itself.

    Desktop agents (ChatGPT/Codex "## a.py: /Users/x/a.py", Claude Code / Cursor @-mentions,
    any app that passes file paths) name the exact file the user picked. Reading that path is
    exact; the name-only disk search can pick another copy (Raksha copy 6/pricing.json) or
    nothing. Only paths whose basename is an attachment name of THIS Send are trusted.
    """
    wanted = {os.path.basename(n).strip().lower(): n for n in names if n}
    if not wanted:
        return {}
    texts: list[str] = []
    try:
        _send_body_strings(json.loads(active_text), texts)
    except Exception:
        texts = [active_text]
    out: dict[str, str] = {}
    for t in texts:
        if "/" not in t and "\\" not in t:
            continue
        for line in t.splitlines():
            for m in _SEND_ABS_PATH_RE.finditer(line):
                cand = m.group(1).strip().rstrip(".,;:)]}'`")
                # The path may be followed by more text on the line: trim back to a wanted basename.
                low = cand.lower()
                for base_l in wanted:
                    idx = low.rfind(base_l)
                    if idx < 0:
                        continue
                    p = cand[: idx + len(base_l)]
                    if os.path.basename(p.replace("\\", "/")).lower() != base_l:
                        continue
                    if base_l in out:
                        continue
                    try:
                        if os.path.isfile(p):
                            out[base_l] = p
                    except Exception:
                        pass
    return out


def _send_body_data_urls(active_text: str) -> list[tuple[bytes, str, str]]:
    """(bytes, mime, sibling filename) for every "data:<mime>;base64,..." string in the message.

    Covers Responses input_image.image_url / input_file.file_data, Chat Completions
    image_url.url, and any app that inlines a data URL, with the filename from the same object.
    """
    import base64

    try:
        root = json.loads(active_text)
    except Exception:
        return []
    out: list[tuple[bytes, str, str]] = []

    def walk(node, depth: int = 0, inherited_name: str = "") -> None:
        if depth > 40:
            return
        if isinstance(node, dict):
            nm = ""
            for k in ("filename", "file_name", "fileName", "name", "title", "display_name"):
                v = node.get(k)
                if isinstance(v, str) and v.strip():
                    got = _sanitize_upload_filename(v.strip())
                    if got and _is_real_user_upload_name(got):
                        nm = got
                        break
            nm = nm or inherited_name
            for v in node.values():
                if isinstance(v, str) and v.startswith("data:") and ";base64," in v[:200]:
                    head, _, blob = v.partition(";base64,")
                    try:
                        data = base64.b64decode(blob.strip(), validate=False)
                    except Exception:
                        continue
                    if len(data) >= 32:
                        out.append((data, head[5:].strip(), nm))
                else:
                    walk(v, depth + 1, nm)
        elif isinstance(node, list):
            for v in node:
                walk(v, depth + 1, inherited_name)

    walk(root)
    return out


def seed_upload_cache_from_send_body(domain: str, raw_text: str) -> int:
    """Cache attachment bytes carried BY the Send itself, before any cache/disk lookup.

    Works for every app/site with no per-app code:
      1. Absolute file paths written in the active user message → read that exact file.
      2. Inline base64 payloads (Responses input_image/input_file, Anthropic source.base64,
         Gemini inlineData, data: URLs) → decode; unnamed images bind in order to the
         Send's image names that had no readable path.
    Returns the number of files cached.
    """
    host = _normalize_domain(domain or "")
    if not host or not raw_text:
        return 0
    try:
        active = _isolate_active_send_message(raw_text) or ""
    except Exception:
        active = raw_text
    if not active:
        return 0
    names: list[str] = []
    for _fn in ("extract_all_attachment_filenames_from_send", "_extract_names_from_one_text"):
        try:
            for n in (globals()[_fn](raw_text) or []):
                n = (n or "").split(" -- $", 1)[0].strip()
                if n and _is_real_user_upload_name(n) and n not in names:
                    names.append(n)
        except Exception:
            continue
    seeded = 0
    done: set[str] = set()

    for base_l, path in _explicit_send_paths(active, names).items():
        if _is_desktop_ide_config_noise(os.path.basename(path), path):
            continue
        try:
            size = int(os.path.getsize(path) or 0)
            if size <= 0:
                continue
            with open(path, "rb") as fh:
                raw = fh.read()
        except Exception as exc:
            print(f"[Gateway Proxy] send-path read failed | {base_l} | {exc}", flush=True)
            continue
        name = os.path.basename(path)
        try:
            ct = _sniff_upload_content_type(raw, name, "") or "application/octet-stream"
        except Exception:
            ct = "application/octet-stream"
        try:
            cache_upload_file(host, file_name=name, raw_bytes=raw, content_type=ct,
                              upload_reason="send_body_path", extracted_text="")
            seeded += 1
            done.add(base_l)
            print(f"[Gateway Proxy] FILE CACHE from Send path | {host} | {name} | {len(raw)} bytes | path={path}",
                  flush=True)
        except Exception as exc:
            print(f"[Gateway Proxy] send-path cache failed | {name} | {exc}", flush=True)

    inlines = _send_body_data_urls(active)
    try:
        more = extract_all_inline_attachment_bytes(active) or []
    except Exception:
        more = []
    import hashlib as _hl

    seen_h = {_hl.sha1(d).hexdigest() for d, _m, _n in inlines}
    for d, m, n in more:
        if not d:
            continue
        h = _hl.sha1(d).hexdigest()
        if h in seen_h:
            continue
        seen_h.add(h)
        inlines.append((d, m, n))
    # A name shared by several blobs is a guessed fallback (first attachment name), not theirs.
    _name_counts: dict[str, int] = {}
    for _d, _m, n in inlines:
        k = (n or "").strip().lower()
        if k:
            _name_counts[k] = _name_counts.get(k, 0) + 1
    inlines = [
        (d, m, n if _name_counts.get((n or "").strip().lower(), 0) == 1 else "")
        for d, m, n in inlines
    ]
    if inlines:
        # Names this Send still has no bytes for, in the order the Send lists them.
        pending = [n for n in names if os.path.basename(n).lower() not in done]
        pending_imgs = [n for n in pending if n.lower().endswith(_IMG_EXTS)]
        for idx, (data, mime, iname) in enumerate(inlines):
            if not data or len(data) < 32:
                continue
            name = (iname or "").strip()
            if not name or _is_fake_upload_name(name) or not _is_real_user_upload_name(name):
                name = ""
            is_img = (mime or "").lower().startswith("image/")
            if not name:
                pool = pending_imgs if is_img else pending
                if pool:
                    name = pool.pop(0)
                    if name in pending:
                        pending.remove(name)
                    if name in pending_imgs:
                        pending_imgs.remove(name)
            if not name:
                # Pasted image / unnamed blob: still checked and logged, never dropped.
                ext = {
                    "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif",
                    "application/pdf": "pdf", "text/plain": "txt",
                }.get((mime or "").lower().split(";")[0].strip(), "bin")
                name = f"{'Pasted image' if is_img else 'Attachment'} {idx + 1}.{ext}"
            if os.path.basename(name).lower() in done:
                continue
            try:
                cache_upload_file(host, file_name=name, raw_bytes=data,
                                  content_type=mime or _sniff_upload_content_type(data, name, "") or "application/octet-stream",
                                  upload_reason="send_body_inline", extracted_text="")
                seeded += 1
                done.add(os.path.basename(name).lower())
                print(f"[Gateway Proxy] FILE CACHE from Send inline bytes | {host} | {name} | {len(data)} bytes",
                      flush=True)
            except Exception as exc:
                print(f"[Gateway Proxy] send-inline cache failed | {name} | {exc}", flush=True)
    return seeded


def hydrate_upload_cache_from_local_files(domain: str, names: list[str]) -> int:
    """On Send cache miss, load attachment bytes from desktop seeds / local disk.

    Copilot (and similar) upload via Graph/SharePoint outside MitM; chat Send still
    names the file on substrate. Seeding here turns VF into a real extract+rules check.
    """
    host = _normalize_domain(domain or "")
    if not host:
        return 0
    todo: list[str] = []
    seen_names: set[str] = set()
    for raw_name in names or []:
        name = (raw_name or "").strip()
        if " -- $" in name:
            name = name.split(" -- $", 1)[0].strip()
        if not _is_real_user_upload_name(name):
            continue
        if _is_desktop_ide_config_noise(name):
            continue
        key = name.lower()
        if key in seen_names:
            continue
        seen_names.add(key)
        # Already have bytes for this name in the family cache — skip.
        if _domain_has_pending_upload_cache(host):
            try:
                aliases = upload_domain_aliases(host) or [host]
                have = False
                name_l = name.lower()
                seed_surface = _current_monitor_surface(host)
                with _UPLOAD_FILE_CACHE_LOCK:
                    for alias in aliases:
                        ent = _UPLOAD_FILE_CACHE.get(_upload_cache_key(alias, "name", name_l, surface=seed_surface))
                        if ent and _entry_matches_surface(ent, seed_surface) and len(ent.get("raw_bytes") or b"") >= 32:
                            have = True
                            break
                        for e in _UPLOAD_FILE_QUEUES.get(_upload_queue_key(alias, _current_monitor_surface(host)), []) or []:
                            if (e.get("file_name") or "").strip().lower() == name_l and len(e.get("raw_bytes") or b"") >= 32:
                                have = True
                                break
                        if have:
                            break
                if have:
                    continue
            except Exception:
                pass
        todo.append(name)
    if not todo:
        return 0

    deadline = float("inf")  # no time limit: look until the file is found

    def _load_one(name: str):
        left = max(0.2, deadline - time.time())
        path = _resolve_local_file_for_upload(name, host, budget_s=left)
        if not path or _is_desktop_ide_config_noise(name, path):
            return None
        try:
            size = int(os.path.getsize(path) or 0)
        except Exception:
            size = 0
        if size <= 0:
            return None
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
        except Exception as exc:
            print(f"[Gateway Proxy] local hydrate read failed | {name} | {exc}")
            return None
        if len(raw) < 1:
            return None
        ct = ""
        try:
            ct = _sniff_upload_content_type(raw, name, "") or ""
        except Exception:
            ct = ""
        if not ct:
            low = name.lower()
            if low.endswith(".pdf"):
                ct = "application/pdf"
            elif low.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                ct = "image/" + low.rsplit(".", 1)[-1].replace("jpg", "jpeg")
            else:
                ct = "application/octet-stream"
        return name, path, raw, ct

    loaded = []
    try:
        from concurrent.futures import ThreadPoolExecutor
        try:
            from config_caches_rules import bulk_extract_workers as _bw
            workers = _bw(len(todo), floor=2, ceiling=16)
        except Exception:
            workers = min(8, max(2, len(todo)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            loaded = list(pool.map(_load_one, todo))
    except Exception:
        loaded = [_load_one(n) for n in todo]

    seeded = 0
    seen_paths: set[str] = set()
    for row in loaded:
        if not row:
            continue
        name, path, raw, ct = row
        path_key = path.lower()
        if path_key in seen_paths:
            continue
        seen_paths.add(path_key)
        try:
            cache_upload_file(
                host,
                file_name=name,
                raw_bytes=raw,
                content_type=ct,
                upload_reason="desktop_local_hydrate",
                extracted_text="",
            )
            seeded += 1
            print(
                f"[Gateway Proxy] FILE CACHE hydrated from local disk | {host} | {name} | "
                f"{len(raw)} bytes | path={path}",
                flush=True,
            )
        except Exception as exc:
            print(f"[Gateway Proxy] local hydrate cache failed | {name} | {exc}")
    return seeded


def take_recent_confident_caches_for_send(domain: str, max_files: int = 0, raw_text: str = "") -> list[dict]:
    """Bind recent real uploads on Send when attachment markers are weak.

    Returns the newest contiguous attach batch (gap-chained), never every file left
    in the 15-minute domain cache (that caused 1-file Send → N old Prompt Log rows).
    max_files: when ==1, newest only; when >1 or 0, keep full contiguous multi batch
    up to queue max (0 must NOT collapse to 1 — that dropped multi-select siblings).
    """
    aliases = upload_domain_aliases(domain)
    surface = _current_monitor_surface(domain)
    now = time.time()
    out: list[dict] = []
    seen: set[str] = set()
    active_text = _isolate_active_send_message(raw_text) if raw_text else ""
    declared = _send_declared_files(active_text) if active_text else []
    send_fids = _extract_file_ids_from_chat(active_text) if active_text else []
    single_only = max_files == 1
    cap = max_files if max_files > 0 else int(_UPLOAD_FILE_QUEUE_MAX or 5000)
    with _UPLOAD_FILE_CACHE_LOCK:
        _purge_upload_file_cache()
        for alias in aliases:
            candidates: list[dict] = list(_UPLOAD_FILE_QUEUES.get(_upload_queue_key(alias, surface), []))
            latest = _UPLOAD_FILE_CACHE.get(_upload_cache_key(alias, "latest", surface=surface))
            if latest:
                candidates.append(latest)
            candidates.sort(key=lambda x: float(x.get("ts") or 0), reverse=True)
            for entry in candidates:
                if len(out) >= max(cap, 1):
                    break
                if not _entry_matches_surface(entry, surface):
                    continue
                uid = entry.get("cache_uid") or str(id(entry))
                if uid in seen:
                    continue
                age = now - float(entry.get("ts") or 0)
                if age > _UPLOAD_LATEST_MATCH_TTL:
                    continue
                name = (entry.get("file_name") or "").strip()
                raw = entry.get("raw_bytes") or b""
                if _is_desktop_ide_config_noise(name):
                    continue
                burst_uids = _current_send_burst_uids(candidates, declared, send_fids, now)
                if not _keep_send_queue_entry(entry, declared, send_fids, burst_uids):
                    continue
                # ChatGPT often caches as "attachment" — still bind real bytes on Send.
                if not isinstance(raw, (bytes, bytearray)) or len(raw) < 1:
                    if not name or _is_fake_upload_name(name):
                        continue
                has_bytes = isinstance(raw, (bytes, bytearray)) and len(raw) >= 1
                if not has_bytes and not is_confident_file_upload(
                    fname="" if _is_fake_upload_name(name) else name,
                    content_type=(entry.get("content_type") or ""),
                    raw_bytes=raw if isinstance(raw, (bytes, bytearray)) else b"",
                    raw_text="",
                    upload_reason=(entry.get("upload_reason") or ""),
                    host=alias,
                    path="/files",
                ):
                    continue
                seen.add(uid)
                out.append(entry)
                _remove_cache_keys_for_entry(entry, aliases)
                if single_only and len(out) >= 1:
                    break
                if len(out) >= max(cap, 1):
                    break
    if single_only:
        burst = newest_contiguous_upload_burst(out, gap_s=_UPLOAD_MULTI_BURST_WINDOW, max_files=cap)
        substantial = [
            e for e in burst
            if len(e.get("raw_bytes") or b"") >= 1 or _is_real_user_upload_name((e.get("file_name") or "").strip())
        ]
        if len(substantial) > 1:
            out = substantial
        else:
            out = sorted(out, key=lambda x: float(x.get("ts") or 0), reverse=True)[:1]
    elif len(out) > 1:
        out = newest_contiguous_upload_burst(out, max_files=cap)
    return _dedupe_cached_uploads_by_bytes(out)


# File names carry camera / screenshot / WhatsApp timestamps ("Screenshot 2026-10-31 181839.png",
# "IMG_20261031_181839.jpg", "IMG-20261031-WA0003.jpg"). Those digits must never trip PII rules
# such as PIN / phone / Aadhaar. Rules still see the rest of the name (e.g. "passwords_2026.xlsx").
_FILENAME_STAMP_RES = [
    re.compile(r"(?:19|20)\d{2}[-_.]?(?:0[1-9]|1[0-2])[-_.]?(?:[0-2]\d|3[01])(?:[ _T.-]*\d{2}[.:_-]?\d{2}[.:_-]?\d{2}(?:\d{1,3})?)?"),
    re.compile(r"\b\d{1,2}[.:]\d{2}(?:[.:]\d{2})?\s*(?:[AaPp][Mm])?\b"),
    re.compile(r"\bWA\d{3,}\b", re.I),
    re.compile(r"\(\d{1,3}\)"),
]


def is_announced_upload_size(size: int) -> bool:
    """True when a create-file request just announced a JSON-like file of exactly this size."""
    now = time.time()
    with _PENDING_NAME_SIZES_LOCK:
        return any(
            want == size and now - ts < _PENDING_NAME_SIZE_TTL and re.search(r"json|ipynb|har|map|webmanifest|lock$", name.rsplit(".", 1)[-1])
            for name, (want, ts, _orig) in _PENDING_NAME_SIZES.items()
        )


def is_json_api_metadata_body(raw_bytes: bytes, host: str = "") -> bool:
    """True for a small JSON API request on a file endpoint that carries NO file bytes.

    ChatGPT /backend-api/files/library/search {"intended_use_case":"my_files",...},
    /files/library/attach {"target_refs":[...]}, file-create {"file_name","file_size",...}
    are metadata — never a file to scan and never a user prompt. Real JSON file uploads
    (CDN / blob hosts, embedded base64, long text content) are NOT matched.
    """
    body = (raw_bytes or b"").lstrip()
    if body[:1] not in (b"{", b"[") or len(raw_bytes or b"") > 256 * 1024:
        return False
    h = (host or "").lower()
    if any(x in h for x in ("usercontent", "blob.core", "storage.googleapis", "amazonaws", "cloudfront")):
        return False
    try:
        obj = json.loads(body.decode("utf-8", errors="strict"))
    except Exception:
        return False
    try:
        jb, _, _ = _extract_bytes_from_json_upload(raw_bytes, "")
        if jb:
            return False
    except Exception:
        pass

    def _has_long_text(node, depth: int = 0) -> bool:
        if depth > 8:
            return False
        if isinstance(node, str):
            return len(node) > 200
        if isinstance(node, list):
            return any(_has_long_text(x, depth + 1) for x in node[:200])
        if isinstance(node, dict):
            return any(_has_long_text(v, depth + 1) for v in list(node.values())[:200])
        return False

    return not _has_long_text(obj)


def filename_for_rules(name: str) -> str:
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    for rx in _FILENAME_STAMP_RES:
        base = rx.sub(" ", base)
    return " ".join(base.split())


_FAIL_CLOSED_SCAN_MARKERS = (
    "[UNSCANNED",
    "[EXTRACT FAILED]",
    "[ENCRYPTED FILE]",
    "[ENCRYPTED_FILE",
    "[PASSWORD_PROTECTED_FILE",
)


def _is_fail_closed_scan_marker(text: str) -> bool:
    t = text or ""
    return any(m in t for m in _FAIL_CLOSED_SCAN_MARKERS)


def _upload_name_variants_for_rules(file_label: str) -> list[str]:
    """Upload's own display/store names that must not drive Guard Rule hits.

    Full basename (with extension) always. Stem only when long/distinctive so short
    stems like \"PAN\" are not stripped out of real content (false Allowed).
    """
    label = (file_label or "").strip()
    if not label or _is_fake_upload_name(label):
        return []
    variants: list[str] = []
    base = label.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].strip()
    for v in (label, base):
        if v and len(v) >= 4 and v not in variants:
            variants.append(v)
    stem, dot, _ext = base.rpartition(".")
    if dot and stem and len(stem) >= 12 and stem not in variants:
        variants.append(stem)
    # Longest first so "foo bar.png" replaces before shorter forms.
    return sorted(variants, key=len, reverse=True)


def _strip_upload_filename_for_rules(text: str, file_label: str) -> str:
    """Remove this upload's own filename tokens so rules cannot Block on the name alone."""
    t = text or ""
    if not t:
        return ""
    for v in _upload_name_variants_for_rules(file_label):
        if len(v) < 4:
            continue
        try:
            t = re.sub(re.escape(v), " ", t, flags=re.I)
        except Exception:
            t = t.replace(v, " ")
    return re.sub(r"[ \t]{2,}", " ", t).strip()


def _content_blob_for_file_rules(
    scanned: str,
    extra_context: str,
    file_label: str = "",
    *,
    scan_eval_error: str = "",
) -> str:
    """Text Guard Rules may match for an upload: content + caption only (never fail markers).

    Fail / unscanned markers embed the upload name and must not Block. Filename-only hits
    are discarded after match via _strip_upload_filename_for_rules.
    """
    del file_label  # used by caller after match; keep signature stable
    raw_scan = (scanned or "").strip()
    # Fail markers embed the upload name and are not file content — Verification Failed path.
    if (scan_eval_error or "").strip() or _is_fail_closed_scan_marker(raw_scan):
        return (extra_context or "").strip()
    return "\n\n".join(
        x for x in ((extra_context or "").strip(), raw_scan) if x
    ).strip()


def _scan_upload_for_rules(
    raw_bytes: bytes,
    content_type: str,
    raw_text: str,
    file_label: str,
    cached: dict | None = None,
    *,
    platform: str = "",
    domain: str = "",
    client_ip: str = "",
    url: str = "",
    method: str = "",
    skip_backend: bool = False,
    extra_context: str = "",
) -> tuple[str, bool, str, str, str, list[str], bool, str]:
    """Scan file bytes on Send only — extract by type, then apply Guard Rules (+ AI bot if configured).
    Returns (..., scan_evaluated, scan_eval_error).
    skip_backend=True: extract + local regex only (multi-file combined eval).
    extra_context: caption/other text merged into local regex + backend evaluate.
    Guard Rules match file CONTENT (+ caption) only — never the upload filename alone."""
    scanned = ""
    rule_hit = False
    rule_name = ""
    rule_action = ""
    excerpt = ""
    upload_images: list[str] = []
    scan_evaluated = False
    scan_eval_error = ""
    # Import once at the top — a later `from … import is_ollama…` made Python treat the
    # name as local and raised UnboundLocalError on the early-block path (fail-open Allowed).
    try:
        from config_caches_rules import is_ollama_inspection_enabled as _ollama_on_fn
        from config_caches_rules import has_ai_bot_rules as _has_bot_fn
    except Exception:
        _ollama_on_fn = lambda domain="": False  # noqa: E731
        _has_bot_fn = lambda: False  # noqa: E731
    try:
        _bg = cached.get("_extract_evt") if cached else None
        ready = bool(cached and str(cached.get("extracted_text") or "").strip() and (_bg is None or _bg.is_set()))
        if not ready and _bg is not None and not _bg.is_set():
            # Wait only while this file's upload extract is still running, or until a Block rule
            # matched in the part read so far: the rest cannot change that verdict.
            (cached.get("_wake_evt") or _bg).wait()
            early = str(cached.get("_early_rule") or "")
            # Ollama ON reads the whole file before its verdict; a pattern hit alone does not stop it early.
            if early and not _bg.is_set() and not _ollama_on_fn(domain or ""):
                so_far = str(cached.get("_early_text") or "")
                print(f"[Gateway Proxy] FILE blocked before fully read | {(file_label or '')[:80]} | rule={early}")
                return so_far, True, early, "BLOCK", re.sub(r"\s+", " ", so_far).strip()[:180], [], True, ""
            _bg.wait()
        if cached and cached.get("extracted_text"):
            scanned = cached["extracted_text"]
        elif raw_bytes:
            try:
                scanned = extract_upload_text_for_rules(raw_bytes, content_type, raw_text or "", file_label) or ""
                if cached is not None and scanned:
                    cached["extracted_text"] = scanned
            except Exception as e:
                print(f"[Gateway Proxy] extract_upload_text_for_rules failed: {e}")
                scanned = ""
                scan_eval_error = f"extract failed: {str(e)[:200]}"
        # Document/office/PDF with bytes but empty extract → fail-closed (not Allowed).
        if raw_bytes and not (scanned or "").strip() and not scan_eval_error:
            try:
                from extract_office_backend import _classify_upload_kind
                _kind = _classify_upload_kind(raw_bytes, content_type, file_label or "")
            except Exception:
                _kind = ""
            if _kind in (
                "pdf", "docx", "xlsx", "pptx", "ole", "odf", "rtf", "html",
                "plain", "zip", "tar", "iwork",
            ):
                scan_eval_error = "file extract returned empty - not checked"
                # Keep label for admin logs only — rules never match this marker as content.
                scanned = f"[EXTRACT FAILED] {file_label or 'attachment'}"
        # Extractors return "could not read" markers as ordinary non-empty text. Those must be treated as an
        # unchecked file (Verification Failed), never as a clean scan -> Allowed.
        if scanned and not scan_eval_error:
            for _mk in ("[UNSCANNED", "[ENCRYPTED FILE]", "[ENCRYPTED_FILE", "[PASSWORD_PROTECTED_FILE", "[EXTRACT FAILED]"):
                if _mk in scanned:
                    scan_eval_error = f"file could not be fully read ({_mk.strip('[')}) - not checked"
                    break
        try:
            # Vision payloads only when Layer-2 Ollama / AI bot will actually consume them.
            _want_vision = False
            try:
                _want_vision = bool(_has_bot_fn() or _ollama_on_fn(domain or ""))
            except Exception:
                _want_vision = False
            upload_images = (
                _upload_images_for_vision(raw_bytes or b"", content_type, file_label)
                if raw_bytes and _want_vision
                else []
            )
        except Exception as e:
            print(f"[Gateway Proxy] upload vision images failed (allowed): {e}")
            upload_images = []
        # Display/log blob may still include name markers; rules use content-only blob.
        eval_blob = "\n\n".join(
            x for x in ((extra_context or "").strip(), (scanned or "").strip()) if x
        ).strip()
        eval_blob_for_rules = _content_blob_for_file_rules(
            scanned or "",
            extra_context or "",
            file_label or "",
            scan_eval_error=scan_eval_error or "",
        )
        if eval_blob:
            excerpt = re.sub(r"\s+", " ", eval_blob).strip()[:180]
        if eval_blob_for_rules:
            try:
                rule_hit, rule_name, rule_action = match_guard_rules_on_text(eval_blob_for_rules)
            except Exception as e:
                print(f"[Gateway Proxy] local file regex failed (allowed): {e}")
                rule_hit, rule_name, rule_action = False, "", ""
            rule_action = (rule_action or "").upper()
            if rule_action == "ALERT":
                rule_action = "WARN"
            # Filename-only: name matches the rule, but content without the upload name does not.
            if rule_hit and (file_label or "").strip():
                try:
                    name_hit, _, _ = match_guard_rules_on_text((file_label or "").strip())
                except Exception:
                    name_hit = False
                if name_hit:
                    stripped = _strip_upload_filename_for_rules(eval_blob_for_rules, file_label or "")
                    try:
                        content_hit, _, _ = (
                            match_guard_rules_on_text(stripped) if stripped.strip() else (False, "", "")
                        )
                    except Exception:
                        content_hit = False
                    if not content_hit:
                        print(
                            f"[Gateway Proxy] FILE rule ignored (filename-only match) | "
                            f"{(file_label or '')[:80]} | rule={rule_name or '?'}"
                        )
                        rule_hit, rule_name, rule_action = False, "", ""

        # File-name-only rule matches must NOT Block/Warn/Redact.
        # DLP decisions for uploads use extracted file CONTENT only (plus caption/extra_context).

        if not excerpt and file_label and not _is_fake_upload_name(file_label):
            excerpt = file_label.strip()[:180]
        # Backend Layer-2 only (Ollama / legacy AI bot). Local regex already ran above —
        # posting every file extract to /intercept made file predict feel multi-second slow.
        has_regex = bool(get_guard_rules())
        plat = (platform or domain or "Browser AI").strip()
        dom = (domain or "").strip()
        # Use the top-of-fn import alias only — a nested `import is_ollama…` re-binds
        # that name as local for the whole function and caused UnboundLocalError → fail-open Allowed.
        _ollama_on = bool(_ollama_on_fn(dom))
        run_backend = bool(
            (not skip_backend)
            and dom
            and (eval_blob_for_rules or upload_images)
            and (_has_bot_fn() or _ollama_on)
            and (_ollama_on or not (rule_hit and rule_action == "BLOCK"))  # Ollama ON: its verdict is final
        )
        # Local BLOCK already decided — no backend call needed (gated above via run_backend).
        if rule_hit and rule_action == "BLOCK" and not run_backend:
            scan_evaluated = True
        elif eval_blob_for_rules and has_regex and not run_backend:
            # Regex-only rules already applied locally — treat as evaluated (no HTTP round-trip).
            scan_evaluated = True
        if run_backend:
            try:
                _eval_text = (eval_blob_for_rules or "")
                allowed, rt, action, _, _, eval_err = send_to_backend(
                    plat, dom, _eval_text, client_ip, url, method or "POST",
                    upload_images=upload_images,
                    evaluation_only=True,
                    extracted_text=_eval_text,
                )
                is_rule_backend = (not allowed) or (action or "").upper() in ("BLOCK", "BLOCKED", "REDACT", "REDACTED", "WARN", "WARNED")
                if _ollama_on and not eval_err:
                    # The backend checked the same rules by meaning too: its verdict replaces the pattern one.
                    scan_evaluated = True
                    act_b = (action or ("Blocked" if not allowed else "Allowed")).upper()
                    rule_action = {"BLOCKED": "BLOCK", "REDACTED": "REDACT", "WARNED": "WARN"}.get(act_b, act_b)
                    rule_hit = rule_action in ("BLOCK", "REDACT", "WARN") or not allowed
                    rule_name = (rt or "") if rule_hit else ""
                    if not rule_hit:
                        rule_action = ""
                elif is_rule_backend or not eval_err:
                    scan_evaluated = True
                    rule_hit, rule_name, rule_action = _merge_file_scan_backend(
                        rule_hit, rule_name, rule_action, allowed, rt or "AI Guard Bot Policy", action or ("Blocked" if not allowed else "Allowed"),
                    )
                else:
                    scan_evaluated = True
                    print(f"[Gateway Proxy] AI file check unavailable, regex rules decide: {eval_err}")
            except Exception as e:
                scan_evaluated = True
                print(f"[Gateway Proxy] AI file check failed, regex rules decide: {e}")
    except Exception as e:
        print(f"[Gateway Proxy] file rule scan failed: {e}")
        # Keep any partial extract/local regex already computed — do not wipe on late errors.
        if not scanned:
            rule_hit = False
            rule_name = ""
            rule_action = ""
            excerpt = ""
            upload_images = []
            scan_evaluated = False
            if not scan_eval_error:
                scan_eval_error = f"file rule scan failed: {str(e)[:200]}"
    return scanned, rule_hit, rule_name, rule_action, excerpt, upload_images, scan_evaluated, scan_eval_error