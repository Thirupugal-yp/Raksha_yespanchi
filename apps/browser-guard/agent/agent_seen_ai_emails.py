"""Persist AI-site login emails scraped by the extension / desktop guard.

Primary Guard contact email stays separate. These addresses power Agents →
Email → Secondary (and Prompt Log metadata when attached to a check).
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any

from agent_config import data_dir

_FILE = "seen_ai_emails.json"
_lock = threading.Lock()
_MAX = 64


def _path() -> str:
    return os.path.join(data_dir(), _FILE)


def _normalize_email(raw: str) -> str:
    em = (raw or "").strip().lower()
    if "@" not in em or len(em) < 5 or len(em) > 120:
        return ""
    if em.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".css", ".js")):
        return ""
    return em


def remember_ai_session_email(email: str, platform: str = "") -> None:
    """Record one AI login email (ChatGPT/Claude/… session). Never raises."""
    em = _normalize_email(email)
    if not em:
        return
    plat = (platform or "").strip().lower()[:64]
    now = time.time()
    try:
        with _lock:
            rows: list[dict[str, Any]] = []
            p = _path()
            if os.path.isfile(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, list):
                        rows = [r for r in data if isinstance(r, dict)]
                except Exception:
                    rows = []
            found = False
            for r in rows:
                if _normalize_email(str(r.get("email") or "")) == em:
                    r["email"] = em
                    r["last_seen"] = now
                    if plat:
                        r["platform"] = plat
                    found = True
                    break
            if not found:
                rows.append({"email": em, "platform": plat, "last_seen": now})
            rows.sort(key=lambda r: float(r.get("last_seen") or 0), reverse=True)
            rows = rows[:_MAX]
            os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(rows, f)
    except Exception:
        pass


def snapshot() -> list[dict[str, str]]:
    """Heartbeat payload: [{email, platform, last_seen_at}, …]."""
    out: list[dict[str, str]] = []
    try:
        with _lock:
            p = _path()
            if not os.path.isfile(p):
                return []
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
        if not isinstance(data, list):
            return []
        for r in data:
            if not isinstance(r, dict):
                continue
            em = _normalize_email(str(r.get("email") or ""))
            if not em:
                continue
            item: dict[str, str] = {"email": em}
            plat = str(r.get("platform") or "").strip()
            if plat:
                item["platform"] = plat
            try:
                ts = float(r.get("last_seen") or 0)
            except Exception:
                ts = 0.0
            if ts > 0:
                item["last_seen_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))
            out.append(item)
    except Exception:
        return []
    return out
