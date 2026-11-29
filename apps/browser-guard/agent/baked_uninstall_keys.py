"""SHA-256 uninstall key hashes baked into the Guard EXE at build time.

Plaintext keys are NEVER stored here — only hashes — so offline uninstall can
verify the company (common) key and (optionally) a build-time daily key when
the backend is unreachable and no heartbeat cache exists yet.

Filled by installer/bake_uninstall_keys.py during build_all / build_agent.
Admin website key changes update agents via heartbeat cache; until then the
baked common hash remains the offline fallback.
"""

from __future__ import annotations

# Filled at build time (hex SHA-256 of trimmed plaintext). Empty = not baked.
BAKED_COMMON_KEY_HASH = "21aa9e5a7b7bcb8ce51ab1f3a2ba2f74059909d03f15a44e32caadc3bbed930e"
BAKED_DAILY_KEY_HASH = "4f44aa128b4632b7807fb1b1c965cb0c6faa3f2a49b56fc2d12690d81b9edf59"
BAKED_AT = "2026-11-29T10:03:24Z"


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
    payload: dict = {}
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
