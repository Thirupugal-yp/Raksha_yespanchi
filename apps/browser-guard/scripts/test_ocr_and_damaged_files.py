#!/usr/bin/env python3
"""Pictures of any size / format are read in full, and unreadable files are never called clean.

Small text on 4K / Retina screenshots used to come back empty (0 of 90 numbers) and was Allowed.
Run: .venv-guard/bin/python scripts/test_ocr_and_damaged_files.py   (OCR part: macOS / Windows)
"""
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="guard-ocr-")
for _k in ("HOME", "APPDATA", "LOCALAPPDATA"):
    os.environ[_k] = TMP
if not os.environ.get("GATEWAY_GUARD_CODE_DIR"):
    shutil.copytree(BG / "proxy" / "gateway_proxy_parts", Path(TMP) / "src" / "gateway_proxy_parts",
                    ignore=shutil.ignore_patterns("*.enc", "__pycache__"))
    os.environ["GATEWAY_GUARD_CODE_DIR"] = str(Path(TMP) / "src")

copies: dict = {}
busy = {"left": 0, "delay": 0.0}
lock = threading.Lock()


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        status = 200
        if self.path.endswith("/intercept-file"):
            time.sleep(busy["delay"])
            with lock:
                if busy["left"] > 0:
                    busy["left"] -= 1
                    status = 503
                else:
                    m = re.search(rb'name="file"; filename="([^"]+)"\r\n[^\r]*\r\n\r\n', body)
                    if m:
                        copies[m.group(1).decode()] = len(body)
        b = b'{"ok": true, "allowed": true, "action": "Allowed"}'
        self.send_response(status)
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    do_GET = do_POST = _reply


srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ["GATEWAY_BACKEND_URL"] = os.environ["SERVER_DOMAIN"] = URL
os.chdir(TMP)
Path(TMP, "gateway_guard_config.json").write_text(json.dumps({"backend_url": URL, "guard_secret": "test"}))
sys.path.insert(0, str(BG / "agent"))
_spec = importlib.util.spec_from_file_location("browser_ai_proxy", str(BG / "proxy" / "browser_ai_proxy.py"))
ra = importlib.util.module_from_spec(_spec)
sys.modules["browser_ai_proxy"] = ra
_spec.loader.exec_module(ra)
for _m in list(sys.modules.values()):
    if getattr(_m, "GATEWAY_BACKEND_URL", None) not in (None, URL) and str(BG) in str(getattr(_m, "__file__", "") or ""):
        _m.GATEWAY_BACKEND_URL = URL
assert ra.GATEWAY_BACKEND_URL == URL, ra.GATEWAY_BACKEND_URL
from mitmproxy.test import tflow, tutils  # noqa: E402

failed = 0


def check(name, ok, detail=""):
    global failed
    failed += 0 if ok else 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {'' if ok else detail}")



import io
import random

import pymupdf
from PIL import Image, ImageDraw, ImageFont

random.seed(4)
FONTS = ("/System/Library/Fonts/Helvetica.ttc", r"C:\Windows\Fonts\arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
FONT = next(p for p in FONTS if os.path.isfile(p))


def font(n):
    return ImageFont.truetype(FONT, n)


def read(name, data):
    return ra.extract_upload_text_for_rules(data, "", "", name) or ""


def save(im, fmt="PNG", **k):
    b = io.BytesIO()
    im.save(b, fmt, **k)
    return b.getvalue()


def shot(w, h, fs, dark=False):
    im = Image.new("RGB", (w, h), "#1e1e1e" if dark else "white")
    d, nums = ImageDraw.Draw(im), []
    for i in range(min(40, int(h / (fs * 1.7)) - 1)):
        a, m = str(random.randint(100000, 999999)), str(random.randint(6000000000, 9999999999))
        nums += [a, m]
        d.text((30, 10 + int(i * fs * 1.7)), f"row {i} customer pin {a} and mobile {m} for delivery", fill="#ddd" if dark else "#222", font=font(fs))
    return save(im), nums


print("== 1. small text on big screens")
for label, args in (("Retina dark", (3024, 1964, 22, True)), ("4K", (3840, 2160, 20)), ("1080p", (1920, 1080, 13)), ("small", (700, 300, 12))):
    data, nums = shot(*args)
    t0 = time.time()
    text = read("s.png", data).replace(" ", "")
    got = sum(n in text for n in nums)
    check(f"{label}: {got}/{len(nums)} numbers in {time.time() - t0:.1f}s", got >= len(nums) * 0.97)

print("== 2. tiles never turn a cut mobile number into a PIN")
im = Image.new("RGB", (3840, 1400), "white")
d = ImageDraw.Draw(im)
for i in range(30):
    d.text((i * 2, 10 + i * 44), "  ".join("call " + str(random.randint(6000000000, 9999999999)) for _ in range(15)), fill="black", font=font(22))
hits = re.findall(r"(?:^|\D)[1-9]\d{5}(?:\D|$)", read("m.png", save(im)))
check("450 mobile numbers, at most 1 six-digit fragment", len(hits) <= 1, hits)

print("== 3. every page / frame / layer")


def card(text, mode="RGB", bg="white"):
    im = Image.new(mode, (900, 160), bg)
    ImageDraw.Draw(im).text((20, 40), text, fill="black", font=font(40))
    return im


a, c = card("nothing here"), card("pin 613002")
check("third TIFF page", "613002" in read("t.tiff", save(a, "TIFF", save_all=True, append_images=[a, c])))
check("second GIF frame", "613002" in read("t.gif", save(a, "GIF", save_all=True, append_images=[c], duration=400)))
check("black text on transparent", "613002" in read("t.png", save(card("pin 613002", "RGBA", (0, 0, 0, 0)))))
tall = Image.new("RGB", (900, 14000), "white")
ImageDraw.Draw(tall).text((20, 13800), "pin 613002", fill="black", font=font(34))
check("bottom of a long screenshot", "613002" in read("l.png", save(tall)))
for fmt, ext in (("PPM", "ppm"), ("TGA", "tga"), ("JPEG2000", "jp2"), ("PCX", "pcx"), ("AVIF", "avif"), ("WEBP", "webp")):
    check(f".{ext}", "613002" in read(f"t.{ext}", save(c, fmt)))

print("== 4. unreadable is not clean")
closed = ra._is_fail_closed_scan_marker
doc = pymupdf.open()
for _ in range(3):
    doc.new_page().insert_text((50, 80), "team notes " * 8)
pdf = doc.tobytes()
check("damaged PDF", closed(read("d.pdf", pdf[:-900])))
check("damaged picture", closed(read("d.png", b"\x89PNG\r\n\x1a\n" + os.urandom(3000))))
check("blank picture is fine", not closed(read("b.png", save(Image.new("RGB", (800, 600), "white")))))
doc = pymupdf.open()
doc.new_page()
check("blank PDF is fine", not closed(read("b.pdf", doc.tobytes())))

print("FAILED" if failed else "ALL PASS", failed, flush=True)
os._exit(1 if failed else 0)
