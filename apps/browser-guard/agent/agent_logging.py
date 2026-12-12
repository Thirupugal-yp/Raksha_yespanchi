"""Logging, single-instance guard, and resource path helpers."""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback

from guard_platform import data_dir, ensure_single_instance as platform_ensure_single_instance


# ── Log size control ────────────────────────────────────────────────────────
# macOS flags processes that dirty >2 GB/day (disk-write diagnostic kills/reports
# them), and an unbounded gateway_guard.log grew past 60 MB. Rotate in place
# (copy + truncate) so every process appending to the same file stays valid.
LOG_MAX_BYTES = int(os.environ.get("GATEWAY_LOG_MAX_BYTES") or 8 * 1024 * 1024)
LOG_BACKUPS = 2
_CHECK_EVERY_BYTES = 256 * 1024

# Benign lines emitted by mitmproxy/asyncio when a client or upstream closes first.
# They are not failures of Guard, only noise that hid real errors in the log.
_NOISE_SUBSTRINGS = (
    "RECV_PING in state ConnectionState.CLOSED",
    "WebSocket Error: ABNORMAL_CLOSURE",
    "Received WebSocket ping from",
    "Received WebSocket pong from",
)

# Employee-facing Guard log must stay clean: never surface WARNING / Traceback /
# Exception spam. Set GATEWAY_LOG_VERBOSE=1 to see everything. Support detail
# still lands in gateway_guard_debug.log (rate-limited).
_ERRORISH_MARKERS = (
    "[Gateway Guard WARNING]",
    "[Gateway Proxy WARNING]",
    "Traceback (most recent call last)",
    "\nTraceback (most recent call last)",
)
_debug_lock = threading.Lock()
_debug_last: dict[str, float] = {}
_DEBUG_GAP_SEC = 120.0
_dropping_traceback = False


def _debug_path() -> str:
    return os.path.join(data_dir(), "gateway_guard_debug.log")


def _write_debug(text: str) -> None:
    """Rate-limited support log — never shown as Guard errors to the employee."""
    key = (text or "").strip()[:160]
    if not key:
        return
    now = time.time()
    with _debug_lock:
        prev = float(_debug_last.get(key) or 0.0)
        if now - prev < _DEBUG_GAP_SEC:
            return
        _debug_last[key] = now
        if len(_debug_last) > 400:
            cutoff = now - _DEBUG_GAP_SEC
            for k in [k for k, ts in _debug_last.items() if ts < cutoff]:
                _debug_last.pop(k, None)
    try:
        path = _debug_path()
        rotate_in_place(path)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text if text.endswith("\n") else text + "\n")
    except Exception:
        pass


def _is_noise(text: str) -> bool:
    global _dropping_traceback
    if os.environ.get("GATEWAY_LOG_VERBOSE") == "1":
        _dropping_traceback = False
        return False
    if not text:
        return False
    # Drop full exception stacks from the main Guard log.
    if "Traceback (most recent call last)" in text:
        _dropping_traceback = True
        _write_debug(text)
        return True
    if _dropping_traceback:
        s = text.lstrip()
        if (
            s.startswith("File ")
            or s.startswith("file ")
            or (s[:1].isupper() and "Error" in s[:80])
            or (s[:1].isupper() and "Exception" in s[:80])
            or text.startswith("  ")
            or text.startswith("\t")
            or text.strip() == ""
        ):
            _write_debug(text)
            if text.endswith("\n") and not (
                s.startswith("File ") or text.startswith("  ") or text.startswith("\t")
            ):
                # End of stack when a non-indented non-File line arrives after Error line.
                if ("Error" in s[:120] or "Exception" in s[:120]) and not s.startswith("File "):
                    _dropping_traceback = False
            return True
        _dropping_traceback = False
    if any(m in text for m in _ERRORISH_MARKERS):
        _write_debug(text)
        return True
    # Mitmproxy / urllib noise that looks like an error to employees.
    low = text.lower()
    if "error during " in low or "exception in " in low:
        _write_debug(text)
        return True
    return any(s in text for s in _NOISE_SUBSTRINGS)


def rotate_in_place(path: str, max_bytes: int = LOG_MAX_BYTES, backups: int = LOG_BACKUPS) -> bool:
    """copy-truncate rotation. Returns True when a rotation happened."""
    import shutil

    try:
        if os.path.getsize(path) <= max_bytes:
            return False
    except OSError:
        return False
    try:
        for i in range(backups, 1, -1):
            src = f"{path}.{i - 1}"
            if os.path.exists(src):
                os.replace(src, f"{path}.{i}")
        shutil.copyfile(path, f"{path}.1")
        with open(path, "r+b") as f:
            f.truncate(0)
        return True
    except OSError:
        return False


class _Tee:
    """File-like stdout/stderr. mitmdump calls isatty(); missing it kills the proxy."""

    closed = False
    errors = "replace"
    name = "<gateway-guard-log>"
    mode = "w"

    def __init__(self, stream, log_file, log_path: str | None = None):
        self._stream = stream
        self._log = log_file
        self._log_path = log_path
        self._since_check = 0
        self._drop_newline = False
        self.encoding = getattr(stream, "encoding", None) or "utf-8"

    def _maybe_rotate(self, n: int) -> None:
        self._since_check += n
        if self._since_check < _CHECK_EVERY_BYTES:
            return
        self._since_check = 0
        # Our own log file.
        if self._log_path:
            rotate_in_place(self._log_path)
        # launchd redirects stdout/stderr to launchd.{out,err}.log (append mode):
        # truncating the open descriptor is safe and keeps it bounded.
        try:
            if self._stream is not None and not self._stream.isatty():
                fd = self._stream.fileno()
                if os.fstat(fd).st_size > LOG_MAX_BYTES:
                    os.ftruncate(fd, 0)
        except Exception:
            pass

    def write(self, data):
        if data is None:
            return 0
        n = len(data)
        try:
            text = data if isinstance(data, str) else data.decode("utf-8", "replace")
        except Exception:
            text = ""
        # Drop benign noise (and the lone "\n" print() writes after it).
        if self._drop_newline and text == "\n":
            self._drop_newline = False
            return n
        self._drop_newline = False
        if text and _is_noise(text):
            self._drop_newline = not text.endswith("\n")
            return n
        try:
            if self._stream is not None:
                self._stream.write(data)
                self._stream.flush()
        except Exception:
            pass
        try:
            self._log.write(data)
            self._log.flush()
        except Exception:
            pass
        self._maybe_rotate(n)
        return n

    def flush(self):
        try:
            if self._stream is not None:
                self._stream.flush()
        except Exception:
            pass
        try:
            self._log.flush()
        except Exception:
            pass

    def isatty(self) -> bool:
        return False

    def readable(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def fileno(self):
        raise OSError(9, "Tee has no fileno")

    def reconfigure(self, *args, **kwargs):
        fn = getattr(self._stream, "reconfigure", None)
        if callable(fn):
            return fn(*args, **kwargs)
        return None


def _install_quiet_excepthook() -> None:
    """Uncaught exceptions must not dump Traceback into the employee Guard log."""
    if os.environ.get("GATEWAY_LOG_VERBOSE") == "1":
        return

    def _hook(exc_type, exc, tb) -> None:
        try:
            msg = "".join(traceback.format_exception(exc_type, exc, tb))
            _write_debug(msg)
        except Exception:
            pass

    sys.excepthook = _hook
    try:
        if hasattr(threading, "excepthook"):
            def _thread_hook(args) -> None:  # type: ignore[no-untyped-def]
                try:
                    msg = "".join(
                        traceback.format_exception(
                            args.exc_type, args.exc_value, args.exc_traceback
                        )
                    )
                    _write_debug(msg)
                except Exception:
                    pass

            threading.excepthook = _thread_hook  # type: ignore[assignment]
    except Exception:
        pass


def setup_file_logging() -> str:
    log_path = os.path.join(data_dir(), "gateway_guard.log")
    rotate_in_place(log_path)  # start each run with a bounded file
    for name in ("launchd.out.log", "launchd.err.log"):
        rotate_in_place(os.path.join(data_dir(), name))
    log_f = open(log_path, "a", encoding="utf-8", buffering=1)
    sys.stdout = _Tee(sys.stdout, log_f, log_path)
    sys.stderr = _Tee(sys.stderr, log_f, log_path)
    _install_quiet_excepthook()
    return log_path


def ensure_single_instance() -> bool:
    return platform_ensure_single_instance()


def get_resource_path(relative_path: str) -> str:
    if hasattr(sys, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), relative_path)
