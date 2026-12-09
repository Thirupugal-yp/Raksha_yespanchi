#!/usr/bin/env python3
"""Bulk-add Target Websites from docs/target_websites_ai_catalog.csv via the Raksha admin API.

Safety defaults:
  * Dry-run unless --apply is given. Dry-run only reads (GET) and prints the plan.
  * Add-only by default: POST /api/browser-ai/targets/import with overwrite=false never edits or
    deletes an existing target.
  * Before any write, every existing target is saved to a JSON backup file.
  * Deleting old targets needs BOTH --apply and --delete-existing. It only deletes existing
    targets whose domain is NOT in the CSV, and only after the import is verified.

Auth: the admin session token is read from the RAKSHA_ADMIN_TOKEN environment variable. It is
never printed or written to disk.

Examples:
  export RAKSHA_ADMIN_TOKEN='...'
  python3 scripts/import_targets_api.py                       # dry-run plan
  python3 scripts/import_targets_api.py --apply --limit 20    # add first 20 only
  python3 scripts/import_targets_api.py --apply               # add the rest
  python3 scripts/import_targets_api.py --apply --delete-existing
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
DEFAULT_CSV = os.path.join(BG_DIR, "docs", "target_websites_ai_catalog.csv")


def _load_repo_env() -> None:
    """Pull SERVER_DOMAIN / GATEWAY_BACKEND_URL from repo root .env when unset."""
    root = os.path.abspath(os.path.join(BG_DIR, "..", ".."))
    env_path = os.path.join(root, ".env")
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k = k.strip()
                if k not in ("SERVER_DOMAIN", "GATEWAY_BACKEND_URL", "RAKSHA_BASE_URL"):
                    continue
                if os.environ.get(k):
                    continue
                os.environ[k] = v.strip().strip('"').strip("'")
    except OSError:
        return


def _default_base_from_env() -> str:
    # Prefer explicit override, then root .env-style gateway URLs — never a baked domain.
    for key in ("RAKSHA_BASE_URL", "SERVER_DOMAIN", "GATEWAY_BACKEND_URL"):
        val = (os.environ.get(key) or "").strip().rstrip("/")
        if val:
            return val
    return ""


_load_repo_env()
DEFAULT_BASE = _default_base_from_env()
TOKEN_ENV = "RAKSHA_ADMIN_TOKEN"
PAC_HOST_SAFE = re.compile(r"^[a-z0-9.-]+$")


def die(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def load_csv(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    out: list[dict] = []
    seen: set[str] = set()
    for r in rows:
        d = (r.get("Domain") or "").strip().lower()
        if not d or not PAC_HOST_SAFE.match(d) or ".." in d or "." not in d:
            die(f"invalid domain in CSV: {d!r}")
        if d in seen:
            die(f"duplicate domain in CSV: {d}")
        seen.add(d)
        out.append({
            "domain": d,
            "platform_name": (r.get("Platform Name") or d).strip(),
            "host_role": (r.get("Host Role") or "").strip(),
            "monitored": (r.get("Monitored") or "TRUE").strip().upper() == "TRUE",
            "block_site": (r.get("Block Entire Website") or "FALSE").strip().upper() == "TRUE",
        })
    return out


class Api:
    def __init__(self, base: str, token: str) -> None:
        self.base = base.rstrip("/")
        self.token = token

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read().decode("utf-8") or "{}"
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            die(f"{method} {path} -> HTTP {e.code}: {detail}")
        except urllib.error.URLError as e:
            die(f"{method} {path} -> network error: {e.reason}")
        return {}

    def list_targets(self) -> list[dict]:
        return list(self.call("GET", "/api/browser-ai/targets").get("targets") or [])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", default=DEFAULT_CSV)
    ap.add_argument("--base-url", default=DEFAULT_BASE)
    ap.add_argument("--apply", action="store_true", help="actually write (default is dry-run)")
    ap.add_argument("--limit", type=int, default=0, help="max new domains to add this run (0 = all)")
    ap.add_argument("--batch", type=int, default=20, help="rows per import request")
    ap.add_argument("--delete-existing", action="store_true",
                    help="also delete existing targets NOT in the CSV (needs --apply)")
    ap.add_argument("--backup-dir", default=os.path.join(BG_DIR, "docs", "backups"))
    args = ap.parse_args()

    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token:
        die(f"{TOKEN_ENV} is not set. Run: export {TOKEN_ENV}='<admin session token>'")
    if not (args.base_url or "").strip():
        die("Set SERVER_DOMAIN / GATEWAY_BACKEND_URL / RAKSHA_BASE_URL in the environment, or pass --base-url (no hardcoded domain).")
    if args.delete_existing and not args.apply:
        die("--delete-existing only works together with --apply")

    catalog = load_csv(args.csv)
    catalog_domains = {r["domain"] for r in catalog}
    api = Api(args.base_url.rstrip("/"), token)

    existing = api.list_targets()
    existing_domains = {str(t.get("domain") or "").lower() for t in existing}

    # Backup first, before any write. Contains no secrets.
    os.makedirs(args.backup_dir, exist_ok=True)
    backup_path = os.path.join(args.backup_dir, f"targets_backup_{time.strftime('%Y%m%d_%H%M%S')}.json")
    with open(backup_path, "w", encoding="utf-8") as f:
        json.dump({"targets": existing}, f, indent=2)

    to_add = [r for r in catalog if r["domain"] not in existing_domains]
    already = [r for r in catalog if r["domain"] in existing_domains]
    if args.limit > 0:
        to_add = to_add[: args.limit]
    to_delete = [t for t in existing if str(t.get("domain") or "").lower() not in catalog_domains]

    print(f"Existing targets on server : {len(existing)} (backup: {backup_path})")
    print(f"CSV catalog rows           : {len(catalog)}")
    print(f"Will add (new)             : {len(to_add)}")
    print(f"Already present (skipped)  : {len(already)}")
    print(f"Existing not in CSV        : {len(to_delete)}" + ("  [delete only with --delete-existing]" if to_delete else ""))
    for r in to_add[:25]:
        print(f"  + {r['domain']}  ({r['platform_name']})")
    if len(to_add) > 25:
        print(f"  ... and {len(to_add) - 25} more")

    if not args.apply:
        print("\nDRY-RUN: nothing written. Re-run with --apply to write.")
        return

    added = 0
    for i in range(0, len(to_add), max(1, args.batch)):
        chunk = to_add[i:i + max(1, args.batch)]
        res = api.call("POST", "/api/browser-ai/targets/import", {
            "targets": chunk,
            "overwrite": False,
        })
        added += len(chunk)
        print(f"  imported batch {i // max(1, args.batch) + 1}: {len(chunk)} rows -> {json.dumps(res)[:160]}")

    # Verify the import before any delete.
    after = {str(t.get("domain") or "").lower() for t in api.list_targets()}
    missing = [r["domain"] for r in catalog if r["domain"] not in after]
    print(f"\nAdded this run: {added}. CSV domains still missing on server: {len(missing)}")

    if args.delete_existing:
        # Deleting old targets is only safe once the WHOLE catalog is on the server.
        if missing:
            die("some CSV domains are still missing; NOT deleting anything. Re-run without --limit.")
        # Only delete common-scope targets. Per-user / per-group scopes are never touched.
        common = [t for t in to_delete if str(t.get("scope_type") or "").lower() in ("", "common")]
        skipped_scope = len(to_delete) - len(common)
        if skipped_scope:
            print(f"Skipping {skipped_scope} non-common-scope target(s); they are not deleted.")
        deleted = 0
        for t in common:
            tid = str(t.get("id") or "")
            if not tid:
                print(f"  skip (no id): {t.get('domain')}")
                continue
            api.call("DELETE", f"/api/browser-ai/targets/{tid}")
            deleted += 1
            print(f"  deleted old target: {t.get('domain')}")
        print(f"Deleted old targets: {deleted}")


if __name__ == "__main__":
    main()
