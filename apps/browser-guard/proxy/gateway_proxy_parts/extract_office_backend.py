# Part of Gateway browser_ai_proxy — do not import directly.
from __future__ import annotations

import hashlib
import asyncio
import base64
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import zipfile


def _run_hidden(cmd, **kwargs):
    """Run helper tools (powershell/ffmpeg/tar) with no flashing console window on Windows."""
    flags = int(kwargs.pop("creationflags", 0) or 0)
    if sys.platform == "win32":
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = kwargs.get("startupinfo")
        if si is None:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0  # SW_HIDE
            kwargs["startupinfo"] = si
    kwargs["creationflags"] = flags
    kwargs.setdefault("capture_output", True)
    return subprocess.run(cmd, **kwargs)

try:
    from config_caches_rules import (
        GEMINI_CHAT_RPCS,
        BATCHEXECUTE_LOCALE_JUNK,
        _is_google_wire_blob,
        _looks_like_document_body_dump,
        _struct_value_ok,
        _UNIVERSAL_PROMPT_KEYS,
        is_ollama_inspection_enabled,
        bulk_extract_workers,
    )
except Exception:
    GEMINI_CHAT_RPCS = {"hR32Ce", "vyAQhe", "wXbdQc", "StreamGenerate", "GenerateContent", "qXbBfe", "otAQvf", "ImageFX"}
    BATCHEXECUTE_LOCALE_JUNK = {"en", "ta-in", "hi-in", "es", "fr", "de"}
    _is_google_wire_blob = lambda x: False
    _looks_like_document_body_dump = lambda x: False
    _struct_value_ok = lambda x: True
    _UNIVERSAL_PROMPT_KEYS = ("prompt", "query", "text", "input", "image_prompt")
    is_ollama_inspection_enabled = lambda domain="": False

    def bulk_extract_workers(n_jobs: int, *, floor: int = 4, ceiling: int = 32) -> int:  # type: ignore
        n = max(1, int(n_jobs or 1))
        if n <= 1:
            return 1
        try:
            cpu = int(os.cpu_count() or 4)
        except Exception:
            cpu = 4
        return max(1, min(n, max(floor, min(ceiling, max(cpu * 2, 8)))))

try:
    from helpers_prompts import (
        looks_like_user_prompt,
        _is_ai_chrome_url,
        _clean_prompt_text,
    )
except Exception:
    looks_like_user_prompt = lambda x: bool(x and len(x.strip()) > 0)
    _is_ai_chrome_url = lambda x: False
    _clean_prompt_text = lambda x: x

try:
    from uploads_detect import extract_upload_file_payload
except Exception:
    def extract_upload_file_payload(raw: bytes, content_type: str = "", file_name: str = ""):
        return raw, content_type, (file_name or "").strip()

try:
    from file_policy import (
        _looks_like_image,
        _looks_like_docx,
        _looks_like_xlsx,
        _looks_like_pptx,
        _looks_like_ole,
        _looks_like_rtf,
        _looks_like_html,
        _looks_like_opendocument,
        _office_zip_bytes,
        _extract_pdf_text_smart,
        _extract_pdf_pypdf,
        _extract_pdf_ocr,
        _extract_pdf_regex,
        _pdf_sound_page_count,
        _extract_docx_text,
        _extract_xlsx_text,
        _extract_pptx_text,
        _extract_ole_office_text,
        _extract_rtf_text,
        _extract_html_text,
        _extract_svg_text,
        _extract_opendocument_text,
    )
except Exception:
    def _pdf_sound_page_count(data: bytes) -> int:  # type: ignore
        return 0

    def _office_zip_bytes(data: bytes):  # type: ignore
        if data and data[:2] == b"PK":
            return data
        return None

    def _looks_like_image(data: bytes, content_type: str = "", file_name: str = "") -> bool:  # type: ignore
        ct = (content_type or "").lower(); fn = (file_name or "").lower()
        if "svg" in ct or fn.endswith(".svg"):
            return False
        if ct.startswith("image/") or fn.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff")):
            return True
        return bool(data) and (
            data.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8"))
            or (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP")
        )

    def _looks_like_docx(data: bytes, content_type: str = "", file_name: str = "") -> bool:  # type: ignore
        return (file_name or "").lower().endswith((".docx", ".docm"))

    def _looks_like_xlsx(data: bytes, content_type: str = "", file_name: str = "") -> bool:  # type: ignore
        return (file_name or "").lower().endswith((".xlsx", ".xlsm"))

    def _looks_like_pptx(data: bytes, content_type: str = "", file_name: str = "") -> bool:  # type: ignore
        return (file_name or "").lower().endswith((".pptx", ".pptm"))

    def _looks_like_ole(data: bytes, content_type: str = "", file_name: str = "") -> bool:  # type: ignore
        return bool(data) and data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

    def _looks_like_rtf(data: bytes, content_type: str = "", file_name: str = "") -> bool:  # type: ignore
        return (file_name or "").lower().endswith(".rtf") or (data or b"").lstrip().startswith(b"{\\rtf")

    def _looks_like_html(data: bytes, content_type: str = "", file_name: str = "") -> bool:  # type: ignore
        return (file_name or "").lower().endswith((".html", ".htm")) or (content_type or "").lower().startswith("text/html")

    def _looks_like_opendocument(data: bytes, content_type: str = "", file_name: str = "") -> bool:  # type: ignore
        return (file_name or "").lower().endswith((".odt", ".ods", ".odp"))

    def _extract_pdf_text_smart(data: bytes) -> str:  # type: ignore
        return ""

    def _extract_pdf_pypdf(data: bytes) -> str:  # type: ignore
        return ""

    def _extract_pdf_ocr(data: bytes, max_pages=None) -> str:  # type: ignore
        return ""

    def _extract_pdf_regex(data: bytes) -> str:  # type: ignore
        return ""

    def _extract_docx_text(data: bytes) -> str:  # type: ignore
        return ""

    def _extract_xlsx_text(data: bytes) -> str:  # type: ignore
        return ""

    def _extract_pptx_text(data: bytes) -> str:  # type: ignore
        return ""

    def _extract_ole_office_text(data: bytes, content_type: str = "", file_name: str = "") -> str:  # type: ignore
        return ""

    def _extract_rtf_text(data: bytes) -> str:  # type: ignore
        return ""

    def _extract_html_text(data: bytes) -> str:  # type: ignore
        try:
            raw = data.decode("utf-8", errors="ignore")
            return re.sub(r"<[^>]+>", " ", raw)
        except Exception:
            return ""

    def _extract_svg_text(data: bytes) -> str:  # type: ignore
        try:
            raw = data.decode("utf-8", errors="ignore")
            if "<svg" not in raw.lower():
                return ""
            return re.sub(r"<[^>]+>", " ", raw)
        except Exception:
            return ""

    def _extract_opendocument_text(data: bytes) -> str:  # type: ignore
        return ""

    def _extract_office_text(data: bytes, content_type: str = "", file_name: str = "") -> str:  # type: ignore
        return ""

    def _pdf_text_sufficient(text: str, min_chars: int = 40) -> bool:  # type: ignore
        return bool(text and len(text.strip()) >= min_chars)


def _run_async(coro):
    """Run an async coroutine from synchronous context (even within mitmproxy loop)."""
    import asyncio
    import threading

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    result: dict = {}
    exc: dict = {}

    def runner() -> None:
        try:
            result["v"] = asyncio.run(coro)
        except Exception as e:
            exc["e"] = e

    t = threading.Thread(target=runner, daemon=True)
    t.start()
    # Wait until OCR finishes — never abort mid-page on a short timer
    # (multi-page / large scans must extract completely).
    t.join()
    if "e" in exc:
        raise exc["e"]
    return result.get("v")


async def _windows_ocr_result(img, max_side: int = 1600):
    """Windows.Media.Ocr (built into Windows 10+) — no Tesseract install required."""
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    if img.mode != "RGBA":
        img = img.convert("RGBA")
    w, h = img.size
    if w < 8 or h < 8:
        return None
    if max(w, h) > max_side:
        scale = max_side / float(max(w, h))
        img = img.resize((max(8, int(w * scale)), max(8, int(h * scale))))

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        for tag in (
            "en-US", "en-GB", "en", "es-ES", "es", "fr-FR", "fr", "de-DE", "de",
            "zh-Hans-CN", "zh-CN", "zh", "ja-JP", "ja", "ko-KR", "ko", "ru-RU", "ru",
            "pt-BR", "pt", "it-IT", "it", "hi-IN", "hi", "ta-IN", "ta", "ar-SA", "ar",
        ):
            try:
                if OcrEngine.is_language_supported(Language(tag)):
                    engine = OcrEngine.try_create_from_language(Language(tag))
                    if engine is not None:
                        break
            except Exception:
                continue
    if engine is None:
        return None

    writer = DataWriter()
    writer.write_bytes(bytearray(img.tobytes()))
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(),
        BitmapPixelFormat.RGBA8,
        img.width,
        img.height,
    )
    return await engine.recognize_async(bitmap)


async def _windows_ocr_pil(img) -> str:
    result = await _windows_ocr_result(img)
    return (getattr(result, "text", None) or "").strip()


async def _windows_ocr_boxes(img) -> list[tuple]:
    """(text, left, top, right, bottom) per line, in pixels of ``img``."""
    side = 2500  # below the engine's MaxImageDimension
    k = min(1.0, side / float(max(img.size)))
    result = await _windows_ocr_result(img, max_side=side)
    out: list[tuple] = []
    for line in (result.lines if result is not None else None) or []:
        rects = [x.bounding_rect for x in line.words]
        if rects and (line.text or "").strip():
            out.append((
                line.text.strip(),
                min(r.x for r in rects) / k, min(r.y for r in rects) / k,
                max(r.x + r.width for r in rects) / k, max(r.y + r.height for r in rects) / k,
            ))
    return out


def _vision_ocr_boxes(png: bytes) -> list[tuple]:
    """Apple Vision (VNRecognizeTextRequest) on image bytes — built into macOS 10.15+.

    Returns (text, x, y, width, height) per line; the box is in fractions, origin bottom left.
    """
    import Foundation  # type: ignore
    import Vision  # type: ignore

    ns_data = Foundation.NSData.dataWithBytes_length_(png, len(png))
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(ns_data, Foundation.NSDictionary.dictionary())
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(True)
    # Mixed-language scans (macOS 13+): let Vision pick the language; older macOS keeps defaults.
    try:
        if hasattr(request, "setAutomaticallyDetectsLanguage_"):
            request.setAutomaticallyDetectsLanguage_(True)
    except Exception:
        pass
    ok, err = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"Vision OCR failed: {err}")
    lines: list[tuple] = []
    for obs in (request.results() or []):
        try:
            cands = obs.topCandidates_(1)
            if cands and len(cands):
                s = str(cands[0].string() or "").strip()
                if s:
                    box = obs.boundingBox()
                    lines.append((s, box.origin.x, box.origin.y, box.size.width, box.size.height))
        except Exception:
            continue
    return lines


def _vision_ocr_png_bytes(png: bytes) -> str:
    return "\n".join(t[0] for t in _vision_ocr_boxes(png))


def _prepare_ocr_image(data: bytes):
    """Load + lightly enhance image for OCR (contrast/sharpen/upscale tiny scans). Returns PIL Image or None."""
    if not data or len(data) < 32:
        return None
    try:
        from PIL import Image, ImageOps, ImageEnhance
    except Exception:
        return None
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        if getattr(img, "n_frames", 1) > 1:
            img.seek(0)
        img = img.convert("RGB")
        w, h = img.size
        if w < 8 or h < 8:
            return None
        # Upscale small screenshots / phone captures so OCR sees sharper glyphs
        long_edge = max(w, h)
        try:
            resample = Image.Resampling.LANCZOS
        except Exception:
            resample = getattr(Image, "LANCZOS", 1)
        if long_edge < 900:
            scale = min(2.5, 1100.0 / float(long_edge))
            img = img.resize((max(8, int(w * scale)), max(8, int(h * scale))), resample)
        elif long_edge > 2400:
            scale = 2000.0 / float(long_edge)
            img = img.resize((max(8, int(w * scale)), max(8, int(h * scale))), resample)
        try:
            img = ImageOps.autocontrast(img, cutoff=1)
            img = ImageEnhance.Sharpness(img).enhance(1.35)  # no median filter: it erased small digits
        except Exception:
            pass
        return img
    except Exception:
        return None


# OCR engines shrink a large picture internally: on a 4K / Retina screenshot normal-size text then
# comes back as nothing at all (0 of 90 numbers in tests). Reading it in tiles keeps every glyph at
# full size; one pass over the whole picture still catches text larger than a tile.
_OCR_TILE_W, _OCR_TILE_H, _OCR_TILE_OVERLAP = 1200, 800, 240
_OCR_MAX_FRAMES = 1 << 31     # animated pictures: every distinct frame
_OCR_MAX_PAGES = 1 << 31      # multi-page TIFF: every page (no page cap)
_OCR_POOL = None
_OCR_POOL_LOCK = threading.Lock()


def _ocr_pool():
    """Shared by all pictures, so 40 images in a zip do not start 160 OCR threads."""
    global _OCR_POOL
    with _OCR_POOL_LOCK:
        if _OCR_POOL is None:
            from concurrent.futures import ThreadPoolExecutor

            _OCR_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ocr-tile")
        return _OCR_POOL


def _flatten_image(img, dark: bool = False):
    """RGB picture; see-through areas get the background that makes the drawn part visible."""
    from PIL import Image

    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        rgba = img.convert("RGBA")
        if rgba.getchannel("A").getextrema()[0] < 250:
            base = Image.new("RGBA", rgba.size, (0, 0, 0, 255) if dark else (255, 255, 255, 255))
            return Image.alpha_composite(base, rgba).convert("RGB")
        return rgba.convert("RGB")
    if img.mode in ("I", "I;16", "I;16B", "I;16L", "F"):  # 16-bit scans: convert() alone clips to white
        lo, hi = img.getextrema()
        img = img.convert("F").point(lambda v, k=255.0 / ((hi - lo) or 1), o=lo: (v - o) * k)
        return img.convert("L").convert("RGB")
    return img.convert("RGB")


def _ocr_pictures(data: bytes) -> list:
    """Every picture to read in one file: all TIFF pages, distinct animation frames, the largest icon.

    Raises when the bytes cannot be decoded as a picture.
    """
    from PIL import Image, ImageOps

    img = Image.open(io.BytesIO(data))
    n = int(getattr(img, "n_frames", 1) or 1)
    cap = _OCR_MAX_PAGES if (img.format or "") == "TIFF" else _OCR_MAX_FRAMES
    idxs = range(n) if n <= cap else sorted({round(i * (n - 1) / (cap - 1)) for i in range(cap)})
    out, seen = [], set()
    for i in idxs:
        if n > 1:
            img.seek(i)
        img.load()
        alpha = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
        variants = [_flatten_image(img)]
        if alpha:
            dark = _flatten_image(img, dark=True)
            if dark.tobytes() != variants[0].tobytes():
                variants.append(dark)
        for pic in variants:
            try:
                pic = ImageOps.exif_transpose(pic) or pic
            except Exception:
                pass
            if min(pic.size) < 8:
                continue
            if n > 1 or alpha:
                h = hashlib.sha1(pic.tobytes()).digest()
                if h in seen:
                    continue
                seen.add(h)
            out.append(pic)
    return out


def _tile_cuts(length: int, tile: int, overlap: int) -> list[tuple[int, int]]:
    if length <= tile * 1.25:
        return [(0, length)]
    n = -(-(length - overlap) // (tile - overlap))
    step = (length - tile) / (n - 1)
    return [(int(i * step), int(i * step) + tile) for i in range(n)]


def _ocr_one_picture(pic, recognize) -> str:
    """Whole picture + tiles. recognize(PIL) -> [(text, left, top, right, bottom)] in pixels."""
    from PIL import Image

    w, h = pic.size
    if max(w, h) < 900:
        k = min(2.5, 1100.0 / max(w, h))
        pic = pic.resize((max(8, int(w * k)), max(8, int(h * k))), Image.Resampling.LANCZOS)
        w, h = pic.size
    xs = _tile_cuts(w, _OCR_TILE_W, _OCR_TILE_OVERLAP)
    ys = _tile_cuts(h, _OCR_TILE_H, _OCR_TILE_OVERLAP)
    whole, k = pic, 1.0
    if max(w, h) > 4096:
        k = 4096.0 / max(w, h)
        whole = pic.resize((max(8, int(w * k)), max(8, int(h * k))), Image.Resampling.LANCZOS)
    if len(xs) * len(ys) == 1:
        return "\n".join(t[0] for t in recognize(whole))

    def _tile(box) -> list[tuple]:
        x0, y0, x1, y1 = box
        kept = []
        for text, l, t, r, b in recognize(pic.crop(box)):
            size = max(1.0, min(b - t, r - l))
            # Cut by a tile border: half a number must never be reported as a number (a cut
            # mobile number looks like a 6-digit PIN). The neighbour tile has it complete.
            if (y0 > 0 and t < 2) or (y1 < h and b > (y1 - y0) - 2):
                continue
            words = text.split()
            # OCR may split the cut number with a space, so digits next to the cut go as well.
            if x0 > 0 and l < size * 1.5:
                words = words[1:]
                while words and words[0][:1].isdigit():
                    words = words[1:]
            if x1 < w and r > (x1 - x0) - size * 1.5:
                words = words[:-1]
                while words and words[-1][-1:].isdigit():
                    words = words[:-1]
            if words:
                kept.append((y0 + t, x0 + l, " ".join(words)))
        return kept

    jobs = [_ocr_pool().submit(_tile, (x0, y0, x1, y1)) for y0, y1 in ys for x0, x1 in xs]
    # Normal text comes from the tiles only: on a very wide line the whole-picture pass breaks
    # numbers in two by itself. It is used for text too large to fit inside a tile overlap.
    full = [(t / k, l / k, text, (b - t) / k) for text, l, t, r, b in recognize(whole)]
    rows = [row for job in jobs for row in job.result()]
    rows += [x[:3] for x in full if x[3] >= 40 or not rows]
    rows.sort(key=lambda x: (int(x[0] / 20), x[1]))
    have: set[str] = set()
    lines: list[str] = []
    for _top, _left, line in rows:
        key = re.sub(r"\W+", "", line).lower()
        if key and key not in have:
            have.add(key)
            lines.append(line)
    return "\n".join(lines)


_OCR_SHARED_LOCK = threading.Lock()
_OCR_SHARED: dict = {}  # (sha256, engine) -> Future, oldest first
_OCR_SHARED_MAX = 500


def _ocr_picture_file(data: bytes, recognize) -> str:
    """OCR of one picture file, done once per content.

    The same upload arrives under its CDN host and its chat site, often with two names, and OCR
    is the slowest step. A failed read is not remembered.
    """
    from concurrent.futures import Future

    key = (hashlib.sha256(data).digest(), getattr(recognize, "__name__", ""))
    with _OCR_SHARED_LOCK:
        fut = _OCR_SHARED.get(key)
        owner = fut is None
        if owner:
            fut = _OCR_SHARED[key] = Future()
            while len(_OCR_SHARED) > _OCR_SHARED_MAX:
                _OCR_SHARED.pop(next(iter(_OCR_SHARED)))
    if not owner:
        return fut.result()
    try:
        text = _ocr_picture_file_now(data, recognize)
    except BaseException as e:
        with _OCR_SHARED_LOCK:
            _OCR_SHARED.pop(key, None)
        fut.set_exception(e)
        raise
    if not text:
        with _OCR_SHARED_LOCK:
            _OCR_SHARED.pop(key, None)
    fut.set_result(text)
    return text


def _ocr_picture_file_now(data: bytes, recognize) -> str:
    """OCR every picture in the file, retrying once with stretched contrast when nothing was read."""
    from PIL import ImageOps

    parts: list[str] = []
    for pic in _ocr_pictures(data):
        t = _ocr_one_picture(pic, recognize).strip()
        if not t:
            lo_hi = pic.convert("L").getextrema()
            if lo_hi[1] - lo_hi[0] > 2:  # a blank page has nothing to stretch
                t = _ocr_one_picture(ImageOps.autocontrast(pic, cutoff=1), recognize).strip()
        if t and t not in parts:
            parts.append(t)
    return "\n".join(parts)


_NATIVE_OCR_WORKED = False  # Apple Vision answered at least once in this process


def native_ocr_is_enough() -> bool:
    """Vision works here, so a picture it finds empty is empty: do not spend seconds in tesseract."""
    return _NATIVE_OCR_WORKED


def _vision_recognize(pic) -> list[tuple]:
    global _NATIVE_OCR_WORKED
    buf = io.BytesIO()
    pic.save(buf, format="PNG", compress_level=1)
    w, h = pic.size
    boxes = _vision_ocr_boxes(buf.getvalue())
    _NATIVE_OCR_WORKED = True
    # Vision boxes are fractions with the origin at the bottom left.
    return [(s, x * w, (1 - y - bh) * h, (x + bw) * w, (1 - y) * h) for s, x, y, bw, bh in boxes]


def _extract_image_vision_ocr(data: bytes) -> str:
    """macOS OCR via Apple Vision — same role as Windows.Media.Ocr. Any format PIL or macOS can read."""
    if sys.platform != "darwin" or not data or len(data) < 32:
        return ""
    try:
        return _ocr_picture_file(data, _vision_recognize)
    except Exception as e:
        # Formats only macOS decodes (camera RAW, JPEG XL …): give Vision the file itself.
        try:
            return _vision_ocr_png_bytes(data).strip()
        except Exception:
            print(f"[Gateway Proxy] Apple Vision OCR unavailable: {e}")
            return ""


def _image_is_readable(data: bytes) -> bool:
    """False when no decoder here can open the picture, so "no text found" would be a guess."""
    try:
        return _ocr_pictures(data) is not None
    except Exception:
        if sys.platform != "darwin":
            return False
        try:
            _vision_ocr_png_bytes(data)
            return True
        except Exception:
            return False


def _windows_recognize(pic) -> list[tuple]:
    return _run_async(_windows_ocr_boxes(pic)) or []


def _extract_image_windows_ocr(data: bytes) -> str:
    """Native OS OCR: Windows.Media.Ocr on Windows (built into Windows 10+), Apple Vision on macOS."""
    if sys.platform == "darwin":
        return _extract_image_vision_ocr(data)
    if not data or len(data) < 32:
        return ""
    try:
        return _ocr_picture_file(data, _windows_recognize)
    except Exception as tile_exc:
        print(f"[Gateway Proxy] tiled OCR unavailable, reading the whole picture: {tile_exc}")
    img = _prepare_ocr_image(data)
    if img is None:
        return ""
    try:
        text = _run_async(_windows_ocr_pil(img)) or ""
        return str(text).strip()
    except Exception as e:
        print(f"[Gateway Proxy] Windows OCR unavailable: {e}")
        return ""


def _resolve_tesseract_cmd() -> str:
    """Locate tesseract binary: PATH, then common Homebrew / Program Files installs."""
    import shutil as _shutil

    candidates: list[str] = []
    found = _shutil.which("tesseract")
    if found:
        candidates.append(found)
    if sys.platform == "win32":
        candidates.extend(
            (
                r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            )
        )
    else:
        candidates.extend(("/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract"))
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


def _extract_image_tesseract(data: bytes) -> str:
    """OCR via pytesseract when installed on the laptop."""
    if not data or len(data) < 32 or native_ocr_is_enough():
        return ""
    try:
        import pytesseract  # type: ignore
    except Exception:
        return ""
    img = _prepare_ocr_image(data)
    if img is None:
        return ""
    try:
        _cmd = _resolve_tesseract_cmd()
        if _cmd:
            pytesseract.pytesseract.tesseract_cmd = _cmd
        # PSM 6 = assume a uniform block of text; good default for screenshots/docs
        text = (pytesseract.image_to_string(img, config="--psm 6") or "").strip()
        if not text:
            text = (pytesseract.image_to_string(img) or "").strip()
        return text
    except Exception:
        return ""


def _looks_like_video(data: bytes, content_type: str = "", file_name: str = "") -> bool:
    """True for video uploads (mp4/mov/webm/mkv/avi) — scan via audio-track STT when possible."""
    ct = (content_type or "").lower()
    fn = (file_name or "").lower()
    if ct.startswith("video/"):
        return True
    if ct.startswith("audio/"):
        return False
    if fn.endswith((".mp4", ".mov", ".mkv", ".avi", ".m4v", ".wmv", ".mpeg", ".mpg")):
        return True
    if not data or len(data) < 12:
        return fn.endswith(".webm")
    head = data[:32]
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        # ISO BMFF video brands (m4a still handled as audio later).
        if brand in (b"isom", b"iso2", b"mp41", b"mp42", b"avc1", b"dash", b"M4V ", b"qt  "):
            return True
    if head[:4] == b"RIFF" and len(data) >= 12 and data[8:12] == b"AVI ":
        return True
    if head[:4] == b"\x1aE\xdf\xa3":
        # Matroska/WebM: video only when a video track codec is present (mic recordings are audio-only).
        return bool(re.search(rb"V_(?:VP[89]|AV1|MPEG|MS/|THEORA|UNCOMPRESSED)", data[:65536]))
    return False


def _looks_like_audio(data: bytes, content_type: str = "", file_name: str = "") -> bool:
    """True for voice notes / audio file uploads (wav/mp3/m4a/ogg/webm/aac/flac)."""
    ct = (content_type or "").lower()
    fn = (file_name or "").lower()
    if ct.startswith("video/") or fn.endswith((".mp4", ".mov", ".mkv", ".avi", ".m4v", ".wmv")):
        return False
    if ct.startswith("audio/") or "audio" in ct.split(";")[0]:
        return True
    if fn.endswith((".wav", ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".webm", ".flac", ".wma")):
        return True
    if not data or len(data) < 12:
        return False
    head = data[:16]
    if head[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return True
    if head[:3] == b"ID3" or head[:2] == b"\xff\xfb" or head[:2] == b"\xff\xf3":
        return True  # mp3
    if head[:4] == b"fLaC" or head[:4] == b"OggS":
        return True
    if head[:4] == b"\x1a\x45\xdf\xa3":  # EBML (WebM Opus browser voice recording)
        return True
    if head[4:8] == b"ftyp":  # m4a/mp4 container
        return True
    return False


def _extract_transcript_fields_from_json(raw_text: str) -> str:
    """Many AI sites STT locally and send transcript JSON with the voice blob."""
    if not raw_text or len(raw_text) < 8:
        return ""
    low = raw_text.lower()
    if not any(
        k in low
        for k in (
            "transcript", "transcription", "spoken", "voice", "dictation",
            "asr", "speech_to_text", "speechtext", "audio_transcript", "audio_text",
            "transcribed_text", "transcribed_prompt", "spoken_text", "speech_text",
            "recognized_text", "spoken_query", "voice_prompt", "utterance", "speech",
            "caption", "user_speech", "voice_input", "input_audio", "audio_input",
        )
    ):
        return ""
    try:
        data = json.loads(raw_text)
    except Exception:
        # Regex fallback for nested / escaped transcripts
        parts = []
        for pat in (
            r'"(?:transcript|transcription|spoken_text|speech_text|dictation|asr_text|audio_transcript|audio_text|voice_text|transcribed_text|transcribed_prompt|utterance|user_speech)"\s*:\s*"((?:\\.|[^"\\])*)"',
            r'"(?:transcript|transcription)"\s*:\s*"((?:\\.|[^"\\])*)"',
        ):
            for m in re.finditer(pat, raw_text, re.I):
                try:
                    val = json.loads(f'"{m.group(1)}"')
                except Exception:
                    val = m.group(1).replace("\\n", "\n").replace('\\"', '"')
                val = (val or "").strip()
                if val and looks_like_user_prompt(val):
                    parts.append(val)
        return "\n".join(parts)

    found: list[str] = []

    def walk(obj, depth=0):
        if depth > 8 or len(found) >= 5:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = str(k).lower()
                if kl in (
                    "transcript", "transcription", "spoken_text", "speech_text",
                    "dictation", "asr_text", "voice_text", "recognized_text",
                    "audio_transcript", "spoken", "audio_text", "spoken_query", "voice_prompt",
                    "transcribed_text", "transcribed_prompt", "utterance", "speech", "user_speech",
                    "voice_input",
                ) and isinstance(v, str) and v.strip():
                    if looks_like_user_prompt(v.strip()):
                        found.append(v.strip())
                elif kl == "content" and isinstance(v, list):
                    for elem in v:
                        if isinstance(elem, dict):
                            t_val = elem.get("text") or elem.get("transcript")
                            if isinstance(t_val, str) and t_val.strip() and looks_like_user_prompt(t_val.strip()):
                                found.append(t_val.strip())
                else:
                    walk(v, depth + 1)
        elif isinstance(obj, list):
            for item in obj:
                walk(item, depth + 1)

    walk(data)
    return "\n".join(found)


def _audio_to_wav_path(data: bytes, content_type: str = "", file_name: str = "") -> str | None:
    """Write audio to a temp path; convert to WAV when possible for Windows STT."""
    import tempfile
    import os

    if not data or len(data) < 64:
        return None
    if len(data) > (1 << 40):
        data = data[: (1 << 40)]

    fn = (file_name or "").lower()
    ct = (content_type or "").lower()
    suffix = ".bin"
    for ext in (".wav", ".mp3", ".m4a", ".ogg", ".webm", ".flac", ".aac", ".wma", ".opus"):
        if fn.endswith(ext) or ext.replace(".", "") in ct:
            suffix = ext
            break
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        suffix = ".wav"

    fd, path = tempfile.mkstemp(prefix="gateway_voice_", suffix=suffix)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)

    if path.lower().endswith(".wav"):
        return path

    # Prefer ffmpeg on PATH (common on IT images) to produce PCM WAV for System.Speech
    wav_path = path + ".wav"
    try:
        import shutil
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            proc = _run_hidden(
                [ffmpeg, "-y", "-i", path, "-ac", "1", "-ar", "16000", wav_path],
                timeout=None,  # long voice files: finish convert, no time-cut
            )
            if proc.returncode == 0 and os.path.isfile(wav_path) and os.path.getsize(wav_path) > 64:
                try:
                    os.remove(path)
                except Exception:
                    pass
                return wav_path
    except Exception as e:
        print(f"[Gateway Proxy] ffmpeg voice convert skipped: {e}")

    # Optional pydub (if installed + ffmpeg)
    try:
        from pydub import AudioSegment  # type: ignore
        fmt = suffix.lstrip(".")
        if fmt == "mp3":
            seg = AudioSegment.from_mp3(path)
        elif fmt in ("ogg", "oga", "opus"):
            seg = AudioSegment.from_ogg(path)
        elif fmt == "wav":
            seg = AudioSegment.from_wav(path)
        else:
            seg = AudioSegment.from_file(path)
        seg = seg.set_channels(1).set_frame_rate(16000)
        seg.export(wav_path, format="wav")
        if os.path.isfile(wav_path) and os.path.getsize(wav_path) > 64:
            try:
                os.remove(path)
            except Exception:
                pass
            return wav_path
    except Exception:
        pass

    return path  # may still be useful for whisper


def _windows_system_speech_stt(wav_path: str) -> str:
    """Offline STT via Windows System.Speech (dictation grammar) for WAV files.

    Windows-only. macOS must never spawn PowerShell (wastes timeout / can error-log).
    Cross-platform voice DLP uses faster-whisper first on both OS.
    """
    import os

    if sys.platform != "win32":
        return ""
    if not wav_path or not os.path.isfile(wav_path):
        return ""
    # Escape for PowerShell single-quoted string
    safe = wav_path.replace("'", "''")
    ps = f"""
Add-Type -AssemblyName System.Speech
$engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine
try {{
  $engine.SetInputToWaveFile('{safe}')
  $engine.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
  $result = $engine.Recognize()
  if ($result -ne $null) {{ $result.Text }}
}} finally {{
  $engine.Dispose()
}}
"""
    try:
        proc = _run_hidden(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
            timeout=None,  # long dictation: wait for STT to finish
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        text = (proc.stdout or "").strip()
        if text and looks_like_user_prompt(text):
            return text
    except Exception as e:
        print(f"[Gateway Proxy] Windows System.Speech STT failed: {e}")
    return ""


_FW_MODEL = None
_FW_MODEL_LOCK = threading.Lock()


def _faster_whisper_model_dir() -> str:
    """Locate the bundled faster-whisper model (offline). Empty string -> let the library download 'tiny'."""
    import os

    cands: list[str] = []
    env = (os.environ.get("GATEWAY_STT_MODEL_DIR") or "").strip()
    if env:
        cands.append(env)
    meipass = getattr(sys, "_MEIPASS", "") or ""
    if meipass:
        cands.append(os.path.join(meipass, "models", "faster-whisper-tiny"))
    try:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        cands.append(os.path.join(exe_dir, "models", "faster-whisper-tiny"))
        cands.append(os.path.join(exe_dir, "..", "Resources", "models", "faster-whisper-tiny"))
    except Exception:
        pass
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        cands.append(os.path.join(here, "..", "..", "models", "faster-whisper-tiny"))
    except NameError:
        pass
    for c in cands:
        try:
            if os.path.isfile(os.path.join(c, "model.bin")):
                return os.path.abspath(c)
        except Exception:
            continue
    return ""


def _get_faster_whisper_model():
    global _FW_MODEL
    if _FW_MODEL is not None:
        return _FW_MODEL
    with _FW_MODEL_LOCK:
        if _FW_MODEL is not None:
            return _FW_MODEL
        from faster_whisper import WhisperModel  # type: ignore

        src = _faster_whisper_model_dir() or "tiny"
        _FW_MODEL = WhisperModel(src, device="cpu", compute_type="int8", cpu_threads=4)
        return _FW_MODEL


def _whisper_stt(path: str) -> str:
    """Local speech-to-text: bundled faster-whisper (offline, any audio/video container via PyAV),
    then optional openai-whisper / speech_recognition if installed."""
    if not path:
        return ""
    # faster-whisper
    try:
        model = _get_faster_whisper_model()
        try:
            segments, _info = model.transcribe(
                path, beam_size=1, vad_filter=True, condition_on_previous_text=False
            )
            parts = [s.text.strip() for s in segments if getattr(s, "text", None)]
        except Exception:
            segments, _info = model.transcribe(path, beam_size=1, condition_on_previous_text=False)
            parts = [s.text.strip() for s in segments if getattr(s, "text", None)]
        text = " ".join(parts).strip()
        # VAD can drop short clips with no error — retry full audio without VAD before other backends.
        if not text:
            try:
                segments, _info = model.transcribe(
                    path, beam_size=1, condition_on_previous_text=False
                )
                parts = [s.text.strip() for s in segments if getattr(s, "text", None)]
                text = " ".join(parts).strip()
            except Exception:
                pass
        if text:
            return text
    except Exception as e:
        print(f"[Gateway Proxy] faster-whisper STT unavailable: {e}")
    # openai-whisper
    try:
        import whisper  # type: ignore

        model = whisper.load_model("tiny")
        result = model.transcribe(path)
        text = (result.get("text") or "").strip()
        if text:
            return text
    except Exception:
        pass
    # speech_recognition + whisper backend
    try:
        import speech_recognition as sr  # type: ignore

        r = sr.Recognizer()
        with sr.AudioFile(path) as source:
            audio = r.record(source)
        if hasattr(r, "recognize_whisper"):
            text = (r.recognize_whisper(audio, model="tiny") or "").strip()
            if text:
                return text
    except Exception:
        pass
    return ""


def _extract_audio_metadata_text(data: bytes) -> str:
    """Extract embedded ID3, MP4 metadata, and text tags from audio files without FFmpeg."""
    if not data or len(data) < 32:
        return ""
    tags: list[str] = []
    # 1. ID3v2 for MP3 / AIFF / WAV
    if data[:3] == b"ID3" and len(data) >= 10:
        try:
            size = ((data[6] & 0x7F) << 21) | ((data[7] & 0x7F) << 14) | ((data[8] & 0x7F) << 7) | (data[9] & 0x7F)
            tag_data = data[10 : 10 + min(size, len(data) - 10)]
            idx = 0
            while idx < len(tag_data) - 10:
                fid = tag_data[idx : idx + 4]
                if fid == b"\x00\x00\x00\x00":
                    break
                fsize = int.from_bytes(tag_data[idx + 4 : idx + 8], "big")
                if fsize <= 0 or idx + 10 + fsize > len(tag_data):
                    break
                fbody = tag_data[idx + 10 : idx + 10 + fsize]
                idx += 10 + fsize
                if fid in (b"TIT2", b"TPE1", b"TALB", b"COMM", b"USLT", b"TXXX", b"TIT3", b"TCON", b"TIT1"):
                    enc = fbody[0] if fbody else 0
                    raw_text = fbody[1:]
                    encoding = "latin-1" if enc == 0 else ("utf-16" if enc in (1, 2) else "utf-8")
                    try:
                        t = raw_text.decode(encoding, errors="ignore").strip("\x00").strip()
                        if t and len(t) >= 2 and t not in tags:
                            tags.append(t)
                    except Exception:
                        pass
        except Exception:
            pass

    # 2. OGG / Vorbis / Opus comment headers
    if b"OggS" in data[:64] or b"OpusTags" in data[:2048] or b"vorbis" in data[:2048]:
        try:
            for m in re.finditer(rb'(?:TITLE|ARTIST|ALBUM|DESCRIPTION|COMMENT|TRANSCRIPT)=([^\x00\r\n]{2,500})', data[:65536], re.I):
                val = m.group(1).decode("utf-8", errors="ignore").strip()
                if val and val not in tags:
                    tags.append(val)
        except Exception:
            pass

    # 3. MP4 / M4A metadata atoms
    if b"ftyp" in data[:32] or b"moov" in data[:4096]:
        try:
            for m in re.finditer(rb'(?:\xa9nam|\xa9ART|\xa9alb|\xa9cmt|desc)\x00[^\x00]{4,8}\x00([A-Za-z0-9 _\-\.,;:\(\)\?!]{3,200})', data[:65536]):
                val = m.group(1).decode("utf-8", errors="ignore").strip()
                if val and val not in tags:
                    tags.append(val)
        except Exception:
            pass

    if tags:
        return "[AUDIO METADATA: " + " | ".join(tags) + "]"
    return ""


def _extract_audio_text(data: bytes, content_type: str = "", file_name: str = "") -> str:
    """
    Speech-to-text for voice / audio uploads so Guard Rules can scan spoken content.
    Same primary path on macOS and Windows:
    1) faster-whisper / Whisper (bundled or installed) — both OS
    2) Windows System.Speech on WAV — Windows only (never on Mac)
    3) Pure Python ID3 / Vorbis / MP4 embedded tags & description
    4) Transparent media label fallback for DLP rule matching
    """
    import os

    if not data or len(data) < 64:
        return ""
    path = None
    try:
        path = _audio_to_wav_path(data, content_type, file_name)
        if path:
            # Primary: Whisper on BOTH Mac and Windows (parity).
            text = _whisper_stt(path)
            if text:
                print(f"[Gateway Proxy] Voice STT (Whisper) | {len(text)} chars | {file_name or 'audio'}")
                return text
            # Windows-only native fallback (skip on darwin — no PowerShell).
            if sys.platform == "win32":
                wav = path if path.lower().endswith(".wav") else None
                if wav:
                    text = _windows_system_speech_stt(wav)
                    if text:
                        print(f"[Gateway Proxy] Voice STT (Windows) | {len(text)} chars | {file_name or 'audio'}")
                        return text
    except Exception as e:
        print(f"[Gateway Proxy] Voice STT error: {e}")
    finally:
        if path:
            try:
                os.remove(path)
            except Exception:
                pass
            try:
                if path.endswith(".wav") is False and os.path.isfile(path + ".wav"):
                    os.remove(path + ".wav")
            except Exception:
                pass

    # Fallback 1: Pure-Python embedded ID3 / MP4 / Vorbis tags without FFmpeg
    meta = _extract_audio_metadata_text(data)
    if meta:
        return meta

    # Fallback 2: generic audio presence tag — never embed the upload filename
    # (Guard Rules must not Block/Warn on the file name alone).
    return "[AUDIO_MEDIA] (Spoken Audio Media File)"


def _plain_text_score(text: str) -> float:
    """Higher = more likely real text (letters/digits/words), lower = binary-as-latin1 junk."""
    if not text:
        return 0.0
    sample = text[:8192]
    if not sample.strip():
        return 0.0
    printable = sum(1 for ch in sample if ch.isprintable() or ch in "\r\n\t")
    total = max(1, len(sample))
    printable_ratio = printable / total
    if printable_ratio < 0.55:
        return 0.0
    nul = sample.count("\x00")
    if nul / total > 0.02:
        return 0.0
    words = re.findall(r"[^\W\d_]{2,}", sample, flags=re.UNICODE)
    word_ratio = min(1.0, (sum(len(w) for w in words) / total) if total else 0.0)
    # Prefer decodes that keep more real words and fewer replacement/control chars.
    ctrl = sum(1 for ch in sample if ord(ch) < 9 or 14 <= ord(ch) < 32)
    return printable_ratio * 0.55 + word_ratio * 0.40 + (0.05 if ctrl / total < 0.02 else 0.0)


def _extract_plain_text_bytes(data: bytes) -> str:
    """Decode plain/code uploads across common encodings (UTF-8/16, Windows, CJK, etc.)."""
    if not data:
        return ""
    # Skip obvious binary without text
    if data.startswith(b"\x89PNG") or data.startswith(b"\xff\xd8\xff") or data.startswith(b"GIF8"):
        return ""
    if data[:2] == b"PK" or data[:5] == b"%PDF-":
        return ""
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return ""
    if data[:4] == b"MZ\x90\x00" or data[:4] == b"\x7fELF" or data[:4] == b"\x00asm":
        return ""

    sample = data
    # BOM-first fast paths
    bom_tries: list[tuple[str, bytes]] = []
    if sample.startswith(b"\xff\xfe"):
        bom_tries.append(("utf-16-le", sample[2:]))
    elif sample.startswith(b"\xfe\xff"):
        bom_tries.append(("utf-16-be", sample[2:]))
    elif sample.startswith(b"\xef\xbb\xbf"):
        bom_tries.append(("utf-8-sig", sample))
    elif sample.startswith(b"\xff\xfe\x00\x00"):
        bom_tries.append(("utf-32-le", sample))
    elif sample.startswith(b"\x00\x00\xfe\xff"):
        bom_tries.append(("utf-32-be", sample))

    candidates: list[tuple[float, str]] = []
    for enc, blob in bom_tries:
        try:
            text = blob.decode(enc, errors="strict")
        except Exception:
            try:
                text = blob.decode(enc, errors="ignore")
            except Exception:
                continue
        score = _plain_text_score(text)
        if score > 0:
            candidates.append((score + 0.15, text))  # BOM bonus

    # Heuristic UTF-16LE without BOM (every other byte NUL in the head)
    if not bom_tries and len(sample) >= 8 and sample[1:2] == b"\x00" and sample[3:4] == b"\x00":
        try:
            text = sample.decode("utf-16-le", errors="ignore")
            score = _plain_text_score(text)
            if score > 0:
                candidates.append((score + 0.08, text))
        except Exception:
            pass

    codecs = (
        "utf-8",
        "utf-8-sig",
        "cp1252",
        "latin-1",
        "cp1251",
        "iso-8859-1",
        "iso-8859-15",
        "gb18030",
        "big5",
        "shift_jis",
        "euc_jp",
        "euc_kr",
    )
    # UTF-16 without BOM only when the byte pattern is clearly UTF-16 (many NULs).
    # Otherwise even-length UTF-8 JSON/text "strict-decodes" as garbage CJK.
    head = sample[:4096]
    nul_odd = sum(1 for i in range(1, len(head), 2) if head[i] == 0) if head else 0
    nul_even = sum(1 for i in range(0, len(head), 2) if head[i] == 0) if head else 0
    pairs = max(1, len(head) // 2)
    if nul_odd / pairs >= 0.35:
        codecs = codecs + ("utf-16-le", "utf-16")
    if nul_even / pairs >= 0.35:
        codecs = codecs + ("utf-16-be",)

    for enc in codecs:
        try:
            text = sample.decode(enc, errors="strict")
        except Exception:
            continue
        score = _plain_text_score(text)
        if score > 0:
            # Prefer strict UTF-8 slightly when it works
            if enc in ("utf-8", "utf-8-sig"):
                score += 0.05
            candidates.append((score, text))

    if not candidates:
        # Last resort: latin-1 always succeeds; keep only if printable enough
        try:
            text = sample.decode("latin-1", errors="ignore")
        except Exception:
            return ""
        if _plain_text_score(text) <= 0:
            return ""
        return text

    candidates.sort(key=lambda x: x[0], reverse=True)
    best_score, best = candidates[0]
    if best_score < 0.45:
        return ""
    sample_chk = best[:4096]
    printable = sum(1 for ch in sample_chk if ch.isprintable() or ch in "\r\n\t")
    total_len = max(1, len(sample_chk))
    if len(sample_chk) >= 8 and (printable / total_len) < 0.65:
        return ""
    if len(sample_chk) < 8 and (printable / total_len) < 0.8:
        return ""
    return best


def _extract_binary_strings(data: bytes, min_len: int = 4, max_chars: int = 1 << 40) -> str:
    """Extract printable ASCII + UTF-16LE/BE string runs from binaries (PE, DB, models, etc.)."""
    if not data:
        return ""
    extracted: list[str] = []
    seen: set[str] = set()
    total = 0

    def _add(s: str) -> bool:
        nonlocal total
        s = (s or "").strip()
        if len(s) < min_len:
            return True
        key = s[:160].lower()
        if key in seen:
            return True
        # Drop pure hex / OLE structural noise that wastes rule budget
        low = s.lower()
        if low in (
            "root entry", "compobj", "summaryinformation", "documentsummaryinformation",
            "worddocument", "workbook", "powerpoint document",
        ):
            return True
        seen.add(key)
        extracted.append(s)
        total += len(s) + 1
        return total < max_chars

    # ASCII / UTF-8-ish printable runs
    for r in re.findall(rb"[\x20-\x7E\t\r\n]{%d,}" % min_len, data):
        if not _add(r.decode("latin-1", errors="ignore")):
            break

    # UTF-16LE printable runs (Windows PE / Office / .NET)
    if total < max_chars:
        for r in re.findall(rb"(?:[\x20-\x7E\t\r\n]\x00){%d,}" % min_len, data):
            try:
                s = r.decode("utf-16-le", errors="ignore")
            except Exception:
                continue
            if not _add(s):
                break

    # UTF-16BE printable runs
    if total < max_chars:
        for r in re.findall(rb"(?:\x00[\x20-\x7E\t\r\n]){%d,}" % min_len, data):
            try:
                s = r.decode("utf-16-be", errors="ignore")
            except Exception:
                continue
            if not _add(s):
                break

    return "\n".join(extracted)[:max_chars]


_PLAIN_TEXT_EXTS = frozenset({
    # 1. Documents & Office text
    ".txt", ".text", ".md", ".markdown", ".mdown", ".tex", ".latex", ".rtf",
    ".csv", ".tsv", ".fb2",
    # 2. Programming and Source Code
    ".py", ".pyw", ".pyi", ".pyx", ".js", ".mjs", ".cjs", ".jsx",
    ".ts", ".tsx", ".mts", ".cts", ".html", ".htm", ".css", ".sass", ".scss",
    ".less", ".java", ".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx",
    ".cs", ".csx", ".fs", ".fsi", ".fsx", ".go", ".rs", ".rlib", ".php",
    ".phtml", ".phar", ".rb", ".rake", ".gemspec", ".swift", ".kt", ".kts",
    ".dart", ".r", ".rmd", ".m", ".mlx", ".jl", ".scala", ".sc",
    ".pl", ".pm", ".t", ".lua", ".sh", ".bash", ".zsh", ".fish", ".bat",
    ".cmd", ".ps1", ".psm1", ".psd1", ".asm", ".s", ".f", ".for", ".f90",
    ".f95", ".cbl", ".cob", ".cpy", ".mm", ".ex", ".exs", ".erl", ".hrl",
    ".hs", ".lhs", ".clj", ".cljs", ".cljc", ".edn", ".lisp", ".lsp", ".cl",
    ".pro", ".sol", ".sql", ".graphql", ".gql", ".proto", ".wat", ".ipynb",
    # 3. Web Development, Configuration and Project Files
    ".json", ".jsonl", ".ndjson", ".xml", ".yaml", ".yml", ".toml", ".ini",
    ".conf", ".config", ".cfg", ".env", ".properties", ".editorconfig", ".map",
    ".vue", ".svelte", ".aspx", ".ascx", ".cshtml", ".razor", ".manifest",
    ".webmanifest", ".tf", ".tfvars", ".tfstate", ".j2", ".jinja", ".jinja2",
    ".cmake", ".gradle", ".pom", ".sln", ".slnx", ".csproj", ".vcxproj",
    ".fsproj", ".lock", ".diff", ".patch", ".log", ".jsonc", ".dockerfile", ".makefile",
    # 4. Vector Graphics text
    ".svg",
    # 5. Subtitle / Caption text
    ".srt", ".vtt", ".ass", ".ssa", ".ttml", ".dfxp",
    # 6. Database scripts & exports
    ".dump",
    # 7. AI config, prompt templates & tokenizers
    ".prompt", ".jinja", ".jinja2", ".j2", ".dvc",
    # 8. Security, Certificates & Cryptographic text
    ".pem", ".crt", ".cer", ".cert", ".csr", ".key", ".pub", ".asc", ".sig",
    ".sha256", ".sha512", ".md5", ".sha1", ".spdx", ".gpg", ".pgp",
    # 9. Email, Messaging & Contacts
    ".eml", ".vcf", ".ics", ".ical",
    # 10. CAD, 3D Models & Hardware text
    ".obj", ".stl", ".gcode", ".nc", ".tap", ".scad", ".dxf", ".step", ".stp",
    ".iges", ".igs", ".kicad_sch", ".kicad_pcb", ".gbr", ".ger", ".gtl",
    ".gbl", ".brd", ".sch", ".x_t", ".x_b", ".lvproj", ".slx", ".mdl",
    ".cnc", ".stpnc", ".schdoc", ".pcbdoc",
    # 11. GIS & Maps text
    ".geojson", ".kml", ".gpx", ".tab", ".mif", ".mid", ".topojson", ".wkt",
    ".prj", ".osm", ".lottie", ".m3u8", ".mpd",
    # 12. OS & System text
    ".reg", ".service", ".socket", ".timer", ".cron", ".plist",
    # 13. Scientific & Research text
    ".bib", ".ris", ".rdf", ".fa", ".fasta", ".fna", ".fq", ".fastq",
    ".sam", ".pdb", ".cif", ".qmd", ".nb", ".wl", ".enl", ".enlx",
    # 14. E-commerce & Business data text
    ".edi", ".x12", ".ofx", ".qfx", ".qif",
    # 15. Shaders
    ".hlsl", ".glsl", ".shader",
    # 16. Localization & Misc text
    ".po", ".pot", ".mo", ".xliff", ".xlf", ".strings", ".stringsdict",
    ".arb", ".rc", ".res", ".har", ".mhtml", ".mht",
    # 17. iOS/macOS UI files (XML)
    ".storyboard", ".xib",
    # 18. Games / 3D assets (text-based formats)
    ".usda", ".x3d", ".x3dv", ".wrl", ".godot", ".tscn", ".tres",
    ".unity", ".prefab", ".asset",
    # 19. Music project text formats
    ".sfz", ".logicx",
    # 20. Video production text
    ".fcpxml", ".aepx",
})

_STANDALONE_FILENAMES = frozenset({
    "dockerfile", ".dockerignore", "makefile", "jenkinsfile", "procfile",
    "gemfile", "rakefile", "justfile", "brewfile", "vagrantfile", "license",
    "license.txt", "licence", "readme", "readme.txt", "readme.md", "changelog",
    "contributing", "codeowners", "notice", ".gitignore", ".gitattributes",
    ".editorconfig", ".env", ".env.local", ".env.production", ".env.development",
    ".npmrc", ".pypirc", ".bashrc", ".zshrc", ".profile", ".nvmrc", ".node-version",
    "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    "requirements.txt", "pyproject.toml", "setup.py", "setup.cfg", "cargo.toml",
    "cargo.lock", "go.mod", "go.sum", "pom.xml", "cmakelists.txt", "config",
    "authorized_keys", "known_hosts", "id_rsa", "id_ed25519", "robots.txt",
    "sitemap.xml", "manifest.json", "site.webmanifest", "compose.yaml",
    "compose.yml", "docker-compose.yml", "chart.yaml", "values.yaml",
    "mlmodel", "config.json", "tokenizer.json", "tokenizer_config.json",
    "vocab.json", "merges.txt",
})

_BINARY_DATA_EXTS = frozenset({
    # Executables / binaries
    ".exe", ".dll", ".sys", ".cpl", ".scr", ".msp", ".msix", ".appx",
    ".appxbundle", ".so", ".dylib", ".kext", ".dex", ".odex", ".vdex", ".elf",
    ".bin", ".hex", ".fw", ".o", ".dsym", ".core", ".dmp",
    ".wasm",
    # AI / ML models
    ".pt", ".pth", ".jit", ".tflite", ".keras", ".weights.h5", ".onnx",
    ".blob", ".engine", ".plan", ".mlmodel", ".mlpackage", ".gguf", ".ggml",
    ".safetensors", ".spm", ".ckpt", ".checkpoint", ".npz", ".npy", ".ubj",
    ".model", ".cbm", ".faiss", ".index", ".ann", ".lance", ".onnx_data",
    # Databases / data storage
    ".db", ".sqlite", ".sqlite3", ".backup", ".mdb", ".accdb", ".bak",
    ".trn", ".exp", ".dat", ".duckdb", ".ldb", ".sst", ".parquet", ".orc",
    ".avro", ".feather", ".arrow", ".arrows", ".h5", ".hdf5", ".pkl",
    ".pickle", ".joblib", ".pb", ".protobuf", ".msgpack", ".mpk", ".bson",
    ".cbor", ".sas7bdat", ".sas7bcat", ".xpt", ".sav", ".zsav", ".por",
    ".dta", ".wal", ".ibd",
    # Crypto / certs binary
    ".p12", ".pfx", ".der", ".jks", ".keystore", ".pk8", ".p7b", ".p7c", ".p7s", ".hc",
    # Fonts (binary)
    ".ttf", ".otf", ".woff", ".woff2", ".eot", ".pfa", ".pfb", ".afm",
    ".pfm", ".ttc", ".otc", ".sfd",
    # CAD / 3D binary
    ".dwg", ".glb", ".fbx", ".3ds", ".sldprt", ".sldasm", ".slddrw",
    ".f3d", ".f3z", ".fcstd", ".skp", ".rvt", ".rfa", ".ifc",
    ".blend", ".3mf", ".amf", ".gltf",
    # GIS binary
    ".shp", ".shx", ".dbf", ".gpkg", ".fgb", ".las", ".laz",
    ".grib", ".grb", ".grb2", ".mbtiles", ".pmtiles", ".pbf",
    # System / VM images
    ".lnk", ".evtx", ".pf", ".crash", ".ips", ".swp", ".swo",
    ".vmdk", ".vdi", ".vhd", ".vhdx", ".qcow2", ".vmx", ".vbox",
    ".ovf", ".ova", ".rom", ".cap", ".fd",
    # Research / science binary
    ".fits", ".fit", ".fts", ".dcm", ".nii", ".bam", ".zarr",
    # Business data binary
    ".qbb", ".qbm", ".qbw",
    # Games / 3D assets binary
    ".unitypackage", ".uproject", ".uasset", ".umap",
    ".mcworld", ".mca", ".save", ".pak",
    ".pck", ".bundle", ".usd", ".usdc", ".usdz", ".bvh", ".x3db",
    # Email / calendar binary
    ".pst", ".ost", ".mbox", ".emlx", ".msg",
    # Audio project / instrument binary
    ".sf2", ".aup3", ".band", ".als", ".flp", ".ptx",
    # Image / raster binary (not routed via image extractor)
    ".psd", ".psb", ".ai", ".indd", ".idml", ".cdr", ".xcf", ".kra",
    ".afphoto", ".afdesign", ".raw", ".dng", ".cr2", ".cr3", ".nef",
    ".arw", ".orf", ".rw2", ".raf", ".exr", ".hdr", ".tga",
    ".dds", ".ktx", ".ktx2", ".ora", ".wmf", ".emf", ".jxl",
    ".jp2", ".j2k", ".pbm", ".pgm", ".ppm", ".pnm",
    # eBook binary
    ".djvu", ".djv", ".azw", ".azw3", ".kfx", ".mobi", ".cbz", ".cbr",
    ".epub",
    # Misc web archive & packages
    ".warc", ".wacz", ".asice", ".asics",
    # Additional bytecode & archives
    ".class", ".pyc", ".pyd", ".jar", ".war",
    # Additional documents & diagrams
    ".eps", ".ps", ".xps", ".oxps", ".vsd", ".vsdx", ".numbers",
    # Additional research & science data
    ".mat", ".rdata", ".rds",
    # Additional GIS & engineering
    ".kmz", ".vi",
})


def _sniff_zip_ooxml_kind(data: bytes) -> str:
    """Return docx/xlsx/pptx/odf/zip from ZIP central directory — never guess from PK alone."""
    if not data:
        return ""
    zdata = None
    try:
        zdata = _office_zip_bytes(data)
    except Exception:
        zdata = None
    if not zdata and data[:2] == b"PK":
        zdata = data
    if not zdata:
        return ""
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            names = zf.namelist()
            if "word/document.xml" in names or any(n.startswith("word/") for n in names):
                return "docx"
            if any(n.startswith("xl/") for n in names):
                return "xlsx"
            if any(n.startswith("ppt/slides/") or n.startswith("ppt/") for n in names):
                return "pptx"
            if "content.xml" in names or any(n.startswith("Thumbnails/") for n in names):
                try:
                    mt = zf.read("mimetype").decode("utf-8", errors="ignore")
                    if "opendocument" in mt:
                        return "odf"
                except Exception:
                    if "content.xml" in names:
                        return "odf"
    except Exception:
        return ""
    return "zip"


def _classify_upload_kind(data: bytes, content_type: str = "", file_name: str = "") -> str:
    """Classify upload bytes so we use one extractor per file type (not all at once).

    Priority: magic bytes → ZIP layout → content-type → filename extension.
    Legacy OLE (.doc/.xls/.ppt) must NOT be routed as OOXML (.docx/.xlsx/.pptx).
    CSV/TSV stay plain text — never xlsx.
    """
    ct = (content_type or "").lower()
    fn = (file_name or "").lower()
    base = fn.replace("\\", "/").rsplit("/", 1)[-1].strip()
    # Prefer last extension; avoid treating ".docx" as ending with ".doc"
    ext = ("." + base.rsplit(".", 1)[-1]) if "." in base else ""

    # Legacy OLE extensions (exact — never match .docx via endswith(".doc"))
    _ole_exts = (".doc", ".xls", ".ppt", ".msg", ".dot", ".xlt", ".pot", ".vsd", ".pub")
    _ooxml_word = (".docx", ".docm", ".dotx", ".dotm")
    _ooxml_excel = (".xlsx", ".xlsm", ".xlsb", ".xltx", ".xltm")
    _ooxml_ppt = (".pptx", ".pptm", ".potx", ".potm", ".ppsx", ".ppsm", ".key")

    def _plain_by_name() -> bool:
        return (
            base in _STANDALONE_FILENAMES
            or ext in _PLAIN_TEXT_EXTS
            or ext in (".csv", ".tsv", ".tab")
        )

    # Extension-only when bytes missing. With bytes, magic/layout wins so a
    # misnamed .txt/.csv that is really PDF/OOXML still extracts correctly.
    if not data:
        if _plain_by_name():
            return "plain"

        if "pdf" in ct or ext == ".pdf":
            return "pdf"
        if "image/" in ct or ext in (
            ".png", ".jpg", ".jpeg", ".jpe", ".webp", ".gif", ".bmp", ".dib",
            ".tif", ".tiff", ".heic", ".heif", ".avif", ".jfif", ".ico", ".cur",
            ".psd", ".psb", ".ai", ".indd", ".idml", ".cdr", ".xcf", ".kra",
            ".afphoto", ".afdesign", ".raw", ".dng", ".cr2", ".cr3", ".nef",
            ".arw", ".orf", ".rw2", ".raf", ".jp2", ".j2k", ".pbm", ".pgm",
            ".ppm", ".pnm", ".exr", ".hdr", ".tga", ".dds", ".ktx", ".ktx2",
            ".blend", ".ora", ".wmf", ".emf", ".jxl",
        ):
            return "image"
        if "audio/" in ct or ext in (
            ".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac",
            ".wma", ".aiff", ".aif", ".opus", ".ra", ".ram", ".au", ".caf",
            ".ape", ".ac3", ".dts", ".weba", ".pcm", ".amr", ".mid", ".midi",
            ".sf2", ".sfz", ".aup3", ".band", ".als", ".flp", ".logicx", ".ptx",
        ):
            return "audio"
        if "video/" in ct or ext in (
            ".mp4", ".mov", ".avi", ".mkv", ".webm", ".wmv", ".flv",
            ".3gp", ".3g2", ".m2ts", ".vob", ".ogv", ".qtl", ".m4v",
            ".mpeg", ".mpg", ".mts", ".ts", ".m4s", ".lottie",
            ".aep", ".aepx", ".prproj", ".drp", ".fcpxml", ".avp",
        ):
            return "video"
        if ext in _ole_exts or (
            any(x in ct for x in ("msword", "ms-excel", "ms-powerpoint", "vnd.ms-"))
            and "openxmlformats" not in ct
        ):
            return "ole"
        if "word" in ct or ext in _ooxml_word:
            return "docx"
        if "excel" in ct or "spreadsheet" in ct or ext in _ooxml_excel:
            return "xlsx"
        if "presentation" in ct or "powerpoint" in ct or ext in _ooxml_ppt:
            return "pptx"
        if "csv" in ct or "tab-separated" in ct:
            return "plain"
        if ext in (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz", ".gz", ".bz2", ".xz", ".zst"):
            return "tar"
        if ext in (
            ".zip", ".rar", ".7z", ".cab", ".iso", ".dmg", ".apk", ".deb", ".rpm",
            ".img", ".wim", ".msi", ".ear", ".aab", ".appimage", ".pkg", ".app",
            ".sfx", ".lzh", ".lha", ".z", ".par2",
        ):
            return "zip"
        if ext in _BINARY_DATA_EXTS:
            return "binary"
        return "unknown"

    # ZIP/OOXML/iWork first when payload starts with PK — an inner stored PDF's
    # "%PDF-" bytes must NOT reclassify the outer archive as pdf (ZIP upload miss).
    if data[:2] == b"PK" or b"PK\x03\x04" in data[:8192]:
        if _looks_like_iwork(data, file_name):
            return "iwork"
        if _looks_like_opendocument(data, content_type, file_name) or ext in (".odt", ".ods", ".odp"):
            return "odf"
        if _looks_like_docx(data, content_type, file_name) or ext in _ooxml_word:
            return "docx"
        if _looks_like_xlsx(data, content_type, file_name) or ext in _ooxml_excel:
            return "xlsx"
        if _looks_like_pptx(data, content_type, file_name) or ext in _ooxml_ppt:
            return "pptx"
        kind = _sniff_zip_ooxml_kind(data)
        return kind or "zip"

    # Real PDF only: leading magic (or .pdf name / pdf content-type). Do NOT scan
    # the first 4KB for "%PDF-" — that false-hits ZIP members stored uncompressed.
    if data[:5] == b"%PDF-" or ((ext == ".pdf" or "pdf" in ct) and data[:2] != b"PK"):
        return "pdf"
    # SVG is XML/text — extract tags, never raster OCR.
    if ext == ".svg" or "svg" in ct or (
        data.lstrip()[:256].lower().startswith((b"<?xml", b"<svg")) and b"<svg" in data[:4096].lower()
    ):
        return "html"
    # 7z / RAR are real archives (member extract), not unknown binary.
    if data[:6] == b"7z\xbc\xaf\x27\x1c" or ext == ".7z" or "7z" in ct:
        return "zip"
    if data.startswith(b"Rar!\x1a\x07") or ext == ".rar" or "rar" in ct:
        return "zip"
    if _looks_like_image(data, content_type, file_name):
        return "image"
    if _looks_like_video(data, content_type, file_name):
        return "video"
    if _looks_like_audio(data, content_type, file_name):
        return "audio"
    if ext == ".rtf" or _looks_like_rtf(data, content_type, file_name):
        return "rtf"
    if ext in (".html", ".htm", ".xhtml") or _looks_like_html(data, content_type, file_name):
        return "html"

    # Apple iWork packages are ZIPs too (.pages/.numbers/.key with Index/*.iwa) — never OOXML.
    if _looks_like_iwork(data, file_name):
        return "iwork"

    # OLE Compound File BEFORE OOXML — .doc/.xls/.ppt magic is D0 CF 11 E0
    if _looks_like_ole(data, content_type, file_name) or (
        ext in _ole_exts and data[:2] != b"PK"
    ):
        return "ole"

    # OOXML by magic / ZIP layout / exact modern extensions (not .doc)
    if _looks_like_docx(data, content_type, file_name) or ext in _ooxml_word:
        return "docx"
    if _looks_like_xlsx(data, content_type, file_name) or ext in _ooxml_excel:
        return "xlsx"
    if _looks_like_pptx(data, content_type, file_name) or ext in _ooxml_ppt:
        return "pptx"
    if _looks_like_opendocument(data, content_type, file_name) or ext in (".odt", ".ods", ".odp"):
        return "odf"
    if ext in (
        ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz", ".gz", ".gzip", ".bz2", ".xz", ".zst",
    ) or data[:2] == b"\x1f\x8b" or (len(data) >= 262 and data[257:262] == b"ustar") or data[:3] == b"BZh" or data[:6] == b"\xfd7zXZ\x00":
        return "tar"
    # Plain last among content-bearing types (after magic) so misnamed binaries aren't "plain".
    if _plain_by_name() or any(
        x in ct for x in ("text/", "csv", "json", "xml", "yaml", "javascript", "typescript", "x-python", "x-sh")
    ):
        return "plain"
    if ext in _BINARY_DATA_EXTS:
        return "binary"
    return "unknown"


def _try_file_extract_chain(
    data: bytes,
    content_type: str,
    file_name: str,
    kind: str,
    steps: list[tuple[str, callable]],
) -> str:
    """Run extractors in order; first non-empty result wins. Logs fallback usage."""
    for i, (label, fn) in enumerate(steps):
        try:
            t = (fn() or "").strip()
            if t:
                if i > 0:
                    print(
                        f"[Gateway Proxy] file extract fallback OK ({label}) | "
                        f"{file_name or kind} | {len(t)} chars"
                    )
                return t
        except Exception as e:
            print(f"[Gateway Proxy] file extract try failed ({label}): {e}")
    return ""


def _office_extract_steps(data: bytes, primary: str) -> list[tuple[str, callable]]:
    """Office OOXML: primary type first, then other Office parsers, then generic ZIP."""
    order = ["docx", "xlsx", "pptx"]
    if primary in order:
        order.remove(primary)
        order.insert(0, primary)
    fns = {
        "docx": ("docx-xml", lambda: _extract_docx_text(data)),
        "xlsx": ("xlsx-xml", lambda: _extract_xlsx_text(data)),
        "pptx": ("pptx-xml", lambda: _extract_pptx_text(data)),
    }
    steps = [fns[k] for k in order if k in fns]
    steps.append(("office-zip-all", lambda: _extract_office_text(data, content_type="", file_name="")))
    return steps


# Archive safety budgets (declared uncompressed sizes). Generous for real files, finite for bombs.
_ARCHIVE_MEMBER_MAX_BYTES = 1 << 40   # no practical per-member size cap
_ARCHIVE_TOTAL_MAX_BYTES = 1 << 40    # no practical archive total size cap


def _extract_zip_archive_members_text(
    data: bytes,
    *,
    depth: int = 0,
    max_depth: int = 24,
    max_files: int = 1 << 31,
    max_chars: int = 1 << 40,
    _ancestors: frozenset = frozenset(),
) -> str:
    """Unpack a real .zip and extract text from each inner file (PDF/Office/image/plain/nested zip).

    Used so Guard Rules + predict see resumes.zip contents, not only the outer archive name.
    """
    if not data:
        return ""
    if depth > max_depth:
        # Never silently return "" (looks like "nothing inside"): nesting this deep is a bomb pattern -> fail-closed.
        return "[UNSCANNED:archive] nested archives too deep to scan safely"
    # gzip / bz2 / xz / 7z / rar / tar streams can contain literal "PK\x03\x04" bytes
    # (stored deflate blocks of an inner .zip) — they are not zips; let the tar/7z steps run.
    if data.startswith((b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07", b"\x28\xb5\x2f\xfd")) or data[257:262] == b"ustar":
        return ""
    zdata = data
    if data[:2] != b"PK":
        zdata = _office_zip_bytes(data) or data
    if not zdata or zdata[:2] != b"PK":
        return ""
    _sliced = zdata is not data
    chunks: list[str] = []
    jobs: list = []
    queued_bytes = 0
    total = 0
    n_files = 0
    _declared_total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            for info in zf.infolist():
                if n_files >= max_files or total >= max_chars:
                    break
                name = (info.filename or "").replace("\\", "/")
                base = name.rsplit("/", 1)[-1] or name or "member"
                low = name.lower()
                if info.is_dir():
                    continue
                # Keep .env / .pem / hidden secrets — only skip Mac junk.
                if "__macosx" in low or low.endswith("/.ds_store") or low.endswith(".ds_store"):
                    continue
                # Zip-bomb guard: a member (or the archive as a whole) that would inflate past these budgets is
                # NOT unpacked into RAM. It is reported as UNSCANNED, which the agent/proxy treat as
                # Verification Failed (never silently Allowed, never an out-of-memory crash).
                _declared_total += int(info.file_size or 0)
                if info.file_size > _ARCHIVE_MEMBER_MAX_BYTES or _declared_total > _ARCHIVE_TOTAL_MAX_BYTES:
                    piece = f"[UNSCANNED:{base}] member too large to scan safely ({int(info.file_size or 0) >> 20} MB declared)"
                    chunks.append(piece)
                    total += len(piece)
                    n_files += 1
                    continue
                try:
                    inner = zf.read(info)
                except Exception as read_err:
                    if "encrypted" in str(read_err).lower() or "password" in str(read_err).lower():
                        piece = f"[PASSWORD_PROTECTED_FILE:{base}] (Encrypted archive member)"
                    else:
                        piece = f"[UNSCANNED:{base}] archive member could not be read: {str(read_err)[:120]}"
                    chunks.append(piece)
                    total += len(piece)
                    n_files += 1
                    continue
                if not inner:
                    piece = f"[UNSCANNED:{base}] empty archive member"
                    chunks.append(piece)
                    total += len(piece)
                    n_files += 1
                    continue
                n_files += 1
                try:
                    inner_kind = _classify_upload_kind(inner, "", base)
                except Exception:
                    inner_kind = "unknown"
                # Nested real archives only — OOXML (docx/xlsx/pptx) also starts with PK.
                queued_bytes += len(inner)
                if queued_bytes > (1 << 40):
                    break
                if inner_kind == "zip" or low.endswith(".zip"):
                    ih = hashlib.sha256(inner).digest()
                    if ih in _ancestors:
                        piece = f"[UNSCANNED:{base}] archive contains itself (cycle)"
                        chunks.append(piece)
                        total += len(piece)
                        continue

                    def _nested_job(inner=inner, base=base, nfiles=n_files, tot=total, ih=ih):
                        nested = _extract_zip_archive_members_text(
                            inner, depth=depth + 1, max_depth=max_depth,
                            max_files=max(8, max_files - nfiles),
                            max_chars=max_chars - tot,
                            _ancestors=_ancestors | {ih},
                        )
                        if nested and nested.strip():
                            return f"[ZIP:{base}]\n{nested}"
                        return f"[UNSCANNED:{base}] nested zip extract empty"

                    jobs.append(_nested_job)
                    continue

                def _member_job(inner=inner, base=base, kind=inner_kind):
                    # Every member: type detect (above) → extract → rules see [FILE:…] text.
                    # Never silently drop a member (empty extract still marked).
                    try:
                        t = _extract_text_from_file_bytes(inner, "", base)
                    except Exception as exc:
                        return f"[UNSCANNED:{base}] extract error: {str(exc)[:120]}"
                    if kind in ("unknown", "binary") and not _is_plain_text_payload(inner) and not (t or "").strip():
                        return f"[UNSCANNED:{base}] unsupported file type inside archive"
                    if t and t.strip():
                        report_extracted_text(t)
                        # Encrypted / labeled extracts still count as checked.
                        return f"[FILE:{base}|type:{kind or 'unknown'}]\n{t.strip()}"
                    if kind in ("image", "audio", "video"):
                        return f"[FILE:{base}|type:{kind}] (no extractable text)"
                    if kind in (
                        "pdf", "docx", "xlsx", "pptx", "ole", "odf", "rtf", "html",
                        "plain", "zip", "tar", "iwork",
                    ):
                        return f"[UNSCANNED:{base}|type:{kind}] extract returned empty"
                    return f"[UNSCANNED:{base}|type:{kind or 'unknown'}] no extractable text"

                jobs.append(_member_job)
        # Members are independent: extract them in parallel (OCR / PDF / Office members overlap).
        if jobs:
            from concurrent.futures import ThreadPoolExecutor

            try:
                _zw = bulk_extract_workers(len(jobs), floor=4, ceiling=16)
            except Exception:
                _zw = min(12, max(4, len(jobs)))
            with ThreadPoolExecutor(max_workers=_zw) as pool:
                for piece in pool.map(with_extract_progress(lambda j: j()), jobs):
                    if piece and total < max_chars:
                        chunks.append(piece)
                        total += len(piece)
    except Exception as e:
        print(f"[Gateway Guard] zip member extract failed: {e}")
        if _sliced and not chunks:
            return ""
        return f"[UNSCANNED:archive] zip could not be read: {str(e)[:160]}"
    if not chunks:
        return "[ZIP:archive] Unzipped — no extractable text."
    out = "\n\n".join(chunks)
    print(
        f"[Gateway Guard] ZIP archive extract | members_text={len(chunks)} files~{n_files} | {len(out)} chars"
    )
    return out[:max_chars]


def _extract_tar_archive_members_text(
    data: bytes,
    *,
    depth: int = 0,
    max_depth: int = 1 << 31,
    max_files: int = 1 << 31,
    max_chars: int = 1 << 40,
    _ancestors: frozenset = frozenset(),
) -> str:
    """Unpack a .tar, .tar.gz, .tgz, .tar.bz2, .tar.xz or standalone .gz/.xz and extract text from each member."""
    if not data or depth > max_depth:
        return ""
    chunks: list[str] = []
    total = 0
    n_files = 0
    import tarfile, io
    leaf_items: list[tuple[str, bytes]] = []
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
            for member in tf.getmembers():
                if n_files >= max_files or total >= max_chars:
                    break
                if not member.isfile():
                    continue
                name = (member.name or "").replace("\\", "/")
                base = name.rsplit("/", 1)[-1] or name or "member"
                low = name.lower()
                # Keep .env / hidden secrets — only skip Mac junk.
                if "__macosx" in low or "ds_store" in low:
                    continue
                if member.size > (1 << 40):
                    piece = f"[UNSCANNED:{base}] member too large"
                    chunks.append(piece)
                    total += len(piece)
                    continue
                try:
                    f = tf.extractfile(member)
                    if not f:
                        piece = f"[UNSCANNED:{base}] archive member could not be opened"
                        chunks.append(piece)
                        total += len(piece)
                        n_files += 1
                        continue
                    inner = f.read((1 << 40))
                except Exception as read_err:
                    piece = f"[UNSCANNED:{base}] archive member could not be read: {str(read_err)[:120]}"
                    chunks.append(piece)
                    total += len(piece)
                    n_files += 1
                    continue
                if not inner:
                    piece = f"[UNSCANNED:{base}] empty archive member"
                    chunks.append(piece)
                    total += len(piece)
                    n_files += 1
                    continue
                n_files += 1
                try:
                    inner_kind = _classify_upload_kind(inner, "", base)
                except Exception:
                    inner_kind = "unknown"
                if inner_kind in ("zip", "tar") or low.endswith((".zip", ".tar", ".tar.gz", ".tgz")):
                    ih = hashlib.sha256(inner).digest()
                    if ih in _ancestors:
                        piece = f"[UNSCANNED:{base}] archive contains itself (cycle)"
                        chunks.append(piece)
                        total += len(piece)
                        continue
                    nested = ""
                    if inner_kind == "zip" or low.endswith(".zip"):
                        nested = _extract_zip_archive_members_text(inner, depth=depth + 1, max_depth=max_depth, _ancestors=_ancestors | {ih})
                    else:
                        nested = _extract_tar_archive_members_text(inner, depth=depth + 1, max_depth=max_depth, _ancestors=_ancestors | {ih})
                    piece = f"[ARCHIVE:{base}]\n{nested}" if nested else f"[UNSCANNED:{base}] nested archive extract empty"
                    chunks.append(piece)
                    total += len(piece)
                    continue
                leaf_items.append((base, inner))
        if leaf_items:
            parallel = _extract_members_parallel(leaf_items, max_chars)
            if parallel:
                chunks.append(parallel)
                total += len(parallel)
    except Exception as e:
        # If it's a standalone .gz, .bz2, or .xz file (not tar archive), decompress directly
        if data.startswith(b"\x1f\x8b"):
            try:
                import gzip
                decomp = gzip.decompress(data)
                t = _extract_text_from_file_bytes(decomp, "", "")
                if t and t.strip():
                    return t[:max_chars]
            except Exception:
                pass
        elif data.startswith(b"BZh"):
            try:
                import bz2
                decomp = bz2.decompress(data)
                t = _extract_text_from_file_bytes(decomp, "", "")
                if t and t.strip():
                    return t[:max_chars]
            except Exception:
                pass
        elif data.startswith(b"\xfd7zXZ\x00") or data.startswith(b"]\x00\x00"):
            try:
                import lzma
                decomp = lzma.decompress(data)
                t = _extract_text_from_file_bytes(decomp, "", "")
                if t and t.strip():
                    return t[:max_chars]
            except Exception:
                pass
    if not chunks:
        if data.startswith(b"\x1f\x8b"):
            try:
                import gzip
                decomp = gzip.decompress(data)
                t = _extract_text_from_file_bytes(decomp, "", "")
                if t and t.strip():
                    return t[:max_chars]
            except Exception:
                pass
        elif data.startswith(b"BZh"):
            try:
                import bz2
                decomp = bz2.decompress(data)
                t = _extract_text_from_file_bytes(decomp, "", "")
                if t and t.strip():
                    return t[:max_chars]
            except Exception:
                pass
        elif data.startswith(b"\xfd7zXZ\x00") or data.startswith(b"]\x00\x00"):
            try:
                import lzma
                decomp = lzma.decompress(data)
                t = _extract_text_from_file_bytes(decomp, "", "")
                if t and t.strip():
                    return t[:max_chars]
            except Exception:
                pass
        return ""
    out = "\n\n".join(chunks)
    print(
        f"[Gateway Proxy] TAR archive extract | members_text={len(chunks)} files~{n_files} | {len(out)} chars"
    )
    return out[:max_chars]


def _extract_archive_via_system_tar(data: bytes, file_name: str = "", max_chars: int = 1 << 40) -> str:
    """Extract .7z, .cab, .iso, and nested archives using Windows built-in tar.exe (bsdtar)."""
    import os
    import shutil
    import tempfile

    if not data or len(data) < 32:
        return ""
    ext = os.path.splitext(file_name or "")[1].lower() or ".7z"
    temp_dir = tempfile.mkdtemp(prefix="gateway_tar_")
    archive_path = os.path.join(temp_dir, f"archive{ext}")
    try:
        with open(archive_path, "wb") as fp:
            fp.write(data)
        out_dir = os.path.join(temp_dir, "extracted")
        os.makedirs(out_dir, exist_ok=True)
        # Windows ships bsdtar as tar.exe; macOS ships bsdtar as `bsdtar` (and `tar`, also bsdtar).
        # bsdtar (libarchive) auto-detects 7z / cab / iso / rar / zip / tar.* from the CONTENT.
        if sys.platform == "win32":
            _tar_bin = "tar.exe"
        else:
            _tar_bin = shutil.which("bsdtar") or shutil.which("tar") or "tar"
        proc = _run_hidden(
            [_tar_bin, "-xf", archive_path, "-C", out_dir],
            timeout=None,  # large archives: finish unpack, no time-cut
        )
        items: list[tuple[str, bytes]] = []
        queued = 0
        for root, _dirs, files in os.walk(out_dir):
            for fname in files:
                if len(items) >= (1 << 31) or queued > (1 << 40):
                    break
                if fname.startswith(".") or fname.lower() == ".ds_store":
                    continue
                fpath = os.path.join(root, fname)
                try:
                    # A symlink member (x -> ~/.ssh/id_rsa) would make us read LOCAL files and leak them into
                    # rules/logs. Only real files that stay inside the extraction dir are read.
                    if os.path.islink(fpath):
                        continue
                    _real = os.path.realpath(fpath)
                    if os.path.commonpath([_real, os.path.realpath(out_dir)]) != os.path.realpath(out_dir):
                        continue
                    fsize = os.path.getsize(fpath)
                    if fsize <= 0:
                        continue
                    if fsize > _ARCHIVE_MEMBER_MAX_BYTES or queued + fsize > _ARCHIVE_TOTAL_MAX_BYTES:
                        items.append((fname, b"[UNSCANNED:%s] member too large to scan safely" % fname.encode("utf-8", "ignore")))
                        continue
                    with open(fpath, "rb") as ifp:
                        items.append((fname, ifp.read(fsize)))
                    queued += fsize
                except Exception:
                    continue
        joined = _extract_members_parallel(items, max_chars)
        if joined.strip():
            print(f"[Gateway Proxy] System tar archive extract | files={len(items)} | {len(joined)} chars")
            return joined
    except Exception as e:
        print(f"[Gateway Proxy] System tar extract skipped: {e}")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    return ""


def _extract_rar_archive_text(data: bytes, file_name: str = "", max_chars: int = 1 << 40) -> str:
    """Best-effort extract for RAR archives using system tar or RAR member header scan + binary strings."""
    if not data or len(data) < 16:
        return ""
    # Never treat PNG/PDF/ZIP/etc as RAR — old path ran system-tar + strings on any bytes
    # and emergency fallback returned binary junk as "extract OK" (false PASS / wrong text).
    is_rar = data.startswith((b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00", b"Rar!\x1a\x07"))
    fn_l = (file_name or "").lower()
    if not is_rar and not fn_l.endswith(".rar"):
        return ""
    if not is_rar:
        return ""
    # 1. Try system tar (some Windows bsdtar builds handle RAR)
    try:
        res = _extract_archive_via_system_tar(data, file_name or ".rar", max_chars=max_chars)
        if res and res.strip():
            return res
    except Exception:
        pass
    # 2. Parse RAR member filenames from archive headers
    files_found: list[str] = []
    try:
        for m in re.finditer(rb'[\w\.-]+\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|png|jpg|json|py|md|log|sql|xml|html)', data[:131072], re.I):
            fn_str = m.group(0).decode("utf-8", errors="ignore").strip()
            if fn_str and fn_str.lower() not in [x.lower() for x in files_found]:
                files_found.append(fn_str)
    except Exception:
        pass
    # 3. String extraction
    strings = _extract_binary_strings(data, min_len=5, max_chars=max_chars)
    out_parts: list[str] = []
    if files_found:
        out_parts.append("[ARCHIVE MEMBERS: " + ", ".join(files_found) + "]")
    if strings:
        out_parts.append(strings)
    return "\n\n".join(out_parts)[:max_chars]


# ---------------------------------------------------------------- HEIC/HEIF/AVIF decode for every PIL-based OCR path
try:
    from pillow_heif import register_heif_opener as _register_heif_opener  # type: ignore

    _register_heif_opener()
except Exception:
    pass


def _is_plain_text_payload(raw: bytes) -> bool:
    """UTF-8/UTF-16 text with only printable characters (any language)."""
    if not raw:
        return True
    try:
        if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
            s = raw.decode("utf-16", errors="strict")
        else:
            s = raw.decode("utf-8", errors="strict")
    except Exception:
        return False
    if not s:
        return True
    good = sum(1 for ch in s if ch.isprintable() or ch in "\r\n\t")
    return good / len(s) >= 0.97


def _extract_members_parallel(items: list[tuple[str, bytes]], max_chars: int = 1 << 40) -> str:
    """Extract text from archive members concurrently (order preserved)."""
    if not items:
        return ""
    from concurrent.futures import ThreadPoolExecutor

    def _one(it):
        name, raw = it
        try:
            t = _extract_text_from_file_bytes(raw, "", name)
        except Exception as exc:
            return f"[UNSCANNED:{name}] extract error: {str(exc)[:120]}"
        try:
            kind = _classify_upload_kind(raw, "", name)
        except Exception:
            kind = "unknown"
        if kind in ("unknown", "binary", "plain") and not _is_plain_text_payload(raw):
            return f"[UNSCANNED:{name}] unsupported file type inside archive"
        if t and t.strip():
            report_extracted_text(t)
            return f"[FILE:{name}]\n{t.strip()}"
        return ""

    chunks: list[str] = []
    total = 0
    try:
        _mw = bulk_extract_workers(len(items), floor=4, ceiling=16)
    except Exception:
        _mw = min(12, max(4, len(items)))
    with ThreadPoolExecutor(max_workers=_mw) as pool:
        for piece in pool.map(with_extract_progress(_one), items):
            if piece and total < max_chars:
                chunks.append(piece)
                total += len(piece)
    return "\n\n".join(chunks)[:max_chars]


def _extract_7z_members_text(data: bytes, max_chars: int = 1 << 40) -> str:
    """.7z via py7zr (pure Python, identical on Mac + Windows; no dependency on tar/7-Zip binaries).

    py7zr 1.x removed SevenZipFile.read(); use extractall into a temp dir instead.
    """
    if not data or data[:6] != b"7z\xbc\xaf\x27\x1c":
        return ""
    try:
        import py7zr  # type: ignore
    except Exception:
        return ""
    import tempfile

    tmp = None
    szf = None
    try:
        szf = py7zr.SevenZipFile(io.BytesIO(data))
        if szf.needs_password():
            return "[ENCRYPTED_FILE: Password-Protected 7z Archive]"
        infos = [
            i for i in szf.list()
            if not getattr(i, "is_directory", False) and 0 < int(getattr(i, "uncompressed", 0) or 0) <= (1 << 40)
        ]
        if not infos:
            return ""
        tmp = tempfile.mkdtemp(prefix="guard7z_")
        # Prefer extractall (py7zr 1.x); fall back to older read() if present.
        if hasattr(szf, "extractall"):
            szf.extractall(path=tmp)
            items: list[tuple[str, bytes]] = []
            for root, _dirs, files in os.walk(tmp):
                for fn in files:
                    path = os.path.join(root, fn)
                    low = path.replace("\\", "/").lower()
                    if "__macosx" in low or fn.startswith("."):
                        continue
                    try:
                        with open(path, "rb") as fh:
                            blob = fh.read()
                    except Exception:
                        continue
                    if blob:
                        items.append((fn, blob))
            return _extract_members_parallel(items, max_chars) if items else ""
        wanted = [i.filename for i in infos]
        members = szf.read(wanted) or {}  # type: ignore[attr-defined]
        items = []
        for name, bio in members.items():
            base = name.replace("\\", "/").rsplit("/", 1)[-1]
            if not base or base.startswith(".") or "__macosx" in name.lower():
                continue
            try:
                blob = bio.read() if hasattr(bio, "read") else bytes(bio or b"")
            except Exception:
                continue
            if blob:
                items.append((base, blob))
        return _extract_members_parallel(items, max_chars)
    except Exception as e:
        if "password" in str(e).lower() or "encrypt" in str(e).lower():
            return "[ENCRYPTED_FILE: Password-Protected 7z Archive]"
        print(f"[Gateway Proxy] py7zr extract failed: {e}")
        return ""
    finally:
        try:
            if szf is not None:
                szf.close()
        except Exception:
            pass
        if tmp:
            try:
                import shutil
                shutil.rmtree(tmp, ignore_errors=True)
            except Exception:
                pass


def _zip_has_encrypted_members(data: bytes) -> bool:
    try:
        zdata = data if data[:2] == b"PK" else (_office_zip_bytes(data) or b"")
        if not zdata:
            return False
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            return any(i.flag_bits & 0x1 for i in zf.infolist())
    except Exception:
        return False


def _zip_encrypted_label(data: bytes) -> str:
    return "[ENCRYPTED_FILE: Password-Protected ZIP Archive]" if _zip_has_encrypted_members(data) else ""


def _extract_psd_text(data: bytes) -> str:
    """Photoshop .psd: text of EVERY layer (incl. hidden ones the flattened image never shows) + OCR of the composite."""
    if not data or data[:4] != b"8BPS":
        return ""
    parts: list[str] = []
    try:
        from psd_tools import PSDImage  # type: ignore

        psd = PSDImage.open(io.BytesIO(data))

        def walk(layer):
            try:
                if layer.kind == "type":
                    t = (getattr(layer, "text", "") or "").strip()
                    if t:
                        parts.append(t)
            except Exception:
                pass
            try:
                if layer.is_group():
                    for ch in layer:
                        walk(ch)
            except Exception:
                pass

        for lyr in psd:
            walk(lyr)
        try:
            img = psd.composite()
            if img is not None:
                buf = io.BytesIO()
                img.convert("RGB").save(buf, "PNG")
                ocr = _ocr_image_bytes(buf.getvalue())
                if ocr:
                    parts.append(ocr)
        except Exception:
            pass
    except Exception as e:
        print(f"[Gateway Proxy] psd extract failed: {e}")
        return ""
    return "\n".join(parts)


def _looks_like_iwork(data: bytes, file_name: str = "") -> bool:
    """Apple Pages / Numbers / Keynote package (ZIP with Index/*.iwa, or the '09 XML flavour)."""
    if not data or data[:2] != b"PK":
        return False
    fn = (file_name or "").lower()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
    except Exception:
        return False
    if any(n.lower().endswith(".iwa") for n in names):
        return True
    return fn.endswith((".pages", ".numbers", ".key")) and any(n.lower() in ("index.xml", "preview.pdf") for n in names)


def _iwa_decompress(raw: bytes) -> bytes:
    """IWA = repeated [0x00, len(3 bytes LE), snappy-raw block] (no framing CRC)."""
    import cramjam  # type: ignore

    out = bytearray()
    i, n = 0, len(raw)
    while i + 4 <= n:
        if raw[i] != 0:
            break
        ln = int.from_bytes(raw[i + 1 : i + 4], "little")
        i += 4
        chunk = raw[i : i + ln]
        i += ln
        try:
            out += bytes(cramjam.snappy.decompress_raw(chunk))
        except Exception:
            continue
    return bytes(out)


def _iwa_strings(buf: bytes) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for m in re.finditer(rb"(?:[\x20-\x7e\t\n\r]|[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3}){4,}", buf):
        try:
            s = m.group(0).decode("utf-8", errors="ignore").strip()
        except Exception:
            continue
        if len(s) < 4 or not re.search(r"[A-Za-z\u00c0-\uffff0-9]", s):
            continue
        if re.fullmatch(r"(?:TS|TN|TSP|TSK|TSD|TSS|TST|TSCE|TSWP|KN|TSA)[A-Za-z]*\.[A-Za-z.]+", s):
            continue  # protobuf class names (noise)
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


_eml_tls = threading.local()


def _extract_eml_mhtml_text(data: bytes, file_name: str = "") -> str:
    """Parse .eml / .mhtml MIME messages: headers + plain/html bodies + attachment names/text."""
    if not data or len(data) < 16:
        return ""
    depth = int(getattr(_eml_tls, "depth", 0) or 0)
    if depth > 2:
        return ""
    fn = (file_name or "").lower()
    head = data[:512].lstrip().lower()
    looks = (
        fn.endswith((".eml", ".mhtml", ".mht", ".mime"))
        or b"content-type:" in head
        or b"from:" in head
        or b"subject:" in head
        or b"mime-version:" in head
        or head.startswith(b"from ")
        or b"multipart/related" in head
        or b"multipart/mixed" in head
    )
    if not looks:
        return ""
    try:
        import email
        from email import policy
        from email.parser import BytesParser
    except Exception:
        return ""
    try:
        msg = BytesParser(policy=policy.default).parsebytes(data)
    except Exception:
        try:
            msg = email.message_from_bytes(data)
        except Exception:
            return ""
    parts: list[str] = []
    for hdr in ("From", "To", "Cc", "Bcc", "Subject", "Date", "Reply-To"):
        try:
            val = msg.get(hdr)
        except Exception:
            val = None
        if val:
            parts.append(f"{hdr}: {val}")

    def _walk(m) -> None:
        try:
            if m.is_multipart():
                for sub in m.iter_parts() if hasattr(m, "iter_parts") else m.get_payload():
                    if sub is not None:
                        _walk(sub)
                return
        except Exception:
            pass
        ctype = ""
        try:
            ctype = (m.get_content_type() or "").lower()
        except Exception:
            ctype = ""
        fname = ""
        try:
            fname = (m.get_filename() or "").strip()
        except Exception:
            fname = ""
        if fname:
            parts.append(f"[ATTACHMENT:{fname}]")
        payload = b""
        try:
            raw = m.get_payload(decode=True)
            if isinstance(raw, bytes):
                payload = raw
            elif isinstance(raw, str):
                payload = raw.encode("utf-8", errors="ignore")
        except Exception:
            try:
                p = m.get_payload()
                if isinstance(p, str):
                    payload = p.encode("utf-8", errors="ignore")
                elif isinstance(p, bytes):
                    payload = p
            except Exception:
                payload = b""
        if not payload:
            return
        if ctype.startswith("text/plain") or (not ctype and fname.lower().endswith((".txt", ".log", ".csv"))):
            t = _extract_plain_text_bytes(payload) or payload.decode("utf-8", errors="ignore")
            if (t or "").strip():
                parts.append(t.strip())
        elif ctype.startswith("text/html") or fname.lower().endswith((".html", ".htm")):
            try:
                t = _extract_html_text(payload)
            except Exception:
                t = ""
            if (t or "").strip():
                parts.append(t.strip())
        elif fname or ctype.startswith(("application/", "image/", "audio/", "video/")):
            try:
                _eml_tls.depth = depth + 1
                inner = _extract_text_from_file_bytes(payload, ctype, fname)
            except Exception:
                inner = ""
            finally:
                _eml_tls.depth = depth
            if (inner or "").strip() and not str(inner).startswith("[UNSCANNED"):
                parts.append(inner.strip())

    try:
        _walk(msg)
    except Exception as e:
        print(f"[Gateway Proxy] eml/mhtml walk failed: {e}")
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        key = p[:180]
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return "\n".join(out)


def _extract_sqlite_text(data: bytes, file_name: str = "") -> str:
    """Harvest table/column names + printable text from SQLite DB uploads (no write)."""
    if not data or len(data) < 100:
        return ""
    if data[:16] != b"SQLite format 3\x00":
        fn = (file_name or "").lower()
        if not fn.endswith((".db", ".sqlite", ".sqlite3", ".db3")):
            return ""
        # Still try string harvest below even if header odd
    parts: list[str] = []
    # Schema / CREATE TABLE statements often sit as ASCII in the first pages
    for m in re.finditer(
        rb"(CREATE\s+TABLE\s+[^\x00]{3,400}|INSERT\s+INTO\s+[^\x00]{3,200})",
        data,
        re.I,
    ):
        try:
            s = m.group(0).decode("utf-8", errors="ignore").strip()
        except Exception:
            continue
        if s:
            parts.append(s)
    # Prefer stdlib sqlite3 over raw strings when file is valid
    try:
        import sqlite3
        import tempfile

        path = None
        try:
            fd, path = tempfile.mkstemp(suffix=".sqlite")
            os.close(fd)
            with open(path, "wb") as f:
                f.write(data)
            # Read-only URI when supported
            uri = f"file:{path}?mode=ro"
            try:
                conn = sqlite3.connect(uri, uri=True, timeout=1.5)
            except Exception:
                conn = sqlite3.connect(path, timeout=1.5)
            try:
                cur = conn.cursor()
                tables = []
                for row in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                ):
                    if row and row[0]:
                        tables.append(str(row[0]))
                if tables:
                    parts.append("[SQLITE_TABLES: " + ", ".join(tables) + "]")
                for tname in tables:
                    try:
                        # Quote identifier safely
                        safe = tname.replace('"', '""')
                        rows = cur.execute(f'SELECT * FROM "{safe}"').fetchall()
                        cols = [d[0] for d in (cur.description or [])]
                        if cols:
                            parts.append(f"[TABLE:{tname}] " + " | ".join(str(c) for c in cols))
                        for row in rows:
                            cells = []
                            for v in row:
                                if v is None:
                                    continue
                                if isinstance(v, bytes):
                                    if len(v) < 8:
                                        continue
                                    s = _extract_plain_text_bytes(v) or _extract_binary_strings(v, min_len=4, max_chars=1 << 40)
                                    if s:
                                        cells.append(s)
                                else:
                                    s = str(v).strip()
                                    if s:
                                        cells.append(s)
                            if cells:
                                parts.append("\t".join(cells))
                    except Exception:
                        continue
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
        finally:
            if path:
                try:
                    os.remove(path)
                except Exception:
                    pass
    except Exception as e:
        print(f"[Gateway Proxy] sqlite extract structured failed: {e}")

    if not parts:
        # Fallback: printable harvest only
        s = _extract_binary_strings(data, min_len=5, max_chars=1 << 40)
        if s:
            parts.append(s)
    return "\n".join(parts)


def _extract_json_structured_text(data: bytes, file_name: str = "") -> str:
    """Flatten JSON / JSONL so nested secrets/prompts are visible to Guard Rules."""
    if not data or len(data) < 2:
        return ""
    fn = (file_name or "").lower()
    head = data.lstrip()[:1]
    if head not in (b"{", b"[") and not fn.endswith((".json", ".jsonl", ".ndjson", ".geojson")):
        return ""
    text = ""
    # Prefer real UTF-8 JSON first — never mis-decode as UTF-16.
    for enc in ("utf-8-sig", "utf-8", "utf-16", "utf-16-le", "cp1252"):
        try:
            cand = data.decode(enc, errors="strict").strip()
        except Exception:
            continue
        if cand[:1] in "{[" or fn.endswith((".jsonl", ".ndjson")):
            text = cand
            break
    if not text:
        try:
            text = data.decode("utf-8", errors="ignore").strip()
        except Exception:
            return ""
    if not text:
        return ""
    values: list[str] = []

    def walk(obj, depth: int = 0) -> None:
        if depth > 200:  # deeper than this json.loads itself gives up; keep the text anyway
            values.append(str(obj))
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(k, str) and k.strip():
                    values.append(str(k))
                walk(v, depth + 1)
        elif isinstance(obj, list):
            for it in obj:
                walk(it, depth + 1)
        elif isinstance(obj, (str, int, float, bool)):
            s = str(obj).strip()
            if s:
                values.append(s)

    # JSONL / NDJSON: one object per line
    if fn.endswith((".jsonl", ".ndjson")) or (text.count("\n") > 0 and not text.lstrip().startswith("[")):
        for line in text.splitlines():
            line = line.strip()
            if not line or line[0] not in "{[":
                continue
            try:
                walk(json.loads(line))
            except Exception:
                continue
        if values:
            return "\n".join(values)

    try:
        walk(json.loads(text))
    except Exception:
        return text  # keep raw decode as fallback
    return "\n".join(values) if values else text


def _extract_iwork_text(data: bytes, file_name: str = "") -> str:
    """Pages / Numbers / Keynote: decode every IWA protobuf blob (snappy) + preview images/PDF + legacy index.xml."""
    if not _looks_like_iwork(data, file_name):
        return ""
    parts: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            for n in sorted((x for x in names if x.lower().endswith(".iwa")), key=_natural_sort_key):
                try:
                    strs = _iwa_strings(_iwa_decompress(zf.read(n)))
                except Exception:
                    continue
                if strs:
                    parts.append("\n".join(strs))
            for n in names:
                low = n.lower()
                try:
                    if low == "index.xml":  # iWork '09
                        xml = zf.read(n).decode("utf-8", errors="ignore")
                        txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", xml)).strip()
                        if txt:
                            parts.append(txt)
                    elif low.endswith(("preview.pdf",)):
                        t = _extract_pdf_text_smart(zf.read(n))
                        if t.strip():
                            parts.append(t)
                    elif low.endswith(("preview.jpg", "preview.png", "thumbnail.jpg")) and not parts:
                        t = _ocr_image_bytes(zf.read(n))
                        if t:
                            parts.append(t)
                except Exception:
                    continue
            try:
                parts.append(_ooxml_media_ocr_text(zf))
            except Exception:
                pass
    except Exception as e:
        print(f"[Gateway Proxy] iWork extract failed: {e}")
        return ""
    return "\n".join(p for p in parts if p and p.strip())


def _extract_text_from_file_bytes(data: bytes, content_type: str = "", file_name: str = "") -> str:
    """Extract scannable text — primary method per file type, then fallbacks until one succeeds."""
    if not data:
        return ""
    kind = _classify_upload_kind(data, content_type, file_name)
    ct = content_type
    fn = file_name
    # Shared fallbacks used by several kinds + unknown
    common_fallbacks = [
        ("7z-py7zr", lambda: _extract_7z_members_text(data)),
        ("system-tar", lambda: _extract_archive_via_system_tar(data, fn)),
        ("rar-archive", lambda: _extract_rar_archive_text(data, fn)),
        ("eml-mhtml", lambda: _extract_eml_mhtml_text(data, fn)),
        ("sqlite", lambda: _extract_sqlite_text(data, fn)),
        ("json-flat", lambda: _extract_json_structured_text(data, fn)),
        ("rtf", lambda: _extract_rtf_text(data)),
        ("html", lambda: _extract_html_text(data)),
        ("odf", lambda: _extract_opendocument_text(data)),
        ("ole-office", lambda: _extract_ole_office_text(data, ct, fn)),
        ("docx-xml", lambda: _extract_docx_text(data)),
        ("xlsx-xml", lambda: _extract_xlsx_text(data)),
        ("pptx-xml", lambda: _extract_pptx_text(data)),
        ("plain-decode", lambda: _extract_plain_text_bytes(data)),
        ("strings-extract", lambda: _extract_binary_strings(data)),
    ]
    try:
        found = ""
        if kind == "pdf":
            found = _try_file_extract_chain(data, ct, fn, kind, [
                ("pdf-smart", lambda: _extract_pdf_text_smart(data)),
                ("pdf-pypdf", lambda: _extract_pdf_pypdf(data)),
                ("pdf-ocr", lambda: _extract_pdf_ocr(data)),
                ("pdf-regex", lambda: (lambda t: t if _pdf_text_sufficient(t) else "")(_extract_pdf_regex(data))),
            ])

            if not found and b"%PDF" in data[:1024]:
                # Never fall through to a raw string dump of a PDF: that is object syntax, not the
                # document, and it made a damaged file look like a clean one.
                label = (fn or "file.pdf").strip()
                pages = _pdf_sound_page_count(data)
                found = (
                    f"[PDF:{label}] {pages} page(s) — no readable text." if pages
                    else f"[UNSCANNED:{label}|type:pdf] damaged PDF, pages could not be read"
                )

        elif kind == "docx":
            steps = _office_extract_steps(data, "docx")
            steps.append(("ole-office", lambda: _extract_ole_office_text(data, ct, fn)))
            steps.append(("plain-decode", lambda: _extract_plain_text_bytes(data)))
            found = _try_file_extract_chain(data, ct, fn, kind, steps)

        elif kind == "xlsx":
            steps = _office_extract_steps(data, "xlsx")
            steps.append(("ole-office", lambda: _extract_ole_office_text(data, ct, fn)))
            steps.append(("plain-decode", lambda: _extract_plain_text_bytes(data)))
            found = _try_file_extract_chain(data, ct, fn, kind, steps)

        elif kind == "pptx":
            steps = _office_extract_steps(data, "pptx")
            steps.append(("ole-office", lambda: _extract_ole_office_text(data, ct, fn)))
            steps.append(("plain-decode", lambda: _extract_plain_text_bytes(data)))
            found = _try_file_extract_chain(data, ct, fn, kind, steps)

        elif kind == "ole":
            found = _try_file_extract_chain(data, ct, fn, kind, [
                ("ole-office", lambda: _extract_ole_office_text(data, ct, fn)),
                ("docx-xml", lambda: _extract_docx_text(data)),
                ("xlsx-xml", lambda: _extract_xlsx_text(data)),
                ("pptx-xml", lambda: _extract_pptx_text(data)),
                ("plain-decode", lambda: _extract_plain_text_bytes(data)),
            ])

        elif kind == "rtf":
            found = _try_file_extract_chain(data, ct, fn, kind, [
                ("rtf", lambda: _extract_rtf_text(data)),
                ("plain-decode", lambda: _extract_plain_text_bytes(data)),
            ])

        elif kind == "odf":
            found = _try_file_extract_chain(data, ct, fn, kind, [
                ("odf", lambda: _extract_opendocument_text(data)),
                ("docx-xml", lambda: _extract_docx_text(data)),
                ("xlsx-xml", lambda: _extract_xlsx_text(data)),
                ("pptx-xml", lambda: _extract_pptx_text(data)),
                ("plain-decode", lambda: _extract_plain_text_bytes(data)),
            ])

        elif kind == "html":
            found = _try_file_extract_chain(data, ct, fn, kind, [
                ("svg-text", lambda: _extract_svg_text(data) if (
                    (fn or "").lower().endswith(".svg") or "svg" in (ct or "").lower()
                    or b"<svg" in (data or b"").lstrip()[:512].lower()
                ) else ""),
                ("html", lambda: _extract_html_text(data)),
                ("eml-mhtml", lambda: _extract_eml_mhtml_text(data, fn)),
                ("plain-decode", lambda: _extract_plain_text_bytes(data)),
            ])

        elif kind == "image":
            found = _try_file_extract_chain(data, ct, fn, kind, [
                ("psd-layers", lambda: _extract_psd_text(data)),
                ("image-windows-ocr", lambda: _extract_image_windows_ocr(data)),
                ("image-tesseract", lambda: _extract_image_tesseract(data)),
                # Never plain-decode / strings raster PNG/JPEG — that yields IDAT junk.
            ])
            if not found and data:
                label = (fn or "image").strip() or "image"
                found = (
                    f"[IMAGE:{label}] OCR complete — no readable text." if _image_is_readable(data)
                    else f"[UNSCANNED:{label}|type:image] picture could not be opened"
                )

        elif kind == "audio":
            found = _try_file_extract_chain(data, ct, fn, kind, [
                ("audio-stt", lambda: _extract_audio_text(data, ct, fn)),
                ("plain-decode", lambda: _extract_plain_text_bytes(data)),
            ])

        elif kind == "video":
            # Pull spoken track via ffmpeg→WAV→STT (same pipeline as voice).
            found = _try_file_extract_chain(data, ct, fn, kind, [
                ("video-audio-stt", lambda: _extract_audio_text(data, ct, fn)),
                ("plain-decode", lambda: _extract_plain_text_bytes(data)),
            ])

        elif kind == "plain":
            found = _try_file_extract_chain(data, ct, fn, kind, [
                ("eml-mhtml", lambda: _extract_eml_mhtml_text(data, fn)),
                ("json-flat", lambda: _extract_json_structured_text(data, fn)),
                ("plain-utf8", lambda: _extract_plain_text_bytes(data)),
                ("strings-extract", lambda: _extract_binary_strings(data)),
                ("html", lambda: _extract_html_text(data)),
                ("rtf", lambda: _extract_rtf_text(data)),
                ("pdf-pypdf", lambda: _extract_pdf_pypdf(data)),
                ("docx-xml", lambda: _extract_docx_text(data)),
            ])

        elif kind == "binary":
            found = _try_file_extract_chain(data, ct, fn, kind, [
                ("sqlite", lambda: _extract_sqlite_text(data, fn)),
                ("strings-extract", lambda: _extract_binary_strings(data)),
                ("plain-decode", lambda: _extract_plain_text_bytes(data)),
                ("pdf-pypdf", lambda: _extract_pdf_pypdf(data)),
                ("eml-mhtml", lambda: _extract_eml_mhtml_text(data, fn)),
            ])

        elif kind == "iwork":
            found = _try_file_extract_chain(data, ct, fn, kind, [
                ("iwork", lambda: _extract_iwork_text(data, fn)),
                ("zip-members", lambda: _extract_zip_archive_members_text(data)),
            ])

        elif kind in ("zip", "tar"):
            # Real archives (resumes.zip, code.tar.gz, backup.7z, files.rar): unpack members → PDF/Office/image/plain → rules.
            found = _try_file_extract_chain(data, ct, fn, kind, [
                ("7z-py7zr", lambda: _extract_7z_members_text(data)),
                ("zip-members", lambda: _extract_zip_archive_members_text(data)),
                ("tar-members", lambda: _extract_tar_archive_members_text(data)),
                ("system-tar-members", lambda: _extract_archive_via_system_tar(data, fn)),
                ("rar-members", lambda: _extract_rar_archive_text(data, fn)),
                ("odf", lambda: _extract_opendocument_text(data)),
            ] + _office_extract_steps(data, "docx") + [
                ("zip-encrypted-flag", lambda: _zip_encrypted_label(data)),
                ("plain-decode", lambda: _extract_plain_text_bytes(data)),
            ])

        else:
            found = _try_file_extract_chain(data, ct, fn, kind or "unknown", [
            ("pdf-smart", lambda: _extract_pdf_text_smart(data)),
            ("pdf-pypdf", lambda: _extract_pdf_pypdf(data)),
            ("pdf-regex", lambda: _extract_pdf_regex(data)),
            ("zip-members", lambda: _extract_zip_archive_members_text(data)),
            ("tar-members", lambda: _extract_tar_archive_members_text(data)),
            ("system-tar-members", lambda: _extract_archive_via_system_tar(data, fn)),
            ("rar-members", lambda: _extract_rar_archive_text(data, fn)),
            ("eml-mhtml", lambda: _extract_eml_mhtml_text(data, fn)),
            ("sqlite", lambda: _extract_sqlite_text(data, fn)),
            ("json-flat", lambda: _extract_json_structured_text(data, fn)),
            ("rtf", lambda: _extract_rtf_text(data)),
            ("html", lambda: _extract_html_text(data)),
            ("odf", lambda: _extract_opendocument_text(data)),
            ("ole-office", lambda: _extract_ole_office_text(data, ct, fn)),
            ("docx-xml", lambda: _extract_docx_text(data)),
            ("xlsx-xml", lambda: _extract_xlsx_text(data)),
            ("pptx-xml", lambda: _extract_pptx_text(data)),
            ("image-windows-ocr", lambda: _extract_image_windows_ocr(data)),
            ("image-tesseract", lambda: _extract_image_tesseract(data)),
            ("audio-stt", lambda: _extract_audio_text(data, ct, fn)),
            ("plain-decode", lambda: _extract_plain_text_bytes(data)),
            ("strings-extract", lambda: _extract_binary_strings(data)),
            ])
        if found:
            return found
        for label, fn_step in common_fallbacks:
            try:
                t = (fn_step() or "").strip()
            except Exception:
                continue
            if t:
                print(f"[Gateway Proxy] file extract emergency OK ({label}) | {fn or kind}")
                return t
    except Exception as e:
        print(f"[Gateway Proxy] file extract ({kind}) failed — will mark unscanned: {e}")
        # Last-resort safe extract so regex still has a chance
        try:
            for label, fn_step in common_fallbacks:
                try:
                    t = (fn_step() or "").strip()
                    if t:
                        print(f"[Gateway Proxy] file extract emergency OK ({label}) | {fn or kind}")
                        return t
                except Exception:
                    continue
        except Exception:
            pass
        label = (file_name or kind or "file").strip() or "file"
        return f"[UNSCANNED:{label}|type:{kind or 'unknown'}] extract error: {str(e)[:160]}"
    # Bytes present but every extractor empty — never silent-blank (rules/log must see a marker).
    label = (file_name or kind or "file").strip() or "file"
    return f"[UNSCANNED:{label}|type:{kind or 'unknown'}] no extractable text"


def extract_upload_text_for_rules(
    raw_bytes: bytes,
    content_type: str = "",
    raw_text: str = "",
    file_name: str = "",
) -> str:
    """
    Pull text from an upload body so Guard Rules can scan file contents
    (PDF, Word, Excel, PowerPoint, ODF, RTF, HTML, image OCR, voice STT,
    ZIP member files, plain text, multipart).
    Uses one extractor per detected file type with safe fallbacks.
    Never returns silent empty when file bytes were present — fail markers instead.
    """
    try:
        parts: list[str] = []
        ct = (content_type or "").lower()
        data = raw_bytes or b""
        fname = (file_name or "").strip()

        # Site often sends STT transcript alongside the voice blob
        transcript = _extract_transcript_fields_from_json(raw_text or "")
        if transcript:
            parts.append(transcript)

        def _tiny_text_ok(blob: bytes, ct_s: str, name_s: str) -> bool:
            if not blob:
                return False
            nl = (name_s or "").lower()
            cl = (ct_s or "").lower()
            if nl.endswith((".txt", ".md", ".csv", ".json", ".xml", ".html", ".log", ".rtf")):
                return True
            if cl.startswith("text/") or "json" in cl or "csv" in cl:
                return True
            if 1 <= len(blob) < 32:
                try:
                    blob.decode("utf-8")
                    return all(b >= 9 or b in (10, 13) for b in blob)
                except Exception:
                    return False
            return False

        # Prefer clean file bytes from multipart / wrappers when present
        payload, sniffed_ct, sniffed_name = extract_upload_file_payload(data, content_type, fname)
        if payload and (len(payload) >= 32 or _tiny_text_ok(payload, sniffed_ct or content_type, sniffed_name or fname)):
            t = _extract_text_from_file_bytes(payload, sniffed_ct or content_type, sniffed_name or fname)
            if t:
                parts.append(t)

        # Direct scan of full body (non-multipart or when payload extract missed)
        if not parts or (transcript and len(parts) == 1):
            t = _extract_text_from_file_bytes(data, content_type, fname)
            if t and t not in parts:
                parts.append(t)

        # Multipart islands: one extractor per part by file type
        if "multipart" in ct or b"filename=" in data[:12000] or b"webkitformboundary" in data[:4000].lower():
            for chunk in re.split(rb"\r\n--[^\r\n]+", data):
                if len(chunk) < 20:
                    continue
                body = chunk
                part_name = ""
                if b"\r\n\r\n" in chunk:
                    header, body = chunk.split(b"\r\n\r\n", 1)
                    try:
                        hdr = header.decode("utf-8", errors="ignore")
                    except Exception:
                        hdr = ""
                    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";\r\n]+)"?', hdr, re.I)
                    if m:
                        part_name = m.group(1).strip()
                t = _extract_text_from_file_bytes(body, content_type, part_name or fname)
                if t and len(t) > 8 and t not in parts:
                    parts.append(t)

        # Plain text bodies only — never treat ChatGPT/API JSON metadata as file content.
        # Tiny .txt files ("Emil id") are often <20 bytes — still scan them.
        if raw_text and not parts:
            stripped = raw_text.lstrip()
            tiny_name = (fname or "").lower().endswith((".txt", ".md", ".csv", ".log"))
            if (
                (len(raw_text) > 20 or tiny_name or len(raw_text.strip()) >= 1)
                and stripped[:1] not in ("{", "[")
                and "filename=" not in raw_text[:2000].lower()
                and raw_text.count("\x00") == 0
            ):
                if len(raw_text) > 20 or tiny_name or (1 <= len(data) < 64):
                    parts.append(raw_text)

        # Deduplicate while preserving order
        seen = set()
        out = []
        for p in parts:
            key = p[:200]
            if key in seen:
                continue
            seen.add(key)
            out.append(p)
        joined = "\n\n".join(out)
        if joined.strip():
            return joined
        # File bytes present but extract produced nothing — marker so rule/log never miss.
        if data and (len(data) >= 32 or _tiny_text_ok(data, content_type, fname)):
            label = fname or "upload"
            return f"[UNSCANNED:{label}] no extractable text"
        return ""
    except Exception as e:
        print(f"[Gateway Proxy] extract_upload_text_for_rules failed — mark unscanned: {e}")
        label = (file_name or "upload").strip() or "upload"
        return f"[UNSCANNED:{label}] extract error: {str(e)[:160]}"


def match_guard_rules_on_text(text: str) -> tuple[bool, str, str]:
    """
    Apply active Guard Rules to arbitrary text (prompt, file extract, or audio STT).
    Same matching semantics as typed prompts (admin regex only).
    Returns (matched, rule_name, action).
    """
    if not text or len(text.strip()) < 1:
        return False, "", ""
    try:
        from config_caches_rules import get_guard_rules as _get_rules, rule_matches_prompt as _rule_matches
    except Exception:
        _get_rules = globals().get("get_guard_rules", lambda: [])
        _rule_matches = globals().get("rule_matches_prompt", lambda r, p: False)

    # Fast path: scan a bounded window (rules rarely need 100k+ of PDF noise)
    scan = text  # whole file text: an 80K window missed rule hits further down
    # Strongest action first: BLOCK > REDACT > WARN.
    _rank = {"BLOCK": 3, "REDACT": 2, "WARN": 1}
    rules = sorted(_get_rules(), key=lambda r: -_rank.get(str(r.get("action") or "BLOCK").upper(), 0))
    for r in rules:
        try:
            if not _rule_matches(r, scan):
                continue
            return True, r.get("name", "Guard Rule"), (r.get("action") or "BLOCK").upper()
        except Exception:
            continue
    return False, "", ""


def extract_rest_sse_ask_prompt(content: str) -> str | None:
    """Extract user query from Perplexity /rest/sse, /rest/thread, entrypoint JSON or SSE lines."""
    if not content:
        return None
    text = content.strip()

    # SSE stream chunks: data: {"query_str":"..."}
    if "data:" in text and not text.lstrip().startswith("{"):
        candidates: list[str] = []
        for line in text.splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if not chunk or chunk in ("[DONE]", "done"):
                continue
            if chunk.startswith("{"):
                nested = extract_rest_sse_ask_prompt(chunk)
                if nested:
                    candidates.append(nested)
        picked = _pick_best_user_text(candidates)
        if picked:
            return picked

    if not text.startswith("{"):
        return None
    try:
        data = json.loads(text)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None

    def _pick(val) -> str | None:
        if isinstance(val, (str, int, float)):
            got = _clean_prompt_text(str(val))
            if got:
                return got
        return None

    qs = data.get("query_str")
    if isinstance(qs, str) and qs.strip():
        got = _clean_prompt_text(qs)
        if got:
            return got

    for key in (
        "query", "user_query", "last_query", "search_query", "user_message",
        "message", "text", "input", "follow_up_input", "user_text", "dsl_query",
        "q", "prompt", "utterance",
    ):
        got = _pick(data.get(key))
        if got:
            return got

    params = data.get("params")
    if isinstance(params, dict):
        for key in ("query_str", "dsl_query", "query", "user_query", "message", "text"):
            got = _pick(params.get(key))
            if got:
                return got

    for wrapper in ("data", "payload", "body", "request", "entry"):
        inner = data.get(wrapper)
        if isinstance(inner, dict):
            try:
                nested = extract_rest_sse_ask_prompt(json.dumps(inner))
            except Exception:
                nested = None
            if nested:
                return nested

    msgs = data.get("messages")
    if isinstance(msgs, list):
        for msg in reversed(msgs):
            if not isinstance(msg, dict):
                continue
            for key in ("query_str", "query", "text", "content", "message", "user_message"):
                got = _pick(msg.get(key))
                if got:
                    return got

    return None


def extract_batchexecute_prompt(content: str) -> str:
    """
    Extract ONLY the user-typed prompt from Gemini/Bard requests.

    Real chat submits go to BardFrontendService/StreamGenerate or chat RPCs:
      f.req=[null,"[[\\"what is python\\\\n\\",0,null,...], ...]"]
    Background/telemetry batchexecute RPCs (ESY5D, L5adhe, VxUbXb, aPya6c, etc.) are ignored.
    """
    decoded = urllib.parse.unquote(content)
    req_str = decoded
    if "f.req=" in decoded:
        # Decode the form value exactly ONCE. Percent-decoding the whole body first and then
        # splitting on "&" truncated every prompt that contains & % + # ; ("Q&A", "R&D",
        # "AT&T", "C++", "50% off") -> no prompt extracted -> silent Gemini Prompt-Log miss.
        _precise = ""
        try:
            _raw_val = content[content.find("f.req=") + 6:]
            if _raw_val[:3].upper() == "%5B":  # raw wire body: value still url-encoded
                _precise = urllib.parse.parse_qs(content, keep_blank_values=False).get("f.req", [""])[0]
            elif _raw_val.startswith("["):  # caller already decoded the value; stop at the JSON end
                _obj_end = json.JSONDecoder().raw_decode(_raw_val)[1]
                _precise = _raw_val[:_obj_end]
        except Exception:
            _precise = ""
        if _precise:
            req_str = _precise
        else:
            try:
                parsed = urllib.parse.parse_qs(decoded, keep_blank_values=False)
                req_str = parsed.get("f.req", [""])[0]
            except Exception:
                idx = decoded.find("f.req=")
                req_str = decoded[idx + 6:]
                if "&" in req_str:
                    req_str = req_str.split("&", 1)[0]
                req_str = urllib.parse.unquote(req_str)

    if not req_str:
        return ""

    def _normalize_prompt(s: str) -> str:
        """Collapse whitespace and unescape JSON escapes."""
        if not s:
            return ""
        if "\\n" in s or "\\t" in s or '\\"' in s or "\\\\" in s:
            s = (
                s.replace("\\\\", "\0")
                .replace("\\n", "\n")
                .replace("\\t", "\t")
                .replace('\\"', '"')
                .replace("\0", "\\")
            )
        return re.sub(r"\s+", " ", s).strip()

    def _is_valid_user_prompt(s: str) -> bool:
        if not s:
            return False
        s = _normalize_prompt(s)
        if not looks_like_user_prompt(s):
            return False
        if _is_ai_chrome_url(s):
            return False
        # Drop exact locale crumbs only — never drop greetings ("hi") or "ok" / "how are you".
        if s.lower() in BATCHEXECUTE_LOCALE_JUNK or re.fullmatch(r"[a-z]{2}-[A-Za-z]{2,3}", s):
            return False
        if re.fullmatch(r"[a-z]{2}-[A-Z]{2,3}", s):
            return False
        if re.fullmatch(r"en", s, re.IGNORECASE):
            return False
        # Reject dot-tokens like "z.fdeb774424ec3df1"
        if re.match(r"^[a-z]\.[a-f0-9]{8,}", s, re.IGNORECASE):
            return False
        # Hex hashes with letters — not digit-only user input
        if " " not in s and re.fullmatch(r"[0-9a-fA-F]{10,64}", s) and re.search(r"[a-fA-F]", s):
            return False
        # Reject tokens starting with c_, r_, v_, rc_, f_, z_, A0vx, %., or bare _session ids
        if s.startswith(("c_", "r_", "v_", "rc_", "f_", "z_", "req0_", "_", "A0vx", "%.")):
            return False
        if re.search(r":[0-9]{10,16}$", s) and len(s) >= 20:
            return False
        if "[null,[[" in s:
            return False
        low = s.strip().lower()
        # Boolean/wire literals only — never drop typed words (ok/hi/me/set/yes/no/…).
        if low in ("null", "true", "false", "undefined", "none", "ping", "pong"):
            return False
        if _is_google_wire_blob(s):
            return False
        if s.startswith("Cgo") and len(s) > 20:
            return False
        if any(bad in low for bad in (
            "bard activity", "generic", "batchexecute", "wrb.fr",
            "assistant.lamda", "bardfrontendservice", "google account",
            "model_metadata", "conversation_turn", "workspace_id", "count=", "&ofs=",
            "/contrib_service", "contrib_service", "/contrib/", "upload_attachment",
        )):
            return False
        if low in ("@ upload_attachment", "@upload_attachment", "upload_attachment") or low.startswith(("@ upload_attachment", "@upload_attachment", "upload_attachment")):
            return False
        if re.fullmatch(r"(?:gemini|gpt|claude|llama|mistral)[-\d\.]+[a-z0-9\-]*", low):
            return False
        if low.startswith(("gemini-1.", "gemini-2.", "gemini-pro", "gemini-flash")):
            return False
        if any(m in low for m in ("openxmlformats", "wordprocessingml", "spreadsheetml", "presentationml", "2fvnd.")):
            return False
        return len(s) >= 1


    def _is_code_or_doc_dump(s: str) -> bool:
        if not s:
            return False
        # Code signatures / file text that must not become a user prompt
        if s.startswith(("def ", "class ", "import ", "from ", "#!/usr/", "package ", "func ", "public class ", "<html", "<?xml", "<?php")):
            return True
        if "\ndef " in s or "\nclass " in s or "\nimport " in s or "\n    def " in s:
            return True
        try:
            from config_caches_rules import _looks_like_document_body_dump
            if _looks_like_document_body_dump(s):
                return True
        except Exception:
            pass
        return False

    def _pick_user_prompt(cands: list[str]) -> str:
        good = []
        for raw in cands:
            cand = _normalize_prompt(raw)
            if _is_valid_user_prompt(cand) and not _is_google_wire_blob(cand):
                good.append(cand)
        if not good:
            return ""
        # Prefer real user prompt text over file content or code dumps
        non_dumps = [s for s in good if not _is_code_or_doc_dump(s)]
        pool = non_dumps if non_dumps else good
        # Prefer real sentences over a leftover token in the same payload.
        pool.sort(key=lambda s: (1 if (" " in s or "\n" in s) else 0, len(s)), reverse=True)
        return pool[0]

    def _from_stream_inner(inner, trusted: bool = False) -> str:
        """StreamGenerate: typed prompt is ONLY the user prompt slot — not code/file dumps or locale."""
        if not isinstance(inner, list) or not inner:
            return ""

        cands: list[str] = []
        if len(inner) > 0 and isinstance(inner[0], list):
            first = inner[0]
            for elem in first:
                if isinstance(elem, list) and len(elem) > 1 and isinstance(elem[0], str) and elem[1] == 0:
                    cands.append(elem[0])
                elif isinstance(elem, list) and len(elem) > 0 and isinstance(elem[0], str):
                    cands.append(elem[0])
                elif isinstance(elem, str):
                    cands.append(elem)
        if not cands and isinstance(inner, list):
            for item in inner:
                if isinstance(item, str) and len(item.strip()) >= 1:
                    cands.append(item)
                elif isinstance(item, list):
                    for sub in item:
                        if isinstance(sub, str) and len(sub.strip()) >= 1:
                            cands.append(sub)
                        elif isinstance(sub, list) and sub and isinstance(sub[0], str):
                            cands.append(sub[0])
                elif isinstance(item, dict):
                    for k in ("prompt", "image_prompt", "query", "text", "input"):
                        if isinstance(item.get(k), str):
                            cands.append(item[k])
        if trusted and cands:
            non_dumps = [s for s in cands if not _is_code_or_doc_dump(s)]
            if non_dumps:
                slot = non_dumps[0].strip()
                if slot and _struct_value_ok(slot) and not _is_google_wire_blob(slot):
                    return slot
            slot = cands[0].strip()
            if slot and _struct_value_ok(slot) and not _is_google_wire_blob(slot):
                return slot
        return _pick_user_prompt(cands)

    try:
        data = json.loads(req_str)
        # 1. StreamGenerate payload: [null, "<json_string>", ...]
        if isinstance(data, list) and len(data) >= 2 and isinstance(data[1], str):
            try:
                inner = json.loads(data[1])
                got = _from_stream_inner(inner, trusted=True)
                if got:
                    return got
            except Exception:
                pass

        # 2. batchexecute: Check recognized chat RPCs first, then fallback to any other item
        if isinstance(data, list):
            items_to_check = []
            for rpc in data:
                item = None
                if isinstance(rpc, list) and rpc and isinstance(rpc[0], list):
                    item = rpc[0]
                elif isinstance(rpc, list) and len(rpc) > 1 and isinstance(rpc[1], str):
                    item = rpc
                if item and len(item) >= 2:
                    items_to_check.append(item)
            # Priority 1: Known Gemini RPC IDs
            for item in items_to_check:
                if str(item[0]) in GEMINI_CHAT_RPCS:
                    payload_str = item[1]
                    if isinstance(payload_str, str) and payload_str not in ("", "[]", "[[]]"):
                        try:
                            payload = json.loads(payload_str)
                            if isinstance(payload, list):
                                got = _from_stream_inner(payload)
                                if got and _is_valid_user_prompt(got):
                                    return got
                                if len(payload) >= 2 and isinstance(payload[1], str):
                                    try:
                                        sub = json.loads(payload[1])
                                        got = _from_stream_inner(sub)
                                        if got and _is_valid_user_prompt(got):
                                            return got
                                    except Exception:
                                        pass
                        except Exception:
                            pass
            # Priority 2: Fallback to other RPCs only if NOT in non-chat RPC blacklist and passes strict user prompt check
            non_chat_ids = {
                "l5adhe", "o30o0e", "mkgd2d", "xbfoee", "r9d32d", "g8utld", "apya6c",
                "k06x8e", "esy5d", "umjey", "vxubxb", "xyhald", "gmailhttp", "log2", "playlog",
                # Google Chat / Flow chrome — never mine space ids or PAGE_VIEW as prompts
                "uqwtvc", "xi9tvb", "uptedb", "jhpbke", "wuwhi",
            }
            for item in items_to_check:
                rpc_name = str(item[0]).strip().lower()
                if str(item[0]) not in GEMINI_CHAT_RPCS and rpc_name not in non_chat_ids:
                    payload_str = item[1]
                    if isinstance(payload_str, str) and payload_str not in ("", "[]", "[[]]"):
                        try:
                            payload = json.loads(payload_str)
                            if isinstance(payload, list):
                                got = _from_stream_inner(payload)
                                if got and len(got.strip()) >= 1 and _is_valid_user_prompt(got):
                                    return got
                                if len(payload) >= 2 and isinstance(payload[1], str):
                                    try:
                                        sub = json.loads(payload[1])
                                        got = _from_stream_inner(sub)
                                        if got and len(got.strip()) >= 1 and _is_valid_user_prompt(got):
                                            return got
                                    except Exception:
                                        pass
                        except Exception:
                            pass
    except Exception:
        pass

    # 3. Slot regex for StreamGenerate-shaped prompts.
    # Google rotates batchexecute RPC ids often — do not require a hard-coded id list.
    for pat in (
        r'\[\s*\[\s*"((?:[^"\\]|\\.)+?)"\s*,\s*0\s*,',
        r'\\"((?:[^"\\]|\\.)+?)\\"\s*,\s*0\s*,',
    ):
        m = re.search(pat, req_str)
        if m:
            cand = _normalize_prompt(m.group(1))
            if _is_valid_user_prompt(cand) and not _is_google_wire_blob(cand):
                return cand

    return ""


def _printable_runs(raw: bytes) -> list[str]:
    """Pull UTF-8 / ASCII strings out of protobuf or mixed ChatGPT bodies."""
    if not raw:
        return []
    text = raw.decode("utf-8", errors="ignore")
    chunks: list[str] = []
    # Min 1 so short Sends ("ok"/"hi"/"a") are not lost before looks_like filters.
    for m in re.finditer(r"[\x20-\x7e\u00a0-\uffff]{1,4000}", text):
        s = (m.group(0) or "").strip()
        if s and len(s) >= 1:
            chunks.append(s)
    return chunks


def extract_messages_parts_prompt(text: str, raw: bytes) -> str | None:
    """ChatGPT web: JSON parts, nested author.content, or protobuf string fields."""
    blob = text or ""
    raw_blob = (raw or b"").decode("utf-8", errors="ignore")
    search_blob = blob if len(blob) >= len(raw_blob) else raw_blob
    if not search_blob and blob:
        search_blob = blob

    # Prefer parts[] / input_text from embedded conversation JSON.
    parts_got = _extract_messages_parts_prompt(search_blob)
    if parts_got and (messages_parts_carries_file(search_blob) or chat_carries_attachment(search_blob)):
        if _looks_like_document_body_dump(parts_got) or len(parts_got) > 320:
            parts_got = None
    if parts_got:
        return parts_got

    candidates: list[str] = []
    if blob.lstrip().startswith(("{", "[")):
        try:
            got = _extract_from_json(json.loads(blob))
            if got and not _is_chat_metadata_token(got):
                candidates.append(got)
        except Exception:
            pass
    for pat in (
        r'"prompt"\s*:\s*"((?:[^"\\]|\\.)*)"',
    ):
        for m in re.finditer(pat, search_blob):
            raw_val = m.group(1) or ""
            if "\\" in raw_val:
                try:
                    import json
                    unescaped = json.loads(f'"{raw_val}"')
                except Exception:
                    unescaped = raw_val.replace('\\n', '\n').replace('\\r', '\r').replace('\\t', '\t').replace('\\"', '"').replace('\\\\', '\\')
            else:
                unescaped = raw_val
            cand = _clean_prompt_text(unescaped)
            if cand and not _is_chat_metadata_token(cand):
                candidates.append(cand)
    for s in _printable_runs(raw or b""):
        if len(s) > 400:
            continue
        if s.startswith("{") or s.startswith("["):
            continue
        if any(x in s.lower() for x in ("text/event-stream", "authorization", "mozilla/")):
            continue
        candidates.append(s)
    return _pick_best_user_text(candidates)


def _extract_prompt_from_multipart(raw: str) -> str | None:
    """Pull user text from multipart form fields (name=prompt/query/...) — not file parts."""
    if not raw or "content-disposition" not in raw.lower():
        return None
    keys = "|".join(re.escape(k) for k in _UNIVERSAL_PROMPT_KEYS)
    pat = (
        rf'Content-Disposition:\s*form-data;\s*name="({keys})"'
        rf'(?![^\r\n]*filename)[^\r\n]*(?:\r\n[^\r\n]+)*\r\n\r\n(.*?)(?:\r\n--|\Z)'
    )
    try:
        for m in re.finditer(pat, raw, re.I | re.S):
            val = (m.group(2) or "").strip()
            if not val or val.startswith("------"):
                continue
            if looks_like_user_prompt(val) and not _is_opaque_wire_blob(val):
                got = _clean_prompt_text(val)
                if got:
                    return got
    except Exception:
        pass
    return None


def extract_prompt(body_bytes: bytes, content_type: str = "", host: str = "") -> str | None:
    """
    Extract ONLY the exact user-typed prompt text from a request body.
    Never returns raw JSON / API metadata / Cloudflare challenge blobs.
    """
    if not body_bytes:
        return None
    if isinstance(body_bytes, str):
        body_bytes = body_bytes.encode("utf-8", errors="ignore")

    try:
        text = body_bytes.decode("utf-8", errors="ignore")
        ct = (content_type or "").lower()
        if not text.strip():
            if _looks_like_messages_parts_body("", body_bytes):
                return extract_messages_parts_prompt(text, body_bytes)
            return None

        # Multipart: extract prompt fields; never treat the raw boundary blob as chat text.
        if "multipart/form-data" in ct or "webkitformboundary" in text[:200].lower() or text.lstrip().startswith("------"):
            return _extract_prompt_from_multipart(text)

        # Body-shape parsers (any admin-monitored domain — no hostname lists).
        if "f.req=" in text or "req0___data__" in text or text.startswith("f.req="):
            batchexecute_prompt = extract_batchexecute_prompt(text)
            if batchexecute_prompt:
                return _clean_prompt_text(batchexecute_prompt)

        if (
            "\x1e" in text
            or is_event_send_chat_submit("", text)
            or '"event":"send"' in text
            or '"event": "send"' in text
            or '"target":"chat"' in text
            or '"target": "chat"' in text
        ):
            event_send_prompt = extract_event_send_prompt(text)
            if event_send_prompt:
                return _clean_prompt_text(event_send_prompt)

        rest_sse_ask_prompt = extract_rest_sse_ask_prompt(text)
        if rest_sse_ask_prompt:
            return rest_sse_ask_prompt

        if _looks_like_messages_parts_body(text, body_bytes):
            messages_parts_got = extract_messages_parts_prompt(text, body_bytes)
            if messages_parts_got:
                return messages_parts_got
            # Fall through — some ChatGPT wires look like conversation JSON but need
            # generic message/content walk (otherwise Claude works and ChatGPT misses).

        # URL-encoded form bodies (Copilot / misc — not Gemini)
        if "application/x-www-form-urlencoded" in ct or (
            "%" in text and not text.lstrip().startswith(("{", "["))
        ) or text.startswith(("count=", "at=", "soc-app=", "req0_", "req1_")):
            try:
                form = urllib.parse.parse_qs(urllib.parse.unquote(text), keep_blank_values=False)
                for key in (
                    "prompt", "query", "query_str", "text", "message",
                    "rawUserQuery", "input", "q", "user_query", "instruction",
                    "inputs", "utterance", "content", "user_input", "question",
                ):
                    vals = form.get(key) or form.get(key.lower())
                    if vals and isinstance(vals[0], str):
                        got = _clean_prompt_text(vals[0])
                        if got:
                            return got
                if form.get("f.req"):
                    batchexecute_prompt = extract_batchexecute_prompt("f.req=" + form["f.req"][0])
                    return _clean_prompt_text(batchexecute_prompt) if batchexecute_prompt else None
            except Exception:
                pass
            return None  # Form data must never fall through to plain text!

        # Structured JSON chat payloads (any platform or custom website)
        if "json" in ct or text.lstrip().startswith(("{", "[")) or "\x1e" in text:
            data = _loads_json_maybe_signalr(text)
            if data is not None:
                got = _extract_from_json(data)
                if got:
                    return got
                got = _deep_extract_from_json(data)
                if got:
                    return got

        # Plain text payloads (only if body itself is a direct user sentence/code)
        cl = text.strip()
        if cl and not cl.startswith(("{", "[")) and looks_like_user_prompt(cl):
            return _clean_prompt_text(cl)

        return None

    except Exception:
        return None


def get_client_ip(flow) -> str:
    try:
        return flow.client_conn.peername[0]
    except Exception:
        return "127.0.0.1"


_client_ua_tls = threading.local()


def bind_client_ua(ua: str) -> None:
    """Remember the current request User-Agent for Monitor=App vs Browser tagging."""
    _client_ua_tls.ua = ua or ""


def current_client_ua() -> str:
    return str(getattr(_client_ua_tls, "ua", "") or "")


# ── Monitor = Browser vs App: decided per request by the CLIENT PROCESS ─────────
# A desktop app (ChatGPT.exe / Claude.exe …) and Chrome can both talk to chatgpt.com
# through this proxy. Tag by who opened the TCP connection, not by "an app was used
# recently" (that sticky flag tagged Chrome prompts as App).

# Any process whose name contains these tokens → Monitor=Browser (Win + Mac).
# Keep broad so new browsers (helpers, betas, GX, Mini, Canary) still classify.
_BROWSER_NAME_TOKENS = (
    "chrome", "chromium", "msedge", "edge", "brave", "firefox", "safari",
    "opera", "operagx", "opera gx", "opera mini", "operamini", "vivaldi",
    "arc", "dia", "yandex", "waterfox", "librewolf", "thorium", "iexplore",
    "internet explorer", "tor browser", "torbrowser", "duckduckgo", "sidekick",
    "whale", "maxthon", "avant", "ucbrowser", "uc browser", "samsung browser",
    "webkit", "comet", "floorp", "zen browser", "orion", "sigmaos", "atlas",
    "ghost browser", "srware", "iridium", "ungoogled", "slimjet", "cent", "seamonkey",
    "pale moon", "basilisk", "netscape", "camino", "midori", "epiphany", "gnome web",
)
# Exact / basename allow-list (still used; tokens cover the rest).
_BROWSER_PROCESSES = frozenset({
    "chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "opera_gx.exe", "opera_mini.exe",
    "operamini.exe", "vivaldi.exe", "firefox.exe", "chromium.exe", "arc.exe", "yandex.exe",
    "browser.exe", "iexplore.exe", "waterfox.exe", "librewolf.exe", "thorium.exe",
    # NOTE: msedgewebview2.exe is NOT listed — Copilot/Gemini Ask host WebView2;
    # classifying it as Browser mistags desktop App Prompt Logs.
    "safari", "google chrome", "microsoft edge", "brave browser", "firefox", "opera",
    "opera gx", "opera mini", "vivaldi", "chromium", "arc", "dia", "tor browser",
    "duckduckgo", "orion", "safari technology preview",
})
# Desktop AI tokens → Monitor=App (Win + Mac). Helpers: "Claude Helper", "ChatGPT Helper".
_DESKTOP_AI_NAME_TOKENS = (
    "chatgpt", "codex", "claude", "anthropic", "gemini", "googleask", "google ask",
    "google gemini", "copilot",
)
_DESKTOP_AI_PROCESSES = frozenset({
    "chatgpt.exe", "codex.exe", "claude.exe", "claude-code.exe", "claudecode.exe",
    "gemini.exe", "googlegemini.exe", "google gemini.exe", "geminiapplauncher.exe",
    "google.exe", "copilot.exe", "microsoftcopilot.exe",
    "chatgpt", "codex", "claude", "claudecode", "claude code", "claude helper",
    "chatgpt helper", "codex helper", "anthropic claude",
    "gemini", "google gemini", "gemini desktop", "google ask", "ask google", "gemini helper",
    "gemini ask", "google gemini helper", "google ask helper", "geminimacos",
    "copilot", "microsoft copilot", "copilot helper", "microsoft copilot helper",
})
_proc_cache: dict = {}  # port -> (name, ts)
_proc_cache_lock = threading.Lock()


def bind_client_conn(flow) -> None:
    """Remember this request's User-Agent and client port (Monitor tagging)."""
    try:
        _client_ua_tls.ua = str(flow.request.headers.get("User-Agent", "") or "")
    except Exception:
        _client_ua_tls.ua = ""
    try:
        peer = flow.client_conn.peername
        _client_ua_tls.peer_ip = str(peer[0])
        _client_ua_tls.port = int(peer[1])
    except Exception:
        _client_ua_tls.peer_ip = ""
        _client_ua_tls.port = 0
    # Connection identity: ephemeral client ports are reused by the OS, so a port alone can
    # point at a DIFFERENT process (an old ChatGPT-app socket vs a new Chrome tab).
    try:
        _client_ua_tls.conn_id = str(getattr(flow.client_conn, "id", "") or "")
    except Exception:
        _client_ua_tls.conn_id = ""


def _norm_proc_name(name: str) -> str:
    n = (name or "").strip().lower()
    if n.endswith(".exe"):
        return n
    # macOS sometimes returns "Google Chrome Helper (Renderer)"
    if "(" in n:
        n = n.split("(", 1)[0].strip()
    return n


def _mac_prefer_app_name(proc) -> str:
    """Prefer ChatGPT/Claude/Gemini parent over generic Electron/Helper child (Mac)."""
    try:
        cur = proc
        for _ in range(5):
            if cur is None:
                break
            n = _norm_proc_name(cur.name() or "")
            if n and _proc_is_desktop_ai(n):
                return n
            try:
                cur = cur.parent()
            except Exception:
                break
        return _norm_proc_name(proc.name() or "")
    except Exception:
        try:
            return _norm_proc_name(proc.name() or "")
        except Exception:
            return ""


def _mac_own_pids() -> set[int]:
    """This proxy process + its parent Guard — never the client of a proxied socket."""
    pids = {os.getpid()}
    try:
        pids.add(os.getppid())
    except Exception:
        pass
    return pids


def _mac_is_guard_proc_name(name: str) -> bool:
    n = (name or "").strip().lower()
    return "yp_raksha" in n or "gateway_guard" in n or "mitmproxy" in n or "mitmdump" in n


def _mac_endpoint_port(ep: str) -> int:
    """'127.0.0.1:50444' / '[::1]:50444' → 50444 (0 if unparsable)."""
    try:
        return int((ep or "").rsplit(":", 1)[1])
    except Exception:
        return 0


# client port -> pid of its owner, filled by the process lookups below
_PORT_OWNER_PID: dict[int, int] = {}


def _note_port_owner(port: int, pid: int) -> None:
    if len(_PORT_OWNER_PID) > 4096:
        _PORT_OWNER_PID.clear()
    _PORT_OWNER_PID[int(port)] = int(pid or 0)


def process_id_for_local_port(port: int) -> int:
    """Pid behind a port whose name was just looked up (0 if unknown)."""
    return _PORT_OWNER_PID.get(int(port or 0), 0)


def _process_name_for_local_port_mac(port: int) -> str:
    """macOS: owning process of the CLIENT socket for this proxied connection.

    `lsof -iTCP:<port>` / psutil list BOTH ends of the loopback pair: the client
    app (local port == <port>) and this proxy's own accepted socket (remote port
    == <port>). The old loop kept whichever came last — usually YP_Raksha itself —
    so desktop AI traffic fell through to Monitor=Browser. Only the socket whose
    LOCAL port is <port>, owned by a non-Guard pid, is the client.
    """
    if not port:
        return ""
    port = int(port)
    own = _mac_own_pids()
    # Prefer psutil when bundled (fast, no subprocess). Usually AccessDenied
    # for other users' sockets on macOS (non-root) → lsof fallback below.
    try:
        import psutil  # type: ignore

        for c in psutil.net_connections(kind="tcp"):
            try:
                lport = int(getattr(c.laddr, "port", 0) or 0) if c.laddr else 0
                if lport != port or not c.pid or int(c.pid) in own:
                    continue
                proc = psutil.Process(int(c.pid))
                name = _mac_prefer_app_name(proc)
                if name and not _mac_is_guard_proc_name(name):
                    _note_port_owner(port, c.pid)
                    return name
            except Exception:
                continue
    except Exception:
        pass
    try:
        import subprocess

        for args in (
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:ESTABLISHED", "-Fpcn"],
            ["lsof", "-nP", f"-iTCP:{port}", "-Fpcn"],
        ):
            completed = subprocess.run(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=1.5,
                check=False,
            )
            out = completed.stdout or ""
            if not out.strip():
                continue
            # -F output: p<pid> starts a process, c<command>, then f<fd>/n<name> per socket.
            pid = 0
            cmd = ""
            for line in out.splitlines():
                tag, val = line[:1], line[1:].strip()
                if tag == "p":
                    try:
                        pid = int(val or 0)
                    except Exception:
                        pid = 0
                    cmd = ""
                elif tag == "c":
                    cmd = val.replace("\\x20", " ")
                elif tag == "n" and pid and pid not in own:
                    # n127.0.0.1:50444->127.0.0.1:18103 — local endpoint is left of '->'
                    local = val.split("->", 1)[0]
                    if _mac_endpoint_port(local) != port:
                        continue  # proxy-side socket (remote == port)
                    _note_port_owner(port, pid)
                    name = ""
                    try:
                        import psutil  # type: ignore

                        name = _mac_prefer_app_name(psutil.Process(pid))
                    except Exception:
                        name = ""
                    name = name or _norm_proc_name(cmd)
                    if name and not _mac_is_guard_proc_name(name):
                        return name
        return ""
    except Exception:
        return ""


def _process_name_for_local_port(port: int) -> str:
    """Owning process of the 127.0.0.1:<port> client socket ('' if unknown).

    Windows: GetExtendedTcpTable. macOS: lsof. Same role for Monitor=App vs Browser.
    """
    if not port:
        return ""
    now = time.time()
    cid = str(getattr(_client_ua_tls, "conn_id", "") or "")
    cache_key = (port, cid)
    with _proc_cache_lock:
        hit = _proc_cache.get(cache_key)
        # Same connection → same process for its whole life (45s). No connection id →
        # only trust the port briefly. A failed lookup ("") is retried after 2s, not 45s:
        # one slow lsof must not pin a Chrome tab to the UA/sticky fallback (→ App).
        if hit:
            ttl = (45.0 if cid else 3.0) if hit[0] else 2.0
            if now - hit[1] < ttl:
                return hit[0]
    name = ""
    if sys.platform == "darwin":
        name = _process_name_for_local_port_mac(port)
    elif sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            iphlp = ctypes.windll.iphlpapi
            size = wintypes.DWORD(0)
            AF_INET, TCP_TABLE_OWNER_PID_ALL = 2, 5
            iphlp.GetExtendedTcpTable(None, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_ALL, 0)
            buf = ctypes.create_string_buffer(size.value + 4096)
            if iphlp.GetExtendedTcpTable(buf, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_ALL, 0) == 0:
                count = ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0]
                row_size = 24  # state, local addr, local port, remote addr, remote port, pid
                base = ctypes.addressof(buf) + 4
                pid = 0
                for i in range(count):
                    fields = (wintypes.DWORD * 6).from_address(base + i * row_size)
                    lport = ((fields[2] & 0xFF) << 8) | ((fields[2] >> 8) & 0xFF)
                    if lport == port and fields[0] == 5:  # ESTABLISHED
                        pid = int(fields[5])
                        break
                if pid:
                    _note_port_owner(port, pid)
                    k32 = ctypes.windll.kernel32
                    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
                    if h:
                        try:
                            n = wintypes.DWORD(1024)
                            out = ctypes.create_unicode_buffer(1024)
                            if k32.QueryFullProcessImageNameW(h, 0, out, ctypes.byref(n)):
                                name = os.path.basename(out.value).lower()
                        finally:
                            k32.CloseHandle(h)
        except Exception:
            name = ""
    name = _norm_proc_name(name)
    with _proc_cache_lock:
        _proc_cache[cache_key] = (name, now)
        if len(_proc_cache) > 2048:
            _proc_cache.clear()
    return name


def _proc_is_desktop_ai(proc: str) -> bool:
    """True for ChatGPT/Claude/Gemini Ask/… desktop shells (incl. Helper processes)."""
    p = _norm_proc_name(proc)
    if not p:
        return False
    # Desktop AI wins over browser-token collisions (e.g. never treat Claude as browser).
    if p in _DESKTOP_AI_PROCESSES:
        return True
    for tok in _DESKTOP_AI_NAME_TOKENS:
        if tok and tok in p:
            return True
    for a in _DESKTOP_AI_PROCESSES:
        if p.startswith(a + " ") or p.startswith(a + " helper"):
            return True
    return False


def _proc_is_browser(proc: str) -> bool:
    """True for Chrome/Edge/Safari/Brave/Opera/Firefox/… including helpers & betas."""
    p = _norm_proc_name(proc)
    if not p:
        return False
    # Never classify AI desktop (Claude Helper, ChatGPT Helper) as Browser.
    if _proc_is_desktop_ai(p):
        return False
    if p in _BROWSER_PROCESSES:
        return True
    for tok in _BROWSER_NAME_TOKENS:
        if tok and tok in p:
            return True
    for b in _BROWSER_PROCESSES:
        if p.startswith(b + " ") or p.startswith(b + " helper"):
            return True
    return False


def _ua_is_browser(ua: str) -> bool:
    u = (ua or "").lower()
    return "mozilla/" in u and any(t in u for t in ("chrome/", "firefox/", "safari/", "edg/")) and not any(
        t in u
        for t in (
            "electron/",
            " electron",
            "chatgpt/",
            "codex/",
            "claude/",
            "anthropic/",
            "gemini/",
            "googlegemini/",
            "googleask",
            "google ask",
            "copilot/",
            "microsoft copilot",
            "google app",
            "yp-raksha",
        )
    )


def classify_client_monitor(domain: str = "") -> str:
    """'browser' or 'app' for the request bound on this thread.

    Windows + macOS same rules: client process wins (Chrome→Browser, ChatGPT/Gemini Ask→App).
    Sticky desktop flag must NEVER override a known browser process.
    Mac Electron often sends Chrome-like UA — sticky/family must beat UA-browser.
    """
    forced = str(getattr(_client_ua_tls, "force_monitor", "") or "")
    if forced in ("app", "browser"):
        return forced  # e.g. Ask Gemini panel inside Chrome → App
    ua = str(getattr(_client_ua_tls, "ua", "") or "")
    peer_ip = str(getattr(_client_ua_tls, "peer_ip", "") or "")
    port = int(getattr(_client_ua_tls, "port", 0) or 0)
    try:
        from guard_platform import detect_desktop_app_user_agent, is_desktop_monitor_active
    except Exception:
        detect_desktop_app_user_agent = None  # type: ignore
        is_desktop_monitor_active = None  # type: ignore

    def _ua_desktop() -> bool:
        return bool(detect_desktop_app_user_agent and detect_desktop_app_user_agent(ua))

    def _sticky_app() -> bool:
        return bool(is_desktop_monitor_active and is_desktop_monitor_active(domain))

    # A real browser UA (Chrome/Safari/Edge/Firefox, no desktop-AI markers) is a browser tab.
    # The sticky "desktop app was just active for this domain" flag must never turn it into App.
    def _ua_browser_tab() -> bool:
        return _ua_is_browser(ua) and not _ua_desktop()

    if peer_ip in ("127.0.0.1", "::1", "localhost"):
        proc = _process_name_for_local_port(port)
        if proc:
            # Desktop AI first (Claude/ChatGPT/Gemini Ask Helper) — never Browser.
            if _proc_is_desktop_ai(proc):
                return "app"
            pnorm = _norm_proc_name(proc)
            # WebView2 hosts Copilot/Gemini Ask — prefer App for known AI hosts.
            if pnorm in ("msedgewebview2.exe", "msedgewebview2") or "webview2" in pnorm:
                if _ua_desktop() or _sticky_app():
                    return "app"
                d = (domain or "").strip().lower()
                if d.startswith("www."):
                    d = d[4:]
                _wv_ai = (
                    "copilot.microsoft.com",
                    "copilot.cloud.microsoft",
                    "copilot.com",
                    "sydney.bing.com",
                    "edgeservices.bing.com",
                    "substrate.office.com",
                    "cr.m365copilotapp.svc.cloud.microsoft",
                    "m365copilotapp.svc.cloud.microsoft",
                    # Copilot desktop files land on OneDrive/SharePoint — must stay App.
                    "my.microsoftpersonalcontent.com",
                    "microsoftpersonalcontent.com",
                    "sharepoint.com",
                    "gemini.google.com",
                    "bard.google.com",
                    "generativelanguage.googleapis.com",
                    "clients6.google.com",
                    "googleapis.com",
                    "alkalimakersuite-pa.clients6.google.com",
                    "chatgpt.com",
                    "chat.openai.com",
                    "claude.ai",
                )
                if d and any(d == h or d.endswith("." + h) for h in _wv_ai):
                    return "app"
                return "browser"
            # Mac: com.apple.WebKit.Networking carries traffic for Safari AND every
            # WKWebView-based desktop app — the process alone can't decide.
            # Desktop UA / sticky → App; Safari UA → Browser.
            if pnorm.startswith("com.apple.webkit"):
                if _ua_desktop():
                    return "app"
                # Copilot.app WKWebView chats hit substrate/sydney with a browser-like UA.
                # Prefer sticky App on those chat backends so MitM Redact toasts fire.
                # OneDrive/SharePoint PUTs use the same WebKit process + browser-like UA —
                # without these hosts here, files cached as browser and Send (app) miss.
                d_wk = (domain or "").strip().lower()
                if d_wk.startswith("www."):
                    d_wk = d_wk[4:]
                _copilot_wire = (
                    "substrate.office.com",
                    "sydney.bing.com",
                    "edgeservices.bing.com",
                    "cr.m365copilotapp.svc.cloud.microsoft",
                    "m365copilotapp.svc.cloud.microsoft",
                    "my.microsoftpersonalcontent.com",
                    "microsoftpersonalcontent.com",
                    "sharepoint.com",
                )
                if _sticky_app() and d_wk and any(
                    d_wk == h or d_wk.endswith("." + h) for h in _copilot_wire
                ):
                    return "app"
                _gem_wire = (
                    "gemini.google.com",
                    "bard.google.com",
                    "generativelanguage.googleapis.com",
                    "clients6.google.com",
                    "googleapis.com",
                    "alkalimakersuite-pa.clients6.google.com",
                )
                if (_ua_desktop() or _sticky_app()) and d_wk and any(
                    d_wk == h or d_wk.endswith("." + h) for h in _gem_wire
                ):
                    return "app"
                if _ua_browser_tab():
                    return "browser"
                if _sticky_app():
                    return "app"
                return "browser"
            # Real browser process — sticky must not override.
            if _proc_is_browser(proc):
                return "browser"
            # Electron / unknown AI shell → App.
            if "electron" in pnorm or "electron" in (ua or "").lower() or _ua_desktop() or _sticky_app():
                return "app"
            return "browser"
        # Mac: lsof miss is common. Browser UA wins over the sticky flag (Chrome tabs were
        # logged as Monitor=App for 10 min after any desktop AI check on the same domain).
        if _ua_desktop():
            return "app"
        if _ua_browser_tab():
            return "browser"
        if _sticky_app():
            return "app"
    if _ua_desktop():
        return "app"
    # Real browser UA first: ChatGPT/Claude/Perplexity desktop UAs are excluded by _ua_is_browser.
    if _ua_browser_tab():
        return "browser"
    # Desktop sticky for non-browser UAs (Electron / unknown shells).
    if _sticky_app():
        return "app"
    return "browser"


def send_to_backend(
    platform: str,
    domain: str,
    prompt: str,
    client_ip: str,
    url: str,
    method: str,
    upload_images: list[str] | None = None,
    evaluation_only: bool = False,
    extracted_text: str = "",
    decision: tuple | None = None,
) -> tuple[bool, str, str, str, str, str]:
    """
    Send intercepted prompt to Gateway backend /api/browser-ai/intercept.
    Backend handles guard rule matching and returns allowed/blocked decision.
    Returns (allowed, rule_triggered, action, redacted_prompt, reply_text, eval_error)

    decision: optional remembered MitM verdict (Block/Redact/Warn) so retry audit rows
    keep the same Action instead of re-logging as Allowed.
    """
    platform = target_platform_name(platform, domain)
    if not GATEWAY_BACKEND_URL:
        # Fail-open / fallback to local rules if backend url is unconfigured
        pass
    if not evaluation_only and not (prompt or "").strip() and not upload_images and not (extracted_text or "").strip():
        # No empty rows in Prompt Logs.
        return True, "", "Allowed", prompt or "", "", ""
    # A "prompt" that is only the name of a file the extension just evaluated (Gemini ProcessFile
    # upload) is evaluated but never stored as its own Prompt Log row.
    if not evaluation_only and not upload_images:
        try:
            from config_caches_rules import is_recent_extension_file_name, looks_like_file_name_prompt
            if is_recent_extension_file_name(domain, prompt) or (
                "processfile" in (url or "").lower() and looks_like_file_name_prompt(prompt)
            ):
                evaluation_only = True
        except Exception:
            pass
    # Desktop EXE + Apps Monitor OFF → never Prompt Log / DLP via MitM (Browser Monitor alone
    # must not control desktop apps).
    try:
        if classify_client_monitor(domain) == "app":
            from config_caches_rules import is_apps_monitor_enabled
            if not is_apps_monitor_enabled(domain):
                return True, "", "Allowed", prompt or "", "", ""
    except Exception:
        pass
    try:
        ua_raw = current_client_ua()
        # Per-request: which process sent it (chrome.exe → browser, ChatGPT.exe → app).
        is_desktop_app = classify_client_monitor(domain) == "app"
        metadata = {
            "domain": domain,
            "url": url,
            "method": method,
            "source": "desktop_app" if is_desktop_app else "proxy",
            "monitor": "app" if is_desktop_app else "browser",
            "user_agent": (ua_raw or "")[:240],
            **_agent_metadata_fields(),
            "evaluation_only": bool(evaluation_only),
        }
        if decision is not None:
            try:
                _d_allowed, _d_rule, _d_action, _d_fwd, _d_msg = decision[:5]
            except Exception:
                _d_allowed, _d_rule, _d_action, _d_fwd, _d_msg = True, "", "Allowed", prompt, ""
            _act_l = str(_d_action or "").strip().lower()
            if (not _d_allowed) or _act_l in ("blocked", "block"):
                metadata["is_blocked"] = True
                metadata["action"] = "Blocked"
                metadata["blocked_reason"] = str(_d_rule or "Guard Rule").strip() or "Guard Rule"
                if _d_msg:
                    metadata["status"] = str(_d_msg)[:250]
            elif _act_l in ("redacted", "redact"):
                metadata["is_redacted"] = True
                metadata["action"] = "Redacted"
                if _d_rule:
                    metadata["blocked_reason"] = str(_d_rule)
            elif _act_l in ("warned", "warn", "alert"):
                metadata["is_warned"] = True
                metadata["action"] = "Warned"
                if _d_rule:
                    metadata["blocked_reason"] = str(_d_rule)
        try:
            from config_caches_rules import current_prompt_send_id

            _sid = current_prompt_send_id()
            if _sid:
                metadata["send_id"] = _sid
        except Exception:
            pass
        if "[REDACTED]" in prompt.upper() or (extracted_text and "[REDACTED]" in str(extracted_text).upper()):
            metadata["action"] = "Redacted"
            metadata["is_redacted"] = True
        ext = (extracted_text or "").strip()
        if ext:
            metadata["extracted_text"] = ext
        # Do NOT set upload_scan for evaluation_only — that flag is for file audit logs only
        # and would skip AI Guard Bot if the eval_only early-return ever changed.
        payload = json.dumps({
            "platform": platform,
            "prompt": prompt,
            "client_ip": client_ip,
            **_agent_wire_fields(),
            "upload_images": upload_images or [],
            "metadata": metadata,
        }).encode("utf-8")

        candidates = [GATEWAY_BACKEND_URL.rstrip("/")] if GATEWAY_BACKEND_URL else []
        res_data = None
        for base in candidates:
            try:
                req = urllib.request.Request(
                    f"{base}/api/browser-ai/intercept",
                    data=payload,
                    headers=_backend_headers({"Content-Type": "application/json"}),
                    method="POST"
                )
                try:
                    # Prompt Log writes can outlive a 5s budget when the API is busy.
                    # Ollama authority path needs cold-load headroom (remote llama can exceed 60s).
                    eval_timeout = float(os.getenv("GATEWAY_EVAL_TIMEOUT", "20"))
                except Exception:
                    eval_timeout = 20.0
                ollama_needed = False
                try:
                    from config_caches_rules import is_ollama_inspection_enabled

                    ollama_needed = bool(is_ollama_inspection_enabled(domain))
                except Exception:
                    ollama_needed = False
                try:
                    from config_caches_rules import is_prompt_optimization_enabled

                    # The backend may also shorten the prompt: its Ollama call needs the same headroom.
                    ollama_needed = ollama_needed or bool(is_prompt_optimization_enabled(domain))
                except Exception:
                    pass
                if ollama_needed:
                    eval_timeout = max(eval_timeout, float(os.getenv("GATEWAY_OLLAMA_EVAL_TIMEOUT", "600") or "600"))
                    eval_timeout = max(45.0, min(eval_timeout, 620.0))
                else:
                    eval_timeout = max(2.0, min(eval_timeout, 30.0))
                if evaluation_only and ((extracted_text or "").strip() or upload_images):
                    # A file check waits for the backend however long the file takes: no time limit.
                    eval_timeout = None
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                last_exc = None
                for attempt in range(2):
                    try:
                        with opener.open(req, timeout=eval_timeout) as response:
                            if response.status == 200:
                                res_data = json.loads(response.read().decode("utf-8"))
                                last_exc = None
                                break
                            print(
                                f"[Gateway Proxy] Prompt Log POST status={response.status} url={base}/api/browser-ai/intercept",
                                flush=True,
                            )
                    except Exception as exc:
                        last_exc = exc
                        if attempt == 0:
                            continue
                        print(
                            f"[Gateway Proxy] Prompt Log POST failed ({type(exc).__name__}: {exc}) → {base}/api/browser-ai/intercept",
                            flush=True,
                        )
                if res_data is not None:
                    break
                if last_exc is not None:
                    continue
            except Exception as exc:
                print(
                    f"[Gateway Proxy] Prompt Log POST failed ({type(exc).__name__}: {exc}) → {base}/api/browser-ai/intercept",
                    flush=True,
                )
                continue

        if isinstance(res_data, dict):
            allowed = res_data.get("allowed", True)
            rule_triggered = res_data.get("rule_triggered", "")
            action = res_data.get("action", "Allowed")
            redacted_prompt = res_data.get("forward_prompt") or res_data.get("redacted_prompt", prompt)
            if (action or "") in ("Redacted", "Warned") and redacted_prompt == prompt:
                redacted_prompt = _redacted_forward(prompt, res_data.get("warning_message", ""))
            reply_text = (res_data.get("reply_text") or "").strip()
            eval_error = (res_data.get("eval_error") or "").strip()
            verdict = (res_data.get("security_verdict") or "").strip().lower()
            if not eval_error and verdict == "eval_failed":
                eval_error = (res_data.get("security_message") or "AI Guard Bot evaluation failed").strip()
            if eval_error:
                print(f"[Gateway Proxy] AI Guard Bot eval failed | {eval_error}")
            return allowed, rule_triggered, action, redacted_prompt, reply_text, eval_error
    except Exception as e:
        print(f"[Gateway Proxy] send_to_backend failed: {e}")

    # Fallback: apply admin guard rules locally if backend is down
    l_allowed, l_rule, l_action, l_forward, l_reply = decide_prompt_locally(prompt)
    if l_action != "Allowed":
        return l_allowed, l_rule, l_action, l_forward, l_reply, ""

    # Backend / evaluator miss — regex already ran locally above.
    # When backend is down/unreachable, if prompt did not violate any local DLP rules,
    # allow safe passthrough so browsers never get proxy network errors!
    # The caller already owns this Prompt Log post. Do not queue send_to_backend again.
    backend_miss = "backend unreachable or AI Guard Bot could not evaluate"
    return True, "", "Allowed", prompt, "", backend_miss


_extract_progress = threading.local()


def report_extracted_text(text: str) -> None:
    """Hand text to whoever waits for this file, while the rest is still being read."""
    sink = getattr(_extract_progress, "sink", None)
    if sink is not None and text and text.strip():
        try:
            sink(text)
        except Exception as e:
            print(f"[Gateway Proxy] early rule check failed (full check still runs): {e}")


def with_extract_progress(fn, sink=None):
    """Run fn with a progress sink: the given one, or the caller's when fn goes to a pool."""
    sink = sink or getattr(_extract_progress, "sink", None)

    def _run(*a, **k):
        before = getattr(_extract_progress, "sink", None)
        _extract_progress.sink = sink
        try:
            return fn(*a, **k)
        finally:
            _extract_progress.sink = before

    return _run


def wrap_client_ctx(fn):
    """Carry this request's client (UA / peer / port) into a background thread,
    so Prompt-Log Monitor tagging (Browser vs App) stays per request."""
    snap = (
        getattr(_client_ua_tls, "ua", ""),
        getattr(_client_ua_tls, "peer_ip", ""),
        getattr(_client_ua_tls, "port", 0),
    )
    snap_cid = getattr(_client_ua_tls, "conn_id", "")

    def _run(*a, **k):
        _client_ua_tls.ua, _client_ua_tls.peer_ip, _client_ua_tls.port = snap
        _client_ua_tls.conn_id = snap_cid
        return fn(*a, **k)

    return _run
