#!/usr/bin/env python3
"""A Block match stops the Send at once; the file is still read to its end and logged in full.

Run: python3 scripts/test_block_before_full_read.py   (needs an OCR engine)
"""
import io
import json
import os
import sys
import threading
import time
import zipfile
from pathlib import Path

os.environ["GATEWAY_GUARD_NO_POPUP"] = "1"  # a test must never show a warning on the desktop
_base = Path(__file__).resolve().parent / "test_many_files_none_missed.py"
_src = _base.read_text()
env = {"__name__": "block_early", "__file__": str(_base)}
exec(compile(_src[:_src.index("N = 1000\n")], str(_base), "exec"), env)  # stub server + isolated Guard
ra, send, check, Stub = env["ra"], env["send"], env["check"], env["Stub"]
live = ra.cache_upload_file.__globals__

import pymupdf  # noqa: E402

rows: list = []  # bodies of /intercept-file
rest: list = []  # bodies of /intercept-file-text


def reply(self):
    body = self.rfile.read(int(self.headers.get("content-length") or 0))
    out = {"ok": True, "allowed": True, "action": "Allowed"}
    if self.path.endswith("/intercept-file"):
        rows.append(body.decode("utf-8", "ignore"))
        out["log"] = {"id": f"log-{len(rows)}"}
    elif self.path.endswith("/intercept-file-text"):
        rest.append(json.loads(body))
    b = json.dumps(out).encode()
    self.send_response(200)
    self.send_header("content-length", str(len(b)))
    self.end_headers()
    self.wfile.write(b)


Stub.do_POST = reply


def scanned_pdf(lines: list) -> bytes:
    """Every page is a picture of its text, so it can only be read by OCR."""
    out = pymupdf.open()
    for line in lines:
        src = pymupdf.open()
        src.new_page(width=600, height=300).insert_text((40, 150), line, fontsize=26)
        pix = src[0].get_pixmap(matrix=pymupdf.Matrix(2, 2))
        out.new_page(width=600, height=300).insert_image(pymupdf.Rect(0, 0, 600, 300), pixmap=pix)
    return out.tobytes()


WORDS = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet", "kilo", "lima"]
PIN = "delivery area 600042 order"
real_ocr = live["_ocr_image_bytes"]


def slow_ocr(raw):
    time.sleep(0.8)  # 12 pages on 4 workers: 2.4 s at least
    return real_ocr(raw)


live["_ocr_image_bytes"] = slow_ocr
MIME = "application/pdf"


def wait_for(cond, limit=40.0):
    end = time.time() + limit
    while not cond() and time.time() < end:
        time.sleep(0.05)
    return cond()


def run(name, raw, mime, n):
    rows.clear()
    rest.clear()
    t = time.time()
    blocked, _ = send([(name, raw, mime)], n)
    took = time.time() - t
    wait_for(lambda: any(f'filename="{name}"' in r for r in rows))
    rows[:] = [r for r in rows if f'filename="{name}"' in r]  # a late row of the previous file is not ours
    return blocked, took


if "bravo" not in real_ocr(pymupdf.open(stream=scanned_pdf(["bravo page text"]))[0].get_pixmap(dpi=150).tobytes("png")).lower():
    print("SKIP: no OCR engine here")
    sys.exit(0)

print("== PIN on page 2 of a 12-page scanned PDF")
pages = [f"{w} page of the report" for w in WORDS]
pages[1] = PIN
blocked, took = run("early.pdf", scanned_pdf(pages), MIME, 1)
check("Send is blocked", blocked)
check("without waiting for all pages", took < 2.2, round(took, 2))
check("log row is written with the part read so far",
      wait_for(lambda: rows) and "600042" in rows[0] and '"file_text_partial": true' in rows[0] and "lima" not in rows[0])
check("the same row then gets the text of every page",
      wait_for(lambda: rest) and rest[0]["log_id"] == "log-1" and all(w in rest[0]["extracted_text"].lower() for w in WORDS if w != "bravo"),
      rest[:1])
check("one row only", len(rows) == 1, len(rows))

print("== PIN on the last page")
pages = [f"{w} page of the memo" for w in WORDS]
pages[-1] = PIN
blocked, _ = run("late.pdf", scanned_pdf(pages), MIME, 2)
check("Send is blocked", blocked)

print("== clean file is read to the end before it may pass")
blocked, took = run("clean.pdf", scanned_pdf([f"{w} page of the plan" for w in WORDS]), MIME, 3)
check("Send passes", not blocked)
check("only after every page was read", took >= 2.4, round(took, 2))
check("its row has the whole text at once",
      wait_for(lambda: rows) and all(w in rows[0].lower() for w in WORDS) and "file_text_partial" not in rows[0])

print("== PIN inside one file of a zip")
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("long.pdf", scanned_pdf([f"{w} page of the annex" for w in WORDS]))
    z.writestr("note.txt", PIN)
blocked, took = run("pack.zip", buf.getvalue(), "application/zip", 4)
check("Send is blocked without waiting for the PDF", blocked and took < 2.2, (blocked, round(took, 2)))
check("log gets the text of both files", wait_for(lambda: rest) and "lima" in rest[0]["extracted_text"].lower() and "600042" in rest[0]["extracted_text"])

print("== a Redact rule and a name that looks like a match never stop early")
ra.get_guard_rules = live["get_guard_rules"] = lambda *a, **k: [{**env["RULE"][0], "action": "REDACT"}]
hits: list = []
state = live["_ExtractRun"]()
state.listen(lambda *a: hits.append(a))
state.feed(PIN)
check("Redact waits for the whole file", not hits)
ra.get_guard_rules = live["get_guard_rules"] = lambda *a, **k: env["RULE"]
live["extract_upload_text_shared"](b"order 600042 " * 9, "text/plain", "order 600042.txt", on_block=lambda *a: hits.append(a))
check("a match that may be the file name waits for the full check", not hits)

print("== one file under two names is read once")
reads: list = []
real_extract = live["extract_upload_text_for_rules"]
live["extract_upload_text_for_rules"] = lambda raw, ct="", text="", name="": reads.append(name) or (
    f"[IMAGE:{name}] no readable text" if raw == b"quotes its name" else real_extract(raw, ct, text, name))
shared = live["extract_upload_text_shared"]
check("same text for both names", shared(b"plain words here\n" * 5, "text/plain", "attachment.txt") == shared(b"plain words here\n" * 5, "text/plain", "real.txt"))
check("read once", reads == ["attachment.txt"], reads)
check("text that quotes the name is not reused", "b.txt" in (shared(b"quotes its name", "", "a.txt") and shared(b"quotes its name", "", "b.txt")))

print(f"\nfailed={env['failed']}", flush=True)
os._exit(1 if env["failed"] else 0)
