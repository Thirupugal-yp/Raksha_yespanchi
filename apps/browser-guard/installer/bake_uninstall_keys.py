#!/usr/bin/env python3
"""Bake company (common) + optional daily uninstall key HASHES into the Guard EXE.

Reads plaintext from (first hit wins per key type):
  1. Env: YP_COMMON_UNINSTALL_KEY / GATEWAY_COMMON_UNINSTALL_KEY / COMPANY_UNINSTALL_KEY
  2. Env: YP_DAILY_UNINSTALL_KEY / GATEWAY_DAILY_UNINSTALL_KEY
  3. Local admin API (X-Gateway-Guard-Key) when SERVER_DOMAIN is reachable
  4. Existing baked hashes (keep if nothing new found)

Writes apps/browser-guard/agent/baked_uninstall_keys.py — HASHES ONLY.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT_DIR = ROOT / "agent"
OUT = AGENT_DIR / "baked_uninstall_keys.py"
REPO = ROOT.parents[1]


def _load_dotenv() -> None:
    for candidate in (REPO / ".env", ROOT / ".env", Path.cwd() / ".env"):
        if not candidate.is_file():
            continue
        try:
            for line in candidate.read_text(encoding="utf-8", errors="replace").splitlines():
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, _, v = s.partition("=")
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
        except Exception:
            pass


def _sha(plain: str) -> str:
    return hashlib.sha256((plain or "").strip().encode("utf-8")).hexdigest()


def _env_plain(*names: str) -> str:
    for n in names:
        v = (os.environ.get(n) or "").strip()
        if v:
            return v
    return ""


def _fetch_company_key_from_api() -> str:
    secret = (os.environ.get("GATEWAY_GUARD_SECRET") or os.environ.get("GUARD_SECRET") or "").strip()
    base = (
        os.environ.get("SERVER_DOMAIN")
        or os.environ.get("GATEWAY_BACKEND_URL")
        or ""
    ).strip().rstrip("/")
    if not base:
        print("[bake_uninstall_keys] SERVER_DOMAIN / GATEWAY_BACKEND_URL missing — skip API key fetch")
        return ""
    if not secret or len(secret) < 8:
        return ""
    url = f"{base}/api/browser-ai/agents/uninstall-key"
    req = urllib.request.Request(
        url,
        headers={
            "X-Gateway-Guard-Key": secret,
            "Accept": "application/json",
            "User-Agent": "YP-Raksha-BakeKeys/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw) if raw else {}
        if isinstance(data, dict):
            return str(data.get("uninstall_key") or data.get("key") or "").strip()
    except Exception as exc:
        print(f"[bake_uninstall_keys] API company key fetch skipped: {exc}")
    return ""


def _hashes_from_local_db() -> tuple[str, str]:
    """Read company + newest daily key HASHES from configs/config.db (build machine)."""
    import sqlite3
    import base64

    common_h = daily_h = ""
    db = REPO / "configs" / "config.db"
    if not db.is_file():
        return common_h, daily_h
    try:
        con = sqlite3.connect(str(db))
        cur = con.cursor()
        cur.execute(
            "SELECT uninstall_key_hash, uninstall_key_enc FROM browser_ai_agent_settings LIMIT 1"
        )
        row = cur.fetchone()
        if row:
            common_h = str(row[0] or "").strip().lower()
            enc = str(row[1] or "").strip()
            # If hash missing but reversible b64 seal exists, derive hash.
            if len(common_h) != 64 and enc.startswith("b64:"):
                try:
                    plain = base64.b64decode(enc[4:]).decode("utf-8", errors="replace").strip()
                    if plain:
                        common_h = _sha(plain)
                except Exception:
                    pass
        # Newest non-expired-looking agent daily hash (optional bake for offline).
        cur.execute(
            "SELECT uninstall_key_hash FROM browser_ai_agents "
            "WHERE uninstall_key_hash IS NOT NULL AND uninstall_key_hash != '' "
            "ORDER BY uninstall_key_rotated_at DESC LIMIT 1"
        )
        row = cur.fetchone()
        if row:
            daily_h = str(row[0] or "").strip().lower()
        con.close()
    except Exception as exc:
        print(f"[bake_uninstall_keys] DB hash read skipped: {exc}")
    return common_h, daily_h


def _read_existing_hashes() -> tuple[str, str]:
    common = daily = ""
    if not OUT.is_file():
        return common, daily
    try:
        text = OUT.read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.startswith("BAKED_COMMON_KEY_HASH"):
                common = line.split("=", 1)[1].strip().strip('"').strip("'")
            elif line.startswith("BAKED_DAILY_KEY_HASH"):
                daily = line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return common, daily


def main() -> int:
    _load_dotenv()
    prev_common, prev_daily = _read_existing_hashes()

    common_plain = _env_plain(
        "YP_COMMON_UNINSTALL_KEY",
        "GATEWAY_COMMON_UNINSTALL_KEY",
        "COMPANY_UNINSTALL_KEY",
        "YP_COMPANY_UNINSTALL_KEY",
    )
    daily_plain = _env_plain(
        "YP_DAILY_UNINSTALL_KEY",
        "GATEWAY_DAILY_UNINSTALL_KEY",
        "AGENT_UNINSTALL_KEY",
    )

    if not common_plain:
        common_plain = _fetch_company_key_from_api()

    db_common, db_daily = _hashes_from_local_db()

    common_hash = _sha(common_plain) if common_plain else (db_common if len(db_common) == 64 else prev_common)
    daily_hash = _sha(daily_plain) if daily_plain else (db_daily if len(db_daily) == 64 else prev_daily)
    baked_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    body = f'''"""SHA-256 uninstall key hashes baked into the Guard EXE at build time.

Plaintext keys are NEVER stored here — only hashes — so offline uninstall can
verify the company (common) key and (optionally) a build-time daily key when
the backend is unreachable and no heartbeat cache exists yet.

Filled by installer/bake_uninstall_keys.py during build_all / build_agent.
Admin website key changes update agents via heartbeat cache; until then the
baked common hash remains the offline fallback.
"""

from __future__ import annotations

# Filled at build time (hex SHA-256 of trimmed plaintext). Empty = not baked.
BAKED_COMMON_KEY_HASH = "{common_hash}"
BAKED_DAILY_KEY_HASH = "{daily_hash}"
BAKED_AT = "{baked_at}"


def baked_uninstall_hashes() -> set[str]:
    """Return non-empty baked hashes (lowercased) for offline uninstall verify."""
    out: set[str] = set()
    for h in (BAKED_COMMON_KEY_HASH, BAKED_DAILY_KEY_HASH):
        v = (h or "").strip().lower()
        if len(v) == 64 and all(c in "0123456789abcdef" for c in v):
            out.add(v)
    return out


def baked_key_payload() -> dict:
    """Dict suitable for merging into cached_uninstall_keys.json."""
    payload: dict = {{}}
    common = (BAKED_COMMON_KEY_HASH or "").strip().lower()
    daily = (BAKED_DAILY_KEY_HASH or "").strip().lower()
    if len(common) == 64:
        payload["company_key_hash"] = common
        payload["common_key_hash"] = common
    if len(daily) == 64:
        payload["agent_key_hash"] = daily
        payload["daily_key_hash"] = daily
    if payload and BAKED_AT:
        payload["baked_at"] = BAKED_AT
    return payload
'''
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(body, encoding="utf-8")

    print("=" * 60)
    print(" Bake uninstall key hashes into EXE")
    print("=" * 60)
    print(f"  common hash: {'SET' if len(common_hash) == 64 else 'MISSING'} ({common_hash[:12] + '…' if len(common_hash) == 64 else '—'})")
    print(f"  daily  hash: {'SET' if len(daily_hash) == 64 else 'MISSING'} ({daily_hash[:12] + '…' if len(daily_hash) == 64 else '—'})")
    print(f"  wrote: {OUT}")
    if len(common_hash) != 64:
        print(
            "  [WARN] No company/common uninstall key found.\n"
            "         Set YP_COMMON_UNINSTALL_KEY in .env or start admin API so bake can fetch it.\n"
            "         Offline uninstall with company key will fail until first successful heartbeat."
        )
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
