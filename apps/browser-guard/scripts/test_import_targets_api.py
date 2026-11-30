#!/usr/bin/env python3
"""Tests for scripts/import_targets_api.py against a local fake Raksha API (no network, no prod).

Run: python3 scripts/test_import_targets_api.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
SCRIPT = os.path.join(HERE, "import_targets_api.py")
CSV_PATH = os.path.join(BG_DIR, "docs", "target_websites_ai_catalog.csv")
TOKEN = "fake-test-token-123"

passed = failed = 0


def test(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")


class FakeState:
    def __init__(self) -> None:
        self.targets: list[dict] = []
        self.writes: list[tuple[str, str]] = []
        self.bad_auth = 0

    def reset(self, seed: list[dict]) -> None:
        self.targets = [dict(t) for t in seed]
        self.writes = []
        self.bad_auth = 0


STATE = FakeState()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a, **k):  # quiet
        pass

    def _auth_ok(self) -> bool:
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            STATE.bad_auth += 1
            self._send(401, {"error": "unauthorized"})
            return False
        return True

    def _send(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        if not self._auth_ok():
            return
        if self.path.split("?")[0] == "/api/browser-ai/targets":
            self._send(200, {"targets": STATE.targets})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._auth_ok():
            return
        if self.path == "/api/browser-ai/targets/import":
            body = self._body()
            STATE.writes.append(("POST", self.path))
            if body.get("overwrite") is not False:
                self._send(400, {"error": "overwrite must be false in this client"})
                return
            have = {t["domain"] for t in STATE.targets}
            added = 0
            for item in body.get("targets", []):
                if item["domain"] in have:
                    continue
                STATE.targets.append({
                    "id": str(uuid.uuid4()), "domain": item["domain"],
                    "platform_name": item.get("platform_name", ""), "scope_type": "", "scope_id": "",
                })
                have.add(item["domain"])
                added += 1
            self._send(200, {"imported": added})
        else:
            self._send(404, {"error": "not found"})

    def do_DELETE(self):
        if not self._auth_ok():
            return
        tid = self.path.rsplit("/", 1)[-1]
        STATE.writes.append(("DELETE", tid))
        before = len(STATE.targets)
        STATE.targets = [t for t in STATE.targets if t["id"] != tid]
        self._send(200 if len(STATE.targets) < before else 404, {"deleted": tid})


def run_script(args: list[str], token: str | None, base: str, backup_dir: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "RAKSHA_ADMIN_TOKEN"}
    if token is not None:
        env["RAKSHA_ADMIN_TOKEN"] = token
    env["RAKSHA_BASE_URL"] = base
    return subprocess.run(
        [sys.executable, SCRIPT, "--base-url", base, "--backup-dir", backup_dir, *args],
        capture_output=True, text=True, env=env, timeout=60,
    )


def csv_domains() -> list[str]:
    import csv

    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        return [r["Domain"].strip().lower() for r in csv.DictReader(f)]


def main() -> None:
    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    domains = csv_domains()
    chatgpt_seed = {"id": "seed-chatgpt", "domain": "chatgpt.com", "platform_name": "ChatGPT",
                    "scope_type": "", "scope_id": ""}
    old_common_1 = {"id": "old-1", "domain": "old-one.example", "platform_name": "x", "scope_type": "", "scope_id": ""}
    old_common_2 = {"id": "old-2", "domain": "old-two.example", "platform_name": "x", "scope_type": "", "scope_id": ""}
    user_scoped = {"id": "user-1", "domain": "only-user.example", "platform_name": "x",
                   "scope_type": "user", "scope_id": "alice"}

    with tempfile.TemporaryDirectory() as tmp:
        print("\n[1] Token handling")
        STATE.reset([chatgpt_seed])
        r = run_script([], None, base, tmp)
        test("missing token exits non-zero", r.returncode != 0)
        test("missing token message names the env var", "RAKSHA_ADMIN_TOKEN" in r.stderr)
        test("no request made without token", STATE.writes == [] and STATE.bad_auth == 0)
        r = run_script([], "wrong-token", base, tmp)
        test("wrong token rejected by server (exit non-zero)", r.returncode != 0)

        print("\n[2] Dry-run writes nothing")
        STATE.reset([chatgpt_seed])
        r = run_script([], TOKEN, base, tmp)
        test("dry-run exits 0", r.returncode == 0, r.stderr[-200:])
        test("dry-run makes zero write requests", STATE.writes == [], str(STATE.writes[:3]))
        test("dry-run says DRY-RUN", "DRY-RUN" in r.stdout)
        test("backup file written before any write", any(f.startswith("targets_backup_") for f in os.listdir(tmp)))
        backups = [f for f in os.listdir(tmp) if f.startswith("targets_backup_")]
        if backups:
            with open(os.path.join(tmp, backups[0]), encoding="utf-8") as f:
                saved = json.load(f)
            test("backup contains the existing server targets", saved.get("targets") == [chatgpt_seed])
        test("token never printed", TOKEN not in r.stdout and TOKEN not in r.stderr)

        print("\n[3] Partial add + refusal to delete on partial run")
        STATE.reset([chatgpt_seed, old_common_1])
        r = run_script(["--apply", "--limit", "5", "--batch", "2"], TOKEN, base, tmp)
        test("limited apply exits 0", r.returncode == 0, r.stderr[-200:])
        added_domains = {t["domain"] for t in STATE.targets} - {"chatgpt.com", "old-one.example"}
        test("limited apply adds exactly 5 new domains", len(added_domains) == 5, str(len(added_domains)))
        test("limited apply sends overwrite=false only", all(w[0] == "POST" for w in STATE.writes))
        STATE.reset([chatgpt_seed, old_common_1])
        r = run_script(["--apply", "--limit", "5", "--delete-existing"], TOKEN, base, tmp)
        test("--limit + --delete-existing refuses (partial catalog)", r.returncode != 0)
        test("refusal deleted nothing", not any(w[0] == "DELETE" for w in STATE.writes))

        print("\n[4] Full apply, add-only (no delete flag)")
        STATE.reset([chatgpt_seed, old_common_1, old_common_2, user_scoped])
        r = run_script(["--apply", "--batch", "25"], TOKEN, base, tmp)
        test("full apply exits 0", r.returncode == 0, r.stderr[-200:])
        have = {t["domain"] for t in STATE.targets}
        test("every CSV domain present after full apply", set(domains) <= have)
        test("no DELETE without --delete-existing", not any(w[0] == "DELETE" for w in STATE.writes))
        test("old targets kept without the delete flag", {"old-one.example", "old-two.example"} <= have)

        print("\n[5] Full apply + --delete-existing")
        STATE.reset([chatgpt_seed, old_common_1, old_common_2, user_scoped])
        r = run_script(["--apply", "--batch", "25", "--delete-existing"], TOKEN, base, tmp)
        test("apply+delete exits 0", r.returncode == 0, r.stderr[-300:])
        have = {t["domain"] for t in STATE.targets}
        test("every CSV domain present", set(domains) <= have)
        test("old common-scope targets deleted", "old-one.example" not in have and "old-two.example" not in have)
        test("user-scoped target NOT deleted", "only-user.example" in have)
        test("chatgpt.com (in CSV) not deleted", "chatgpt.com" in have)
        deletes = [w for w in STATE.writes if w[0] == "DELETE"]
        test("exactly the 2 out-of-catalog common targets deleted", len(deletes) == 2, str(deletes))

    server.shutdown()
    print(f"\nImport API test summary: Passed={passed}, Failed={failed}")
    if failed:
        sys.exit(1)
    print("ALL IMPORT API TESTS PASSED")


if __name__ == "__main__":
    main()
