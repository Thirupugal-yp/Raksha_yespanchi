
def send(chat, text, fids):
    checked.clear()
    body = json.dumps({"prompt": text, "attachments": [], "files": fids, "rendering_mode": "messages"}).encode()
    f = req("POST", SITE, f"{ORG}/chat_conversations/{chat}/completion", body, "application/json")
    return f.response is not None, sorted(set(checked))


buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("inside.txt", "delivery area 600042 for the order\n" * 20)
ZIP = buf.getvalue()
PIN = b"delivery area 600042 for the order\n" * 4
OK = b"weekly notes about the project plan\n" * 4
A, B, C, D = (str(uuid.uuid4()) for _ in range(4))

print("== zip upload that carries a JSON parameter part")
blocked, names = send(A, "new life", [upload_with_params("folder.zip", ZIP, "application/zip")])
check("zip is checked once and blocked", blocked and len(names) == 1 and names[0].startswith("folder.zip"), (blocked, names))

print("== file left in another chat")
upload(A, "old-shot.txt", PIN, "text/plain")
blocked, names = send(B, "how are you", [upload(B, "Document 6.txt", OK, "text/plain")])
check("only this Send's file is checked", names == ["Document 6.txt"], names)
check("a clean file is not blocked by old files", not blocked)

print("== the other chat still checks its own file")
blocked, names = send(A, "back here", [str(uuid.uuid4())])
check("file waiting in the first chat is still blocked there", blocked and "old-shot.txt" in names, (blocked, names))

print("== several files in one chat")
fids = [upload(C, f"n{i}.txt", PIN if i == 3 else OK + str(i).encode(), "text/plain") for i in range(5)]
blocked, names = send(C, "all", fids)
check("all five files are checked", len(names) == 5 and blocked, (blocked, names))

print("== a chat id that changed between upload and Send misses nothing")
upload(D, "moved.txt", PIN, "text/plain")
blocked, names = send(str(uuid.uuid4()), "moved", [str(uuid.uuid4())])
check("the file is still checked and blocked", blocked and "moved.txt" in names, (blocked, names))

print("== scope is read from the URL only when it names a chat")
scope = live["chat_scope_from_path"]
check("organization id is not a chat", scope(ORG + "/files") == "")
check("chat/completions is not a chat id", scope("/v1/chat/completions") == "")
check("upload and Send of one chat agree", scope(f"{ORG}/conversations/{A}/upload") == scope(f"{ORG}/chat_conversations/{A}/completion") == A)

print(f"\nfailed={env['failed']}", flush=True)
os._exit(1 if env["failed"] else 0)
