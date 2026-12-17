
MP = f"multipart/form-data; boundary={BD}"
C = "copilot.microsoft.com"
check("file with a PIN is refused", refused(req("POST", C, "/c/api/attachments", form(("c1.txt", BAD)), C, content_type=MP)))
check("clean file uploads", req("POST", C, "/c/api/attachments", form(("c2.txt", OK)), C, content_type=MP).response is None)
check("one bad file among two refuses the request",
      refused(req("POST", C, "/c/api/attachments", form(("c3.txt", OK), ("c4.txt", PIN * 3)), C, content_type=MP)))

print("== Copilot app (OneDrive upload session)")
O, P = "my.microsoftpersonalcontent.com", "/personal/abc/_api/v2.0/drive/items/01X/uploadSession?guid='{}'&path='doc{}.txt'"
check("file with a PIN is refused", refused(req("PUT", O, P.format(1, 1), BAD, "", content_range=f"bytes 0-{len(BAD) - 1}/{len(BAD)}")))
check("clean file uploads", req("PUT", O, P.format(2, 2), OK, "", content_range=f"bytes 0-{len(OK) - 1}/{len(OK)}").response is None)
a = req("PUT", O, P.format(3, 3), BAD[:half], "", content_range=f"bytes 0-{half - 1}/{len(BAD)}")
b = req("PUT", O, P.format(3, 3), BAD[half:], "", content_range=f"bytes {half}-{len(BAD) - 1}/{len(BAD)}")
check("file in pieces is refused at its last piece", a.response is None and refused(b))

print("== Redact rule")
rules = live["get_guard_rules"]
redact = lambda *_a, **_k: [{**env["RULE"][0], "action": "REDACT"}]  # noqa: E731
ra.get_guard_rules = live["get_guard_rules"] = redact
check("a Redact match is refused too", refused(gemini("red.txt", [BAD + b"v2"])[-1]))
ra.get_guard_rules = live["get_guard_rules"] = rules

print("== requests that are not files pass")
rpc = json.dumps([243, "", None, ["600042"]]).encode() * 1
check("Google RPC", req("POST", "ogads-pa.clients6.google.com", "/$rpc/x/GetAsyncData", rpc, "gemini.google.com",
                         content_type="application/json+protobuf").response is None)
check("Copilot JSON call", req("POST", C, "/c/api/user/settings", b'{"theme":"dark","id":"600042"}', C,
                                content_type="application/json").response is None)

print("== other sites are judged on Send")
for host in ("claude.ai", "chatgpt.com", "api.githubcopilot.com"):
    check(f"{host} upload is not held", req("POST", host, "/api/files/upload", form(("o.txt", BAD)), host, content_type=MP).response is None)

print(f"\nfailed={env['failed']}", flush=True)
os._exit(1 if env["failed"] else 0)
