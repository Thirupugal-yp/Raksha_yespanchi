#!/usr/bin/env python3
"""Fail closed if Guard artifacts disagree with repo-root .env.

Used by Mac/Windows package builds after sync_config_from_env.py so a skipped
sync cannot ship stale PAC/backend hardcodes in endpoint.js / gateway_guard_config.json.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

BG = Path(__file__).resolve().parents[1]
REPO = BG.parents[1] if (BG.parents[1] / ".env").is_file() else BG


def _read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip("'\"")
        if k:
            out[k] = v
    return out


def _env(key: str, file_env: dict[str, str]) -> str:
    return (os.environ.get(key) or file_env.get(key) or "").strip()


def _host_port_from_backend(url: str) -> str:
    """Match sync_config_from_env endpoint.js GATEWAY_SERVER_HOST (netloc, no default :443/:80)."""
    u = urlparse(url if "://" in url else f"http://{url}")
    host = (u.netloc or "").rsplit("@", 1)[-1].strip()
    if host.lower().startswith("www."):
        host = host[4:]
    return host


def main() -> int:
    file_env = _read_env(REPO / ".env")
    if not file_env and not any(os.environ.get(k) for k in ("SERVER_DOMAIN", "PAC_HTTP_PORT")):
        print("ERROR: repo .env missing and required env vars unset", file=sys.stderr)
        return 1

    server = _env("SERVER_DOMAIN", file_env) or _env("GATEWAY_BACKEND_URL", file_env)
    pac_host = _env("PAC_HTTP_HOST", file_env)
    # Advertise loopback to browsers when bind host is all-interfaces — still requires .env set.
    if pac_host in ("0.0.0.0", "*", "::"):
        pac_host = "127.0.0.1"
    pac_port = _env("PAC_HTTP_PORT", file_env)
    proxy_addr = _env("GATEWAY_PROXY_ADDR", file_env)

    errors: list[str] = []
    if not server:
        errors.append("SERVER_DOMAIN / GATEWAY_BACKEND_URL not set")
    if not _env("PAC_HTTP_HOST", file_env):
        errors.append("PAC_HTTP_HOST not set")
    if not pac_port:
        errors.append("PAC_HTTP_PORT not set")
    if not proxy_addr:
        errors.append("GATEWAY_PROXY_ADDR not set")
    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        print("  Fix: edit repo .env then: make sync-guard-config", file=sys.stderr)
        return 1

    want_guard_base = f"http://{pac_host}:{pac_port}"
    want_server_host = _host_port_from_backend(server.rstrip("/"))
    server_norm = server.rstrip("/")

    # --- extension/endpoint.js ---
    ep = BG / "extension" / "endpoint.js"
    if not ep.is_file():
        print(f"ERROR: missing {ep}", file=sys.stderr)
        return 1
    ep_txt = ep.read_text(encoding="utf-8", errors="ignore")
    m_base = re.search(r'GATEWAY_GUARD_BASE\s*=\s*"([^"]+)"', ep_txt)
    m_host = re.search(r'GATEWAY_SERVER_HOST\s*=\s*"([^"]+)"', ep_txt)
    got_base = (m_base.group(1) if m_base else "").rstrip("/")
    got_host = m_host.group(1) if m_host else ""
    if got_base != want_guard_base:
        print(
            f"ERROR: extension/endpoint.js GATEWAY_GUARD_BASE={got_base!r} "
            f"!= .env PAC {want_guard_base!r}",
            file=sys.stderr,
        )
        return 1
    if got_host != want_server_host:
        print(
            f"ERROR: extension/endpoint.js GATEWAY_SERVER_HOST={got_host!r} "
            f"!= .env backend host {want_server_host!r}",
            file=sys.stderr,
        )
        return 1

    # --- gateway_guard_config.json copies ---
    cfg_paths = [
        BG / "config" / "gateway_guard_config.json",
        BG / "agent" / "gateway_guard_config.json",
    ]
    for cfg_path in cfg_paths:
        if not cfg_path.is_file():
            print(f"ERROR: missing {cfg_path}", file=sys.stderr)
            return 1
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"ERROR: bad JSON {cfg_path}: {exc}", file=sys.stderr)
            return 1
        bu = str(cfg.get("backend_url") or "").rstrip("/")
        if bu != server_norm:
            print(
                f"ERROR: {cfg_path.relative_to(BG)} backend_url={bu!r} != .env {server_norm!r}",
                file=sys.stderr,
            )
            return 1
        try:
            got_pac = int(cfg.get("pac_http_port") or 0)
        except Exception:
            got_pac = 0
        if got_pac != int(pac_port):
            print(
                f"ERROR: {cfg_path.relative_to(BG)} pac_http_port={got_pac} != .env {pac_port}",
                file=sys.stderr,
            )
            return 1
        pa = str(cfg.get("proxy_addr") or "").strip()
        if pa != proxy_addr:
            print(
                f"ERROR: {cfg_path.relative_to(BG)} proxy_addr={pa!r} != .env {proxy_addr!r}",
                file=sys.stderr,
            )
            return 1

    # MDM PAC (optional file)
    mdm = BG / "installer" / "mdm" / "chromium_proxy_quic_off.mobileconfig"
    if mdm.is_file():
        mdm_txt = mdm.read_text(encoding="utf-8", errors="ignore")
        want_pac_url = f"{want_guard_base}/proxy.pac"
        if want_pac_url not in mdm_txt and f"http://127.0.0.1:{pac_port}/proxy.pac" not in mdm_txt:
            # Allow either configured host or loopback rewrite used by sync
            print(
                f"ERROR: {mdm.relative_to(BG)} missing PAC URL for port {pac_port} "
                f"(run make sync-guard-config)",
                file=sys.stderr,
            )
            return 1

    print(
        f"OK: Guard artifacts match .env "
        f"(PAC={want_guard_base}, backend_host={want_server_host}, proxy={proxy_addr})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
