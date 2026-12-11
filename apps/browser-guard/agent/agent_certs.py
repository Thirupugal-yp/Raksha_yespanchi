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


_CA_FILES = (
    "mitmproxy-ca.pem",
    "mitmproxy-ca-cert.pem",
    "mitmproxy-ca-cert.cer",
    "mitmproxy-ca-cert.p12",
    "mitmproxy-ca.p12",
    "mitmproxy-dhparam.pem",
)


def _ca_backup_dir() -> str:
    return os.path.join(data_dir(), "ca_backup")


def _sync_ca_files(src: str, dst: str) -> bool:
    """Copy the CA key/cert set src -> dst (private files). True when something was copied."""
    import shutil

    if not os.path.isfile(os.path.join(src, "mitmproxy-ca.pem")):
        return False
    os.makedirs(dst, exist_ok=True)
    try:
        os.chmod(dst, 0o700)
    except OSError:
        pass
    copied = False
    for name in _CA_FILES:
        a, b = os.path.join(src, name), os.path.join(dst, name)
        if not os.path.isfile(a):
            continue
        try:
            if os.path.isfile(b) and open(a, "rb").read() == open(b, "rb").read():
                continue
            shutil.copyfile(a, b)
            try:
                os.chmod(b, 0o600)
            except OSError:
                pass
            copied = True
        except OSError:
            pass
    return copied


def ensure_mitm_certs() -> None:
    """Create the mitmproxy CA in ~/.mitmproxy if missing - but NEVER mint a second CA.

    A new CA means a new certificate to trust (extra keychain entries, a window where HTTPS breaks until it is
    trusted, and a failure when no admin is around). The CA key + cert are therefore mirrored into the Guard
    data dir; if ~/.mitmproxy is deleted / reset, the same CA is restored from that mirror instead of regenerated.
    """
    try:
        from pathlib import Path

        mitm_dir = Path(os.path.expanduser("~/.mitmproxy"))
        backup = _ca_backup_dir()
        if not (mitm_dir / "mitmproxy-ca.pem").is_file() and os.path.isfile(os.path.join(backup, "mitmproxy-ca.pem")):
            mitm_dir.mkdir(parents=True, exist_ok=True)
            if _sync_ca_files(backup, str(mitm_dir)):
                print("[Gateway Guard] Restored the existing Guard CA from backup (no new certificate created).")
        from mitmproxy.certs import CertStore

        mitm_dir.mkdir(parents=True, exist_ok=True)
        CertStore.from_store(path=mitm_dir, basename="mitmproxy", key_size=2048)
        _sync_ca_files(str(mitm_dir), backup)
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
