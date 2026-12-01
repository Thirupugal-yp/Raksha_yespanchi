"""MITM CA certificate helpers for Gateway Guard."""

from __future__ import annotations

import os

from guard_platform import (
    ca_trusted as platform_ca_trusted,
    data_dir,
    install_ca_certificate as platform_install_ca,
)


def ca_trusted() -> bool:
    return platform_ca_trusted(os.path.join(data_dir(), "ca_install_status.txt"))


def ensure_mitm_certs() -> None:
    """Create mitmproxy CA in ~/.mitmproxy if missing."""
    try:
        from pathlib import Path
        from mitmproxy.certs import CertStore

        mitm_dir = Path(os.path.expanduser("~/.mitmproxy"))
        mitm_dir.mkdir(parents=True, exist_ok=True)
        CertStore.from_store(path=mitm_dir, basename="mitmproxy", key_size=2048)
        print(f"[Gateway Guard] mitmproxy cert store ready: {mitm_dir}")
    except Exception as e:
        print(f"[Gateway Guard WARNING] Could not ensure mitm certs: {e}")


def install_ca_certificate(*, allow_ui_prompt: bool = False) -> bool:
    """Install / verify mitmproxy CA trust.

    allow_ui_prompt=True only for installers / --trust-ca (may show Mac admin dialog).
    Normal Guard start, health retries, and PAC wait paths MUST pass False so
    employees are never re-prompted after install.
    """
    ensure_mitm_certs()
    status_path = os.path.join(data_dir(), "ca_install_status.txt")
    # Always clear sticky HTTP(S)_PROXY left by older Guard builds. Proxy env is
    # re-armed only after MitM is listening (see set_desktop_http_proxy_env).
    try:
        from guard_platform import set_desktop_http_proxy_env

        set_desktop_http_proxy_env(False)
    except Exception:
        pass
    # Thumbprint-accurate trust check (wrong/old mitmproxy CA must NOT skip install —
    # that caused Chrome "Your connection is not private").
    if platform_ca_trusted(status_path):
        print("[Gateway Guard] Current CA already trusted — skip reinstall.")
        return True
    return platform_install_ca(status_path, allow_ui_prompt=allow_ui_prompt)
