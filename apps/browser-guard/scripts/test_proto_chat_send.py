#!/usr/bin/env python3
"""Claude desktop / claude.ai protobuf (Connect-RPC) chat sends: Redact, Block (403), Allow, read-only skip.
Offline: stubs the backend decision. Run: .venv-guard/bin/python scripts/test_proto_chat_send.py"""
import sys, os, re, types, pathlib
BG = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BG / "agent"))
parts = BG / "proxy/gateway_proxy_parts"
ns = {"__name__": "browser_ai_proxy_test", "__file__": str(BG / "proxy/browser_ai_proxy.py")}
order = [l.strip() for l in (parts/"MANIFEST.txt").read_text().splitlines() if l.strip()]
for n in order:
    sys.modules[n[:-3]] = types.ModuleType(n[:-3])
for n in order:
    exec(compile((parts/n).read_text(encoding="utf-8"), str(parts/n), "exec"), ns)
pt = ns
V = pt["_pb_put_varint"]
def f_str(n,s): b=s.encode(); return V((n<<3)|2)+V(len(b))+b
def f_msg(n,m): return V((n<<3)|2)+V(len(m))+m
def f_int(n,v): return V(n<<3)+V(v)
def body(text):
    inner=f_str(1,text)+f_str(2,"claude-sonnet-4-5")+f_str(3,"Asia/Kolkata")
    return f_str(1,"6aff0a01-1234-4abc-8def-0123456789ab")+f_msg(2,f_msg(1,inner))+f_int(5,3)
compile_rx = pt["_compile_guard_regex"]
MOB=r"(?:^|\D)(?:\+91[ -]?|91[ -]?|0)?[6-9]\d{9}(?:\D|$)"
RULES=[{"name":"Mobile number","pattern":MOB,"regex":compile_rx(MOB),"action":"REDACT"},
       {"name":"Codename","pattern":"project falcon","regex":compile_rx("project falcon"),"action":"BLOCK"}]
calls=[]
def fake_eval(**kw):
    p=kw["prompt"]; calls.append(p)
    for r in RULES:
        if r["regex"].search(p):
            if r["action"]=="BLOCK": return False, r["name"], "Blocked", p, ""
            red=r["regex"].sub(lambda m: pt["mask_sensitive_value"](m.group(0)), p)
            return True, r["name"], "Redacted", red, ""
    return True, "", "Allowed", p, ""
ns["evaluate_prompt_coalesced"]=fake_eval
ns["get_guard_rules"]=lambda *a,**k: RULES
ns["detect_target"]=lambda h:(True,"claude.ai","claude") if "claude.ai" in (h or "") else (False,"","")
ns["detect_site_block"]=lambda h:(False,"","")
ns["get_client_ip"]=lambda f:"127.0.0.1"
ns["is_duplicate_event"]=lambda *a,**k: False
ns["mark_duplicate_event"]=lambda *a,**k: None
from mitmproxy.test import tflow, tutils
Interceptor = ns["BrowserAIInterceptor"]
inst = Interceptor.__new__(Interceptor)
def run(text, path="/claudeai-rpc/anthropic.bard.api.v1alpha.ConversationService/PerformAction"):
    req=tutils.treq(host="claude.ai", port=443, scheme=b"https", authority=b"claude.ai", method=b"POST", path=path.encode(), content=body(text))
    req.headers["content-type"]="application/proto"; req.headers["user-agent"]="Claude/1.0 Electron/38"
    f=tflow.tflow(req=req); f.request.stream=False
    inst.request(f)
    return f
ok=True
f=run("my number 9876543210")
out=f.request.content
txt=pt["proto_user_texts"](pt["proto_decode_body"](out,"application/proto"))
r1 = b"9876543210" not in out and f.response is None and any("XXXX" in t for t in txt)
print("REDACT   ok=%s masked=%s" % (r1, txt[:1])); ok&=r1
f=run("tell me about project falcon")
r2 = f.response is not None and f.response.status_code >= 400
print("BLOCK    ok=%s status=%s" % (r2, f.response.status_code if f.response else None)); ok&=r2
f=run("write a haiku about rain")
r3 = f.request.content==body("write a haiku about rain") and f.response is None
print("ALLOW    ok=%s" % r3); ok&=r3
n=len(calls); run("my number 9876543210", path="/claudeai-rpc/x.ConversationService/StreamTimeline")
r4 = len(calls)==n
print("READONLY ok=%s (not evaluated)" % r4); ok&=r4
# Claude.app ReadConversation / locale noise must never be treated as a Send.
n=len(calls); run("en-US", path="/claudeai-rpc/x.ConversationService/ReadConversation")
r5 = len(calls)==n
print("READCONV ok=%s (not evaluated)" % r5); ok&=r5
r6 = bool(pt["_pb_is_identifier"]("en-US"))
print("LOCALE   ok=%s" % r6); ok&=r6
r7 = bool(pt["_pb_is_identifier"]("user")) and bool(pt["_pb_is_identifier"]("assistant"))
print("ROLEID   ok=%s" % r7); ok&=r7
# Short / first Sends must predict the typed text, never the protobuf role token "user".
n = len(calls)
f = run("hi")
r8 = len(calls) == n + 1 and calls[-1] == "hi"
print("SHORT HI ok=%s predicted=%r" % (r8, calls[-1] if calls else None)); ok&=r8
# Role token alone must not be treated as a Send prompt when mixed into the body strings.
role_noise = pt.get("_is_claude_wire_noise") or (lambda s: False)
r9 = bool(role_noise("user")) if callable(role_noise) else True
pick = pt.get("_filter_and_pick_claude_prompt")
if callable(pick):
    r9 = r9 and pick(["user", "text/plain", "hi", "claude-sonnet-4-5"]) == "hi"
    r9 = r9 and pick(["user", "assistant"]) is None
print("NOROLE   ok=%s" % r9); ok&=r9
print("prompts predicted:", calls)
print("RESULT:", "ALL PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
