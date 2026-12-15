"""HTTP helpers for Gateway Guard backend API calls."""

from __future__ import annotations

import json
import os
import ssl
import time
import urllib.error
import urllib.request

from agent_config import AGENT_VERSION, GATEWAY_GUARD_SECRET

# Keep agent↔backend calls resilient under load (targets/rules/intercept).
# Heartbeat uses a shorter timeout (see send_heartbeat) so a half-dead NIC
# cannot stall the loop for 15s×3 and flip the website Agent to Offline.
_DEFAULT_TIMEOUT = 12
# Extra attempt so brief Wi‑Fi blips do not drop website connect.
_MAX_ATTEMPTS = 3


def _backend_ssl_context() -> ssl.SSLContext:
    """TLS for Guard → company HTTPS API.

    Desktop MITM often sets SSL_CERT_FILE / REQUESTS_CA_BUNDLE to the mitm /
    DLP CA only. That breaks urllib to the company HTTPS backend
    (CERTIFICATE_VERIFY_FAILED) so FILE PREDICT rows never reach Prompt Logs.
    Always use a public CA store for backend calls.
    """
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


_BACKEND_SSL = _backend_ssl_context()
# No HTTP(S)_PROXY + public CAs — never inherit mitm-only SSL_CERT_FILE for API.
_DIRECT_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    urllib.request.HTTPSHandler(context=_BACKEND_SSL),
)


def _guard_headers(extra: dict | None = None) -> dict:
    headers = {
        "Accept": "application/json",
        "User-Agent": f"Gateway-Guard/{AGENT_VERSION}",
        "Connection": "keep-alive",
    }
    secret = (
        GATEWAY_GUARD_SECRET
        or os.environ.get("GATEWAY_GUARD_SECRET")
        or ""
    ).strip()
    if secret:
        headers["X-Gateway-Guard-Key"] = secret
    try:
        from agent_identity import get_or_create_agent_id

        aid = (get_or_create_agent_id() or "").strip()
        if aid:
            headers["X-Gateway-Agent-Id"] = aid
    except Exception:
        pass
    if extra:
        headers.update(extra)
    return headers


def _is_transient_http_error(exc: BaseException) -> bool:
    msg = str(exc or "").lower()
    return any(
        token in msg
        for token in (
            "timed out",
            "timeout",
            "temporarily unavailable",
            "connection reset",
            "connection refused",
            "broken pipe",
            "network is unreachable",
            "errno 51",
            "errno 50",
            "errno 64",
            "nodename nor servname",
            "name or service not known",
            "temporary failure in name resolution",
            "10054",
            "10060",
            "10061",
        )
    )


# Transient backend blips must not flood gateway_guard.log (Errno 61 spam).
_http_warn_lock = __import__("threading").Lock()
_http_warn_last: dict[str, float] = {}
_HTTP_WARN_GAP_SEC = 60.0


def _log_http_warning(kind: str, message: str) -> None:
    """At most one WARNING per kind per minute — Guard log stays clean."""
    now = time.time()
    key = (kind or "http")[:120]
    with _http_warn_lock:
        prev = float(_http_warn_last.get(key) or 0.0)
        if now - prev < _HTTP_WARN_GAP_SEC:
            return
        _http_warn_last[key] = now
    print(message, flush=True)


def _is_empty_log_row(url: str, payload: dict | None) -> bool:
    """A Prompt Log write with no prompt text, no file and no image (never a useful row)."""
    if not isinstance(payload, dict) or not url.rstrip("/").endswith("/api/browser-ai/intercept"):
        return False
    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    if meta.get("evaluation_only"):
        return False
    if str(payload.get("prompt") or "").strip():
        return False
    if payload.get("upload_images") or meta.get("file_name") or meta.get("upload_scan"):
        return False
    return True


def _http_json(
    method: str,
    url: str,
    payload: dict | None = None,
    timeout: int = _DEFAULT_TIMEOUT,
    *,
    max_attempts: int | None = None,
) -> tuple[int, dict | None]:
    if _is_empty_log_row(url, payload):
        # No empty rows in Prompt Logs.
        return 200, {"status": "skipped", "allowed": True, "action": "Allowed", "reason": "empty prompt"}
    data = None
    headers = _guard_headers()
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    attempts = _MAX_ATTEMPTS if max_attempts is None else max(1, int(max_attempts))
    last_err: BaseException | None = None
    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with _DIRECT_OPENER.open(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                try:
                    return resp.status, json.loads(body) if body else {}
                except Exception:
                    return resp.status, None
        except urllib.error.HTTPError as e:
            try:
                body = e.read().decode("utf-8", errors="replace")
                parsed = json.loads(body) if body else None
            except Exception:
                parsed = None
            return e.code, parsed
        except Exception as e:
            last_err = e
            if attempt < attempts and _is_transient_http_error(e):
                time.sleep(0.15 * attempt)
                continue
            _log_http_warning(
                f"{method}:{url}",
                f"[Gateway Guard WARNING] HTTP {method} {url} failed: {e}",
            )
            return 0, None
    if last_err is not None:
        _log_http_warning(
            f"{method}:{url}",
            f"[Gateway Guard WARNING] HTTP {method} {url} failed: {last_err}",
        )
    return 0, None


def _http_get_text(
    url: str,
    accept: str,
    timeout: int = _DEFAULT_TIMEOUT,
    *,
    quiet: bool = False,
) -> str | None:
    """GET text. Set quiet=True for optional endpoints (e.g. target-apps on older backends)."""
    last_err: BaseException | None = None
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            req = urllib.request.Request(url, headers=_guard_headers({"Accept": accept}))
            with _DIRECT_OPENER.open(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                low = body.lstrip().lower()
                if low.startswith("<!doctype") or low.startswith("<html"):
                    if not quiet:
                        print(
                            f"[Gateway Guard WARNING] Got HTML instead of API from {url} "
                            "(backend missing Browser AI routes)."
                        )
                    return None
                return body
        except Exception as e:
            last_err = e
            # Older production builds may not expose optional routes yet (404).
            if quiet and isinstance(e, urllib.error.HTTPError) and e.code in (404, 401, 403):
                return None
            if attempt < _MAX_ATTEMPTS and _is_transient_http_error(e):
                time.sleep(0.15 * attempt)
                continue
            if not quiet:
                _log_http_warning(
                    f"GET:{url}",
                    f"[Gateway Guard WARNING] HTTP get failed {url}: {e}",
                )
            return None
    if last_err is not None and not quiet:
        _log_http_warning(
            f"GET:{url}",
            f"[Gateway Guard WARNING] HTTP get failed {url}: {last_err}",
        )
    return None
