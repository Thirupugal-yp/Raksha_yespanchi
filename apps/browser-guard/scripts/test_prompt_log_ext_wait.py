"""Prompt Log delay: wait for the extension's row only when the sending browser has one."""
import json, os, sys, tempfile, time

sys.path.insert(0, "agent"); sys.path.insert(0, "proxy/gateway_proxy_parts")
import guard_platform

TMP = tempfile.mkdtemp()
guard_platform.data_dir = lambda *a, **k: TMP

import config_caches_rules as ccr
import extract_office_backend as eob

CH = "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
EDGE = CH + " Edg/131.0"
SAF = "Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
FILE = os.path.join(TMP, "extension_instances.json")
SEEN = os.path.join(TMP, "extension_last_seen.txt")
proc = {"name": ""}
eob._process_name_for_local_port = lambda port: proc["name"]
monitor = {"v": "browser"}
eob.classify_client_monitor = lambda d="": monitor["v"]

failed = 0
def check(name, got, want):
    global failed
    ok = got == want
    failed += not ok
    print("PASS" if ok else "FAIL", name, "->", got, "" if ok else f"(want {want})")

def wait(ua, rows=None, process="google chrome helper"):
    if rows is None:
        if os.path.exists(FILE): os.remove(FILE)
    else:
        with open(FILE, "w") as f:
            json.dump({str(i): {"browser": b, "status": s} for i, (b, s) in enumerate(rows)}, f)
    t = eob._client_ua_tls
    t.ua, t.peer_ip, t.port, t.conn_id = ua, "127.0.0.1", 50001, ""
    proc["name"] = process
    ccr._last_ext_status_checked_at = 0
    return ccr._prompt_log_wait_seconds("chatgpt.com")

W = ccr._PROMPT_EXT_WAIT_S
check("no extension at all", wait(CH), 0.0)
check("Chrome has extension", wait(CH, [("chrome", "connected")]), W)
check("Chrome extension Off", wait(CH, [("chrome", "off")]), 0.0)
check("Chrome extension uninstalled", wait(CH, [("chrome", "uninstalled")]), 0.0)
check("extension only in Edge, prompt from Chrome", wait(CH, [("edge", "connected")]), 0.0)
check("extension only in Chrome, prompt from Edge", wait(EDGE, [("chrome", "connected")], "microsoft edge"), 0.0)
check("extension only in Chrome, prompt from Safari", wait(SAF, [("chrome", "connected")], "com.apple.webkit.networking"), 0.0)
check("extension only in Chrome, prompt from Brave", wait(CH, [("chrome", "connected")], "brave browser helper"), 0.0)
check("extension only in Brave, prompt from Brave", wait(CH, [("brave", "connected")], "brave browser helper"), W)
check("process unknown, extension in Brave", wait(CH, [("brave", "connected")], ""), W)
check("browser unknown, extension somewhere", wait("", [("chrome", "connected")], ""), W)
with open(SEEN, "w") as f: f.write(str(int(time.time())))
check("old extension build (no install ID)", wait(CH), W)
os.remove(SEEN)
with open(FILE, "w") as f: f.write("{broken")
ccr._last_ext_status_checked_at = 0
check("instances file unreadable", ccr._prompt_log_wait_seconds("chatgpt.com"), W)
monitor["v"] = "app"
check("desktop app unchanged", wait(CH), ccr._PROMPT_APP_WAIT_S)
monitor["v"] = "browser"

# End to end: the real log_prompt_async, with only the backend POST replaced.
posts = []
ccr.send_to_backend = lambda *a, **k: posts.append(time.monotonic())
ccr.wrap_client_ctx = eob.wrap_client_ctx
ccr.is_monitored_ai_site = lambda d: (True, d, d)

def run(rows, record_after=None):
    posts.clear(); wait(CH, rows)
    seen_at = None if record_after is None else time.monotonic() + record_after
    ccr.is_already_handled_by_extension = lambda *a, **k: seen_at is not None and time.monotonic() >= seen_at
    t0 = time.monotonic()
    ccr.log_prompt_async("ChatGPT", "chatgpt.com", "huii", "127.0.0.1", "https://chatgpt.com/x", "POST")
    time.sleep(W + 0.6)
    return [round(p - t0, 2) for p in posts]

got = run(None)
print("Guard only: posted after", got); check("Guard only posts at once", len(got) == 1 and got[0] < 0.3, True)
got = run([("chrome", "connected")], record_after=0.0)
check("extension already logged -> Guard does not log again", got, [])
got = run([("chrome", "connected")])
print("extension silent: posted after", got); check("extension silent -> Guard still logs at once", len(got) == 1 and got[0] < 0.3, True)

print("ALL OK" if not failed else f"{failed} FAILED")
sys.exit(bool(failed))
