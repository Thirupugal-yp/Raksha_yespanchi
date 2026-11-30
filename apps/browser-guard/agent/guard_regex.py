"""Guard Rule regex engine — ONE implementation shared by the agent, the MitM proxy and
(translated 1:1 in) the browser extension.

- guard_regex_portable(): Go RE2 syntax -> Python/RE2 syntax (flags, named groups, \\Q..\\E, \\z, anchors)
- compile_guard_regex(): google-re2 when it accepts the pattern (linear time, no ReDoS),
  otherwise Python `re` wrapped in a per-call time budget.
- rule_hit(): True only for a NON-EMPTY match (a zero-width rule such as ^, \\b or (foo)?
  must never block every prompt), with the digit-token exemption (#123, &123, 0x123).

Keep the translation identical to extension/page_hook.js compileRegex.
"""
from __future__ import annotations

import re
import threading

try:
    import re2 as _google_re2
    _HAS_RE2 = True
except ImportError:
    _google_re2 = None
    _HAS_RE2 = False

# --- Guard Rule regex: one translation for agent, MitM proxy and extension ----------
# Rules are saved on the server as Go RE2. Python `re` and browser JS read some RE2
# syntax differently (mid-pattern (?i), (?s), (?P<n>), \z, \Q..\E) — a new rule used to
# block in one place and be silently skipped or throw in another. All three engines
# now run the same translation (keep identical to page_hook.js compileRegex).
_GUARD_FLAG_GROUP_RE = re.compile(r"\(\?([imsU]*)(?:-([imsU]*))?(\)|:)")
_GUARD_NAMED_GROUP_RE = re.compile(r"\(\?P?<([A-Za-z_][A-Za-z0-9_]*)>")
_GUARD_WORD_EDGE_L = r"(?<![0-9A-Za-z_])"
_GUARD_WORD_EDGE_R = r"(?![0-9A-Za-z_])"


def _guard_regex_portable(raw: str) -> tuple[str, set[str]]:
    """RE2 pattern → (Python pattern, flags subset of {'m','s'}). IGNORECASE is always on."""
    p = (raw or "").strip()
    flags: set[str] = set()
    out: list[str] = []
    i, n = 0, len(p)
    in_class = False
    class_open_at = -1
    while i < n:
        c = p[i]
        if c == "\\" and i + 1 < n:
            nx = p[i + 1]
            if not in_class and nx == "Q":
                j = p.find("\\E", i + 2)
                lit = p[i + 2:] if j < 0 else p[i + 2:j]
                out.append(re.escape(lit))
                i = n if j < 0 else j + 2
                continue
            if not in_class and nx == "z":
                out.append(r"\Z")
                i += 2
                continue
            out.append(p[i:i + 2])
            i += 2
            continue
        if in_class:
            # ']' right after '[' or '[^' is a literal member, not the end.
            if c == "]" and i != class_open_at:
                in_class = False
            out.append(c)
            i += 1
            continue
        if c == "[":
            in_class = True
            class_open_at = i + 1
            if i + 1 < n and p[i + 1] == "^":
                class_open_at = i + 2
            out.append(c)
            i += 1
            continue
        if c == "(" and p.startswith("(?", i):
            m = _GUARD_FLAG_GROUP_RE.match(p, i)
            if m:
                flags.update(ch for ch in (m.group(1) or "") if ch in "ms")
                if m.group(3) == ":":
                    out.append("(?:")
                i = m.end()
                continue
            m = _GUARD_NAMED_GROUP_RE.match(p, i)
            if m:
                out.append(f"(?P<{m.group(1)}>")
                i = m.end()
                continue
        out.append(c)
        i += 1
    body = "".join(out)
    return _guard_normalize_anchors(body), flags


def _guard_anchor_positions(body: str) -> list[int]:
    """Indexes of unescaped ^ / $ outside character classes."""
    pos: list[int] = []
    i, n = 0, len(body)
    in_class = False
    class_open_at = -1
    while i < n:
        c = body[i]
        if c == "\\":
            i += 2
            continue
        if in_class:
            if c == "]" and i != class_open_at:
                in_class = False
        elif c == "[":
            in_class = True
            class_open_at = i + 2 if i + 1 < n and body[i + 1] == "^" else i + 1
        elif c in "^$":
            pos.append(i)
        i += 1
    return pos


def _guard_normalize_anchors(body: str) -> str:
    """DLP scans whole prompts/files: ^X$ / ^X / X$ mean "X as its own token", not
    "the entire prompt". Word-edge lookarounds (not \\b) so ^\\+91… still matches."""
    if len(body) < 2:
        return body
    pos = _guard_anchor_positions(body)
    starts = 0 in pos
    ends = (len(body) - 1) in pos
    if not (starts or ends):
        return body
    inner = [x for x in pos if not (starts and x == 0) and not (ends and x == len(body) - 1)]
    if inner:
        return body  # complex anchoring (alternation of anchored parts) — keep as written
    core = body[1 if starts else 0: len(body) - 1 if ends else len(body)]
    if not core:
        return body
    return (
        (_GUARD_WORD_EDGE_L if starts else "")
        + "(?:" + core + ")"
        + (_GUARD_WORD_EDGE_R if ends else "")
    )


# RE2 has no lookaround and no \Z — those shapes (anchored / word-edge rules) go to the
# guarded Python engine directly, so RE2 never prints a parse error for a valid rule.
_RE2_UNSUPPORTED = re.compile(r"\(\?<?[=!]|\\Z")
# Unicode classes (\p{L}) are RE2-only syntax; Python `re` rejects them.
_UNICODE_CLASS = re.compile(r"\\[pP]\{")


def compile_guard_regex(pattern: str):
    """Admin Guard Rule regex -> compiled matcher (identical translation everywhere).

    Order: Python `re` validates the pattern (so an invalid rule fails quietly with one
    exception, no RE2 log noise). Then google-re2 is used when it supports the syntax
    (linear time — no ReDoS). Otherwise the Python matcher runs under a time budget."""
    p, extra = _guard_regex_portable(pattern)
    inline = "".join(sorted(extra))

    flags = re.IGNORECASE | re.ASCII  # ASCII classes: \b \w \d behave like Go RE2 and JS
    if "m" in extra:
        flags |= re.MULTILINE
    if "s" in extra:
        flags |= re.DOTALL
    py_err = None
    compiled = None
    try:
        compiled = re.compile(p, flags)
    except re.error as e:
        py_err = e

    if _HAS_RE2 and not _RE2_UNSUPPORTED.search(p) and (compiled is not None or _UNICODE_CLASS.search(p)):
        try:
            # google-re2 has no IGNORECASE constant — inline (?i) is the same thing.
            return _google_re2.compile("(?i" + inline + ")" + p)
        except Exception:
            pass

    if compiled is None:
        raise py_err  # invalid rule: caller skips it and logs once
    # Python `re` can backtrack exponentially ((a+)+$ ...) and freeze the whole proxy.
    # Every match through this wrapper is time-boxed.
    return _GuardedRegex(compiled, bool(_GUARD_RISKY_RE.search(p)))


# Nested unbounded quantifier — the classic catastrophic-backtracking shape: (a+)+ (.*)* (x+x+)+ …
_GUARD_RISKY_RE = re.compile(r"\((?:[^()\\]|\\.)*(?:[+*]|\{\d+,\})(?:[^()\\]|\\.)*\)(?:[+*]|\{\d+,\})")
_GUARD_MATCH_BUDGET_S = 0.4


class _GuardTimeout(Exception):
    pass


class _GuardedRegex:
    """Python `re` wrapper with a hard time budget per call (main thread: SIGALRM, which
    CPython's regex engine honours). Where no timer is possible (worker thread / Windows)
    a pattern shaped like (a+)+ is NOT run at all — one bad rule must never stall every
    prompt. A rule that times out is disabled until the next rule refresh builds it anew."""

    def __init__(self, rx, risky: bool):
        self._rx = rx
        self._risky = risky
        self._dead = False

    @property
    def pattern(self):
        return self._rx.pattern

    def _timer_ok(self) -> bool:
        try:
            import signal
            return hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread()
        except Exception:
            return False

    def _call(self, name, *a, **k):
        fn = getattr(self._rx, name)
        if self._dead:
            return [] if name in ("finditer", "findall") else (None if name != "sub" else a[1] if len(a) > 1 else "")
        timed = self._timer_ok()
        if not timed and self._risky:
            self._dead = True
            print(f"[Gateway Proxy] WARNING: rule regex skipped (backtracking risk, no timer): {self._rx.pattern[:60]}")
            return self._call(name, *a, **k)
        def _mat(res):
            return list(res) if hasattr(res, "__next__") else res
        if not timed:
            return _mat(fn(*a, **k))
        import signal

        def _on_alarm(signum, frame):
            raise _GuardTimeout()

        old_handler = signal.signal(signal.SIGALRM, _on_alarm)
        old_timer = signal.setitimer(signal.ITIMER_REAL, _GUARD_MATCH_BUDGET_S)
        try:
            return _mat(fn(*a, **k))
        except _GuardTimeout:
            self._dead = True
            print(f"[Gateway Proxy] WARNING: rule regex took >{_GUARD_MATCH_BUDGET_S}s — disabled "
                  f"(catastrophic backtracking): {self._rx.pattern[:60]}")
            return self._call(name, *a, **k)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old_handler)
            if old_timer and old_timer[0] > 0:
                signal.setitimer(signal.ITIMER_REAL, old_timer[0], old_timer[1])

    def search(self, *a, **k):
        return self._call("search", *a, **k)

    def match(self, *a, **k):
        return self._call("match", *a, **k)

    def finditer(self, *a, **k):
        return iter(self._call("finditer", *a, **k))

    def findall(self, *a, **k):
        return self._call("findall", *a, **k)

    def sub(self, repl, text, *a, **k):
        return self._call("sub", repl, text, *a, **k)


def rule_hit(rx, text: str) -> bool:
    """True when `rx` has a non-empty, non-exempt match in `text`."""
    if rx is None or not text:
        return False
    try:
        for m in rx.finditer(text):
            tok = m.group(0)
            if not tok:
                continue  # zero-width match is not a hit
            if tok.isdigit():
                start = m.start()
                if start > 0 and text[start - 1] in ("#", "&"):
                    continue
                if start >= 2 and text[start - 2:start].lower() == "0x":
                    continue
            return True
        return False
    except Exception as e:
        print(f"[Gateway Guard] Rule evaluation failed: {e}")
        return False
