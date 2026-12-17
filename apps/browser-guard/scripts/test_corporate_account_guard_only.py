#!/usr/bin/env python3
"""Corporate account control with the Guard alone: only logins of the added domain may Send.

Runs the real proxy hooks on simulated site traffic; the server is a local stub.
"""
import base64
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="guard-corp-")
os.environ["HOME"] = os.environ["LOCALAPPDATA"] = TMP
os.environ["GATEWAY_GUARD_CODE_DIR"] = os.environ.get("GATEWAY_GUARD_CODE_DIR") or str(BG / "proxy")
rows = []


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        if self.path.endswith("/intercept"):
            rows.append(json.loads(body))
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")

    do_GET = do_POST


srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ["GATEWAY_BACKEND_URL"] = os.environ["SERVER_DOMAIN"] = URL
sys.path[:0] = [str(BG / "agent"), str(BG / "proxy")]
import guard_platform  # noqa: E402

guard_platform.data_dir = lambda *a, **k: TMP
import browser_ai_proxy as ra  # noqa: E402
from mitmproxy.test import tflow, tutils  # noqa: E402
from mitmproxy.websocket import WebSocketMessage  # noqa: E402

ra.GATEWAY_BACKEND_URL = URL
SITES = ("claude.ai", "chatgpt.com", "gemini.google.com", "newai.example")
NAMES = {"claude.ai": "Claude", "chatgpt.com": "ChatGPT", "gemini.google.com": "Gemini", "newai.example": "New AI"}
ra.detect_target = lambda h, *a, **k: (h in SITES, h if h in SITES else "", NAMES.get(h, ""))
CHROME = "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
icept = ra.BrowserAIInterceptor()
failed = n = 0


def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {'' if ok else detail}")


def controls(on=True, domains="yespanchi.com", sites="ALL"):
    ra._cached_controls = ra._controls_dict_from_payload({
        "enabled": True, "enforce_corporate_domains": on, "corporate_email_domains": domains, "corporate_target_websites": sites})
    ra._controls_from_backend, ra._controls_fetched_at = True, 9e18


def call(host, path, reply=None, body=None, ctype="application/json", reply_type="application/json", **headers):
    f = tflow.tflow(req=tutils.treq(method=b"POST" if body is not None else b"GET", scheme=b"https", host=host, port=443,
                                    authority=host.encode(), path=path.encode(), content=body or b""))
    f.request.headers.update({"host": host, "user-agent": CHROME, "content-type": ctype})
    f.request.headers.update({k.replace("_", "-"): v for k, v in headers.items()})
    icept.request(f)
    if f.response is None and reply is not None:
        data = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
        f.response = tutils.tresp(status_code=200, content=data)
        f.response.headers["content-type"] = reply_type
        icept.responseheaders(f)
        if callable(f.response.stream):  # as mitmproxy does: the copy is made while streaming
            f.response.stream(data); f.response.stream(b""); f.response.content = None
        icept.response(f)
    return f


def send(host, **headers):
    """True = the Send left for the site."""
    global n
    n += 1
    text = f"please write a short poem about river number {n}"
    if host == "chatgpt.com":
        path, b = "/backend-api/f/conversation", {"action": "next", "messages": [{"author": {"role": "user"}, "content": {"content_type": "text", "parts": [text]}}]}
    else:
        path, b = "/api/organizations/1/chat_conversations/2/completion", {"prompt": text, "attachments": [], "files": []}
    return call(host, path, body=json.dumps(b).encode(), **headers).response is None


def jwt(email):
    enc = lambda o: base64.urlsafe_b64encode(json.dumps(o).encode()).decode().rstrip("=")  # noqa: E731
    return f"Bearer {enc({'alg': 'RS256'})}.{enc({'https://api.openai.com/profile': {'email': email}})}.c2ln"


def cookie(who):
    return f"sessionKey=sk-ant-sid01-{who}-0123456789abcdef; _ga=GA1.1.222222222222222222"


controls()
check("ChatGPT: gmail login blocked", not send("chatgpt.com", authorization=jwt("a@gmail.com")))
check("ChatGPT: company login and its subdomain allowed",
      send("chatgpt.com", authorization=jwt("r@yespanchi.com")) and send("chatgpt.com", authorization=jwt("r@hr.yespanchi.com")))
check("look-alike domain blocked", not send("chatgpt.com", authorization=jwt("r@notyespanchi.com")))

for who, em in (("gm", "a@gmail.com"), ("co", "info@yespanchi.com")):
    call("claude.ai", "/api/bootstrap/1/app_start", {"account": {"email_address": em, "memberships": [{"email": "x@other.com"}]}}, cookie=cookie(who))
check("Claude: gmail blocked, company allowed (two Chrome profiles at once)",
      not send("claude.ai", cookie=cookie("gm")) and send("claude.ai", cookie=cookie("co")))
call("claude.ai", "/api/organizations/1/members", {"user": {"email": "friend@gmail.com"}}, cookie=cookie("co"))
call("claude.ai", "/api/projects/7", {"creator": {"email": "friend@gmail.com"}}, cookie=cookie("co"))
check("another person's email in a reply does not change the login", send("claude.ai", cookie=cookie("co")))
check("unknown login is not blocked", send("claude.ai", cookie=cookie("nobody")))

call("newai.example", "/api/v0/users/current", {"code": 0, "data": {"biz_data": {"email": "ab***@gmail.com"}}}, authorization="Bearer opaque-token-0123456789abcdef")
check("a site Guard has never heard of", not send("newai.example", authorization="Bearer opaque-token-0123456789abcdef"))

g = "SID=google-cookie-0123456789abcdef"
for slot, em in (("0", "r@yespanchi.com"), ("1", "a@gmail.com")):
    call("gemini.google.com", f"/u/{slot}/app", f'<html><script>W={{"oPEP7c":"{em}"}}</script>help: support@google.com</html>'.encode(),
         reply_type="text/html; charset=utf-8", sec_fetch_dest="document", cookie=g)
probe = lambda p: ra.corporate_account_block(call("gemini.google.com", p, cookie=g))[0]  # noqa: E731
check("Gemini: two accounts behind one cookie are told apart", not probe("/u/0/x") and probe("/u/1/x") == "a@gmail.com")

up = b'--b\r\nContent-Disposition: form-data; name="file"; filename="plan.txt"\r\nContent-Type: text/plain\r\n\r\nsecret plan text\r\n--b--\r\n'
f = call("claude.ai", "/api/organizations/1/upload", body=up, ctype="multipart/form-data; boundary=b", cookie=cookie("gm"))
check("file upload from a gmail login is refused", f.response is not None)

w = tflow.twebsocketflow()
w.request.host = "newai.example"; w.request.path = "/chat/ws"
w.request.headers.update({"host": "newai.example", "user-agent": CHROME, "authorization": "Bearer opaque-token-0123456789abcdef"})
secret = b'{"event":"send","content":[{"type":"text","text":"tell me about the moon landing"}]}'
w.websocket.messages = [WebSocketMessage(1, True, secret)]
icept.websocket_message(w)
m = w.websocket.messages[0]
check("WebSocket chat from a gmail login is refused", m.dropped or b"moon landing" not in m.content, m.content)

time.sleep(0.7)
got = [r["prompt"] for r in rows if r["prompt"].startswith("--corporate account [UNAUTHORIZED DOMAIN] User: ")]
check("every refused Send / upload has its own Blocked row", len(got) == 6, got)

check("rows show the site's name, not its address", {r["platform"] for r in rows if r["prompt"].startswith("--corp")} == {"ChatGPT", "Claude", "New AI"},
      {r["platform"] for r in rows})


def page(host, path="/", **h):
    return call(host, path, reply=b"<html><head></head><body>hi</body></html>", reply_type="text/html", sec_fetch_dest="document", **h)


f = page("claude.ai", cookie=cookie("gm"))
check("page opened with a gmail login: signed out, login cookie removed", f.response.status_code == 403 and '"cookies", "storage"' in f.response.headers["clear-site-data"]
      and "a@gmail.com" in f.response.text and any(c.startswith("sessionKey=;") for c in f.response.headers.get_all("set-cookie")))
f = page("claude.ai", cookie=cookie("co"))
check("company login: page opens, only the helper is added", f.response.status_code == 200 and "__ypRakshaAccount" in f.response.text)
asks = lambda who: json.loads(call("claude.ai", "/__yp_guard/account", cookie=cookie(who)).response.content)["signout"]  # noqa: E731
check("helper is told to leave only for the gmail login", asks("gm") and not asks("co") and not asks("nobody"))
f = call("newai.example", "/api/list", {"a": 1}, authorization="Bearer opaque-token-0123456789abcdef")
check("login kept outside cookies: the reply is marked for the helper", f.response.headers.get("x-gateway-account") == "personal")
k = len(rows)
f = page("newai.example", "/__yp_guard/signout", sec_fetch_site="same-origin")
time.sleep(0.5)
check("its sign-out page names the login and makes a row", "ab***@gmail.com" in f.response.text and [r["platform"] for r in rows[k:]] == ["New AI"], rows[k:])
f = page("gemini.google.com", "/u/1/app", cookie=g)
check("Google login is not signed out (Gmail uses it too)", f.response.status_code == 200 and "clear-site-data" not in f.response.headers)
ra._ACCOUNT_BY_CREDENTIAL.clear(); ra._ACCOUNT_STATE["loaded"] = False
check("still known after a Guard restart", not send("claude.ai", cookie=cookie("gm")))
saved = Path(TMP, "account_sessions.json")
check("saved file holds no cookie and is private", "sk-ant" not in saved.read_text() and saved.stat().st_mode & 0o077 == 0)
ok = True
for kw in ({"on": False}, {"domains": ""}, {"sites": "chatgpt.com"}):
    controls(**kw)
    ok = ok and send("claude.ai", cookie=cookie("gm"))
check("OFF / no domain / site not selected: nothing is blocked", ok)
print("ALL OK" if not failed else f"{failed} FAILED")
sys.stdout.flush()
os._exit(bool(failed))
