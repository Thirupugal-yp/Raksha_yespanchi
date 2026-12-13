#!/usr/bin/env python3
"""Live Chromium smoke test for every Browser Setting (Governance Control) of the extension.

Loads the REAL `extension/` (copied to a temp dir with endpoint.js pointed at a mock Guard EXE),
opens target-website look-alike pages (hosts are mapped to a local server) and, for every
control x target x state, checks BOTH behaviour and "zero errors":

  controls : upload, download, clipboard (copy/paste), drag & drop, screenshot, file-extension
  states   : OFF, ON (target list = all targets), ON but site not in target list
  errors   : no uncaught page exception, no console.error, no extension service-worker error

Needs:  pip install playwright && playwright install chromium
Run  :  python scripts/live_check_browser_settings.py [--headed] [--hosts a.com,b.com] [--keep]
Exit 0 = all checks passed, 1 = at least one failure, 77 = Playwright/Chromium not available.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1] if (ROOT.parents[1] / ".env").is_file() else ROOT
EXT_SRC = ROOT / "extension"


def _load_dotenv() -> None:
    env_path = REPO / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip("'\"")
        if k and k not in os.environ:
            os.environ[k] = v


def _server_host_for_endpoint() -> str:
    """GATEWAY_SERVER_HOST must come from .env — no hardcoded :6000."""
    from urllib.parse import urlparse

    url = (
        os.environ.get("SERVER_DOMAIN")
        or os.environ.get("GATEWAY_BACKEND_URL")
        or ""
    ).strip()
    if not url:
        raise SystemExit(
            "ERROR: set SERVER_DOMAIN or GATEWAY_BACKEND_URL in repo .env "
            "(no hardcoded backend host fallback)"
        )
    u = urlparse(url if "://" in url else f"http://{url}")
    host = u.hostname or ""
    if not host:
        raise SystemExit(f"ERROR: cannot parse backend host from {url!r}")
    if u.port:
        return f"{host}:{u.port}"
    if u.scheme == "https":
        return f"{host}:443"
    if u.scheme == "http":
        return f"{host}:80"
    return host

TARGETS = [
    "chatgpt.com",
    "claude.ai",
    "gemini.google.com",
    "copilot.microsoft.com",
    "chat.newadmin-added-ai.io",  # an admin-added domain: nothing may be hard-coded
]
OUTSIDE_HOST = "example.org"  # not a monitored target

# Strict page policies like the real sites ship (connect-src 'self' hides loopback; Trusted Types on Google).
CSP_BY_HOST = {
    "chatgpt.com": "default-src 'self' 'unsafe-inline' 'unsafe-eval' blob: data:; connect-src 'self'",
    "claude.ai": "script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; connect-src 'self'; frame-src 'none'",
    "gemini.google.com": "require-trusted-types-for 'script'; trusted-types goog#html default; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:",
}

# Console noise that is NOT an extension/page-hook bug (the stub pages and mock EXE cause it).
_IGNORED_ERROR_RE = re.compile(
    r"favicon|net::ERR_(?:ABORTED|BLOCKED_BY_CLIENT|FAILED)|Failed to load resource: the server responded with a status of (?:404|204)",
    re.I,
)

PAGE_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>AI chat stub</title></head>
<body>
<h1>AI chat</h1>
<textarea id="src" rows="2">secret-clipboard-text</textarea>
<textarea id="dst" rows="2"></textarea>
<div id="ce" contenteditable="true" style="min-height:30px;border:1px solid #888"></div>
<input id="file" type="file" multiple>
<div id="drop" style="width:240px;height:80px;border:2px dashed #888">drop here</div>
<a id="dl" href="/report.pdf" download="report.pdf">Download report</a>
<a id="dlplain" href="/report.pdf">plain link</a>
<button id="dlbtn" aria-label="Download file">Download</button>
<script>
  window.__drops = 0; window.__changes = 0;
  // blob: download (what chat UIs do for exports) — needs no network, so no site-specific navigation can interfere.
  document.getElementById('dl').href = URL.createObjectURL(new Blob(['%PDF-1.4 test'], { type: 'application/pdf' }));
  document.getElementById('drop').addEventListener('drop', function (e) { e.preventDefault(); window.__drops += (e.dataTransfer && e.dataTransfer.files ? e.dataTransfer.files.length : 0); });
  document.getElementById('drop').addEventListener('dragover', function (e) { e.preventDefault(); });
  document.getElementById('file').addEventListener('change', function () { window.__changes += 1; });
</script>
</body></html>"""

PDF_BYTES = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class Mock:
    """Mock Guard EXE: /extension/* endpoints the extension talks to."""

    def __init__(self, targets: list[str]):
        self.targets = targets
        self.gov: dict = {}
        self.version = 1
        self.cv = threading.Condition()
        self.requests: list[tuple[str, str]] = []

    def set_gov(self, **gov) -> None:
        with self.cv:
            self.gov = dict(gov)
            self.version += 1
            self.cv.notify_all()

    def rules_payload(self) -> dict:
        p = {
            "rules": [],
            "server_host": "",
            "status": "active",
            "tampered": False,
            "policy_version": self.version,
            "uninstalling": False,
            "agent_off": False,
            "enabled": True,
        }
        p.update(self.gov)
        return p


def make_handler(mock: Mock):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):  # silence
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json", extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            origin = self.headers.get("Origin")
            self.send_header("Access-Control-Allow-Origin", origin or "*")
            self.send_header("Access-Control-Allow-Headers", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj).encode())

        def do_OPTIONS(self):
            self._send(204, b"")

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(n)
            path = self.path.split("?", 1)[0]
            mock.requests.append(("POST", path))
            if path == "/extension/check":
                self._json({"blocked": False, "allowed": True, "action": "Allowed", "rule": "", "redacted_prompt": ""})
            else:
                self._json({"ok": True})

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            mock.requests.append(("GET", path))
            if path in ("/extension/ping", "/extension/status"):
                self._json({"status": "ok", "agent_online": True, "connected": True,
                            "extension_status": "connected", "agent_version": "1.5"})
            elif path == "/extension/sites":
                self._json({"hosts": mock.targets, "blocked_hosts": [], "apps_monitor_hosts": [],
                            "server_host": "", "policy_version": mock.version,
                            "uninstalling": False, "agent_off": False})
            elif path == "/extension/rules":
                self._json(mock.rules_payload())
            elif path == "/extension/wait":
                q = dict(p.split("=", 1) for p in (self.path.split("?", 1) + [""])[1].split("&") if "=" in p)
                try:
                    since = int(q.get("v", "-1"))
                except ValueError:
                    since = -1
                with mock.cv:
                    if mock.version == since:
                        mock.cv.wait(timeout=8)
                    ver = mock.version
                self._json({"policy_version": ver, "uninstalling": False, "agent_off": False})
            elif path in ("/extension/sync_storage", "/extension/storage"):
                self._json({})
            else:
                self._json({})

    return H


def make_site_handler():
    class S(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/report.pdf":
                body = PDF_BYTES
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Disposition", 'attachment; filename="report.pdf"')
            else:
                body = PAGE_HTML.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return S


def serve(handler, port: int = 0) -> tuple[ThreadingHTTPServer, int]:
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


class Results:
    def __init__(self):
        self.passed = 0
        self.failed = 0
        self.failures: list[str] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        if ok:
            self.passed += 1
            print(f"  [PASS] {name}")
        else:
            self.failed += 1
            self.failures.append(f"{name} | {detail}")
            print(f"  [FAIL] {name} | {detail}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--hosts", default="")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        print("SKIP: playwright not installed (pip install playwright && playwright install chromium)")
        return 77

    _load_dotenv()
    server_host = _server_host_for_endpoint()

    targets = [h for h in args.hosts.split(",") if h] or TARGETS
    mock = Mock(list(targets))
    guard_srv, guard_port = serve(make_handler(mock))

    tmp = Path(tempfile.mkdtemp(prefix="raksha-live-"))
    ext_dir = tmp / "extension"
    shutil.copytree(EXT_SRC, ext_dir)
    (ext_dir / "endpoint.js").write_text(
        f'var GATEWAY_GUARD_BASE = "http://127.0.0.1:{guard_port}";\n'
        f'var GATEWAY_SERVER_HOST = "{server_host}";\n',
        encoding="utf-8",
    )
    # Mock port + 1/+2 are probed too; nothing else may answer there.
    R = Results()
    errors: list[str] = []
    marks = {"i": 0}

    def err_since(i: int) -> list[str]:
        return errors[i:]

    with sync_playwright() as pw:
        try:
            ctx = pw.chromium.launch_persistent_context(
                str(tmp / "profile"),
                channel="chromium",
                headless=not args.headed,
                accept_downloads=True,
                viewport={"width": 1000, "height": 700},
                args=[
                    f"--disable-extensions-except={ext_dir}",
                    f"--load-extension={ext_dir}",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
            )
        except Exception as e:  # noqa: BLE001
            print(f"SKIP: cannot launch Chromium with extension: {e}")
            return 77

        def hook_page(p):
            p.on("pageerror", lambda e: errors.append(f"pageerror[{p.url}]: {e}"))

            def on_console(m):
                if m.type == "error" and not _IGNORED_ERROR_RE.search(m.text or ""):
                    errors.append(f"console.error[{p.url}]: {m.text}")

            p.on("console", on_console)

        def hook_worker(w):
            try:
                w.on("console", lambda m: errors.append(f"sw.console.error: {m.text}") if m.type == "error" and not _IGNORED_ERROR_RE.search(m.text or "") else None)
            except Exception:
                pass

        def fulfill(route):
            url = route.request.url
            if url.startswith(("chrome-extension://", "data:", "blob:")) or "://127.0.0.1" in url or "://localhost" in url:
                return route.continue_()
            if url.split("?", 1)[0].endswith("/report.pdf"):
                return route.fulfill(status=200, body=PDF_BYTES, headers={
                    "Content-Type": "application/pdf",
                    "Content-Disposition": 'attachment; filename="report.pdf"'})
            if os.environ.get("LIVE_DEBUG") and not url.rstrip("/").endswith(("chatgpt.com", "claude.ai")):
                print("  [route]", route.request.resource_type, url)
            if route.request.method == "POST":
                return route.fulfill(status=200, body='{"ok":true}', content_type="application/json")
            host = url.split("://", 1)[-1].split("/", 1)[0]
            return route.fulfill(status=200, body=PAGE_HTML, headers={
                "Content-Type": "text/html; charset=utf-8",
                # Real sites ship strict CSPs; the extension must stay silent under them.
                "Content-Security-Policy": CSP_BY_HOST.get(host, ""),
            } if CSP_BY_HOST.get(host) else {"Content-Type": "text/html; charset=utf-8"})

        ctx.route("**/*", fulfill)
        ctx.on("page", hook_page)
        ctx.on("serviceworker", hook_worker)
        for w in ctx.service_workers:
            hook_worker(w)
        for p in ctx.pages:
            hook_page(p)

        page = ctx.new_page()
        sample = "secret-clipboard-text"
        tmpfile = tmp / "doc.txt"
        tmpfile.write_text("hello upload")
        pdffile = tmp / "secret.pdf"
        pdffile.write_bytes(PDF_BYTES)
        exefile = tmp / "tool.exe"
        exefile.write_bytes(b"MZ\x90\x00not-really")

        def load(host: str):
            page.goto(f"https://{host}/", wait_until="domcontentloaded")
            page.wait_for_timeout(300)

        def settle():
            """Wait until the extension's chrome.storage holds exactly the policy the mock serves."""
            deadline = time.time() + 10
            on = mock.gov.get("enabled", True) is not False
            while time.time() < deadline:
                try:
                    sw = ctx.service_workers[0]
                    st = sw.evaluate("() => chrome.storage.local.get(null)")
                except Exception:
                    st = {}
                ok = bool(st)
                for k, v in (st or {}).items():
                    if k.startswith(("block_", "enforce_")) and isinstance(v, bool):
                        ok = ok and v == (on and bool(mock.gov.get(k)))
                    elif k.endswith("_target_websites") and isinstance(v, str):
                        ok = ok and v == str(mock.gov.get(k, ""))
                if ok:
                    break
                time.sleep(0.25)
            time.sleep(0.4)  # storage -> content script -> page hook

        def bubble() -> bool:
            return bool(page.evaluate("!!document.getElementById('yp-raksha-alert-card') || !!document.querySelector('[id^=yp-raksha]')"))

        # ---- individual probes (each returns True when the action was BLOCKED) ----
        def probe_clipboard() -> bool:
            # Type with the real keyboard: Guard purges composer text the user did not type
            # (restored drafts) on every Target page, so pre-filled text would be wiped.
            page.focus("#src")
            page.keyboard.press("ControlOrMeta+A")
            page.keyboard.press("Delete")
            page.keyboard.type(sample)
            page.focus("#dst")
            page.keyboard.press("ControlOrMeta+A")
            page.keyboard.press("Delete")
            page.focus("#src")
            page.keyboard.press("ControlOrMeta+A")
            page.keyboard.press("ControlOrMeta+C")
            page.focus("#dst")
            page.keyboard.press("ControlOrMeta+V")
            page.wait_for_timeout(300)
            return page.evaluate("document.getElementById('dst').value") != sample

        def probe_screenshot() -> bool:
            page.keyboard.press("PrintScreen")
            page.wait_for_timeout(300)
            return bool(page.evaluate("!!document.getElementById('yp-screenshot-shield') && getComputedStyle(document.getElementById('yp-screenshot-shield')).opacity==='1'"))

        def probe_download() -> bool:
            try:
                with page.expect_download(timeout=1500):
                    page.click("#dl", no_wait_after=True)
                return False
            except Exception:
                return True

        def probe_upload(path) -> bool:
            """Attach + send a file the way a chat UI does (multipart POST). True = Guard stopped it."""
            data = Path(path).read_bytes()
            res = page.evaluate(
                """async ([name, b64]) => {
                    const bin = atob(b64); const u8 = new Uint8Array(bin.length);
                    for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
                    const fd = new FormData();
                    fd.append('file', new File([u8], name));
                    try {
                        const r = await fetch('/api/files/upload', { method: 'POST', body: fd });
                        return { status: r.status };
                    } catch (e) { return { threw: String(e && e.message || e) }; }
                }""",
                [Path(path).name, __import__("base64").b64encode(data).decode()],
            )
            page.wait_for_timeout(150)
            return bool(res.get("threw")) or res.get("status") in (204, 403)

        def probe_drop(path) -> bool:
            page.evaluate("window.__drops=0")
            data = Path(path).read_bytes()
            page.evaluate(
                """async ([name, b64]) => {
                    const bin = atob(b64); const u8 = new Uint8Array(bin.length);
                    for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
                    const dt = new DataTransfer(); dt.items.add(new File([u8], name));
                    const el = document.getElementById('drop');
                    for (const t of ['dragenter', 'dragover', 'drop']) {
                        el.dispatchEvent(new DragEvent(t, { dataTransfer: dt, bubbles: true, cancelable: true }));
                    }
                }""",
                [Path(path).name, __import__("base64").b64encode(data).decode()],
            )
            page.wait_for_timeout(300)
            return page.evaluate("window.__drops") == 0

        base = dict(
            enabled=True,
            governance_block_message="Blocked by corporate policy (test).",
            screenshot_block_message="Capture is blocked (test).",
        )
        all_hosts = ",".join(targets)

        controls = {
            "clipboard": ("block_clipboard", "clipboard_target_websites", lambda: probe_clipboard()),
            "screenshot": ("block_screenshot", "screenshot_target_websites", lambda: probe_screenshot()),
            "download": ("block_download", "download_target_websites", lambda: probe_download()),
            "upload": ("block_upload", "upload_target_websites", lambda: probe_upload(tmpfile)),
            "drag_drop": ("block_drag_drop", "drag_drop_target_websites", lambda: probe_drop(tmpfile)),
        }

        for host in targets:
            print(f"\n=== {host} ===")
            for cname, (flag, tkey, probe) in controls.items():
                # OFF
                mock.set_gov(**base)
                settle(); load(host)
                e0 = len(errors)
                r = probe()
                R.check(f"{host} {cname} OFF -> allowed", r is False, "was blocked while OFF")
                R.check(f"{host} {cname} OFF -> zero errors", not err_since(e0), "; ".join(err_since(e0))[:300])
                # ON, all targets
                mock.set_gov(**base, **{flag: True, tkey: all_hosts})
                settle(); load(host)
                e0 = len(errors)
                r = probe()
                R.check(f"{host} {cname} ON -> blocked", r is True, "was NOT blocked while ON")
                if cname == "screenshot" and r:
                    txt = page.evaluate("(document.getElementById('yp-screenshot-shield')||{}).innerText||''")
                    R.check(f"{host} screenshot shield shows the admin message", "Capture is blocked (test)." in txt, repr(txt[:120]))
                R.check(f"{host} {cname} ON -> zero errors", not err_since(e0), "; ".join(err_since(e0))[:300])
                # ON but list names another site
                mock.set_gov(**base, **{flag: True, tkey: "some-other-site.example"})
                settle(); load(host)
                e0 = len(errors)
                r = probe()
                R.check(f"{host} {cname} ON, other site listed -> allowed", r is False, "blocked outside target list")
                R.check(f"{host} {cname} ON, other site listed -> zero errors", not err_since(e0), "; ".join(err_since(e0))[:300])

            # file-extension control (block_listed)
            mock.set_gov(**base, block_file_extension=True, file_extension_mode="block_listed",
                         restricted_file_extensions=".pdf,.exe", file_extension_target_websites=all_hosts)
            settle(); load(host)
            e0 = len(errors)
            R.check(f"{host} extension block_listed: .pdf blocked", probe_upload(pdffile) is True)
            R.check(f"{host} extension block_listed: .exe blocked", probe_upload(exefile) is True)
            R.check(f"{host} extension block_listed: .txt allowed", probe_upload(tmpfile) is False)
            R.check(f"{host} extension control -> zero errors", not err_since(e0), "; ".join(err_since(e0))[:300])
            mock.set_gov(**base, block_file_extension=True, file_extension_mode="allow_listed",
                         allowed_file_extensions=".txt", file_extension_target_websites=all_hosts)
            settle(); load(host)
            e0 = len(errors)
            R.check(f"{host} extension allow_listed: .txt allowed", probe_upload(tmpfile) is False)
            R.check(f"{host} extension allow_listed: .pdf blocked", probe_upload(pdffile) is True)
            R.check(f"{host} extension allow_listed -> zero errors", not err_since(e0), "; ".join(err_since(e0))[:300])

        # master switch off + non-target site: nothing ever blocked, nothing errors
        print(f"\n=== {OUTSIDE_HOST} (not a target) ===")
        mock.set_gov(**base, **{f: True for f, _, _ in controls.values()},
                     **{t: all_hosts for _, t, _ in controls.values()})
        settle(); load(OUTSIDE_HOST)
        e0 = len(errors)
        for cname, (_f, _t, probe) in controls.items():
            R.check(f"{OUTSIDE_HOST} {cname} never blocked off-target", probe() is False)
        R.check(f"{OUTSIDE_HOST} zero errors", not err_since(e0), "; ".join(err_since(e0))[:300])

        mock.set_gov(**{**base, "enabled": False}, **{f: True for f, _, _ in controls.values()},
                     **{t: all_hosts for _, t, _ in controls.values()})
        settle(); load(targets[0])
        e0 = len(errors)
        for cname, (_f, _t, probe) in controls.items():
            R.check(f"{targets[0]} {cname} master switch OFF -> allowed", probe() is False)
        R.check("master switch OFF -> zero errors", not err_since(e0), "; ".join(err_since(e0))[:300])

        # Guard EXE not running: the page must stay usable and the extension must stay silent.
        print("\n=== Guard EXE down ===")
        guard_srv.shutdown()
        guard_srv.server_close()
        time.sleep(1.0)
        load(targets[0])
        e0 = len(errors)
        page.focus("#src")
        page.keyboard.type("hello while guard is down")
        page.wait_for_timeout(2500)
        R.check("guard down: typing still works", page.evaluate("document.getElementById('src').value").startswith("hello"))
        R.check("guard down -> zero page errors", not err_since(e0), "; ".join(err_since(e0))[:300])

        R.check("no stray errors anywhere in the run", not errors, "; ".join(errors)[:600])
        ctx.close()

    if not args.keep:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n TOTAL: {R.passed + R.failed} | PASSED: {R.passed} | FAILED: {R.failed}")
    for line in R.failures[:60]:
        print("  -", line[:260])
    return 0 if R.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
