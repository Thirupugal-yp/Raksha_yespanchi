#!/usr/bin/env python3
"""Delete any Target Website / related host whose domain is Cursor-related."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ENV = ROOT / ".env"

CURSOR_DOMAIN_SUFFIXES = (
    "cursor.com",
    "cursor.sh",
    "cursor-cdn.com",
    "cursorapi.com",
    "cursorvm.com",
)


def load_env() -> None:
    if not ENV.is_file():
        return
    for line in ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def http_json(method: str, url: str, body: dict | None = None, headers: dict | None = None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode(errors="ignore")
            parsed = json.loads(raw) if raw else {}
            cookie = resp.headers.get("Set-Cookie") or ""
            if cookie and isinstance(parsed, dict):
                parsed["_set_cookie"] = cookie
            return resp.status, parsed
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="ignore")
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {"raw": raw[:500]}
        return e.code, parsed


def token_from_set_cookie(set_cookie: str) -> str:
    for part in (set_cookie or "").split(";"):
        part = part.strip()
        if part.lower().startswith("token="):
            return part.split("=", 1)[1].strip()
    return ""


def is_cursor_domain(domain: str) -> bool:
    d = (domain or "").strip().lower().lstrip("*.")
    if d.startswith("www."):
        d = d[4:]
    if not d:
        return False
    for suf in CURSOR_DOMAIN_SUFFIXES:
        if d == suf or d.endswith("." + suf):
            return True
    return False


def main() -> int:
    load_env()
    base = (os.environ.get("SERVER_DOMAIN") or os.environ.get("GATEWAY_BACKEND_URL") or "").rstrip("/")
    user = (os.environ.get("ADMIN_EMAIL") or "").strip()
    password = (os.environ.get("ADMIN_PASSWORD") or "").strip()
    if not base or not user or not password:
        print("Missing SERVER_DOMAIN / ADMIN_EMAIL / ADMIN_PASSWORD")
        return 1

    code, login = http_json("POST", f"{base}/api/session/login", {"username": user, "password": password})
    token = ""
    if isinstance(login, dict):
        token = token_from_set_cookie(str(login.get("_set_cookie") or ""))
    if not token:
        print(f"Login failed HTTP {code}")
        return 1
    auth = {"Authorization": f"Bearer {token}", "Cookie": f"token={token}"}

    code, tdata = http_json("GET", f"{base}/api/browser-ai/targets", headers=auth)
    if code != 200:
        print(f"GET targets failed HTTP {code}: {tdata}")
        return 1
    targets = list(tdata.get("targets") or [])
    doomed = [t for t in targets if is_cursor_domain(str(t.get("domain") or ""))]
    print(f"Found {len(doomed)} Cursor-related Target Website row(s) of {len(targets)}")

    deleted = 0
    errors = 0
    for t in doomed:
        tid = t.get("id")
        dom = t.get("domain")
        if not tid:
            continue
        dcode, dres = http_json("DELETE", f"{base}/api/browser-ai/targets/{tid}", headers=auth)
        ok = dcode in (200, 204)
        print(f"  {'OK' if ok else 'FAIL'} DELETE {dom} id={tid} HTTP {dcode}")
        if ok:
            deleted += 1
        else:
            errors += 1
            print("   ", dres)

    # Target Apps catalog soft-delete if any cursor app remains
    acode, adata = http_json("GET", f"{base}/api/browser-ai/target-apps", headers=auth)
    apps = list((adata.get("apps") if isinstance(adata, dict) else None) or [])
    if acode == 200:
        for app in apps:
            key = str(app.get("app_key") or "").lower()
            dom = str(app.get("domain") or "").lower()
            name = str(app.get("name") or "").lower()
            if key == "cursor" or is_cursor_domain(dom) or name == "cursor":
                aid = app.get("id")
                if not aid:
                    continue
                dcode, dres = http_json("DELETE", f"{base}/api/browser-ai/target-apps/{aid}", headers=auth)
                print(f"  target-app DELETE {app.get('app_key')} {dom} HTTP {dcode}")
                if dcode not in (200, 204):
                    errors += 1

    print(f"Done. deleted_targets={deleted} errors={errors}")
    return 0 if errors == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
