"""Per-file extract/check progress for browser extension + desktop EXE UI.

Stages map to percent so users can see whether extract is fast or slow:
  queued → reading → extracting → rules → done
"""

from __future__ import annotations

import threading
import time
from typing import Any

_lock = threading.RLock()
# key (lower name) -> progress row
_rows: dict[str, dict[str, Any]] = {}
_pulses: dict[str, threading.Event] = {}


def _key(name: str) -> str:
    return (name or "").strip().lower() or "_unnamed_"


def set_progress(name: str, percent: int, stage: str = "") -> None:
    """Update one file's progress (0–100). Safe from any thread."""
    k = _key(name)
    pct = max(0, min(100, int(percent)))
    with _lock:
        row = _rows.get(k) or {"name": (name or "").strip() or "file", "percent": 0, "stage": ""}
        row["name"] = (name or "").strip() or row.get("name") or "file"
        # Never move backwards except when resetting near start.
        if pct >= int(row.get("percent") or 0) or pct <= 5:
            row["percent"] = pct
        if stage:
            row["stage"] = stage
        row["updated"] = time.time()
        _rows[k] = row


def begin(name: str) -> None:
    set_progress(name, 5, "queued")
    _start_pulse(name)


def mark_reading(name: str) -> None:
    set_progress(name, 15, "reading")


def mark_extracting(name: str) -> None:
    set_progress(name, 30, "extracting")


def mark_extract_done(name: str) -> None:
    _stop_pulse(name)
    # Do not park forever at 80% — climb toward rules quickly so UI never looks stuck.
    set_progress(name, 85, "extracted")


def mark_rules(name: str) -> None:
    _stop_pulse(name)
    set_progress(name, 95, "rules")


def finish(name: str, ok: bool = True) -> None:
    _stop_pulse(name)
    set_progress(name, 100, "done" if ok else "failed")
    # Brief 100%, then drop so chip % clears.
    def _drop() -> None:
        time.sleep(0.8)
        clear(name)

    threading.Thread(target=_drop, name="file-progress-drop", daemon=True).start()


def clear(name: str) -> None:
    k = _key(name)
    _stop_pulse(name)
    with _lock:
        _rows.pop(k, None)


def clear_all() -> None:
    with _lock:
        keys = list(_rows.keys())
    for k in keys:
        clear(k)


def snapshot() -> list[dict[str, Any]]:
    """Active progress rows for UI /extension/file-progress."""
    now = time.time()
    with _lock:
        out = []
        stale = []
        for k, row in _rows.items():
            age = now - float(row.get("updated") or 0)
            if age > 120:
                stale.append(k)
                continue
            out.append(
                {
                    "name": str(row.get("name") or k),
                    "percent": int(row.get("percent") or 0),
                    "stage": str(row.get("stage") or ""),
                }
            )
        for k in stale:
            _rows.pop(k, None)
            _stop_pulse(k)
    out.sort(key=lambda r: str(r.get("name") or "").lower())
    return out


def format_progress_text() -> str:
    rows = snapshot()
    if not rows:
        return ""
    lines = ["Processing file(s):"]
    for r in rows:
        nm = str(r.get("name") or "file")
        pct = int(r.get("percent") or 0)
        stage = str(r.get("stage") or "processing")
        lines.append(f"  • {nm} — {pct}% ({stage})")
    return "\n".join(lines)


def _start_pulse(name: str) -> None:
    """While extract runs, slowly climb toward 85% so slow OCR is visible."""
    k = _key(name)
    with _lock:
        if k in _pulses and not _pulses[k].is_set():
            return
        stop = threading.Event()
        _pulses[k] = stop

    def _run() -> None:
        # Cap pulse so "rules" / finish can still jump ahead.
        while not stop.wait(0.45):
            with _lock:
                row = _rows.get(k)
                if not row:
                    break
                cur = int(row.get("percent") or 0)
                stage = str(row.get("stage") or "")
                if cur >= 100 or stage in ("done", "failed", "rules"):
                    break
                if cur < 85:
                    # Faster early, slower near the top (feels like real extract).
                    step = 6 if cur < 40 else (3 if cur < 70 else 1)
                    row["percent"] = min(85, cur + step)
                    if not stage or stage in ("queued", "reading"):
                        row["stage"] = "extracting"
                    row["updated"] = time.time()

    threading.Thread(target=_run, name=f"file-progress-pulse-{k[:24]}", daemon=True).start()


def _stop_pulse(name: str) -> None:
    k = _key(name)
    with _lock:
        stop = _pulses.pop(k, None)
    if stop:
        stop.set()
