#!/usr/bin/env python3
"""Live check: Normal / Block / Warn / Redact prompts across Target Websites.

Uses the running Guard agent stack (agent_extension.check_prompt + live /extension/check).
Does not print secrets. Add-missing targets needs RAKSHA_ADMIN_TOKEN or --skip-import.

Run:
  cd apps/browser-guard && .venv/bin/python scripts/live_top50_prompt_actions_check.py
  .venv/bin/python scripts/live_top50_prompt_actions_check.py --limit 50 --http-check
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
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
ROOT = BG.parents[1]
AGENT_DIR = BG / "agent"
CATALOG = BG / "docs" / "target_websites_ai_catalog.csv"
MARKER = "YP_LIVE50_MARKER"
FAKE_PAN = "ABCDE1234F"
FAKE_AADHAAR = "4573 4747 4637"
WARN_TOKEN = "YP_WARN_TOKEN_ZZ"
REDACT_TOKEN = "YP_REDACT_TOKEN_ZZ"
ALLOW_TEXT = f"{MARKER} hello world ordinary chat about weather"

if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _load_dotenv() -> None:
    env_path = ROOT / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        if k in os.environ:
            continue
        os.environ[k] = v.strip().strip('"').strip("'")


def _catalog(limit: int) -> list[dict]:
    rows = []
    with CATALOG.open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            d = (r.get("Domain") or "").strip().lower()
            if not d or "." not in d:
                continue
            rows.append({
                "domain": d,
                "platform_name": (r.get("Platform Name") or d).strip(),
                "monitored": (r.get("Monitored") or "TRUE").strip().upper() == "TRUE",
                "block_site": (r.get("Block Entire Website") or "FALSE").strip().upper() == "TRUE",
            })
            if limit and len(rows) >= limit:
                break
    return rows


def _http_json(method: str, url: str, body: dict | None = None, headers: dict | None = None, timeout: float = 30) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8") or "{}"
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, {"raw": raw[:200]}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return e.code, {"error": raw[:200]}
    except Exception as e:
        return 0, {"error": str(e)}


def _guard_headers() -> dict:
    """Load guard key the same way the agent does — never print values."""
    headers = {}
    secret = (os.environ.get("GATEWAY_GUARD_SECRET") or "").strip()
    if not secret:
        for p in (
            Path.home() / "Library/Application Support/Gateway/Guard/failsafe_contact.json",
            BG / "agent" / "gateway_guard_config.json",
            BG / "config" / "gateway_guard_config.json",
        ):
            if p.is_file():
                try:
                    secret = str(json.loads(p.read_text()).get("guard_secret") or "").strip()
                except Exception:
                    secret = ""
                if secret:
                    break
    if secret:
        headers["X-Gateway-Guard-Key"] = secret
    aid_path = Path.home() / "Library/Application Support/Gateway/Guard/agent_id.txt"
    if aid_path.is_file():
        aid = aid_path.read_text(encoding="utf-8").strip()
        if aid:
            headers["X-Gateway-Agent-Id"] = aid
    return headers


def _backend() -> str:
    url = (
        os.environ.get("RAKSHA_BASE_URL")
        or os.environ.get("GATEWAY_BACKEND_URL")
        or os.environ.get("SERVER_DOMAIN")
        or ""
    ).strip().rstrip("/")
    if not url:
        raise SystemExit(
            "ERROR: set SERVER_DOMAIN or GATEWAY_BACKEND_URL in repo .env "
            "(no hardcoded backend fallback)"
        )
    return url


def _pac_base() -> str:
    port_s = (os.environ.get("PAC_HTTP_PORT") or "").strip()
    host = (os.environ.get("PAC_HTTP_HOST") or "").strip() or "127.0.0.1"
    if host in ("0.0.0.0", "*", "::"):
        host = "127.0.0.1"
    port = 0
    if port_s:
        port = int(port_s)
    for p in (
        Path.home() / "Library/Application Support/Gateway/Guard/failsafe_contact.json",
        BG / "agent" / "gateway_guard_config.json",
    ):
        if p.is_file():
            try:
                cfg = json.loads(p.read_text(encoding="utf-8"))
                if cfg.get("pac_http_port") and not port_s:
                    port = int(cfg["pac_http_port"])
                h = (cfg.get("pac_http_host") or "").strip()
                if h and host == "127.0.0.1" and not (os.environ.get("PAC_HTTP_HOST") or "").strip():
                    host = "127.0.0.1" if h in ("0.0.0.0", "*", "::") else h
            except Exception:
                pass
    if not port:
        raise SystemExit(
            "ERROR: set PAC_HTTP_PORT in repo .env (no hardcoded PAC port fallback)"
        )
    return f"http://{host}:{port}"


def _act(dec: dict) -> str:
    return str(dec.get("action") or ("Blocked" if dec.get("blocked") else "Allowed"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=50, help="top N catalog domains")
    ap.add_argument("--http-check", action="store_true", help="also hit live /extension/check")
    ap.add_argument("--skip-import", action="store_true", help="do not add missing targets")
    ap.add_argument("--inject-suite-rules", action="store_true", default=True,
                    help="pin WARN/REDACT suite tokens so all 4 actions are testable")
    args = ap.parse_args()

    _load_dotenv()
    catalog = _catalog(args.limit)
    backend = _backend()
    headers = _guard_headers()
    qs = "for=agent"
    aid = headers.get("X-Gateway-Agent-Id")
    if aid:
        qs += f"&agent_id={aid}"

    code, tdata = _http_json("GET", f"{backend}/api/browser-ai/targets?{qs}", headers=headers)
    targets = list(tdata.get("targets") or []) if code == 200 else []
    existing = {str(t.get("domain") or "").lower() for t in targets}
    print(f"Backend: {backend}")
    print(f"Live targets fetched: {len(targets)} (HTTP {code})")
    print(f"Catalog check set: {len(catalog)}")

    code_r, rdata = _http_json("GET", f"{backend}/api/browser-ai/rules?{qs}", headers=headers)
    rules = list(rdata.get("rules") or []) if code_r == 200 else []
    print(f"Live rules fetched: {len(rules)} (HTTP {code_r})")
    for r in rules:
        print(f"  rule action={r.get('action')} active={r.get('active')} name={r.get('name')}")

    missing = [r for r in catalog if r["domain"] not in existing]
    print(f"Missing from Target Websites: {len(missing)}")
    for m in missing[:15]:
        print(f"  + {m['domain']}")
    if len(missing) > 15:
        print(f"  ... +{len(missing)-15} more")

    # Add missing via admin token if present
    admin = (os.environ.get("RAKSHA_ADMIN_TOKEN") or "").strip()
    if missing and not args.skip_import:
        if not admin:
            print("NOTE: RAKSHA_ADMIN_TOKEN unset — cannot add missing targets via API.")
            print("      Set token or add via UI; continuing checks on existing + catalog domains.")
        else:
            batch = missing[: args.limit]
            print(f"Importing {len(batch)} missing targets...")
            icode, ires = _http_json(
                "POST",
                f"{backend}/api/browser-ai/targets/import",
                {
                    "overwrite": False,
                    "targets": [
                        {
                            "domain": m["domain"],
                            "platform_name": m["platform_name"],
                            "monitored": True,
                            "block_site": False,
                        }
                        for m in batch
                    ],
                },
                headers={"Authorization": f"Bearer {admin}"},
            )
            print(f"Import HTTP {icode}: keys={list(ires.keys())[:8]}")
            time.sleep(2)
            code, tdata = _http_json("GET", f"{backend}/api/browser-ai/targets?{qs}", headers=headers)
            targets = list(tdata.get("targets") or []) if code == 200 else targets
            existing = {str(t.get("domain") or "").lower() for t in targets}
            print(f"Targets after import: {len(targets)}")

    # Domains to check: catalog ∩ (existing OR all catalog if import skipped — still probe predict)
    check_domains = [r["domain"] for r in catalog]
    present = [d for d in check_domains if d in existing]
    absent = [d for d in check_domains if d not in existing]
    print(f"Will predict-check: {len(check_domains)} (present={len(present)} absent={len(absent)})")

    from agent_extension import check_prompt  # noqa: E402
    import agent_extension as ax  # noqa: E402

    suite_rules = [
        {"name": "Suite Block PAN", "pattern": r"\b[A-Z]{5}[0-9]{4}[A-Z]\b",
         "action": "BLOCK", "warning_message": "PAN blocked by live50"},
        {"name": "Suite Block Aadhaar", "pattern": r"\b\d{4}\s?\d{4}\s?\d{4}\b",
         "action": "BLOCK", "warning_message": "Aadhaar blocked by live50"},
        {"name": "Suite Warn Token", "pattern": re.escape(WARN_TOKEN),
         "action": "WARN", "warning_message": "Warn token hit"},
        {"name": "Suite Redact Token", "pattern": re.escape(REDACT_TOKEN),
         "action": "REDACT", "warning_message": "Redact token hit"},
    ]
    if args.inject_suite_rules:
        ax._rules_cache = (time.time(), list(suite_rules))
        ax.dynamic_rules = lambda: list(suite_rules)  # type: ignore[assignment]
        try:
            with ax._sites_lock:
                for d in check_domains:
                    ax._domain_platform_map.setdefault(d, d)
                    ax._monitored_domains.add(d) if hasattr(ax, "_monitored_domains") else None
        except Exception:
            pass
        # Ensure monitored map for check_prompt host matching
        try:
            if hasattr(ax, "_target_domains"):
                ax._target_domains.update(check_domains)
        except Exception:
            pass

    cases = [
        ("normal", ALLOW_TEXT, "Allowed"),
        ("block", f"{MARKER} my pan is {FAKE_PAN}", "Blocked"),
        ("warn", f"{MARKER} please review {WARN_TOKEN}", "Warned"),
        ("redact", f"{MARKER} please hide {REDACT_TOKEN}", "Redacted"),
    ]

    pass_n = fail_n = 0
    rows_out = []
    print("\n=== check_prompt (agent) per domain × action ===")
    for domain in check_domains:
        in_targets = domain in existing
        for label, prompt, expect in cases:
            try:
                dec = check_prompt(
                    domain, f"https://{domain}/", prompt,
                    files=[], eval_only=True, monitor="browser",
                ) or {}
                act = _act(dec)
                blocked = bool(dec.get("blocked"))
                ok = False
                if expect == "Allowed":
                    ok = (not blocked) and act.lower() in ("allowed", "", "passthrough")
                elif expect == "Blocked":
                    ok = blocked or act == "Blocked"
                elif expect == "Warned":
                    ok = (not blocked) and act == "Warned"
                elif expect == "Redacted":
                    rp = str(dec.get("redacted_prompt") or "")
                    ok = (not blocked) and act == "Redacted" and bool(rp) and REDACT_TOKEN not in rp
                status = "PASS" if ok else "FAIL"
                if ok:
                    pass_n += 1
                else:
                    fail_n += 1
                detail = f"action={act} blocked={blocked} in_targets={in_targets}"
                if not ok and expect == "Redacted":
                    detail += f" redacted={(dec.get('redacted_prompt') or '')[:40]!r}"
                print(f"  {status}  {domain:28s} {label:7s}  {detail}")
                rows_out.append({
                    "domain": domain, "case": label, "expect": expect,
                    "action": act, "ok": ok, "in_targets": in_targets,
                })
            except Exception as e:
                fail_n += 1
                print(f"  FAIL  {domain:28s} {label:7s}  EXC {e}")
                rows_out.append({
                    "domain": domain, "case": label, "expect": expect,
                    "action": "EXC", "ok": False, "in_targets": in_targets, "err": str(e),
                })

    if args.http_check:
        print("\n=== live /extension/check (running Guard process) ===")
        pac = _pac_base()
        # Live process may NOT have suite rules — report actual live behavior
        live_cases = [
            ("normal", ALLOW_TEXT),
            ("block_pan", f"{MARKER} my pan is {FAKE_PAN}"),
            ("block_aadhaar", f"{MARKER} aadhaar {FAKE_AADHAAR}"),
            ("warn_token", f"{MARKER} please review {WARN_TOKEN}"),
            ("redact_token", f"{MARKER} please hide {REDACT_TOKEN}"),
        ]
        sample = present[:10] or check_domains[:10]
        for domain in sample:
            for label, prompt in live_cases:
                code, dec = _http_json(
                    "POST",
                    f"{pac}/extension/check",
                    {"prompt": prompt, "url": f"https://{domain}/", "host": domain, "monitor": "browser"},
                )
                act = _act(dec) if isinstance(dec, dict) else "?"
                print(f"  HTTP {code}  {domain:28s} {label:14s}  action={act} blocked={dec.get('blocked') if isinstance(dec, dict) else None} rule={dec.get('rule') if isinstance(dec, dict) else None}")

    # Summary matrix
    print("\n=== SUMMARY ===")
    print(f"PASS={pass_n} FAIL={fail_n} domains={len(check_domains)} cases=4")
    by_case = {}
    for row in rows_out:
        by_case.setdefault(row["case"], {"pass": 0, "fail": 0})
        by_case[row["case"]]["pass" if row["ok"] else "fail"] += 1
    for k, v in by_case.items():
        print(f"  {k}: {v['pass']} pass / {v['fail']} fail")
    print(f"Targets present in server for catalog set: {len(present)}/{len(check_domains)}")
    if absent:
        print(f"Still missing (not in Target Websites): {', '.join(absent[:20])}" + (" ..." if len(absent) > 20 else ""))

    out_path = BG / "docs" / "backups" / f"live50_prompt_check_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({
        "pass": pass_n, "fail": fail_n,
        "present": present, "absent": absent,
        "rows": rows_out,
    }, indent=2), encoding="utf-8")
    print(f"Wrote {out_path}")
    return 0 if fail_n == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
