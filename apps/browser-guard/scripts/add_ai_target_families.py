#!/usr/bin/env python3
"""Add 6 AI Target Website parents + related hosts (nested under parent_id)."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ENV = ROOT / ".env"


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
            # Login sets HttpOnly cookie "token=..."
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
    # token=<uuid>; Path=/; ...
    for part in (set_cookie or "").split(";"):
        part = part.strip()
        if part.lower().startswith("token="):
            return part.split("=", 1)[1].strip()
    return ""


# parent domain -> (platform, apps_monitor, children[(host, role)])
FAMILIES: list[tuple[str, str, bool, list[tuple[str, str]]]] = [
    (
        "chatgpt.com",
        "ChatGPT",
        True,
        [
            ("chat.openai.com", "ui"),
            ("api.openai.com", "chat"),
            ("auth.openai.com", "ui"),
            ("oaiusercontent.com", "file"),
            ("files.oaiusercontent.com", "file"),
            ("oaistatic.com", "ui"),
            ("cdn.oaistatic.com", "ui"),
            ("ws.chatgpt.com", "chat"),
            ("api.chatgpt.com", "chat"),
        ],
    ),
    (
        "claude.ai",
        "Claude",
        True,
        [
            ("anthropic.com", "ui"),
            ("api.anthropic.com", "chat"),
            ("claudeusercontent.com", "file"),
            ("console.claude.ai", "ui"),
            ("assets.claude.ai", "ui"),
        ],
    ),
    (
        "gemini.google.com",
        "Gemini",
        True,
        [
            ("bard.google.com", "ui"),
            ("generativelanguage.googleapis.com", "chat"),
            ("alkalimakersuite-pa.clients6.google.com", "chat"),
            ("geminiweb-pa.clients6.google.com", "chat"),
            ("aitk.googleapis.com", "chat"),
        ],
    ),
    (
        "copilot.microsoft.com",
        "Copilot",
        True,
        [
            ("copilot.cloud.microsoft", "ui"),
            ("copilot.com", "ui"),
            ("sydney.bing.com", "chat"),
            ("edgeservices.bing.com", "chat"),
            ("substrate.office.com", "chat"),
            ("microsoftpersonalcontent.com", "file"),
            ("my.microsoftpersonalcontent.com", "file"),
            ("auth.copilot.microsoft.com", "ui"),
        ],
    ),
    (
        "deepseek.com",
        "DeepSeek",
        True,
        [
            ("chat.deepseek.com", "ui"),
            ("api.deepseek.com", "chat"),
            ("files.deepseek.com", "file"),
            ("cdn.deepseek.com", "ui"),
            ("platform.deepseek.com", "ui"),
        ],
    ),
    (
        "perplexity.ai",
        "Perplexity",
        True,
        [
            ("api.perplexity.ai", "chat"),
            ("pplx.ai", "ui"),
            ("frontend-cdn.perplexity.ai", "ui"),
            ("r2cdn.perplexity.ai", "ui"),
            ("pplx-res.cloudinary.com", "file"),
            ("ppl-ai-file-upload.s3.amazonaws.com", "file"),
        ],
    ),
]


def main() -> int:
    load_env()
    base = (os.environ.get("SERVER_DOMAIN") or os.environ.get("GATEWAY_BACKEND_URL") or "").rstrip("/")
    user = (os.environ.get("ADMIN_EMAIL") or "").strip()
    password = (os.environ.get("ADMIN_PASSWORD") or "").strip()
    if not base or not user or not password:
        print("Missing SERVER_DOMAIN / ADMIN_EMAIL / ADMIN_PASSWORD in .env")
        return 1

    code, login = http_json(
        "POST",
        f"{base}/api/session/login",
        {"username": user, "password": password},
    )
    token = ""
    if isinstance(login, dict):
        token = token_from_set_cookie(str(login.get("_set_cookie") or ""))
        token = (
            token
            or str(login.get("token") or "")
            or str(login.get("access_token") or "")
            or str((login.get("session") or {}).get("token") or "")
        )
    if not token:
        print(f"Login HTTP {code}; no session cookie/token. keys={list(login.keys()) if isinstance(login, dict) else type(login)}")
        return 1

    auth = {"Authorization": f"Bearer {token}", "Cookie": f"token={token}"}
    code, tdata = http_json("GET", f"{base}/api/browser-ai/targets", headers=auth)
    if code != 200:
        print(f"GET targets failed HTTP {code}: {tdata}")
        return 1
    existing = list(tdata.get("targets") or [])
    # common-scope index by domain
    by_domain: dict[str, dict] = {}
    for t in existing:
        st = (t.get("scope_type") or "common").lower()
        sid = t.get("scope_id") or ""
        if st != "common" or sid:
            continue
        d = (t.get("domain") or "").strip().lower()
        if d:
            by_domain[d] = t
    print(f"Existing common targets: {len(by_domain)}")

    created = updated = linked = skipped = 0
    errors: list[str] = []

    def upsert(domain: str, platform: str, *, parent_id: str = "", role: str = "", apps: bool = False) -> str | None:
        nonlocal created, updated, linked, skipped
        key = domain.lower()
        payload = {
            "domain": domain,
            "platform_name": platform,
            "monitored": True,
            "block_site": False,
            "apps_monitor_enabled": bool(apps),
            "status": "MONITORED",
            "host_role": role or "",
            "parent_id": parent_id or "",
            "scope_type": "common",
            "scope_id": "",
            "scope_label": "Common",
        }
        found = by_domain.get(key)
        if found and found.get("id"):
            updates = {
                "platform_name": platform,
                "monitored": True,
                "block_site": False,
                "status": "MONITORED",
                "host_role": role or found.get("host_role") or "",
                "parent_id": parent_id or "",
            }
            if apps:
                updates["apps_monitor_enabled"] = True
            ucode, ures = http_json(
                "PUT",
                f"{base}/api/browser-ai/targets/{found['id']}",
                updates,
                headers=auth,
            )
            if ucode not in (200, 204):
                errors.append(f"update {domain}: HTTP {ucode} {ures}")
                return found.get("id")
            updated += 1
            if parent_id:
                linked += 1
            found.update(updates)
            return found.get("id")

        ccode, cres = http_json("POST", f"{base}/api/browser-ai/targets", payload, headers=auth)
        if ccode not in (200, 201):
            # maybe already exists in another shape
            errors.append(f"create {domain}: HTTP {ccode} {cres}")
            skipped += 1
            return None
        tgt = (cres.get("target") if isinstance(cres, dict) else None) or {}
        tid = tgt.get("id")
        if tid:
            by_domain[key] = tgt
            created += 1
            if parent_id:
                linked += 1
            return tid
        errors.append(f"create {domain}: no id in response {cres}")
        return None

    for parent, platform, apps, children in FAMILIES:
        print(f"\n== {platform}: {parent}")
        pid = upsert(parent, platform, role="ui", apps=apps)
        if not pid:
            print(f"  FAIL parent {parent}")
            continue
        print(f"  parent id={pid}")
        for host, role in children:
            if host.lower() == parent.lower():
                continue
            cid = upsert(host, platform, parent_id=pid, role=role, apps=False)
            print(f"  {'OK' if cid else 'FAIL'} child {host} role={role}")

    print("\n==== SUMMARY ====")
    print(f"created={created} updated={updated} linked_under_parent={linked} skipped={skipped} errors={len(errors)}")
    for e in errors[:20]:
        print(" ERR:", e)
    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main())
