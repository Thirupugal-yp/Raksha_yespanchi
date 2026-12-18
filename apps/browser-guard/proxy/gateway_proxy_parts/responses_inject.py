# Part of Gateway browser_ai_proxy — loaded via browser_ai_proxy.py into one shared namespace.
# Do not import this file directly.
import asyncio
import base64
import json
import re
import time
import urllib
import urllib.parse
import uuid

try:
    from mitmproxy import http
except Exception:
    class _MockResponse:
        @classmethod
        def make(cls, status_code=200, content=b"", headers=None):
            resp = cls()
            resp.status_code = status_code
            resp.content = content if isinstance(content, (bytes, bytearray)) else (content or "").encode("utf-8")
            resp.headers = headers or {}
            return resp
    class _MockHttp:
        Response = _MockResponse
        HTTPFlow = object
    http = _MockHttp

try:
    from config_caches_rules import (
        detect_target,
        get_guard_rules,
        _cached_rules,
        _cached_rule_catalog,
    )
except Exception:
    detect_target = lambda *args, **kwargs: (False, args[0] if args else "", "")
    get_guard_rules = lambda *args, **kwargs: []
    _cached_rules = []
    _cached_rule_catalog = {}

try:
    from helpers_prompts import (
        is_batchexecute_chat_submit,
        _path_looks_like_upload,
        _is_anthropic_messages_api_shape,
        _completion_turn_shape,
        is_event_send_chat_submit,
        is_rest_sse_ask_submit,
        websocket_frame_text,
    )
except Exception:
    is_batchexecute_chat_submit = lambda p, b: ("batchexecute" in (p or "").lower() or "streamgenerate" in (p or "").lower())
    _path_looks_like_upload = lambda p: any(x in (p or "").lower() for x in ("/upload", "/files", "/attachment", "/convert_document"))
    _completion_turn_shape = lambda p, b: ("chat_conversations" in (p or "").lower() and "completion" in (p or "").lower())
    _is_anthropic_messages_api_shape = lambda p, b: any(x in (p or "").lower() for x in ("claude", "anthropic", "messages"))
    is_event_send_chat_submit = lambda p, b: any(x in (p or "").lower() for x in ("eventsend", "chathub", "sydney", "signalr"))
    is_rest_sse_ask_submit = lambda p, b: any(x in (p or "").lower() for x in ("perplexity", "ask", "query"))
    websocket_frame_text = lambda m: getattr(m, "text", "") or ""

try:
    from config_caches_rules import is_guard_extension_active
except Exception:
    is_guard_extension_active = lambda: False

# Guard-only (extension Off): only these sites get Guard's in-page reply bubble.
# Every other browser site is still enforced, but the user is told via OS notification.
_INPAGE_UI_HOSTS = ("chatgpt.com", "openai.com", "claude.ai", "anthropic.com")
_INPAGE_UI_PLATFORM_MARKERS = ("chatgpt", "openai", "claude", "anthropic")


def guard_inpage_ui_allowed(host: str) -> bool:
    """May Guard paint its block/warn message inside this page? (Windows + macOS same)

    True  → extension On (it owns the page UI), ChatGPT / Claude, or a desktop AI app.
    False → any other browser website while only Guard runs: notification only.
    """
    h = (host or "").lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    if any(h == d or h.endswith("." + d) for d in _INPAGE_UI_HOSTS):
        return True
    plat_l = ""
    canon = h
    try:
        _hit, _canon, _plat = detect_target(h)
        plat_l = (_plat or "").lower()
        canon = (_canon or h).lower()
    except Exception:
        pass
    if any(m in plat_l for m in _INPAGE_UI_PLATFORM_MARKERS):
        return True
    try:
        if is_guard_extension_active():
            return True
    except Exception:
        pass
    try:
        _ccm = globals().get("classify_client_monitor")
        if not callable(_ccm):
            from extract_office_backend import classify_client_monitor as _ccm
        if _ccm(canon) == "app":
            return True
    except Exception:
        pass
    return False


# ── Guard-only "clear the type box on block" page helper ───────────────────────────
# Injected (by the proxy) into HTML pages of Target sites other than ChatGPT/Claude.
# It does nothing until Guard answers a Send with its own block reply
# (X-Gateway-Blocked header, HTTP 400): then it empties the composer the user just
# sent from — like a normal send — while the OS popup says why. Some sites (Perplexity)
# put the text back after a failed send, so it clears again a few times.
GUARD_CLEAR_JS = r"""(function(){
  try { if (window.__ypRakshaClear) return; window.__ypRakshaClear = true; } catch (e) { return; }
  var last = null;
  // Guard's block reply sets the cookie __yp_rk_block=<ms>. Watching document.cookie
  // works however the site sends (own fetch copy, worker, Service Worker) — no
  // network request of our own (a Service Worker answered those with its 404 shell).
  var pollTimer = null, sentAt = 0, handled = 0;
  function blockCookie(){
    var m = document.cookie.match(/(?:^|;\s*)__yp_rk_block=(\d+)/);
    return m ? parseInt(m[1], 10) : 0;
  }
  function armPoll(){
    sentAt = Date.now();
    var tries = 0;
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(function(){
      if (++tries > 40) { clearInterval(pollTimer); pollTimer = null; return; }
      var at = blockCookie();
      if (at && at >= sentAt - 1500 && at > handled) {
        handled = at; clearInterval(pollTimer); pollTimer = null; onBlocked();
      }
    }, 200);
  }
  document.addEventListener('keydown', function(e){
    if (e.key === 'Enter' && !e.shiftKey && editable(e.target)) armPoll();
  }, true);
  document.addEventListener('click', function(e){
    var b = e.target && e.target.closest && e.target.closest('button,[role="button"]');
    if (b && last) armPoll();
  }, true);
  function editable(el){
    if (!el || el.nodeType !== 1) return null;
    var t = el.closest && el.closest('textarea,input[type="text"],input:not([type]),[contenteditable="true"],[contenteditable=""],[role="textbox"]');
    return t || null;
  }
  function remember(e){ var t = editable(e && e.target) || editable(document.activeElement); if (t) last = t; }
  document.addEventListener('focusin', remember, true);
  document.addEventListener('input', remember, true);
  document.addEventListener('keydown', function(e){ if (e.key === 'Enter') remember(e); }, true);
  document.addEventListener('pointerdown', function(){ var t = editable(document.activeElement); if (t) last = t; }, true);
  function clearBox(){
    var el = (last && last.isConnected) ? last : editable(document.activeElement);
    if (!el) return;
    try {
      if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') {
        var proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        var setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
        if (!el.value) return;
        setter.call(el, '');
        el.dispatchEvent(new Event('input', { bubbles: true }));
      } else {
        var txt = function(){ return (el.textContent || '').trim(); };
        if (!txt()) return;
        // 1) Lexical (Perplexity, …): its own API — it ignores execCommand.
        var ed = el.__lexicalEditor;
        if (ed && ed.getEditorState && ed.parseEditorState) {
          try {
            var st = ed.getEditorState().toJSON();
            st.root.children = [{ children: [], direction: null, format: '', indent: 0, type: 'paragraph', version: 1 }];
            ed.setEditorState(ed.parseEditorState(st));
          } catch (e) {}
          if (!txt()) return;
        }
        el.focus();
        var sel = window.getSelection(); var r = document.createRange();
        r.selectNodeContents(el); sel.removeAllRanges(); sel.addRange(r);
        // 2) Editors driven by beforeinput (Lexical, Slate, …).
        el.dispatchEvent(new InputEvent('beforeinput', { bubbles: true, cancelable: true, inputType: 'deleteContentBackward' }));
        if (!txt()) return;
        // 3) ProseMirror / plain contenteditable.
        r = document.createRange(); r.selectNodeContents(el); sel.removeAllRanges(); sel.addRange(r);
        document.execCommand('delete');
        if (txt()) { el.innerHTML = ''; }
        el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'deleteContentBackward' }));
      }
    } catch (e) {}
  }
  function onBlocked(){ [0, 60, 300, 900, 1800, 3000, 5000].forEach(function(ms){ setTimeout(clearBox, ms); }); }
  function isBlock(status, hdr){ return (status === 400 || status === 403) && !!hdr; }
  try {
    var of = window.fetch;
    if (typeof of === 'function') {
      window.fetch = function(){
        var p = of.apply(this, arguments);
        try { p.then(function(r){ try { if (isBlock(r.status, r.headers.get('x-gateway-blocked'))) onBlocked(); } catch (e) {} }, function(){}); } catch (e) {}
        return p;
      };
    }
  } catch (e) {}
  try {
    var oo = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.send = function(){
      var x = this;
      try { x.addEventListener('load', function(){ try { if (isBlock(x.status, x.getResponseHeader('x-gateway-blocked'))) onBlocked(); } catch (e) {} }); } catch (e) {}
      return oo.apply(this, arguments);
    };
  } catch (e) {}
})();"""


def _set_block_cookie(flow: http.HTTPFlow, host: str) -> None:
    """Short-lived, script-readable marker the page helper watches (__yp_rk_block=<ms>)."""
    try:
        h = (host or flow.request.pretty_host or "").lower().strip(".")
        labels = h.split(".")
        # Shared parent domain so api.site.com replies reach the site.com page.
        dom = ".".join(labels[-2:]) if len(labels) >= 2 else h
        cookie = (f"__yp_rk_block={int(time.time() * 1000)}; Path=/; Max-Age=60; "
                  f"Domain={dom}; SameSite=Lax; Secure")
        flow.response.headers.add("Set-Cookie", cookie) if hasattr(flow.response.headers, "add") \
            else flow.response.headers.__setitem__("Set-Cookie", cookie)
    except Exception:
        pass


# Reports the files a person picks, drops or pastes on any Target page. Guard checks exactly those
# while they upload; what the site sends on its own is never taken for a file of the user.
PICKED_FILES_JS = r"""(function(){
  try { if (window.__ypRakshaPicked) return; window.__ypRakshaPicked = true; } catch (e) { return; }
  var guardFetch = window.fetch ? window.fetch.bind(window) : null;
  function picked(files){
    try {
      var out = [];
      for (var i = 0; files && i < files.length && i < 500; i++) out.push([files[i].name, files[i].size]);
      if (out.length && guardFetch) guardFetch('/__yp_guard/files', { method: 'POST', credentials: 'omit', body: JSON.stringify(out) }).catch(function(){});
    } catch (e) {}
  }
  function pickedIn(e){ var t = e.target; if (t && t.type === 'file') picked(t.files); }
  window.addEventListener('change', pickedIn, true);
  window.addEventListener('drop', function(e){ picked(e.dataTransfer && e.dataTransfer.files); }, true);
  window.addEventListener('paste', function(e){ picked(e.clipboardData && e.clipboardData.files); }, true);
  try {
    var realClick = HTMLInputElement.prototype.click;
    HTMLInputElement.prototype.click = function(){  // an input outside the page: its event never reaches window
      if (this.type === 'file' && !this.isConnected) this.addEventListener('change', pickedIn, { once: true });
      return realClick.apply(this, arguments);
    };
    var realPicker = window.showOpenFilePicker;
    if (realPicker) window.showOpenFilePicker = function(){
      return realPicker.apply(window, arguments).then(function(hs){
        Promise.all(hs.map(function(h){ return h.getFile(); })).then(picked).catch(function(){});
        return hs;
      });
    };
  } catch (e) {}
})();"""


def _html_inject_pos(body: str) -> int:
    """Index after <head> or <html> open tag, or -1 if not HTML shell."""
    low = (body or "")[:20000].lower()
    pos = low.find("<head")
    if pos >= 0:
        return low.find(">", pos) + 1
    if low.find("<html") >= 0:
        return low.find(">", low.find("<html")) + 1
    return -1


def _csp_allow_nonce(resp, nonce: str) -> None:
    """Let our script run under every policy of the page (Gemini sends several; all must allow it)."""
    for hname in ("Content-Security-Policy", "Content-Security-Policy-Report-Only"):
        policies = [p for value in resp.headers.get_all(hname) for p in value.split(",") if p.strip()]
        if policies:
            resp.headers.set_all(hname, [_csp_policy_with_nonce(p, nonce) for p in policies])


def _csp_policy_with_nonce(policy: str, nonce: str) -> str:
    parts = [p.strip() for p in policy.split(";") if p.strip()]
    names = [p.split()[0].lower() for p in parts]
    target = next((n for n in ("script-src-elem", "script-src", "default-src") if n in names), "")
    if target:
        i = names.index(target)
        if "'unsafe-inline'" not in parts[i] or "'nonce-" in parts[i] or "'sha" in parts[i]:
            parts[i] += f" 'nonce-{nonce}'"
    return "; ".join(parts)


def inject_guard_clear_script(flow: http.HTTPFlow) -> bool:
    """Add GUARD_CLEAR_JS to a Target page's HTML (CSP-nonce aware). True when injected."""
    return _inject_page_script(flow, GUARD_CLEAR_JS, "__ypRakshaClear")


def _inject_page_script(flow: http.HTTPFlow, script: str, marker: str) -> bool:
    import secrets as _secrets
    resp = flow.response
    try:
        body = resp.get_text(strict=False) or ""
    except Exception:
        return False
    if not body or marker in body:
        return False
    pos = _html_inject_pos(body)
    if pos <= 0:
        return False
    nonce = _secrets.token_urlsafe(16)
    _csp_allow_nonce(resp, nonce)
    tag = f'<script nonce="{nonce}">{script}</script>'
    resp.set_text(body[:pos] + tag + body[pos:])
    return True


# Page helper for clipboard / drag-drop / screenshot when no extension is there. It re-reads its
# settings from /__yp_guard/controls and reports blocks to /__yp_guard/event; the proxy answers both.
_BROWSER_CONTROLS_JS = r"""(function(){
  try { if (window.__ypRakshaBrowserControls) return; window.__ypRakshaBrowserControls = true; } catch (e) { return; }
  var CFG = __CFG__;
  var realFetch = window.fetch ? window.fetch.bind(window) : null;
  // The extension shows its own notice in this page: stand down instead of warning twice.
  function extensionHere(){
    try { return !!document.querySelector('script[data-guard-nonce]'); } catch (e) { return false; }
  }
  function on(k){ return !!CFG[k] && !extensionHere(); }
  function refresh(){
    if (!realFetch || document.hidden) return;
    realFetch('/__yp_guard/controls', { cache: 'no-store', credentials: 'omit' })
      .then(function(r){ return r.ok ? r.json() : null; })
      .then(function(c){ if (c && typeof c.clip === 'boolean') { CFG = c; printRule(); } })
      .catch(function(){});
  }
  setInterval(refresh, 10000);
  document.addEventListener('visibilitychange', refresh);

  var last = {};
  function report(kind){
    var now = Date.now();
    if (now - (last[kind] || 0) < 1500) return;
    last[kind] = now;
    try {
      if (realFetch) realFetch('/__yp_guard/event', { method: 'POST', credentials: 'omit', keepalive: true, body: kind }).catch(function(){});
    } catch (e) {}
  }
  // Text nodes only: pages with Trusted Types (Gemini) refuse innerHTML, and the admin's message is not markup.
  function box(id, css, title, msg){
    var el = document.createElement('div'), b = document.createElement('b'), s = document.createElement('div');
    el.id = id; el.setAttribute('role', 'alert'); el.style.cssText = css;
    b.textContent = title; s.textContent = msg || '';
    el.appendChild(b); el.appendChild(s);
    (document.body || document.documentElement).appendChild(el);
    return el;
  }
  var toastEl = null, toastTimer = 0;
  function toast(title, msg){
    try {
      if (toastEl) toastEl.remove();
      clearTimeout(toastTimer);
      toastEl = box('yp-rk-bc-toast', 'position:fixed;z-index:2147483646;right:16px;bottom:16px;max-width:360px;'
        + 'font:14px/1.4 system-ui,Segoe UI,sans-serif;color:#7f1d1d;background:#fff;border:1px solid #fecaca;'
        + 'border-radius:10px;padding:12px 14px;box-shadow:0 8px 24px rgba(0,0,0,.18)', title, msg);
      toastTimer = setTimeout(function(){ try { toastEl.remove(); } catch (e) {} }, 4500);
    } catch (e) {}
  }
  function stop(ev){
    try { ev.preventDefault(); ev.stopPropagation(); ev.stopImmediatePropagation(); } catch (e) {}
  }

  // Copy / cut / paste: the events cover keys, Edit menu and right-click alike.
  function clip(kind, ev){
    if (!on('clip')) return false;
    if (ev) stop(ev);
    toast('Clipboard ' + kind.charAt(0).toUpperCase() + kind.slice(1) + ' Restricted', CFG.clipMsg);
    report(kind);
    return true;
  }
  ['copy', 'cut', 'paste'].forEach(function(t){
    window.addEventListener(t, function(e){ clip(t, e); }, true);
  });
  // "Copy" buttons of the site write through the Clipboard API.
  try {
    [['writeText', 'copy'], ['write', 'copy'], ['readText', 'paste'], ['read', 'paste']].forEach(function(m){
      var proto = window.Clipboard && window.Clipboard.prototype, real = proto && proto[m[0]];
      if (!real) return;
      proto[m[0]] = function(){
        if (clip(m[1])) return Promise.reject(new DOMException('Clipboard blocked', 'NotAllowedError'));
        return real.apply(this, arguments);
      };
    });
  } catch (e) {}

  ['dragstart', 'dragenter', 'dragover', 'drop'].forEach(function(t){
    window.addEventListener(t, function(e){
      if (!on('drag')) return;
      try { if (e.dataTransfer) e.dataTransfer.dropEffect = 'none'; } catch (x) {}
      stop(e);
      if (t === 'dragover') return;
      toast('Drag & Drop Restricted', CFG.dragMsg);
      report('drag');
    }, true);
  });

  // Screenshots. macOS and Windows keep the last key (3/4/5, S) for themselves, so the page only ever
  // sees Cmd+Shift / Win+Shift go down: hide the page right then, and bring it back at once when the
  // next key shows it was an ordinary shortcut.
  var shield = null, shieldTimer = 0, armTimer = 0;
  function hide(){ clearTimeout(shieldTimer); if (shield) { try { shield.remove(); } catch (e) {} shield = null; } }
  function cover(ms){
    try {
      if (!shield) shield = box('yp-screenshot-shield', 'position:fixed;inset:0;z-index:2147483647;background:#0f172a;color:#fff;'
        + 'display:flex;flex-direction:column;gap:12px;align-items:center;justify-content:center;padding:24px;'
        + 'font:16px/1.45 system-ui,Segoe UI,sans-serif;text-align:center', 'Screen Capture Restricted', CFG.shotMsg);
      clearTimeout(shieldTimer); shieldTimer = setTimeout(hide, ms);
    } catch (e) {}
  }
  function captured(){ clearTimeout(armTimer); armTimer = 0; cover(8000); report('screenshot'); }
  window.addEventListener('keydown', function(e){
    if (!on('shot')) return;
    var k = e.key || '', c = e.code || '', mod = k === 'Meta' || k === 'Shift' || k === 'Control' || k === 'Alt' || k === 'OS';
    if (k === 'PrintScreen' || c === 'PrintScreen' || (e.metaKey && e.shiftKey && /^(Digit[345]|KeyS)$/.test(c))) {
      stop(e); captured(); return;
    }
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && (k === 'p' || k === 'P')) { stop(e); toast('Print Restricted', CFG.shotMsg); report('screenshot'); return; }
    if (mod && e.metaKey && e.shiftKey) {
      if (!armTimer) { cover(8000); armTimer = setTimeout(captured, 900); }
      return;
    }
    if (armTimer && !mod) { clearTimeout(armTimer); armTimer = 0; hide(); }
  }, true);
  window.addEventListener('keyup', function(e){
    if (on('shot') && (e.key === 'PrintScreen' || e.code === 'PrintScreen')) captured();
  }, true);
  try {
    var realPrint = window.print;
    window.print = function(){
      if (!on('shot')) return realPrint.call(window);
      toast('Print Restricted', CFG.shotMsg); report('screenshot');
    };
  } catch (e) {}
  try {
    var mp = window.MediaDevices && window.MediaDevices.prototype, realShare = mp && mp.getDisplayMedia;
    if (realShare) mp.getDisplayMedia = function(){
      if (!on('shot')) return realShare.apply(this, arguments);
      captured();
      return Promise.reject(new DOMException('Screen capture blocked', 'NotAllowedError'));
    };
  } catch (e) {}
  // A constructed sheet is not subject to the page's style CSP.
  var sheet = null;
  function printRule(){
    try {
      if (!sheet) { sheet = new CSSStyleSheet(); document.adoptedStyleSheets = document.adoptedStyleSheets.concat([sheet]); }
      sheet.replaceSync(on('shot') ? '@media print{body{visibility:hidden!important}}' : '');
    } catch (e) {}
  }
  printRule();
})();"""


def browser_controls_payload(cfg: dict) -> dict:
    """browser_page_controls_for_host() in the short shape the page helper reads."""
    return {
        "clip": bool(cfg.get("block_clipboard")),
        "clipMsg": (cfg.get("clipboard_block_message") or "")[:500],
        "drag": bool(cfg.get("block_drag_drop")),
        "dragMsg": (cfg.get("drag_drop_block_message") or "")[:500],
        "shot": bool(cfg.get("block_screenshot")),
        "shotMsg": (cfg.get("screenshot_block_message") or "")[:500],
    }


def build_guard_browser_controls_js(cfg: dict) -> str:
    # "</" must not end the <script> element early.
    raw = json.dumps(browser_controls_payload(cfg), ensure_ascii=True).replace("</", "<\\/")
    return _BROWSER_CONTROLS_JS.replace("__CFG__", raw, 1)


# kind sent by the page -> (Prompt Log text, reason): the wording the extension uses.
_BROWSER_CONTROL_EVENTS = {
    "copy": ("--copy paste [CLIPBOARD COPY]", "Clipboard Policy"),
    "cut": ("--copy paste [CLIPBOARD CUT]", "Clipboard Policy"),
    "paste": ("--copy paste [CLIPBOARD PASTE]", "Clipboard Policy"),
    "drag": ("--drag drop [DRAG & DROP BLOCKED]", "Drag & Drop Policy"),
    "screenshot": ("--screenshot [SCREEN CAPTURE RESTRICTED]", "Screen Capture Policy"),
}


def _log_browser_control_block(kind: str, domain: str, platform: str, client_ip: str, host: str) -> None:
    text, reason = _BROWSER_CONTROL_EVENTS[kind]
    _post_browser_control_row(
        text, reason, f"browser-control|{client_ip}|{kind}", 1.2, domain, platform, client_ip, host)


def _post_browser_control_row(
    text: str, reason: str, dedupe_key: str, ttl: float, domain: str, platform: str, client_ip: str, host: str,
) -> None:
    if is_duplicate_event(domain, dedupe_key, ttl=ttl):
        return
    platform = target_platform_name(platform, domain)

    def _post() -> None:
        body = json.dumps({
            "platform": platform, "prompt": text, "client_ip": client_ip, **_agent_wire_fields(),
            "metadata": {
                "domain": domain, "url": f"https://{host}/", "method": "POST", "source": "proxy", "monitor": "browser",
                "is_blocked": True, "blocked_reason": reason, **_agent_metadata_fields(),
            },
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{str(GATEWAY_BACKEND_URL).rstrip('/')}/api/browser-ai/intercept", data=body,
            headers=_backend_headers({"Content-Type": "application/json"}), method="POST",
        )
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=15) as resp:
                print(f"[Gateway Proxy] BROWSER CONTROL BLOCKED | {domain} | {reason} | log HTTP {resp.status}", flush=True)
        except Exception as e:
            print(f"[Gateway Proxy WARNING] browser control log failed | {domain} | {reason}: {e}", flush=True)

    threading.Thread(target=_post, daemon=True, name="browser-control-log").start()


_PICKED_FILES: list[dict] = []  # files chosen on a Target page, newest last
_PICKED_FILES_LOCK = threading.Lock()


def note_picked_files(flow: http.HTTPFlow, platform: str) -> None:
    """Names and sizes the page helper saw in a file dialog, a drop or a paste."""
    try:
        rows = json.loads((flow.request.content or b"")[:200_000])
    except ValueError:
        return
    now, who = time.time(), (get_client_ip(flow), (platform or "").lower())
    with _PICKED_FILES_LOCK:
        _PICKED_FILES[:] = [p for p in _PICKED_FILES if now - p["ts"] < 900][-2000:]
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, list) and len(row) == 2 and isinstance(row[0], str) and isinstance(row[1], int):
                _PICKED_FILES.append({"ts": now, "who": who, "name": row[0][:255], "size": row[1]})


def take_picked_name(flow: http.HTTPFlow, platform: str, size: int, name: str = "", resized: bool = False) -> str:
    """Name of the picked file these bytes are ("" when none): each pick stands for one upload.

    Same name and size first, then the size, then with resized the name alone (sites shrink images).
    """
    who = (get_client_ip(flow), (platform or "").lower())
    with _PICKED_FILES_LOCK:
        mine = [p for p in _PICKED_FILES if p["who"] == who and time.time() - p["ts"] < 900]
        hit = (
            next((p for p in mine if p["size"] == size and p["name"] == name), None)
            or next((p for p in mine if p["size"] == size), None)
            or next((p for p in mine if resized and name and p["name"] == name), None)
        )
        if hit:
            _PICKED_FILES.remove(hit)
            return hit["name"]
    return ""


def answer_browser_controls_request(flow: http.HTTPFlow) -> bool:
    """Serve the page helper's own URLs on a Target site. They never reach the site."""
    path = (flow.request.path or "").split("?", 1)[0]
    if not path.startswith("/__yp_guard/"):
        return False
    from config_caches_rules import browser_page_controls_for_host

    host = (flow.request.pretty_host or "").lower()
    is_target, domain, platform = detect_target(host)
    status, out = 404, {}
    if is_target:
        cfg = browser_controls_payload(browser_page_controls_for_host(host))
        if path == "/__yp_guard/controls":
            status, out = 200, cfg
        elif path == "/__yp_guard/event" and flow.request.method == "POST":
            kind = (flow.request.content or b"")[:20].decode("ascii", "ignore")
            needs = {"drag": "drag", "screenshot": "shot"}.get(kind, "clip")
            if kind in _BROWSER_CONTROL_EVENTS and cfg[needs]:
                _log_browser_control_block(kind, domain or host, platform or domain or host, get_client_ip(flow), host)
            status = 200
        elif path == "/__yp_guard/files" and flow.request.method == "POST":
            note_picked_files(flow, platform)
            status = 200
    flow.response = http.Response.make(
        status, json.dumps(out).encode("utf-8"), {"Content-Type": "application/json", "Cache-Control": "no-store"},
    )
    return True


def inject_guard_browser_controls(flow: http.HTTPFlow, host: str = "") -> bool:
    """Inject clipboard/drag/screenshot deterrent when extension is Off. True when injected."""
    import secrets as _secrets
    try:
        from config_caches_rules import browser_page_controls_for_host, browser_page_controls_needed
    except Exception:
        return False
    h = (host or getattr(getattr(flow, "request", None), "pretty_host", "") or "").strip()
    if not browser_page_controls_needed(h):
        return False
    cfg = browser_page_controls_for_host(h)
    resp = flow.response
    if resp is None:
        return False
    try:
        body = resp.get_text(strict=False) or ""
    except Exception:
        return False
    if not body or "__ypRakshaBrowserControls" in body:
        return False
    pos = _html_inject_pos(body)
    if pos <= 0:
        return False
    js = build_guard_browser_controls_js(cfg)
    nonce = _secrets.token_urlsafe(16)
    _csp_allow_nonce(resp, nonce)
    tag = f'<script nonce="{nonce}">{js}</script>'
    resp.set_text(body[:pos] + tag + body[pos:])
    return True


# Same rule/send must not paint 3 chat bubbles (Claude multi-request / multi-file).
_BLOCK_UI_DEDUPE_TTL = 1.2
_block_ui_history: dict[tuple[str, str], float] = {}



def _security_reply_text(rule_triggered: str, warning_message: str = "") -> str:
    """Admin block message first; otherwise a clear default that still names the rule."""
    w = (warning_message or "").strip()
    if w:
        return w
    name = (rule_triggered or "").strip()
    if name:
        return f"Blocked by YP-Raksha ({name})."
    return "This request was blocked by YP-Raksha."


def _block_ui_dedupe_key(host: str, msg: str) -> tuple[str, str]:
    """Domain + normalized message key for one-visible-bubble-per-send."""
    host_l = (host or "").strip().lower()
    domain = ""
    try:
        _is_t, dom, _plat = detect_target(host_l)
        domain = (dom or "").strip().lower()
    except Exception:
        domain = ""
    if not domain:
        # Strip www. for stable key even when targets cache is empty in unit tests.
        domain = host_l[4:] if host_l.startswith("www.") else host_l
        domain = domain or "unknown"
    norm = re.sub(r"\s+", " ", (msg or "").strip().lower())[:240]
    return domain, f"block-ui|{norm}"


def _xssi_length_frame(payload: str) -> str:
    """Google batchexecute chunk: decimal byte length, then that many UTF-8 bytes."""
    raw = payload.encode("utf-8")
    return f"{len(raw)}\n{payload}\n"


def _gemini_block_body(msg: str, rpc: str = "") -> bytes:
    """Gemini web reply. Uses valid RPC targets so client resolves promise cleanly without network error."""
    text = msg or ""
    candidate = ["c_1", [text], None, None, None, None, None, None, []]
    rc_candidate = ["rc_1", [text], None, None, None, None, []]
    payload_data = [None, [rc_candidate], None, None, [candidate]]
    payload_str = json.dumps(payload_data, ensure_ascii=False)

    target_rpcs = []
    if rpc:
        target_rpcs.append(rpc)
    for default_rpc in ("StreamGenerate", "wXbdQc"):
        if default_rpc not in target_rpcs:
            target_rpcs.append(default_rpc)

    envelopes = [["wrb.fr", trpc, payload_str, None, None, None, "generic"] for trpc in target_rpcs]
    chunk = json.dumps(envelopes, ensure_ascii=False)
    di = json.dumps(["di", 1], ensure_ascii=False)
    return (")]}'\n\n" + _xssi_length_frame(chunk) + _xssi_length_frame(di)).encode("utf-8")


def _is_deepseek_completion(path: str, host_l: str) -> bool:
    """DeepSeek web uses singular /chat/completion or /api/v0/chat/completion (not plural /completions)."""
    p = (path or "").lower().split("?", 1)[0]
    h = (host_l or "").lower()
    plat_l = ""
    try:
        _, _, target_plat = detect_target(h)
        plat_l = (target_plat or "").lower()
    except Exception:
        pass
    if "completions" in p:
        return False
    if "deepseek" in h or "deepseek" in plat_l:
        # Match only web completion endpoints, never general background APIs like /chat_session or /pow
        return "completion" in p
    return "/api/v0/chat/completion" in p or p.rstrip("/").endswith("/chat/completion")


def _plain_security_text(msg: str) -> str:
    text = re.sub(r"<[^>]+>", "", msg or "")
    return text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").strip()


def _deepseek_block_sse(msg: str, raw_body: str = "") -> bytes:
    """DeepSeek SSE stream. Message ID must strictly differ from parent ID to avoid tree cycles."""
    parent_id = None
    chat_session_id = None
    search_enabled = False
    thinking_enabled = False
    try:
        data = json.loads(raw_body or "")
    except Exception:
        data = None
    if isinstance(data, dict):
        parent_id = data.get("parent_message_id")
        chat_session_id = data.get("chat_session_id")
        search_enabled = bool(data.get("search_enabled"))
        thinking_enabled = bool(data.get("thinking_enabled"))
    if isinstance(parent_id, str) and parent_id.isdigit():
        parent_id = int(parent_id)
    cursor_id = parent_id if isinstance(parent_id, int) else int(time.time() * 1000)
    resp_id = cursor_id + 1 if isinstance(cursor_id, int) else f"{cursor_id}_resp"
    text = _plain_security_text(msg)
    ready = {
        "request_message_id": cursor_id,
        "response_message_id": resp_id,
        "model_type": "default",
    }
    if chat_session_id:
        ready["chat_session_id"] = chat_session_id

    init_response = {
        "message_id": resp_id,
        "parent_id": cursor_id,
        "model": "deepseek-chat",
        "role": "ASSISTANT",
        "content": "",
        "fragments": [{"type": "text", "content": ""}],
        "thinking_content": None,
        "status": "STREAMING",
        "thinking_enabled": thinking_enabled,
        "search_enabled": search_enabled,
        "accumulated_token_count": 0,
    }
    if chat_session_id:
        init_response["chat_session_id"] = chat_session_id

    parts = [
        f"event: ready\ndata: {json.dumps(ready, ensure_ascii=False)}\n\n",
        "event: update_session\ndata: {}\n\n",
        f"data: {json.dumps({'v': {'response': init_response}}, ensure_ascii=False)}\n\n",
        f"data: {json.dumps({'p': 'response/fragments/-1/content', 'o': 'APPEND', 'v': text}, ensure_ascii=False)}\n\n",
        f"data: {json.dumps({'p': 'response/content', 'o': 'SET', 'v': text}, ensure_ascii=False)}\n\n",
        "data: {\"p\":\"response/status\",\"o\":\"SET\",\"v\":\"FINISHED\"}\n\n",
        f"data: {json.dumps({'p': 'response/accumulated_token_count', 'o': 'SET', 'v': max(1, len(text) // 4)}, ensure_ascii=False)}\n\n",
        "event: update_session\ndata: {}\n\n",
        "event: close\ndata: {\"click_behavior\":\"none\",\"auto_resume\":false}\n\n",
    ]
    return "".join(parts).encode("utf-8")


def _close_blocked_stream(flow) -> None:
    """End the HTTP body so the page's fetch reader can leave generating."""
    resp = getattr(flow, "response", None)
    if resp is None:
        return
    raw = resp.content or b""
    try:
        resp.headers["Content-Length"] = str(len(raw))
        resp.headers["Connection"] = "close"
        resp.headers["Cache-Control"] = "no-cache"
    except Exception:
        pass


def _request_text(flow) -> str:
    raw = b""
    try:
        raw = flow.request.content or b""
    except Exception:
        raw = b""
    if not isinstance(raw, (bytes, bytearray)):
        return str(raw or "")
    data = bytes(raw)
    if data[:2] == b"\x1f\x8b":
        try:
            import gzip
            data = gzip.decompress(data)
        except Exception:
            pass
    return data.decode("utf-8", errors="ignore")


def _silent_block_response(flow: http.HTTPFlow, common_headers: dict, *, path: str, raw_body: str, accept: str) -> None:
    """Kill a duplicate blocked request without adding another in-chat bubble."""
    path_l = (path or "").lower()
    raw_low = (raw_body or "").lower()
    accept_l = (accept or "").lower()
    host_l = ""
    try:
        host_l = (flow.request.pretty_host or "").lower()
    except Exception:
        host_l = ""
    target_plat = ""
    try:
        _, _, target_plat = detect_target(host_l)
    except Exception:
        target_plat = ""
    plat_l = (target_plat or "").lower()
    if (
        "gemini" in plat_l
        or "gemini" in host_l
        or is_batchexecute_chat_submit(path_l, raw_body or "")
        or ("f.req=" in (raw_body or "") and any(rpc in (raw_body or "") for rpc in ("StreamGenerate", "wXbdQc", "vyAQhe", "hR32Ce")))
        or "streamgenerate" in path_l
    ):
        flow.response = http.Response.make(
            200,
            _gemini_block_body("", "StreamGenerate"),
            {**common_headers, "Content-Type": "application/json; charset=utf-8", "X-Content-Type-Options": "nosniff"},
        )
        _close_blocked_stream(flow)
        return
    if _is_deepseek_completion(path_l, host_l):
        flow.response = http.Response.make(
            200,
            b'event: close\ndata: {"click_behavior":"none","auto_resume":false}\n\n',
            {**common_headers, "Content-Type": "text/event-stream; charset=utf-8"},
        )
        _close_blocked_stream(flow)
        return
    # Completion-turn / messages shape: empty finished turn (no text delta).
    if (
        _completion_turn_shape(path_l, raw_body or "")
        or _is_anthropic_messages_api_shape(path_l, raw_body or "")
        or "claude.ai" in host_l
        or "anthropic.com" in host_l
        or "claude" in plat_l
        or "anthropic" in plat_l
    ):
        raw = _anthropic_block_sse("", path_l, raw_body or "", with_message=False)
        flow.response = http.Response.make(
            200,
            raw,
            {**common_headers, "Content-Type": "text/event-stream; charset=utf-8", "X-Accel-Buffering": "no"},
        )
        _close_blocked_stream(flow)
        return
    # ChatGPT-shaped / generic SSE: DONE with no assistant content.
    if (
        "text/event-stream" in accept_l
        or "event-stream" in accept_l
        or "/stream" in path_l
        or '"stream":true' in raw_low.replace(" ", "")
        or '"stream": true' in raw_low
        or "conversation" in path_l
    ):
        flow.response = http.Response.make(
            200,
            b"data: [DONE]\n\n",
            {**common_headers, "Content-Type": "text/event-stream; charset=utf-8"},
        )
        _close_blocked_stream(flow)
        return
    flow.response = http.Response.make(
        200,
        b'{"id":"gateway-block-dup","object":"chat.completion","choices":[]}',
        {**common_headers, "Content-Type": "application/json; charset=utf-8"},
    )
    _close_blocked_stream(flow)


def _warning_for_rule_name(rule_name: str) -> str:
    name = (rule_name or "").strip()
    if not name:
        return ""
    get_guard_rules()
    entry = _cached_rule_catalog.get(name)
    if entry:
        return (entry.get("warning_message") or "").strip()
    for r in _cached_rules:
        if (r.get("name") or "").strip() == name:
            return (r.get("warning_message") or "").strip()
    return ""


def inject_file_redact_notice(raw_text: str, notice: str, user_caption: str = "") -> str | None:
    """Append redaction notice to chat Send body. Log keeps original; browser gets notice."""
    notice = (notice or "").strip()
    if not notice or not raw_text:
        return None
    caption = (user_caption or "").strip()
    if caption:
        return inject_warned_prompt(raw_text, caption, _redacted_forward(caption, notice.replace("[GATEWAY REDACTED]", "").strip()))
    if notice in raw_text:
        return raw_text
    escaped = json.dumps(notice)[1:-1]
    if '"content":' in raw_text or '"text":' in raw_text:
        for needle in ('"content":"', '"text":"', '"parts":["'):
            if needle in raw_text:
                return raw_text.replace(needle, needle + escaped + "\\n\\n", 1)
    if raw_text.lstrip()[:1] in ("{", "["):
        return None
    return raw_text + "\n" + notice


def _ws_frames_event_send(reply: str) -> list[bytes]:
    frames = [
        json.dumps({"event": "received"}, ensure_ascii=False).encode("utf-8"),
        json.dumps({"event": "startMessage", "messageId": "gateway-reply"}, ensure_ascii=False).encode("utf-8"),
    ]
    step = 400
    for i in range(0, len(reply), step):
        frames.append(
            json.dumps({"event": "appendText", "text": reply[i : i + step]}, ensure_ascii=False).encode("utf-8")
        )
    frames.append(json.dumps({"event": "done"}, ensure_ascii=False).encode("utf-8"))
    return frames


def _ws_frames_openai(reply: str) -> list[bytes]:
    """ChatGPT / OpenAI-compatible / DeepSeek / many chat UIs."""
    return [
        json.dumps({
            "id": "gateway-reply",
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply}, "finish_reason": None}],
        }, ensure_ascii=False).encode("utf-8"),
        json.dumps({
            "id": "gateway-reply",
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }, ensure_ascii=False).encode("utf-8"),
        b"[DONE]",
        json.dumps({
            "message": {
                "id": "gateway-reply",
                "author": {"role": "assistant"},
                "content": {"content_type": "text", "parts": [reply]},
                "status": "finished_successfully",
            },
            "error": None,
        }, ensure_ascii=False).encode("utf-8"),
    ]


def _ws_frames_rest_sse(reply: str) -> list[bytes]:
    return [
        json.dumps({"text": reply}, ensure_ascii=False).encode("utf-8"),
        json.dumps({"status": "completed", "text": reply, "final": True}, ensure_ascii=False).encode("utf-8"),
        json.dumps({"event": "done"}, ensure_ascii=False).encode("utf-8"),
    ]


def _ws_frames_copilot_turn(reply: str, request_frame: str, path: str = "") -> list[bytes]:
    """Microsoft 365 Copilot hub: a finished bot turn that answers exactly this request.

    The app shows a reply only when it carries the request's own requestId, a messageId and
    turnState "Completed"; anything else left an empty chat. Returns [] for other SignalR wires.
    """
    import uuid
    from datetime import datetime, timezone
    from urllib.parse import parse_qs

    ask, inv = None, "0"
    for rec in (request_frame or "").split("\x1e"):
        try:
            data = json.loads(rec)
            arg = (data.get("arguments") or [None])[0]
        except Exception:
            continue
        if data.get("target") == "chat" and isinstance(arg, dict) and isinstance(arg.get("message"), dict):
            ask, inv = arg, str(data.get("invocationId") or "0")
    if ask is None:
        return []
    user = ask["message"]
    rid = str(user.get("requestId") or ask.get("requestId") or "")
    if not rid:
        return []
    query = {k.lower(): v[0] for k, v in parse_qs((path or "").partition("?")[2]).items() if v}
    conv = str(ask.get("conversationId") or query.get("conversationid") or ask.get("sessionId") or "")
    now = datetime.now(timezone.utc).isoformat()
    mid = str(uuid.uuid4())
    bot = {
        "text": reply, "author": "bot", "responseIdentifier": "Default", "createdAt": now, "timestamp": now,
        "messageId": mid, "requestId": rid, "offense": "None", "sourceAttributions": [], "references": {},
        "contentOrigin": "DeepLeo",
        "adaptiveCards": [{"type": "AdaptiveCard", "version": "1.0", "body": [
            {"type": "TextBlock", "id": "model-text-" + uuid.uuid4().hex, "text": reply, "wrap": True}]}],
    }
    asked = {
        "text": str(user.get("text") or ""), "author": "user", "createdAt": now, "timestamp": now,
        "messageId": rid, "requestId": rid, "offense": "None", "adaptiveCards": [],
        "contentOrigin": str(ask.get("source") or "officedesktop"), "turnCount": 1,
    }
    nonce = base64.b64encode(uuid.uuid4().bytes).decode()
    records = [
        {"type": 1, "target": "update", "arguments": [
            {"messages": [bot], "nonce": nonce, "isLastUpdate": True, "conversationId": conv, "requestId": rid}]},
        {"type": 2, "invocationId": inv, "item": {
            "messages": [asked, dict(bot, turnState="Completed", turnCount=1)], "firstNewMessageIndex": 1,
            "turnState": "Completed", "conversationId": conv, "requestId": rid,
            "result": {"value": "Success", "message": reply, "serviceVersion": ""}}},
        {"type": 3, "invocationId": inv},
    ]
    return [json.dumps(r, ensure_ascii=False).encode("utf-8") + b"\x1e" for r in records]


def _ws_frames_signalr(reply: str, invocation_ids: list[str] | None = None) -> list[bytes]:
    """
    Microsoft Copilot / Bing Sydney / ASP.NET SignalR Hub protocol frames.
    SignalR strictly requires 0x1E record separator at the end of every message,
    and a type: 2 (completion item with AdaptiveCard) and type: 3 (invocation ack)
    to terminate the client-side loading spinner and render the block message.
    """
    signalr_sep = b"\x1e"
    # Type 1: Streaming update / AdaptiveCard message
    type1_update = {
        "type": 1,
        "target": "update",
        "arguments": [{
            "cursor": {"j": 0, "p": 0},
            "messages": [{
                "text": reply,
                "author": "bot",
                "messageType": "Chat",
                "contentOrigin": "DeepLeo",
                "adaptiveCards": [{
                    "type": "AdaptiveCard",
                    "version": "1.5",
                    "body": [{
                        "type": "TextBlock",
                        "text": reply,
                        "wrap": True,
                    }],
                }],
            }],
        }],
    }
    # Type 1: Append text target (Copilot web/app variations)
    type1_append = {
        "type": 1,
        "target": "append",
        "arguments": [{
            "text": reply,
            "author": "bot",
        }],
    }
    # Type 2: Completion item (Sydney / Copilot message complete)
    type2_complete = {
        "type": 2,
        "item": {
            "result": {
                "value": "Success",
                "message": reply,
            },
            "messages": [{
                "text": reply,
                "author": "bot",
                "messageType": "Chat",
                "contentOrigin": "DeepLeo",
                "adaptiveCards": [{
                    "type": "AdaptiveCard",
                    "version": "1.5",
                    "body": [{
                        "type": "TextBlock",
                        "text": reply,
                        "wrap": True,
                    }],
                }],
            }],
        },
    }
    # Type 3: Invocation complete - stops the spinning wheel / loading indicator.
    # Must name the invocation the client opened; "0"/"1" are only a last resort.
    ids = [i for i in (invocation_ids or []) if i] or ["0", "1"]
    frames = [
        json.dumps(type1_update, ensure_ascii=False).encode("utf-8") + signalr_sep,
        json.dumps(type1_append, ensure_ascii=False).encode("utf-8") + signalr_sep,
    ]
    for inv in ids:
        item = dict(type2_complete, invocationId=inv)
        frames.append(json.dumps(item, ensure_ascii=False).encode("utf-8") + signalr_sep)
        frames.append(json.dumps({"type": 3, "invocationId": inv}, ensure_ascii=False).encode("utf-8") + signalr_sep)
    return frames


def _ws_frames_universal(reply: str) -> list[bytes]:
    """
    Multi-shape burst for unknown Target Websites.
    Clients ignore frames they don't understand; one matching shape is enough.
    """
    frames: list[bytes] = []
    frames.extend(_ws_frames_event_send(reply))
    frames.extend(_ws_frames_openai(reply))
    frames.extend(_ws_frames_rest_sse(reply))
    frames.append(json.dumps({
        "type": "message",
        "role": "assistant",
        "content": reply,
        "text": reply,
        "message": {"role": "assistant", "content": reply, "text": reply},
    }, ensure_ascii=False).encode("utf-8"))
    frames.extend(_ws_frames_signalr(reply))
    return frames


def _ws_frames_socketio(reply: str, last_client_msg: str = "") -> list[bytes]:
    """
    Socket.IO / Engine.IO protocol frames (Perplexity, OpenWebUI, LibreChat, custom bots).
    Engine.IO packet 4 = message; Socket.IO packet 2 = event.
    Must start with 42[...] or 43<id>[...] so the browser socket.io client parses them cleanly.
    """
    ask_evt = {
        "text": reply,
        "answer": reply,
        "status": "completed",
        "final": True,
        "step_type": "FINAL",
        "display_model": "YP-Raksha",
        "blocks": [{
            "intended_usage": "ask_text",
            "markdown_block": {"answer": reply, "chunks": [reply]},
        }],
        "text_chunks": [reply],
        "message": reply,
        "content": reply,
        "error": None,
        "gateway_blocked": True,
    }
    evt_json = json.dumps(ask_evt, ensure_ascii=False)
    frames = [
        f'42["query_progress",{evt_json}]'.encode("utf-8"),
        f'42["query_answered",{evt_json}]'.encode("utf-8"),
        f'42["perplexity_ask",{evt_json}]'.encode("utf-8"),
        f'42["message",{evt_json}]'.encode("utf-8"),
        f'42["chat",{{"message":{json.dumps(reply)},"text":{json.dumps(reply)},"content":{json.dumps(reply)}}}]'.encode("utf-8"),
        f'42["response",{{"message":{json.dumps(reply)},"text":{json.dumps(reply)},"content":{json.dumps(reply)}}}]'.encode("utf-8"),
    ]
    if last_client_msg:
        m = re.match(r"^42(\d+)", last_client_msg.strip())
        if m:
            ack_id = m.group(1)
            frames.append(f'43{ack_id}[{evt_json}]'.encode("utf-8"))
    return frames


def _graphql_ws_client_id(last_client_msg: str) -> str:
    """Pull subscribe/start id from a GraphQL-WS client frame (default '1')."""
    raw = (last_client_msg or "").strip()
    if not raw:
        return "1"
    try:
        data = json.loads(raw)
        if isinstance(data, dict) and data.get("id") is not None:
            return str(data.get("id"))
    except Exception:
        pass
    m = re.search(r'"id"\s*:\s*"([^"]+)"', raw) or re.search(r'"id"\s*:\s*(\d+)', raw)
    if m:
        return m.group(1)
    return "1"


def _ws_frames_graphql_pplx(reply: str, last_client_msg: str = "") -> list[bytes]:
    """GraphQL-WS / Relay frames for Perplexity `/rest/perplexity_ask/graphql/ws`.

    Newer Perplexity uses GraphQL over WebSocket (not Socket.IO). Socket.IO
    `42["perplexity_ask",…]` frames never render → blocked prompt appears missing.
    """
    msg = (reply or "").strip() or "Blocked by YP-Raksha Security Policy."
    sid = _graphql_ws_client_id(last_client_msg)
    answer_payload = {
        "text": msg,
        "answer": msg,
        "status": "completed",
        "final": True,
        "step_type": "FINAL",
        "display_model": "YP-Raksha",
        "blocks": [{
            "intended_usage": "ask_text",
            "markdown_block": {"answer": msg, "chunks": [msg]},
        }],
        "text_chunks": [msg],
        "message": msg,
        "content": msg,
        "error": None,
        "gateway_blocked": True,
    }
    # Cover graphql-ws (next/complete) and legacy subscriptions-transport-ws (data/complete).
    frames = [
        json.dumps({"id": sid, "type": "next", "payload": {"data": answer_payload}}, ensure_ascii=False).encode("utf-8"),
        json.dumps({"id": sid, "type": "data", "payload": {"data": answer_payload}}, ensure_ascii=False).encode("utf-8"),
        json.dumps({
            "id": sid,
            "type": "next",
            "payload": {
                "data": {
                    "ask": answer_payload,
                    "perplexity_ask": answer_payload,
                    "answer": msg,
                    "text": msg,
                }
            },
        }, ensure_ascii=False).encode("utf-8"),
        json.dumps({"id": sid, "type": "complete"}, ensure_ascii=False).encode("utf-8"),
        json.dumps({"type": "complete", "id": sid}, ensure_ascii=False).encode("utf-8"),
    ]
    return frames


# Text of the client frame dropped last (callers inject the block reply right after the
# drop, on the same hook), so the reply can answer that exact SignalR invocation.
_last_dropped_ws_frame: list[str] = [""]


def _remember_dropped_ws_frame(msg) -> None:
    try:
        txt = msg.text if hasattr(msg, "text") else (msg.content or b"").decode("utf-8", "ignore")
    except Exception:
        txt = ""
    if txt:
        _last_dropped_ws_frame[0] = txt[:200000]


def _drop_websocket_outbound(msg) -> None:
    """Stop a client WebSocket Send from reaching the site. Empty payload if drop is late."""
    _remember_dropped_ws_frame(msg)
    try:
        msg.drop()
    except Exception:
        try:
            msg.kill()
        except Exception:
            pass
    try:
        if hasattr(msg, "content"):
            msg.content = b""
        if hasattr(msg, "text"):
            msg.text = ""
    except Exception:
        pass


_EVENT_LOOP = None  # mitmproxy loop; set by the off-loop hook wrapper in responses_addon.py


def _run_on_event_loop(fn) -> None:
    """mitmproxy inject commands are not thread-safe — hand them to the proxy loop."""
    loop = _EVENT_LOOP
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if loop is not None and running is not loop and not loop.is_closed():
        loop.call_soon_threadsafe(fn)
    else:
        fn()


def inject_websocket_reply(
    flow: http.HTTPFlow, host: str, reply_text: str, *, desktop_finish: bool = False
) -> None:
    """
    Notify on Block; optionally push an in-chat assistant reply for *file* Blocks.

    desktop_finish=True  → file Block (browser + desktop): finish the WS turn with Guard text.
    desktop_finish=False → prompt Block: toast only (no in-chat inject).
    """
    reply = (reply_text or "").strip()
    if not reply or not flow.websocket:
        return

    # Block always notifies on browser sites (ChatGPT / Claude included).
    first = reply.replace("⛔", "").strip().splitlines()
    body = " ".join(x.strip() for x in first if x.strip() and "blocked by yp-raksha" not in x.lower()) or reply
    try:
        from guard_platform import guard_popup_parts

        _t, _m = guard_popup_parts("block", host, "", body)
        notify_if_no_inpage_ui(host, _t, _m)
    except Exception:
        notify_if_no_inpage_ui(host, "YP-Raksha - Blocked", body)

    # Responses-API apps wait on "Thinking" until the turn is completed, so a prompt Block has to
    # finish it too (without text). Other WebSocket sites keep notification-only prompt Blocks.
    blocked_frame = _last_dropped_ws_frame[0]
    responses_ws = _is_responses_api_ws(getattr(flow.request, "path", "") or "", blocked_frame)

    # Prompt Block: notification only. File Block: finish WS turn (browser + desktop).
    if not desktop_finish and not responses_ws:
        print(f"[Gateway Proxy] WS BLOCK (notification only, no page UI) | {(host or '').lower()} | prompt")
        return

    try:
        from mitmproxy import ctx
    except Exception as e:
        print(f"[Gateway Proxy WARNING] WS inject unavailable: {e}")
        return

    host_l = (host or "").lower()
    path_l = (getattr(flow.request, "path", "") or "").lower()
    last_client_text = ""
    for m in reversed(flow.websocket.messages or []):
        if getattr(m, "from_client", False):
            last_client_text = (websocket_frame_text(m) or "").strip()
            break
    # SignalR records end with \x1e (handshake included); blocked frames are already emptied.
    is_signalr = any(x in path_l for x in ("signalr", "chathub", "sydney", "edgesvc", "/c/api/chat")) or any(
        "\x1e" in (websocket_frame_text(m) or "")
        for m in list(flow.websocket.messages or [])[-40:]
    )
    # Newer Perplexity chat uses GraphQL-WS — do NOT treat host=perplexity as Socket.IO alone.
    is_graphql_ws = (
        "graphql/ws" in path_l
        or "/graphql" in path_l and "ws" in path_l
        or '"type":"subscribe"' in (last_client_text or "")
        or '"type": "subscribe"' in (last_client_text or "")
        or '"type":"start"' in (last_client_text or "")
    )
    is_socketio = (
        any(x in path_l for x in ("socket.io", "engine.io"))
        or (
            any(x in host_l for x in ("perplexity.ai", "openwebui", "librechat"))
            and not is_graphql_ws
        )
        or any(
            re.match(r"^\d+(?:/[^,]*,\s*)?[\[\{]", (websocket_frame_text(m) or "").strip())
            for m in list(flow.websocket.messages or [])[-30:]
        )
    )

    if responses_ws:
        _last_dropped_ws_frame[0] = ""
        frames = _ws_frames_responses(_desktop_chat_msg(reply), blocked_frame, with_message=desktop_finish)
    elif is_signalr:
        # Complete the exact invocation the dropped frame opened, or the client keeps waiting.
        inv_ids: list[str] = []
        for src in (_last_dropped_ws_frame[0], last_client_text):
            for m in re.finditer(r'"invocationId"\s*:\s*"?([A-Za-z0-9_-]{1,64})"?', src or ""):
                if m.group(1) not in inv_ids:
                    inv_ids.append(m.group(1))
        _last_dropped_ws_frame[0] = ""
        frames = _ws_frames_copilot_turn(
            _desktop_chat_msg(reply), blocked_frame, getattr(flow.request, "path", "") or ""
        ) or _ws_frames_signalr(reply, inv_ids)
    elif is_graphql_ws:
        # GraphQL frames first; keep a Socket.IO fallback for mixed clients.
        frames = _ws_frames_graphql_pplx(reply, last_client_text) + _ws_frames_socketio(reply, last_client_text)
    elif is_socketio:
        frames = _ws_frames_socketio(reply, last_client_text)
    else:
        frames = _ws_frames_universal(reply)
        if "perplexity.ai" in host_l:
            frames = _ws_frames_graphql_pplx(reply, last_client_text) + _ws_frames_socketio(reply, last_client_text) + frames

    def _send() -> None:
        ok = 0
        for frame in frames:
            try:
                ctx.master.commands.call("inject.websocket", flow, True, frame, True)
                ok += 1
            except Exception as e:
                print(f"[Gateway Proxy WARNING] WS inject frame failed: {e}")
                break
        print(f"[Gateway Proxy] WS file finish inject -> {host_l} ({ok}/{len(frames)} frames)")

    _run_on_event_loop(_send)


# One user Send reaches Guard 2-3 times within a fraction of a second (parallel / retried
# requests). Collapse only those echoes — every separate Send must notify again, however
# often the same message is sent.
_NOTIFY_DEDUPE_SEC = 1.5
_notify_history: dict[tuple[str, str], float] = {}


def _is_desktop_app_traffic(host: str) -> bool:
    """True when the request comes from a desktop AI app (ChatGPT / Claude / Copilot / …).

    Prompt allow/block/redact + toast for these apps is MitM/proxy-owned (keypad Prompt
    predict removed). Proxy MUST notify on rule match — do not skip desktop toasts.
    """
    h = (host or "").lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    canon = h
    try:
        _hit, _canon, _plat = detect_target(h)
        canon = (_canon or h).lower()
    except Exception:
        pass
    try:
        _ccm = globals().get("classify_client_monitor")
        if not callable(_ccm):
            from extract_office_backend import classify_client_monitor as _ccm
        return _ccm(canon) == "app"
    except Exception:
        return False


def _browser_popup_suppressed(host: str, prompt: str = "") -> bool:
    """True when Guard must NOT show its own popup for this browser site Send.

    Never use global extension Connected — one Chrome profile with the extension must
    not silence MitM toasts for other profiles. Suppress only when THIS Send was already
    owned by an extension policy toast (Blocked/Warn/Redact eval record).
    Desktop apps are never suppressed here (extension does not run in them).
    """
    try:
        if _is_desktop_app_traffic(host):
            return False
    except Exception:
        pass
    p = (prompt or "").strip()
    if not p:
        return False
    try:
        from config_caches_rules import get_extension_eval_record, detect_target

        _is_t, _dom, _plat = detect_target(host or "")
        _dom = _dom or (host or "")
        _rec = get_extension_eval_record(_dom, p) if _dom else None
        if _rec is None:
            return False
        _eact = str(_rec.get("action") or "").strip().lower()
        return bool(_rec.get("is_blocked")) or _eact in (
            "warned", "warn", "alert",
            "blocked", "block",
            "redacted", "redact",
            "bot answered", "replied", "verification failed",
        )
    except Exception:
        return False


def _guard_hud_recent(window_s: float = 5.0) -> bool:
    """True when a Guard popup (agent or proxy) was shown for this Send (Win+Mac)."""
    try:
        from guard_platform import guard_popup_recent

        return guard_popup_recent(window_s)
    except Exception:
        return False


_POPUP_RULE_COLON = re.compile(
    r"^YP-Raksha\s*[-·]\s*(Blocked|Warning|Redacted|Redaction Failed)(?:\s*[:：]\s*(.+))?$",
    re.I,
)
_POPUP_RULE_IN_TITLE = re.compile(r"\(([^()]+)\)\s*$")
_POPUP_GENERIC_RULES = (
    "blocked", "warning", "warned", "redacted", "security policy", "dlp block", "security",
)


def _canonical_popup_text(title: str, message: str, kind: str, host: str = "") -> tuple[str, str]:
    """ONE format for every toast: 'YP-Raksha - Blocked: <Rule>' + guard_notice_text body.

    Rebuilds title+body even when the caller already used a near-canonical title, so short
    legacy messages (and middle-dot / paren titles) never leak to the HUD. Never raises.
    """
    try:
        from guard_platform import guard_popup_parts

        t = (title or "").strip()
        msg = (message or "").strip()
        rule = ""
        m = _POPUP_RULE_COLON.match(t)
        if m:
            rule = (m.group(2) or "").strip()
        else:
            m2 = _POPUP_RULE_IN_TITLE.search(t)
            if m2:
                rule = m2.group(1).strip()
        if rule.lower() in _POPUP_GENERIC_RULES:
            rule = ""
        low = msg.lower()
        # File Send FULL STOP summary — keep spaced per-file sections; never flatten newlines.
        if "nothing was sent" in low and (
            "blocked:" in low
            or "redacted:" in low
            or "verification failed:" in low
            or "allowed (held)" in low
            or "remove blocked" in low
        ):
            from guard_platform import guard_popup_title

            return guard_popup_title("file_check"), msg
        if (
            low.startswith("sensitive data hidden")
            or "was blocked and hidden" in low
            or "only the masked" in low
            or "masked text was sent" in low
        ):
            notice_kind, reason = "block_masked", ""
        elif kind in ("warn", "redact"):
            notice_kind, reason = kind, msg
        else:
            notice_kind, reason = "block", msg
        # Collapse whitespace only for non-file-check bodies (single-paragraph notices).
        reason = " ".join(reason.replace("⛔", " ").split())
        rl = reason.lower()
        if (
            notice_kind == "redact"
            or "blocked by yp-raksha" in rl
            or rl in ("restricted content", "this message contains restricted content.")
        ):
            reason = ""
        return guard_popup_parts(notice_kind, host, rule, reason)
    except Exception:
        return title, message


def _guard_popup(title: str, message: str, is_block: bool, warn: bool = False, host: str = "") -> bool:
    """The ONE YP-Raksha popup (same as desktop apps): ✕ + OK, auto-close. True if shown.

    Colour: Redacted=blue, Warning=yellow, Blocked=red (title-driven; body text never flips it).
    """
    try:
        from guard_platform import guard_popup_color_kind, show_guard_popup

        hint = "warn" if warn else ("block" if is_block else "")
        kind = guard_popup_color_kind(title, message, hint)
        c_title, c_msg = _canonical_popup_text(title, message, kind, host)
        kind = guard_popup_color_kind(c_title, c_msg, kind)
        return show_guard_popup(c_title, c_msg, kind)
    except Exception:
        return False


def notify_if_no_inpage_ui(host: str, title: str, message: str, prompt: str = "") -> bool:
    """Show OS/Guard toast for policy hits when there is no in-page warning UI.

    - Desktop AI apps: show only when that app is frontmost.
    - Browser: skip only when extension already owned THIS Send (eval record), not global Connected.
    - Otherwise: show only when the Target tab is frontmost.
    True if shown.
    """
    try:
        desktop = bool(_is_desktop_app_traffic(host))
    except Exception:
        desktop = False
    if not desktop and _browser_popup_suppressed(host, prompt or ""):
        return False
    # Focus gate: never toast for background MitM / unfocused Target.
    try:
        from guard_platform import should_show_guard_notice

        if not should_show_guard_notice(host or ""):
            return False
    except Exception:
        return False
    if _guard_hud_recent():
        return False  # Guard popup already on screen — one warning per Send
    try:
        from guard_platform import guard_popups_enabled

        if not guard_popups_enabled():
            return False
    except Exception:
        pass
    _show_desktop_notification(title, message, host)
    return True


def _show_desktop_notification(title: str, message: str, host: str = "") -> None:
    """Display non-blocking native OS notification (Windows balloon / macOS Notification Center)."""
    import sys, subprocess, threading
    try:
        from guard_platform import guard_popups_enabled

        if not guard_popups_enabled():
            return
    except Exception:
        pass
    # Same Send often hits Guard 2–3 times — one popup per message.
    # Stamp is shared with the agent EXE on Windows (was Mac-only → stacked MessageBoxes).
    if _guard_hud_recent(4.0):
        return  # Guard popup already on screen — one warning per Send
    key = ((title or "").strip(), (message or "").strip())
    now = time.monotonic()
    if len(_notify_history) > 100:
        _notify_history.clear()
    if now - _notify_history.get(key, -1e9) < max(_NOTIFY_DEDUPE_SEC, 4.0):
        return
    _notify_history[key] = now
    try:
        from guard_platform import mark_guard_popup_shown

        mark_guard_popup_shown()
    except Exception:
        pass

    # Same popup the desktop-app guard shows (agent_desktop_apps): a banner alone is
    # dropped by macOS when YP_Raksha has no Notification Center permission / Focus is
    # on, so browser blocks were silent. A timed popup is always visible and closes itself.
    try:
        from guard_platform import guard_popup_color_kind

        _tone = guard_popup_color_kind(title, message)
    except Exception:
        _tone = "block"
    is_block = _tone == "block"
    is_warn = _tone == "warn"
    try:
        from guard_platform import GUARD_POPUP_SECONDS

        popup_secs = int(max(1.0, float(GUARD_POPUP_SECONDS)))
    except Exception:
        popup_secs = 4

    def _osa_str(s: str, limit: int) -> str:
        s = " ".join(str(s or "").replace("\\", " ").replace('"', "'").split())
        return s[:limit]

    def _run():
        try:
            # Shared Mac+Windows toast first (canonical title/body + OK/✕ + colour + 4s).
            if _guard_popup(title or "YP-Raksha", message or "", is_block, warn=is_warn, host=host):
                return
            safe_title = _osa_str(title or "YP-Raksha", 120) or "YP-Raksha"
            # Keep newlines for MessageBox fallback (file summaries).
            safe_msg = (message or "Policy violation detected.").replace("\r\n", "\n").replace("\r", "\n")
            safe_msg = "\n".join(
                " ".join(line.replace("\\", " ").replace('"', "'").split())
                for line in safe_msg.split("\n")
            )[:900] or "Policy violation detected."
            if sys.platform == "win32":
                import ctypes
                user32 = ctypes.windll.user32
                icon = {"block": 0x10, "warn": 0x30, "redact": 0x40}.get(_tone, 0x10)
                u_type = icon | 0x00040000 | 0x00010000
                if hasattr(user32, "MessageBoxTimeoutW"):
                    user32.MessageBoxTimeoutW(None, safe_msg, safe_title, u_type, 0, popup_secs * 1000)
                else:
                    user32.MessageBoxW(None, safe_msg, safe_title, u_type)
            elif sys.platform == "darwin":
                try:
                    subprocess.run(
                        ["osascript", "-e", f'display notification "{_osa_str(safe_msg, 450)}" with title "{safe_title}" subtitle "DLP Guardrail"'],
                        capture_output=True, timeout=3, check=False,
                    )
                except Exception:
                    pass
                # Numeric icons: inside `tell application "System Events"` the word
                # `stop` is a System Events term → compile error -2741 (0=stop, 2=caution).
                icon = "0" if is_block else ("1" if _tone == "redact" else "2")
                dialog = (
                    f'display dialog "{_osa_str(safe_msg, 450)}" with title "{safe_title}" '
                    f'buttons {{"OK"}} default button 1 with icon {icon} giving up after {popup_secs}'
                )
                d = subprocess.run(
                    ["osascript", "-e", 'tell application "System Events"', "-e", "activate", "-e", dialog, "-e", "end tell"],
                    capture_output=True, text=True, timeout=popup_secs + 8, check=False,
                )
                if d.returncode != 0 and "giving up" not in (d.stdout or ""):
                    err = (d.stderr or "").strip()
                    if err and "-128" not in err:  # -128 = user pressed OK/cancel
                        print(f"[Gateway Proxy] macOS popup failed: {err[:200]}")
                        # Fallback without System Events (no Automation permission).
                        subprocess.run(["osascript", "-e", dialog], capture_output=True, timeout=popup_secs + 8, check=False)
        except Exception as e:
            print(f"[Gateway Proxy] notification failed: {e}")
    threading.Thread(target=_run, name="guard-block-popup", daemon=True).start()


_BLOCK_DIALOG_HOSTS = ("chatgpt.com", "chat.openai.com", "claude.ai")


def _is_block_dialog_host(host: str) -> bool:
    """ChatGPT / Claude web: Block also shows a popup dialog (works with extension off)."""
    h = (host or "").lower().strip(".")
    return any(h == d or h.endswith("." + d) for d in _BLOCK_DIALOG_HOSTS)


def _show_guard_dialog(title: str, message: str, body_prefix: str, icon: str = "stop", tail: str = "") -> None:
    """macOS popup dialog for Block / Warn / Redact on browser sites. Non-blocking, auto-closes after 15 s.

    display dialog is not silenced by Focus / Do Not Disturb, unlike banner notifications.
    icon: "stop" for Block, "caution" for Warn / Redact.
    """
    import sys, subprocess, threading
    if sys.platform != "darwin":
        return
    try:
        from guard_platform import guard_popups_enabled

        if not guard_popups_enabled():
            return
    except Exception:
        pass
    if _guard_hud_recent():
        return  # Guard popup already on screen — one warning per Send
    key = (("dialog:" + (title or "").strip()), (message or "").strip())
    now = time.monotonic()
    if now - _notify_history.get(key, -1e9) < _NOTIFY_DEDUPE_SEC:
        return
    _notify_history[key] = now

    if _guard_popup(title or "YP-Raksha", message or "", icon == "stop", warn=(icon != "stop" and "warn" in (title or "").lower())):
        return

    def _run():
        try:
            safe_title = (title or "YP-Raksha Security").replace('"', '').replace("'", "").replace("\\", "")
            safe_msg = (message or "Policy violation detected.").replace('"', '').replace("'", "").replace("\\", "")[:200]
            body = f"{body_prefix}\n\n{safe_msg}"
            if tail:
                body = f"{body}\n\n{tail}"
            body = body.replace("\n", " ")
            osa = (
                f'display dialog "{body}" with title "{safe_title}" '
                f'buttons {{"OK"}} default button 1 with icon {icon} giving up after 15'
            )
            subprocess.run(["osascript", "-e", osa], timeout=25, check=False)
        except Exception:
            pass
    threading.Thread(target=_run, daemon=True).start()


def _show_block_dialog(title: str, message: str) -> None:
    """Block dialog on ChatGPT / Claude (text stays in the chat box)."""
    _show_guard_dialog(
        title,
        message,
        "Blocked by YP-Raksha Security Policy.",
        icon="stop",
        tail="Your text is still in the chat box.",
    )


def _desktop_chat_msg(msg: str) -> str:
    """Guard text for desktop in-chat inject (toast may keep the full body)."""
    fallback = "Blocked by YP-Raksha Security Policy. Your message was not sent."
    text = (msg or "").strip() or fallback
    if len(text) > 800:
        return text[:797].rstrip() + "…"
    return text


def _file_block_finish_inject(
    flow: http.HTTPFlow,
    *,
    msg: str,
    common_headers: dict,
    path: str,
    raw_body: str,
    accept: str,
    host: str,
) -> None:
    """Finish a *file* Block with Guard text in chat (browser Targets + desktop apps).

    Call only when make_blocked_response(..., desktop_finish=True). Prompt Blocks stay
    notification-only via _silent_block_response.
    """
    host_l = (host or "").lower()
    path_l = (path or "").lower().split("?", 1)[0]
    accept_l = (accept or "").lower()
    chat_msg = _desktop_chat_msg(msg)
    msg_json = json.dumps(chat_msg)
    try:
        _client = "desktop" if _is_desktop_app_traffic(host_l) else "browser"
    except Exception:
        _client = "browser"

    # Parallel/multi requests within TTL: finish silently (no second bubble).
    dedupe_key = _block_ui_dedupe_key(host_l, chat_msg)
    now_mono = time.monotonic()
    if len(_block_ui_history) > 200:
        _block_ui_history.clear()
    last_block = _block_ui_history.get(dedupe_key, 0.0)
    if now_mono - last_block < _BLOCK_UI_DEDUPE_TTL:
        _silent_block_response(flow, common_headers, path=path, raw_body=raw_body, accept=accept)
        return
    _block_ui_history[dedupe_key] = now_mono

    target_plat = ""
    try:
        _, _, target_plat = detect_target(host_l)
    except Exception:
        target_plat = ""
    plat_l = (target_plat or "").lower()

    messages_parts_body = None
    try:
        parsed = json.loads(raw_body or "")
        if isinstance(parsed, dict) and isinstance(parsed.get("messages"), list):
            if "conversation_id" in parsed or "parent_message_id" in parsed:
                messages_parts_body = parsed
            elif any(isinstance(m, dict) and isinstance(m.get("author"), dict) for m in parsed["messages"]):
                messages_parts_body = parsed
    except Exception:
        messages_parts_body = None

    is_claude_conv = (
        _completion_turn_shape(path_l, raw_body)
        or _is_anthropic_messages_api_shape(path_l, raw_body)
        or "claude.ai" in host_l
        or "anthropic.com" in host_l
        or "claude" in plat_l
        or "anthropic" in plat_l
    )
    if is_claude_conv:
        _anthropic_block_stream(flow, common_headers, chat_msg, path=path_l, raw_body=raw_body)
        _close_blocked_stream(flow)
        print(f"[Gateway Proxy] BLOCK -> completion turn file finish | {_client} | {host_l}")
        return

    is_chatgpt_conv = (
        messages_parts_body is not None
        or "chatgpt.com" in host_l
        or "openai.com" in host_l
        or "chatgpt" in plat_l
        or "openai" in plat_l
        or "/backend-api/f/conversation" in path_l
        or "/backend-api/conversation" in path_l
    )
    if is_chatgpt_conv:
        import uuid

        req_data = messages_parts_body if isinstance(messages_parts_body, dict) else {}
        if not req_data:
            try:
                req_data = json.loads(raw_body or "")
            except Exception:
                req_data = {}
        if not isinstance(req_data, dict):
            req_data = {}
        conv_id = req_data.get("conversation_id")
        user_msg_id = req_data.get("parent_message_id") or ""
        msgs = req_data.get("messages") or []
        if isinstance(msgs, list):
            for m in reversed(msgs):
                if not isinstance(m, dict):
                    continue
                author = m.get("author") if isinstance(m.get("author"), dict) else {}
                if (author.get("role") or "").lower() == "user" and m.get("id"):
                    user_msg_id = m.get("id")
                    break
        reply_msg_id = str(uuid.uuid4())
        now_ts = time.time()
        in_prog_obj = {
            "message": {
                "id": reply_msg_id,
                "author": {"role": "assistant", "name": None, "metadata": {}},
                "create_time": now_ts,
                "content": {"content_type": "text", "parts": [chat_msg]},
                "status": "in_progress",
                "end_turn": False,
                "metadata": {"parent_id": user_msg_id or None},
                "recipient": "all",
            },
            "conversation_id": conv_id,
            "error": None,
        }
        done_obj = {
            "message": {
                "id": reply_msg_id,
                "author": {"role": "assistant", "name": None, "metadata": {}},
                "create_time": now_ts,
                "update_time": None,
                "content": {"content_type": "text", "parts": [chat_msg]},
                "status": "finished_successfully",
                "end_turn": True,
                "weight": 1.0,
                "metadata": {
                    "finish_details": {"type": "stop"},
                    "is_complete": True,
                    "model_slug": "gpt-4o",
                    "parent_id": user_msg_id or None,
                },
                "recipient": "all",
            },
            "conversation_id": conv_id,
            "error": None,
        }
        sse_payload = (
            f"data: {json.dumps(in_prog_obj, ensure_ascii=False)}\n\n"
            f"data: {json.dumps(done_obj, ensure_ascii=False)}\n\n"
            "data: [DONE]\n\n"
        )
        flow.response = http.Response.make(
            200,
            sse_payload.encode("utf-8"),
            {**common_headers, "Content-Type": "text/event-stream; charset=utf-8", "X-Gateway-Blocked": "file"},
        )
        print(f"[Gateway Proxy] BLOCK -> ChatGPT conversation file finish | {_client} | {host_l}")
        return

    # Microsoft Copilot / Bing HTTP chat (browser + desktop)
    if is_event_send_chat_submit(path_l, raw_body) or (
        any(x in host_l or x in plat_l for x in ("copilot", "sydney", "edgeservices", "bing"))
        and ("/chat" in path_l or "/conversation" in path_l or "/c/api/" in path_l)
    ):
        copilot_card = {
            "type": "AdaptiveCard",
            "version": "1.5",
            "body": [{"type": "TextBlock", "text": chat_msg, "wrap": True}],
        }
        signalr_complete = {
            "type": 2,
            "item": {
                "result": {"value": "Success"},
                "messages": [{
                    "text": chat_msg,
                    "author": "bot",
                    "messageType": "Chat",
                    "contentOrigin": "DeepLeo",
                    "adaptiveCards": [copilot_card],
                }],
            },
        }
        signalr_ack = {"type": 3, "invocationId": "0"}
        event_send_sse = (
            f"data: {json.dumps(signalr_complete, ensure_ascii=False)}\n\n"
            f"data: {json.dumps(signalr_ack, ensure_ascii=False)}\n\n"
            f'data: {{"choices":[{{"index":0,"delta":{{"role":"assistant","content":{msg_json}}},"finish_reason":null}}]}}\n\n'
            'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
            "data: [DONE]\n\n"
        )
        event_send_json = json.dumps({
            "result": {"value": "Success"},
            "item": signalr_complete["item"],
            "message": {"text": chat_msg, "role": "assistant", "content": chat_msg},
            "messages": [{"text": chat_msg, "author": "bot", "role": "assistant", "content": chat_msg}],
            "text": chat_msg,
            "error": None,
            "gateway_blocked": True,
        }, ensure_ascii=False)
        use_sse = "event-stream" in accept_l or "stream" in path_l
        body = event_send_sse if use_sse else event_send_json
        ctype = "text/event-stream; charset=utf-8" if use_sse else "application/json; charset=utf-8"
        flow.response = http.Response.make(
            200,
            body.encode("utf-8"),
            {**common_headers, "Content-Type": ctype, "X-Gateway-Blocked": "file"},
        )
        print(f"[Gateway Proxy] BLOCK -> Copilot HTTP file finish | {_client} | {host_l}")
        return

    # Gemini REST / batchexecute / StreamGenerate
    is_gemini_rest = (
        ":generatecontent" in path_l
        or ":streamgeneratecontent" in path_l
        or "generativelanguage.googleapis.com" in host_l
    )
    is_gemini = (
        is_gemini_rest
        or "gemini" in plat_l
        or "gemini" in host_l
        or is_batchexecute_chat_submit(path_l, raw_body)
        or ("f.req=" in (raw_body or "") and any(
            rpc in (raw_body or "") for rpc in ("StreamGenerate", "wXbdQc", "vyAQhe", "hR32Ce")
        ))
        or "streamgenerate" in path_l
    )
    if is_gemini_rest:
        if "event-stream" in accept_l or "alt=sse" in path_l or "stream" in path_l:
            gemini_sse = (
                f'data: {{"candidates": [{{"content": {{"parts": [{{"text": {msg_json}}}], "role": "model"}}, "finishReason": "STOP"}}]}}\n\n'
            )
            flow.response = http.Response.make(
                200,
                gemini_sse.encode("utf-8"),
                {**common_headers, "Content-Type": "text/event-stream; charset=utf-8", "X-Gateway-Blocked": "file"},
            )
        else:
            gemini_json = json.dumps({
                "candidates": [{
                    "content": {"parts": [{"text": chat_msg}], "role": "model"},
                    "finishReason": "STOP",
                }]
            }, ensure_ascii=False)
            flow.response = http.Response.make(
                200,
                gemini_json.encode("utf-8"),
                {**common_headers, "Content-Type": "application/json; charset=utf-8", "X-Gateway-Blocked": "file"},
            )
        print(f"[Gateway Proxy] BLOCK -> Gemini REST file finish | {_client} | {host_l}")
        return
    if is_gemini:
        detected_rpc = "StreamGenerate"
        try:
            m_rpc = re.search(r'\[\[\["([A-Za-z0-9_]+)"', raw_body or "")
            if not m_rpc:
                m_rpc = re.search(r'%5B%5B%5B%22([A-Za-z0-9_]+)%22', raw_body or "")
            if m_rpc:
                detected_rpc = m_rpc.group(1)
        except Exception:
            pass
        if "rpcids=" in path_l:
            m_q = re.search(r"rpcids=([A-Za-z0-9_]+)", path_l)
            if m_q:
                detected_rpc = m_q.group(1)
        # Browser Gemini batchexecute: prefer an RPC that actually appears in the request.
        if detected_rpc == "StreamGenerate":
            for rpc_cand in ("StreamGenerate", "wXbdQc", "vyAQhe", "hR32Ce", "GenerateContent"):
                if rpc_cand in (raw_body or "") or rpc_cand in path_l:
                    detected_rpc = rpc_cand
                    break
        flow.response = http.Response.make(
            200,
            _gemini_block_body(chat_msg, detected_rpc),
            {
                **common_headers,
                "Content-Type": "application/json; charset=utf-8",
                "X-Content-Type-Options": "nosniff",
                "X-Gateway-Blocked": "file",
            },
        )
        print(f"[Gateway Proxy] BLOCK -> Gemini batchexecute file finish | {_client} | {host_l} | rpc={detected_rpc}")
        return

    # Perplexity ask / SSE / socket.io poll (browser + desktop)
    if is_rest_sse_ask_submit(path_l, raw_body) or "perplexity.ai" in host_l or "perplexity" in plat_l:
        ask_evt = {
            "text": chat_msg,
            "answer": chat_msg,
            "status": "completed",
            "final": True,
            "step_type": "FINAL",
            "display_model": "YP-Raksha",
            "blocks": [{
                "intended_usage": "ask_text",
                "markdown_block": {"answer": chat_msg, "chunks": [chat_msg]},
            }],
            "text_chunks": [chat_msg],
            "message": chat_msg,
            "content": chat_msg,
            "error": None,
            "gateway_blocked": True,
        }
        ask_json = json.dumps(ask_evt, ensure_ascii=False)
        if "/socket.io" in path_l:
            sio_poll = (
                f'42["query_progress",{ask_json}]\n'
                f'42["query_answered",{ask_json}]\n'
                f'42["perplexity_ask",{ask_json}]'
            )
            flow.response = http.Response.make(
                200,
                sio_poll.encode("utf-8"),
                {**common_headers, "Content-Type": "text/plain; charset=UTF-8", "X-Gateway-Blocked": "file"},
            )
            print(f"[Gateway Proxy] BLOCK -> Perplexity socket.io file finish | {_client} | {host_l}")
            return
        pplx_sse = (
            f"data: {ask_json}\n\n"
            f"event: query_progress\ndata: {ask_json}\n\n"
            f"event: query_answered\ndata: {ask_json}\n\n"
            f"event: message\ndata: {ask_json}\n\n"
            f'data: {{"text":{msg_json},"answer":{msg_json},"status":"completed","final":true}}\n\n'
            "event: end_of_stream\ndata: {}\n\n"
            "data: [DONE]\n\n"
        )
        if "application/json" in accept_l and "event-stream" not in accept_l and "/sse" not in path_l:
            flow.response = http.Response.make(
                200,
                ask_json.encode("utf-8"),
                {**common_headers, "Content-Type": "application/json; charset=utf-8", "X-Gateway-Blocked": "file"},
            )
        else:
            flow.response = http.Response.make(
                200,
                pplx_sse.encode("utf-8"),
                {**common_headers, "Content-Type": "text/event-stream; charset=utf-8", "X-Gateway-Blocked": "file"},
            )
        print(f"[Gateway Proxy] BLOCK -> Perplexity file finish | {_client} | {host_l}")
        return

    if _is_deepseek_completion(path_l, host_l) or ("deepseek" in plat_l and "completions" not in path_l):
        flow.response = http.Response.make(
            200,
            _deepseek_block_sse(chat_msg, raw_body or ""),
            {
                **common_headers,
                "Content-Type": "text/event-stream; charset=utf-8",
                "X-Accel-Buffering": "no",
                "X-Gateway-Blocked": "file",
            },
        )
        print(f"[Gateway Proxy] BLOCK -> DeepSeek file finish | {_client} | {host_l}")
        return

    # Unknown chat shape: OpenAI-compat SSE with Guard text (Tier B Targets).
    generic_sse = (
        f"data: {json.dumps({'text': chat_msg, 'message': chat_msg, 'content': chat_msg, 'role': 'assistant'}, ensure_ascii=False)}\n\n"
        f"data: {json.dumps({'choices': [{'delta': {'content': chat_msg}, 'finish_reason': None}]}, ensure_ascii=False)}\n\n"
        f"data: {json.dumps({'choices': [{'delta': {}, 'finish_reason': 'stop'}]}, ensure_ascii=False)}\n\n"
        "data: [DONE]\n\n"
    )
    flow.response = http.Response.make(
        200,
        generic_sse.encode("utf-8"),
        {**common_headers, "Content-Type": "text/event-stream; charset=utf-8", "X-Gateway-Blocked": "file"},
    )
    _close_blocked_stream(flow)
    print(f"[Gateway Proxy] BLOCK -> generic SSE file finish | {_client} | {host_l}")


# Back-compat alias (older call sites / logs).
_desktop_block_finish_inject = _file_block_finish_inject


def make_blocked_response(
    flow: http.HTTPFlow,
    rule_triggered: str,
    host: str,
    reply_text: str = "",
    *,
    desktop_finish: bool = False,
) -> None:
    """
    Block a Send: toast/notification always; optional in-chat file finish inject.

    desktop_finish=True  → file Block/Redact/FULL STOP (browser Targets + desktop apps):
                           finish the turn with Guard text in chat.
    desktop_finish=False → prompt Block (default): notification only; silent completed turn.
    """
    path = (flow.request.path or "").lower()
    host_l = (host or "").lower()
    accept = (flow.request.headers.get("Accept", "") or "").lower()
    raw_reason = (reply_text or "").strip()
    if not raw_reason or "evaluation failed" in raw_reason.lower():
        raw_reason = "Restricted Content"

    # The chat shows EXACTLY the Guard Rule's block message — no branding, prefix or suffix.
    # Only a rule with no message of its own gets the short default naming the rule.
    msg = (reply_text or "").strip()
    if not msg or "evaluation failed" in msg.lower():
        msg = _security_reply_text(rule_triggered, "")
    if not flow.metadata.get("yp_upload_retry") and not _browser_popup_suppressed(host):
        # ONE popup per Send — same title/body as desktop apps (canonical format).
        try:
            from guard_platform import guard_popup_parts

            _block_title, _block_body = guard_popup_parts(
                "block", host, rule_triggered or "", raw_reason
            )
        except Exception:
            _block_title = f"YP-Raksha - Blocked: {rule_triggered}" if rule_triggered else "YP-Raksha - Blocked"
            _block_body = raw_reason
        _show_desktop_notification(_block_title, _block_body, host)
    msg_json = json.dumps(msg)
    msg_escaped = (
        msg.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
    )

    # Mirror request origin dynamically for valid CORS (Origin: * + Credentials: true causes browser CORS failure / 'Internet Error')
    req_origin = flow.request.headers.get("Origin", "") or f"https://{flow.request.pretty_host}"
    req_headers = flow.request.headers.get("Access-Control-Request-Headers", "*")
    common_headers = {
        "Access-Control-Allow-Origin": req_origin,
        "Access-Control-Allow-Credentials": "true",
        "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS, PATCH",
        "Access-Control-Allow-Headers": req_headers,
        "Cache-Control": "no-cache",
        "Vary": "Origin",
    }

    raw_body = _request_text(flow)
    path_l_early = (path or "").lower().split("?", 1)[0]
    is_upload_ep = bool(flow.metadata.get("yp_upload_refused")) or _path_looks_like_upload(path_l_early) or any(
        x in path_l_early for x in ("/files", "/upload", "/attachments")
    )

    if is_upload_ep:
        flow.response = http.Response.make(
            403,
            b'{"error":"blocked","status":"blocked","blocked":true}',
            {**common_headers, "Content-Type": "application/json; charset=utf-8", "X-Gateway-Blocked": "upload"},
        )
        if flow.request.headers.get("x-goog-upload-command"):
            flow.response.headers["X-Goog-Upload-Status"] = "final"  # resumable client: do not retry
            # Another origin's page can only read the header when it is named here.
            flow.response.headers["Access-Control-Expose-Headers"] = "X-Goog-Upload-Status"
        return

    try:
        _desktop = bool(_is_desktop_app_traffic(host))
    except Exception:
        _desktop = False
    _client = "desktop" if _desktop else "browser"

    # Responses-API clients treat a stream without response.completed as a fault and RETRY.
    # File blocks show Guard text; prompt blocks finish silent.
    if _is_responses_api_send(path_l_early, raw_body):
        if desktop_finish:
            print(
                f"[Gateway Proxy] BLOCK Responses file finish inject | {_client} | {host_l} | rule={rule_triggered}"
            )
            _responses_api_block_response(flow, common_headers, msg, raw_body)
        else:
            print(f"[Gateway Proxy] BLOCK Responses silent complete | {_client} | {host_l} | rule={rule_triggered}")
            _responses_api_block_response(flow, common_headers, msg, raw_body, with_message=False)
        _close_blocked_stream(flow)
        return

    # File Block/Redact/FULL STOP (browser + desktop): finish turn with Guard text.
    # Prompt Block: notification + silent complete — no in-chat inject.
    if desktop_finish:
        print(
            f"[Gateway Proxy] BLOCK file finish inject | {_client} | {host_l} | rule={rule_triggered}"
        )
        _file_block_finish_inject(
            flow,
            msg=msg,
            common_headers=common_headers,
            path=path,
            raw_body=raw_body,
            accept=accept,
            host=host_l,
        )
        try:
            flow.response.headers["X-Gateway-Blocked"] = "file"
        except Exception:
            pass
        _close_blocked_stream(flow)
        return

    print(f"[Gateway Proxy] BLOCK (notification only, no page UI) | {_client} | {host_l} | rule={rule_triggered}")
    _silent_block_response(flow, common_headers, path=path, raw_body=raw_body, accept=accept)

    try:
        flow.response.headers["X-Gateway-Blocked"] = "prompt"
    except Exception:
        pass
    _close_blocked_stream(flow)
    return
    # Wire-format routing (legacy / reference — desktop live path uses _desktop_block_finish_inject):
    messages_parts_body = None
    try:
        parsed = json.loads(raw_body or "")
        if isinstance(parsed, dict) and isinstance(parsed.get("messages"), list):
            if "conversation_id" in parsed or "parent_message_id" in parsed:
                messages_parts_body = parsed
            elif any(isinstance(m, dict) and isinstance(m.get("author"), dict) for m in parsed["messages"]):
                messages_parts_body = parsed
    except Exception:
        messages_parts_body = None

    # Dedicated upload-endpoint response: return proper JSON error so SPA shows block message instead of network error
    path_l = path_l_early
    if is_upload_ep:
        upload_err_obj = {
            "error": {
                "message": msg,
                "type": "gateway_guard_blocked",
                "code": "upload_blocked",
                "rule": rule_triggered,
            },
            "detail": msg,
            "message": msg,
            "status": "blocked",
            "blocked": True,
        }
        flow.response = http.Response.make(
            400,
            json.dumps(upload_err_obj, ensure_ascii=False).encode("utf-8"),
            {**common_headers, "Content-Type": "application/json; charset=utf-8"},
        )
        return

    # Deduplicate in-chat assistant responses so parallel/multi requests within _BLOCK_UI_DEDUPE_TTL (e.g. Claude multi-file) don't paint duplicate bubbles.
    dedupe_key = _block_ui_dedupe_key(host, msg)
    now_mono = time.monotonic()
    if len(_block_ui_history) > 200:
        _block_ui_history.clear()
    last_block = _block_ui_history.get(dedupe_key, 0.0)
    if now_mono - last_block < _BLOCK_UI_DEDUPE_TTL:
        _silent_block_response(flow, common_headers, path=path, raw_body=raw_body, accept=accept)
        return
    _block_ui_history[dedupe_key] = now_mono

    target_plat = ""
    try:
        _, _, target_plat = detect_target(host_l)
    except Exception:
        target_plat = ""
    plat_l = (target_plat or "").lower()

    # Claude is decided before ChatGPT. A Claude body can also contain
    # conversation_id or parent_message_id, and that must not take the ChatGPT reply.
    is_claude_conv = (
        _is_anthropic_messages_api_shape(path, raw_body)
        or "claude.ai" in host_l
        or "anthropic.com" in host_l
        or "claude" in plat_l
        or "anthropic" in plat_l
    )
    # ── ChatGPT-shaped conversation APIs (body shape or host/path, any monitored domain) ──
    is_chatgpt_conv = not is_claude_conv and (
        messages_parts_body is not None
        or "chatgpt.com" in host_l
        or "openai.com" in host_l
        or "chatgpt" in plat_l
        or "openai" in plat_l
        or "/backend-api/f/conversation" in path
        or "/backend-api/conversation" in path
    )
    if is_chatgpt_conv:
        user_msg_id = ""
        conv_id = None
        req_data = messages_parts_body if isinstance(messages_parts_body, dict) else {}
        if not req_data:
            try:
                req_data = json.loads(flow.request.content.decode("utf-8", errors="ignore"))
            except Exception:
                req_data = {}
        if not isinstance(req_data, dict):
            req_data = {}
        conv_id = req_data.get("conversation_id")
        user_msg_id = req_data.get("parent_message_id") or ""
        msgs = req_data.get("messages") or []
        if isinstance(msgs, list):
            for m in reversed(msgs):
                if not isinstance(m, dict):
                    continue
                author = m.get("author") if isinstance(m.get("author"), dict) else {}
                if (author.get("role") or "").lower() == "user" and m.get("id"):
                    user_msg_id = m.get("id")
                    break

        import uuid
        reply_msg_id = str(uuid.uuid4())
        now_ts = time.time()

        in_prog_obj = {
            "message": {
                "id": reply_msg_id,
                "author": {"role": "assistant", "name": None, "metadata": {}},
                "create_time": now_ts,
                "content": {"content_type": "text", "parts": [msg]},
                "status": "in_progress",
                "end_turn": False,
                "metadata": {"parent_id": user_msg_id or None},
                "recipient": "all",
            },
            "conversation_id": conv_id,
            "error": None,
        }
        messages_parts_resp_obj = {
            "message": {
                "id": reply_msg_id,
                "author": {"role": "assistant", "name": None, "metadata": {}},
                "create_time": now_ts,
                "update_time": None,
                "content": {"content_type": "text", "parts": [msg]},
                "status": "finished_successfully",
                "end_turn": True,
                "weight": 1.0,
                "metadata": {
                    "finish_details": {"type": "stop"},
                    "is_complete": True,
                    "model_slug": "gpt-4o",
                    "parent_id": user_msg_id or None,
                },
                "recipient": "all",
            },
            "conversation_id": conv_id,
            "error": None,
        }
        sse_payload = f"data: {json.dumps(in_prog_obj, ensure_ascii=False)}\n\ndata: {json.dumps(messages_parts_resp_obj, ensure_ascii=False)}\n\ndata: [DONE]\n\n"
        flow.response = http.Response.make(
            200,
            sse_payload.encode("utf-8"),
            {**common_headers, "Content-Type": "text/event-stream; charset=utf-8"},
        )
        return

    # ── Claude / Anthropic chat APIs (path/body shape) ──
    if is_claude_conv:
        anthropic_sse = (
            'event: message_start\n'
            'data: {"type":"message_start","message":{"id":"msg_gateway_block","type":"message",'
            '"role":"assistant","content":[],"model":"gateway-guard","stop_reason":null}}\n\n'
            'event: content_block_start\n'
            'data: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n'
            'event: content_block_delta\n'
            f'data: {{"type":"content_block_delta","index":0,"delta":{{"type":"text_delta","text":{msg_json}}}}}\n\n'
            'event: content_block_stop\n'
            'data: {"type":"content_block_stop","index":0}\n\n'
            'event: message_delta\n'
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn","stop_sequence":null},"usage":{"output_tokens":1}}\n\n'
            'event: message_stop\n'
            'data: {"type":"message_stop"}\n\n'
            # No legacy "event: completion" here: claude.ai appends its text to the
            # delta text, which painted the block message twice in one bubble.
        )
        flow.response = http.Response.make(
            200,
            anthropic_sse.encode("utf-8"),
            {
                **common_headers,
                "Content-Type": "text/event-stream; charset=utf-8",
                "X-Accel-Buffering": "no",
            },
        )
        return

    # ── Microsoft Copilot / Bing (request shape) ──
    if is_event_send_chat_submit(path, raw_body) or (
        any(x in host_l or x in plat_l for x in ("copilot", "sydney", "edgeservices", "bing"))
        and ("/chat" in path or "/conversation" in path)
    ):
        copilot_card = {
            "type": "AdaptiveCard",
            "version": "1.5",
            "body": [{"type": "TextBlock", "text": msg, "wrap": True}],
        }
        signalr_complete = {
            "type": 2,
            "item": {
                "result": {"value": "Success"},
                "messages": [{
                    "text": msg,
                    "author": "bot",
                    "messageType": "Chat",
                    "contentOrigin": "DeepLeo",
                    "adaptiveCards": [copilot_card],
                }],
            },
        }
        signalr_ack = {"type": 3, "invocationId": "0"}

        event_send_sse = (
            f"data: {json.dumps(signalr_complete, ensure_ascii=False)}\n\n"
            f"data: {json.dumps(signalr_ack, ensure_ascii=False)}\n\n"
            f'data: {{"choices":[{{"index":0,"delta":{{"role":"assistant","content":{msg_json}}},"finish_reason":null}}]}}\n\n'
            'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
            "data: [DONE]\n\n"
        )
        # Also provide a Graph-style message payload some Copilot UIs accept
        event_send_json = json.dumps({
            "result": {"value": "Success"},
            "item": {
                "result": {"value": "Success"},
                "messages": [{
                    "text": msg,
                    "author": "bot",
                    "messageType": "Chat",
                    "contentOrigin": "DeepLeo",
                    "adaptiveCards": [copilot_card],
                }],
            },
            "message": {"text": msg, "role": "assistant", "content": msg},
            "messages": [{"text": msg, "author": "bot", "role": "assistant", "content": msg}],
            "text": msg,
            "error": None,
            "gateway_blocked": True,
        }, ensure_ascii=False)
        body = event_send_sse if "event-stream" in accept or "stream" in path else event_send_json
        ctype = (
            "text/event-stream; charset=utf-8"
            if body == event_send_sse
            else "application/json; charset=utf-8"
        )
        flow.response = http.Response.make(
            200,
            body.encode("utf-8"),
            {**common_headers, "Content-Type": ctype},
        )
        return

    # ── Perplexity (request shape) ──
    if is_rest_sse_ask_submit(path, raw_body) or "perplexity.ai" in host_l or "perplexity" in plat_l:
        # Ask-text UIs read text, answer, or a markdown block. Same reply across all shapes.
        ask_evt = {
            "text": msg,
            "answer": msg,
            "status": "completed",
            "final": True,
            "step_type": "FINAL",
            "display_model": "YP-Raksha",
            "blocks": [{
                "intended_usage": "ask_text",
                "markdown_block": {"answer": msg, "chunks": [msg]},
            }],
            "text_chunks": [msg],
            "message": msg,
            "content": msg,
            "error": None,
            "gateway_blocked": True,
        }
        ask_json = json.dumps(ask_evt, ensure_ascii=False)

        # Socket.io polling transport
        if "/socket.io" in path:
            sio_poll = (
                f'42["query_progress",{ask_json}]\n'
                f'42["query_answered",{ask_json}]\n'
                f'42["perplexity_ask",{ask_json}]'
            )
            flow.response = http.Response.make(
                200,
                sio_poll.encode("utf-8"),
                {**common_headers, "Content-Type": "text/plain; charset=UTF-8"},
            )
            return

        pplx_sse = (
            f"data: {ask_json}\n\n"
            f"event: query_progress\ndata: {ask_json}\n\n"
            f"event: query_answered\ndata: {ask_json}\n\n"
            f"event: message\ndata: {ask_json}\n\n"
            f'data: {{"text":{msg_json},"answer":{msg_json},"status":"completed","final":true}}\n\n'
            "event: end_of_stream\ndata: {}\n\n"
            "data: [DONE]\n\n"
        )
        if "application/json" in accept and "event-stream" not in accept and "/sse" not in path:
            flow.response = http.Response.make(
                200,
                ask_json.encode("utf-8"),
                {**common_headers, "Content-Type": "application/json; charset=utf-8"},
            )
            return

        flow.response = http.Response.make(
            200,
            pplx_sse.encode("utf-8"),
            {**common_headers, "Content-Type": "text/event-stream; charset=utf-8"},
        )
        return

    # ── Gemini REST / Google AI Studio API ──
    path_l = (path or "").lower()
    is_gemini_rest = (
        ":generatecontent" in path_l
        or ":streamgeneratecontent" in path_l
        or "generativelanguage.googleapis.com" in host_l
    )
    if is_gemini_rest:
        if "event-stream" in accept or "alt=sse" in path_l or "stream" in path_l:
            gemini_sse = (
                f'data: {{"candidates": [{{"content": {{"parts": [{{"text": {msg_json}}}], "role": "model"}}, "finishReason": "STOP"}}]}}\n\n'
            )
            flow.response = http.Response.make(
                200,
                gemini_sse.encode("utf-8"),
                {**common_headers, "Content-Type": "text/event-stream; charset=utf-8"},
            )
            return
        gemini_json = json.dumps({
            "candidates": [{
                "content": {"parts": [{"text": msg}], "role": "model"},
                "finishReason": "STOP",
            }]
        }, ensure_ascii=False)
        flow.response = http.Response.make(
            200,
            gemini_json.encode("utf-8"),
            {**common_headers, "Content-Type": "application/json; charset=utf-8"},
        )
        return

    # ── Gemini (request shape or dynamic platform / domain) ──
    is_gemini = (
        "gemini" in plat_l
        or "gemini" in host_l
        or is_batchexecute_chat_submit(path, raw_body)
        or ("f.req=" in (raw_body or "") and any(rpc in (raw_body or "") for rpc in ("StreamGenerate", "wXbdQc", "vyAQhe", "hR32Ce")))
        or "streamgenerate" in path
    )
    if is_gemini:
        detected_rpc = "StreamGenerate"
        try:
            m_rpc = re.search(r'\[\[\["([A-Za-z0-9_]+)"', raw_body or "")
            if not m_rpc:
                m_rpc = re.search(r'%5B%5B%5B%22([A-Za-z0-9_]+)%22', raw_body or "")
            if m_rpc:
                detected_rpc = m_rpc.group(1)
        except Exception:
            pass
        if "rpcids=" in path:
            m_q = re.search(r'rpcids=([A-Za-z0-9_]+)', path)
            if m_q:
                detected_rpc = m_q.group(1)
        if detected_rpc == "StreamGenerate":
            for rpc_cand in ("StreamGenerate", "wXbdQc", "vyAQhe", "hR32Ce", "GenerateContent"):
                if rpc_cand in (raw_body or "") or rpc_cand in path:
                    detected_rpc = rpc_cand
                    break

        flow.response = http.Response.make(
            200,
            _gemini_block_body(msg, detected_rpc),
            {**common_headers, "Content-Type": "application/json; charset=utf-8", "X-Content-Type-Options": "nosniff"},
        )
        return

    # ── DeepSeek web chat (singular /chat/completion) vs API (/chat/completions) ──
    if _is_deepseek_completion(path, host_l) or ("deepseek" in plat_l and "completions" not in path):
        flow.response = http.Response.make(
            200,
            _deepseek_block_sse(msg, raw_body or ""),
            {**common_headers, "Content-Type": "text/event-stream; charset=utf-8", "X-Accel-Buffering": "no"},
        )
        return

    # ── Lovable AI (lovable.dev / lovable.app) ──
    if "lovable" in host_l or "lovable.dev" in host_l or "lovable" in plat_l:
        lovable_chunk = {
            "id": "gateway-security-block",
            "role": "assistant",
            "message": msg,
            "text": msg,
            "content": msg,
            "delta": {"role": "assistant", "content": msg, "text": msg},
            "choices": [{"index": 0, "delta": {"content": msg, "role": "assistant"}, "message": {"role": "assistant", "content": msg}, "finish_reason": None}],
            "status": "blocked",
            "finish_reason": None,
        }
        lovable_done = {
            "id": "gateway-security-block",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            "status": "completed",
            "finish_reason": "stop",
        }
        lovable_sse = (
            f"data: {json.dumps(lovable_chunk, ensure_ascii=False)}\n\n"
            f"data: {json.dumps(lovable_done, ensure_ascii=False)}\n\n"
            "data: [DONE]\n\n"
        )
        if "event-stream" in accept or "stream" in path or "/chat" in path:
            flow.response = http.Response.make(
                200,
                lovable_sse.encode("utf-8"),
                {**common_headers, "Content-Type": "text/event-stream; charset=utf-8"},
            )
            return
        flow.response = http.Response.make(
            200,
            json.dumps({
                "id": "gateway-security-block",
                "message": msg,
                "text": msg,
                "content": msg,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": msg}, "finish_reason": "stop"}],
                "status": "blocked",
                "success": True,
            }, ensure_ascii=False).encode("utf-8"),
            {**common_headers, "Content-Type": "application/json; charset=utf-8"},
        )
        return

    # ── Mistral AI (chat.mistral.ai / console.mistral.ai) ──
    if "mistral.ai" in host_l or "mistral" in host_l or "mistral" in plat_l:
        now_t = int(time.time())
        mistral_chunk = {
            "id": "gateway-reply",
            "object": "chat.completion.chunk",
            "created": now_t,
            "model": "mistral-large-latest",
            "choices": [{
                "index": 0,
                "delta": {"role": "assistant", "content": msg, "text": msg},
                "finish_reason": None,
            }],
            "text": msg,
            "content": msg,
        }
        mistral_done = {
            "id": "gateway-reply",
            "object": "chat.completion.chunk",
            "created": now_t,
            "model": "mistral-large-latest",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
        mistral_sse = (
            f"data: {json.dumps(mistral_chunk, ensure_ascii=False)}\n\n"
            f"data: {json.dumps(mistral_done, ensure_ascii=False)}\n\n"
            "data: [DONE]\n\n"
        )
        if "application/json" in accept and "event-stream" not in accept and "/stream" not in path:
            mistral_json = {
                "id": "gateway-reply",
                "object": "chat.completion",
                "created": now_t,
                "model": "mistral-large-latest",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": msg}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": max(1, len(msg) // 4), "total_tokens": 10 + max(1, len(msg) // 4)},
            }
            flow.response = http.Response.make(
                200,
                json.dumps(mistral_json, ensure_ascii=False).encode("utf-8"),
                {**common_headers, "Content-Type": "application/json; charset=utf-8"},
            )
            return
        flow.response = http.Response.make(
            200,
            mistral_sse.encode("utf-8"),
            {**common_headers, "Content-Type": "text/event-stream; charset=utf-8"},
        )
        return

    # ── OpenAI-compatible SSE (Accept/path/body stream flag — any admin-added domain) ──
    raw_low = (raw_body or "").lower()
    is_explicit_non_stream = '"stream":false' in raw_low.replace(" ", "") or '"stream": false' in raw_low
    wants_stream = not is_explicit_non_stream and (
        "event-stream" in accept
        or "chat/completions" in path
        or "/chat/completion" in path
        or "/api/chat" in path
        or "/stream" in path
        or path.endswith("/stream")
        or "stream" in path and ("completion" in path or "chat" in path or "generate" in path)
        or '"stream":true' in raw_low.replace(" ", "")
        or '"stream": true' in raw_low
    )
    if wants_stream:
        # Session-completion pages read delta.content, a plain "v" string, or "text".
        chunk = {
            "id": "gateway-reply",
            "object": "chat.completion.chunk",
            "choices": [{
                "index": 0,
                "delta": {"role": "assistant", "content": msg, "text": msg, "type": "text"},
                "finish_reason": None,
            }],
            "v": msg,
            "text": msg,
            "content": msg,
        }
        done = {
            "id": "gateway-reply",
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
        openai_sse = (
            f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
            f"data: {json.dumps(done, ensure_ascii=False)}\n\n"
            "data: [DONE]\n\n"
        )
        flow.response = http.Response.make(
            200,
            openai_sse.encode("utf-8"),
            {**common_headers, "Content-Type": "text/event-stream; charset=utf-8"},
        )
        return

    # ── Fallback for ANY other Target Website ──
    # Many UIs (Abacus, Poe, custom chat apps) ignore plain OpenAI JSON and keep spinning.
    # Emit a multi-shape body + SSE twin so at least one field the SPA reads shows the block message.
    multi = {
        "id": "gateway-security-block",
        "object": "chat.completion",
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": msg},
            "delta": {"role": "assistant", "content": msg},
            "text": msg,
            "finish_reason": "stop",
        }],
        "message": {
            "id": "gateway-security-block",
            "role": "assistant",
            "author": {"role": "assistant"},
            "content": msg,
            "text": msg,
            "parts": [msg],
            "content_type": "text",
        },
        "messages": [{"role": "assistant", "content": msg, "text": msg}],
        "text": msg,
        "content": msg,
        "answer": msg,
        "reply": msg,
        "response": msg,
        "output": msg,
        "result": {
            "content": [{"type": "text", "text": msg}],
            "message": msg,
            "text": msg,
        },
        "data": {"message": msg, "text": msg, "content": msg, "answer": msg},
        "error": None,
        "gateway": {
            "blocked": True,
            "rule": rule_triggered,
            "message": msg,
        },
        # Some SPAs surface server "detail" / "error_message" even on HTTP 200.
        "detail": msg,
        "error_message": msg,
        "status": "ok",
        "success": True,
    }
    # Prefer SSE when the path looks chatty — stops infinite "thinking" loaders on unknown sites.
    chatty_path = any(
        x in path
        for x in (
            "chat", "message", "completion", "generate", "ask", "prompt",
            "conversation", "thread", "query", "agent", "llm", "ai/",
        )
    )
    if chatty_path and not is_explicit_non_stream and not ("application/json" in accept and "event-stream" not in accept):
        sse_lines = (
            f"data: {json.dumps({'text': msg, 'message': msg, 'content': msg, 'role': 'assistant'}, ensure_ascii=False)}\n\n"
            f"data: {json.dumps({'choices': [{'delta': {'content': msg}, 'finish_reason': None}]}, ensure_ascii=False)}\n\n"
            f"data: {json.dumps({'choices': [{'delta': {}, 'finish_reason': 'stop'}]}, ensure_ascii=False)}\n\n"
            f"data: {json.dumps(multi, ensure_ascii=False)}\n\n"
            "data: [DONE]\n\n"
        )
        flow.response = http.Response.make(
            200,
            sse_lines.encode("utf-8"),
            {**common_headers, "Content-Type": "text/event-stream; charset=utf-8"},
        )
        return

    flow.response = http.Response.make(
        200,
        json.dumps(multi, ensure_ascii=False).encode("utf-8"),
        {**common_headers, "Content-Type": "application/json; charset=utf-8"},
    )




def _json_body_dict(raw_body: str) -> dict:
    text = raw_body or ""
    if isinstance(raw_body, (bytes, bytearray)):
        data = bytes(raw_body)
        if data[:2] == b"\x1f\x8b":
            try:
                import gzip
                data = gzip.decompress(data)
            except Exception:
                pass
        text = data.decode("utf-8", "ignore")
    elif text and not text.lstrip()[:1] in "{[":
        try:
            import gzip
            text = gzip.decompress(text.encode("latin1", "ignore")).decode("utf-8")
        except Exception:
            pass
    if not text or text.lstrip()[:1] != "{":
        return {}
    try:
        data = json.loads(text)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _thinking_mode_open(data: dict, path_l: str, body_readable: bool) -> bool:
    """Completion turns that opened thinking must receive a closed thinking block."""
    if "thinking_mode" in data:
        mode = data.get("thinking_mode")
        if mode in (None, False, "", "off", "none", "disabled", "Off"):
            return False
        return True
    # Gzip/unreadable body on a completion path: current web turns open thinking.
    return (not body_readable) and "chat_conversations" in (path_l or "") and "completion" in (path_l or "")


def _anthropic_block_sse(msg: str, path: str = "", raw_body: str = "", *, with_message: bool = True) -> bytes:
    """Finished messages stream for one blocked turn.

    Completion-turn shape (chat_conversations/.../completion, turn_message_uuids,
    thinking_mode) gets the events that UI waits on: conversation_ready, the
    request's assistant uuid, message_limit, message_stop, and CRLF framing.
    An empty thinking block is omitted so the finished turn does not keep a
    Thought process label. Messages API shape keeps the Anthropic event sequence
    and ends on message_stop. Block text is written once.
    """
    text = (msg or "").strip()
    if with_message and not text:
        text = BLOCK_REPLY_FALLBACK_TEXT
    path_l = (path or "").lower().split("?", 1)[0]
    data = _json_body_dict(raw_body or "")
    body_readable = bool(data) or (raw_body or "").lstrip()[:1] == "{"
    completion = _completion_turn_shape(path_l, raw_body or "")
    turn = data.get("turn_message_uuids") if isinstance(data.get("turn_message_uuids"), dict) else {}
    assistant_uuid = str(turn.get("assistant_message_uuid") or "").strip()
    human_uuid = str(turn.get("human_message_uuid") or "").strip()
    parent_uuid = str(data.get("parent_message_uuid") or human_uuid or "").strip()
    model = str(data.get("model") or "yp-raksha")
    msg_id = assistant_uuid or "msg_yp_block"
    nl = "\r\n" if completion else "\n"
    events: list[tuple[str, dict]] = []
    if completion:
        events.append(("conversation_ready", {"type": "conversation_ready"}))
    message = {
        "id": msg_id,
        "type": "message",
        "role": "assistant",
        "content": [],
        "model": model,
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 0, "output_tokens": 0},
    }
    if completion:
        message["uuid"] = msg_id
        if parent_uuid:
            message["parent_uuid"] = parent_uuid
    events.append(("message_start", {"type": "message_start", "message": message}))
    index = 0
    if with_message:
        events.append(("content_block_start", {
            "type": "content_block_start",
            "index": index,
            "content_block": {"type": "text", "text": ""},
        }))
        events.append(("content_block_delta", {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "text_delta", "text": text},
        }))
        events.append(("content_block_stop", {"type": "content_block_stop", "index": index}))
    events.append(("message_delta", {
        "type": "message_delta",
        "delta": {"stop_reason": "end_turn", "stop_sequence": None},
        "usage": {"output_tokens": max(1, len(text) // 4) if with_message else 0},
    }))
    if completion:
        events.append(("message_limit", {
            "type": "message_limit",
            "message_limit": {"type": "within_limit", "resetsAt": None, "remaining": None},
        }))
    events.append(("message_stop", {"type": "message_stop"}))
    body = "".join(
        f"event: {name}{nl}data: {json.dumps(payload, ensure_ascii=False)}{nl}{nl}"
        for name, payload in events
    )
    return body.encode("utf-8")


def _anthropic_block_stream(flow, common_headers: dict, msg: str, path: str = "", raw_body: str = "") -> None:
    if not path:
        path = getattr(flow.request, "path", "") or ""
    if not raw_body:
        raw_body = _request_text(flow)
    raw = _anthropic_block_sse(msg, path, raw_body, with_message=True)
    flow.response = http.Response.make(
        200, raw,
        {**common_headers, "Content-Type": "text/event-stream; charset=utf-8", "X-Accel-Buffering": "no",
         "X-Gateway-Blocked": "file"},
    )
    _close_blocked_stream(flow)
    print(f"[Gateway Proxy] BLOCK -> completion turn with reason | {(flow.request.pretty_host or '').lower()}")


def _is_responses_api_send(path_l: str, raw_body: str) -> bool:
    if not (path_l or "").rstrip("/").endswith("/responses"):
        return False
    s = (raw_body or "").lstrip()
    if not s.startswith("{"):
        return False
    try:
        return isinstance(json.loads(s).get("input"), (list, str))
    except Exception:
        return False


def _responses_api_block_response(
    flow, common_headers: dict, msg: str, raw_body: str, *, with_message: bool = True
) -> None:
    """Complete a Responses-API turn so the client does not retry.

    with_message=True  → assistant output is the Guard block text (file finish inject).
    with_message=False → completed with empty output (prompt Block: toast only).
    """
    try:
        req = json.loads(raw_body or "{}")
        stream = bool(req.get("stream"))
    except Exception:
        req, stream = {}, True
    kind = "file" if with_message else "prompt"
    events = _responses_api_block_events(msg, str(req.get("model") or ""), with_message=with_message)
    if not stream:
        flow.response = http.Response.make(
            200, json.dumps(events[-1]["response"], ensure_ascii=False).encode("utf-8"),
            {**common_headers, "Content-Type": "application/json; charset=utf-8", "X-Gateway-Blocked": kind},
        )
        return
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n" for e in events)
    flow.response = http.Response.make(
        200, body.encode("utf-8"),
        {**common_headers, "Content-Type": "text/event-stream; charset=utf-8", "X-Accel-Buffering": "no",
         "X-Gateway-Blocked": kind},
    )
    print(f"[Gateway Proxy] BLOCK -> Responses {'file turn completed' if with_message else 'silent complete'}"
          f" | {(flow.request.pretty_host or '').lower()}")


def _responses_api_block_events(msg: str, model: str = "", *, with_message: bool = True, rid: str | None = None) -> list[dict]:
    """Events of one finished Responses-API turn, shared by the SSE and the WebSocket wire."""
    import uuid

    mid = "msg_yp_" + uuid.uuid4().hex[:24]
    usage = {"input_tokens": 0, "input_tokens_details": {"cached_tokens": 0},
             "output_tokens": 0, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 0}
    base = {"id": "resp_yp_" + uuid.uuid4().hex[:24] if rid is None else rid,
            "object": "response", "model": model, "created_at": int(time.time())}
    created = {"type": "response.created", "response": dict(base, status="in_progress", output=[])}
    if not with_message:
        return [created, {"type": "response.completed", "response": dict(base, status="completed", output=[], usage=usage)}]
    text = (msg or "").strip() or BLOCK_REPLY_FALLBACK_TEXT
    part = {"type": "output_text", "text": text, "annotations": []}
    item = {"type": "message", "id": mid, "role": "assistant", "status": "completed", "content": [part]}
    at = {"item_id": mid, "output_index": 0, "content_index": 0}
    return [
        created,
        {"type": "response.output_item.added", "output_index": 0, "item": dict(item, status="in_progress", content=[])},
        {"type": "response.content_part.added", **at, "part": dict(part, text="")},
        {"type": "response.output_text.delta", **at, "delta": text},
        {"type": "response.output_text.done", **at, "text": text},
        {"type": "response.content_part.done", **at, "part": part},
        {"type": "response.output_item.done", "output_index": 0, "item": item},
        {"type": "response.completed", "response": dict(base, status="completed", output=[item], usage=usage)},
    ]


def _ws_frames_responses(reply: str, request_frame: str = "", *, with_message: bool = True) -> list[bytes]:
    """Responses API over WebSocket (ChatGPT desktop app): one JSON event per text frame.

    The turn carries no response id. The server never saw it, so a client that continued from an
    invented id would get "previous response not found" on the next message.
    """
    try:
        model = str(json.loads(request_frame or "{}").get("model") or "")
    except Exception:
        model = ""
    return [json.dumps(e, ensure_ascii=False).encode("utf-8")
            for e in _responses_api_block_events(reply, model, with_message=with_message, rid="")]


def _is_responses_api_ws(path: str, frame: str) -> bool:
    if (path or "").lower().split("?", 1)[0].rstrip("/").endswith("/responses"):
        return True
    return bool(re.match(r'\s*\{\s*"type"\s*:\s*"response\.create"', frame or ""))


BLOCK_REPLY_FALLBACK_TEXT = "Blocked by YP-Raksha Security Policy. Your message was not sent."


def _replace_prompt_in_json_tree(node, original: str, warned: str):
    """Returns (node, changed). Recurses into strings that are themselves JSON (Gemini f.req)."""
    if isinstance(node, str):
        s = node.strip()
        if len(s) >= 2 and s[0] in "[{" and s[-1] in "]}":
            try:
                inner = json.loads(s)
            except ValueError:
                inner = None
            if inner is not None:
                inner, changed = _replace_prompt_in_json_tree(inner, original, warned)
                if changed:
                    return json.dumps(inner, ensure_ascii=False, separators=(",", ":")), True
        if original in node:
            return node.replace(original, warned), True
        orig_s = original.strip()
        warn_s = warned.strip()
        if orig_s and orig_s in node:
            return node.replace(orig_s, warn_s), True
        if orig_s and " ".join(orig_s.split()) in " ".join(node.split()):
            orig_words = orig_s.split()
            if orig_words:
                pat = r"\s+".join(re.escape(w) for w in orig_words)
                try:
                    subbed, count = re.subn(pat, warn_s, node)
                    if count > 0:
                        return subbed, True
                except Exception:
                    pass
        return node, False
    if isinstance(node, list):
        changed = False
        for i, item in enumerate(node):
            node[i], c = _replace_prompt_in_json_tree(item, original, warned)
            changed = changed or c
        return node, changed
    if isinstance(node, dict):
        changed = False
        for k in list(node):
            node[k], c = _replace_prompt_in_json_tree(node[k], original, warned)
            changed = changed or c
        return node, changed
    return node, False


def _inject_warned_json(raw_text: str, original: str, warned: str) -> str | None:
    # SignalR (Copilot/Bing) frames are JSON records separated by \x1e.
    sep = "\x1e" if "\x1e" in raw_text else ""
    records = raw_text.split(sep) if sep else [raw_text]
    changed_any = False
    out = []
    for rec in records:
        if not rec.strip():
            out.append(rec)
            continue
        try:
            obj = json.loads(rec)
        except ValueError:
            if original in rec:
                rec = rec.replace(original, warned)
                changed_any = True
            elif original.strip() and original.strip() in rec:
                rec = rec.replace(original.strip(), warned.strip())
                changed_any = True
            out.append(rec)
            continue
        # Specific Copilot SignalR inspection (text, rawText, hiddenText, spokenText, rawUserQuery)
        rec_changed = False
        if isinstance(obj, dict) and isinstance(obj.get("arguments"), list):
            for arg in obj["arguments"]:
                if isinstance(arg, dict):
                    msg = arg.get("message")
                    if isinstance(msg, dict):
                        for mk in ("text", "rawText", "hiddenText", "spokenText"):
                            if isinstance(msg.get(mk), str):
                                val = msg[mk]
                                if original in val:
                                    msg[mk] = val.replace(original, warned)
                                    rec_changed = True
                                elif original.strip() and original.strip() in val:
                                    msg[mk] = val.replace(original.strip(), warned.strip())
                                    rec_changed = True
                                elif val.strip() == original.strip():
                                    msg[mk] = warned
                                    rec_changed = True
                    for rk in ("rawUserQuery", "text", "query", "userMessage"):
                        if isinstance(arg.get(rk), str):
                            val = arg[rk]
                            if original in val:
                                arg[rk] = val.replace(original, warned)
                                rec_changed = True
                            elif original.strip() and original.strip() in val:
                                arg[rk] = val.replace(original.strip(), warned.strip())
                                rec_changed = True
                            elif val.strip() == original.strip():
                                arg[rk] = warned
                                rec_changed = True
        obj, changed = _replace_prompt_in_json_tree(obj, original, warned)
        changed_any = changed_any or changed or rec_changed
        out.append(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) if (changed or rec_changed) else rec)
    return sep.join(out) if changed_any else None


def _inject_warned_form(raw_text: str, original: str, warned: str) -> str | None:
    pairs = urllib.parse.parse_qsl(raw_text, keep_blank_values=True)
    if not pairs:
        return None
    changed_any = False
    new_pairs = []
    for k, v in pairs:
        nv = inject_warned_prompt(v, original, warned) if v else None
        if nv is not None:
            changed_any = True
            new_pairs.append((k, nv))
        else:
            new_pairs.append((k, v))
    return urllib.parse.urlencode(new_pairs) if changed_any else None


def inject_warned_prompt(raw_text: str, original: str, warned: str) -> str | None:
    """Rewrite a Send body (JSON, nested JSON strings, form f.req, SignalR frames) so the AI
    receives `warned` instead of `original`. The result stays valid for the site's parser."""
    if not raw_text or not original or not warned or original == warned:
        return None
    head = raw_text.lstrip(" \t\r\n\x1e")[:1]
    if head in ("{", "[") or "\x1e" in raw_text:
        rewritten = _inject_warned_json(raw_text, original, warned)
        if rewritten is not None:
            return rewritten
    elif "=" in raw_text and original not in raw_text:
        rewritten = _inject_warned_form(raw_text, original, warned)
        if rewritten is not None:
            return rewritten

    # Partial / non-standard JSON: swap the JSON-escaped form so the string stays valid.
    for ensure_ascii in (False, True):
        ov = json.dumps(original, ensure_ascii=ensure_ascii)[1:-1]
        wv = json.dumps(warned, ensure_ascii=ensure_ascii)[1:-1]
        if ov in raw_text:
            return raw_text.replace(ov, wv)
    # Never whole-body replace for 1–2 char prompts — hits JSON keys / enum tokens first.
    o_strip = (original or "").strip()
    if len(o_strip) <= 2:
        return None
    if original in raw_text:
        return raw_text.replace(original, warned)
    if o_strip and o_strip in raw_text:
        return raw_text.replace(o_strip, (warned or "").strip())
    # Aadhaar-style spacing variants: "4743 3478 3833" vs "4743  3478 3833" / NBSP.
    import re as _re
    spaced = _re.sub(r"\s+", r"\\s+", _re.escape(original.strip()))
    try:
        if spaced and _re.search(spaced, raw_text):
            return _re.sub(spaced, lambda _m: warned.strip(), raw_text, count=1)
    except Exception:
        pass
    o_digits = "".join(ch for ch in original if ch.isdigit())
    if len(o_digits) >= 6 and len(o_digits) >= int(max(len(original.strip()), 1) * 0.5):
        # Build masked digit string from warned (digits + X), keep length of original digits.
        w_mask = "".join(ch for ch in warned if ch.isdigit() or ch.upper() == "X")
        if len(w_mask) == len(o_digits) and o_digits in raw_text and w_mask != o_digits:
            return raw_text.replace(o_digits, w_mask, 1)
    return None


def _split_length_prefixed_frames(data: bytes) -> list[tuple[int, bytes]] | None:
    """Connect / gRPC-web envelopes: 1 flag byte + 4-byte big-endian length + payload, repeated."""
    frames: list[tuple[int, bytes]] = []
    i = 0
    while i < len(data):
        if len(data) - i < 5:
            return None
        flag = data[i]
        n = int.from_bytes(data[i + 1:i + 5], "big")
        if flag not in (0x00, 0x01, 0x02, 0x03, 0x80, 0x81) or i + 5 + n > len(data):
            return None
        frames.append((flag, data[i + 5:i + 5 + n]))
        i += 5 + n
    return frames or None


def _inject_warned_framed(data: bytes, original: str, warned: str) -> bytes | None:
    frames = _split_length_prefixed_frames(data)
    if not frames:
        return None
    out = bytearray()
    changed = False
    for flag, payload in frames:
        body = payload
        if flag == 0x00 and payload.lstrip()[:1] in (b"{", b"["):
            try:
                rewritten = inject_warned_prompt(payload.decode("utf-8"), original, warned)
            except UnicodeDecodeError:
                rewritten = None
            if rewritten is not None:
                body = rewritten.encode("utf-8")
                changed = True
        out += bytes([flag]) + len(body).to_bytes(4, "big") + body
    return bytes(out) if changed else None


def _inject_warned_multipart(data: bytes, content_type: str, original: str, warned: str) -> bytes | None:
    """Rewrite only text fields; file parts keep their exact bytes."""
    m = re.search(r'boundary="?([^";]+)"?', content_type or "", re.IGNORECASE)
    if m:
        boundary = m.group(1).strip().encode("latin-1", errors="ignore")
    else:
        first = data.split(b"\r\n", 1)[0]
        if not first.startswith(b"--"):
            return None
        boundary = first[2:]
    delim = b"--" + boundary
    chunks = data.split(delim)
    out = [chunks[0]]
    changed = False
    for chunk in chunks[1:]:
        head_end = chunk.find(b"\r\n\r\n")
        if head_end == -1 or chunk.startswith(b"--") or b"filename=" in chunk[:head_end].lower():
            out.append(chunk)
            continue
        rest = chunk[head_end + 4:]
        trail = b"\r\n" if rest.endswith(b"\r\n") else b""
        try:
            text = (rest[:-2] if trail else rest).decode("utf-8")
        except UnicodeDecodeError:
            out.append(chunk)
            continue
        rewritten = inject_warned_prompt(text, original, warned)
        if rewritten is None:
            out.append(chunk)
            continue
        changed = True
        out.append(chunk[:head_end + 4] + rewritten.encode("utf-8") + trail)
    return delim.join(out) if changed else None


def inject_warned_into_request(flow, raw_text: str, original: str, warned: str) -> bool:
    """Forward `warned` instead of `original` in whatever shape the Send used. True when rewritten."""
    req = flow.request
    data = req.content or b""
    if not data:
        pairs = list(req.query.items(multi=True))
        if not any(original in v for _, v in pairs):
            return False
        req.query = [(k, v.replace(original, warned)) for k, v in pairs]
        return True
    ct = req.headers.get("content-type", "")
    new = _inject_warned_framed(data, original, warned)
    if new is None and ("multipart" in ct.lower() or data.startswith(b"--")) and b"content-disposition" in data[:4096].lower():
        new = _inject_warned_multipart(data, ct, original, warned)
        if new is None:
            return False
    if new is None:
        text = inject_warned_prompt(raw_text, original, warned)
        if not text and original and original.strip() in raw_text:
            text = raw_text.replace(original.strip(), warned.strip())
        new = text.encode("utf-8") if text is not None else None
    if new is None and original and original.strip().encode("utf-8") in data:
        new = data.replace(original.strip().encode("utf-8"), warned.strip().encode("utf-8"))
    if new is None:
        return False
    req.content = new
    return True


# ─────────────────────────────────────────────
# mitmproxy Addon Class
# ─────────────────────────────────────────────


# ── Corporate account (Guard alone) ──────────────────────────────────────────
# Which login a Send belongs to is read from the traffic itself, with no per-site code: a signed
# token that names the email, or the email the site returned for the same login cookie / token.
# Only a hash of the cookie / token is kept. A login that was never seen is not blocked.

_ACCOUNT_LOCK = threading.Lock()
_ACCOUNT_BY_CREDENTIAL: dict[str, list] = {}  # credential hash -> [email, time, sure]
_ACCOUNT_STATE = {"loaded": False}
_ACCOUNT_MAX = 400
_ACCOUNT_TTL_S = 30 * 86400
_ACCOUNT_EMAIL_KEYS = {"email", "emailaddress", "useremail", "primaryemail", "accountemail", "loginemail"}
_ACCOUNT_OWNER_KEYS = {
    "user", "account", "me", "profile", "viewer", "session", "currentuser", "currentaccount", "authuser",
    "userinfo", "userdata", "useraccount", "identity", "whoami",
}
_ACCOUNT_WRAPPER_KEYS = {
    "data", "bizdata", "result", "response", "json", "payload", "body", "props", "pageprops", "initialstate", "auth",
}
_ACCOUNT_PATH_RE = re.compile(
    r"(?:^|/)(?:me|self|current|whoami|session|account|profile|bootstrap|user|(?:get|current|auth)[-_]?user|user[-_]?info)(?:/|$)", re.I)
# Pages and replies about other people (shared chats, team lists, invites).
_ACCOUNT_OTHERS_PATH_RE = re.compile(r"share|invit|member|search|people|contact|directory|team|admin|/s/", re.I)
# Some sites mask the name ("ab***@gmail.com"); the domain is what counts.
_ACCOUNT_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+*\-]{1,64}@(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}")
_ACCOUNT_KEYED_EMAIL_RE = re.compile(
    r"(?:email|email_?address|user_?email|primary_?email)\\*[\"']\s*:\s*\\*[\"']([^\"'\\<>\s]{3,120})", re.I)
_ACCOUNT_ROLE_NAMES = {
    "support", "help", "info", "sales", "privacy", "legal", "press", "security", "contact", "feedback", "noreply",
    "no-reply", "donotreply", "notifications", "postmaster", "abuse", "admin", "hello", "team", "you", "name", "user",
}
_ACCOUNT_ASSET_ENDINGS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".map", ".woff", ".woff2")
_ACCOUNT_COOKIE_RE = re.compile(r"sess|sid|auth|token|sso|login|jwt", re.I)
_ACCOUNT_LOGIN_PATH_RE = re.compile(r"log[-_]?in|log[-_]?out|sign[-_]?in|sign[-_]?out|sign[-_]?up|oauth|callback|verify", re.I)


def _account_email(raw: str) -> str:
    """An email in lower case, or "" (placeholders, image names)."""
    em = (raw or "").strip().lower()
    if not _ACCOUNT_EMAIL_RE.fullmatch(em) or em.endswith(_ACCOUNT_ASSET_ENDINGS):
        return ""
    if em.rsplit("@", 1)[1] in ("example.com", "example.org", "example.net") or "placeholder" in em:
        return ""
    return em


def _account_email_in_token(token: str) -> str:
    """Email named in a JWT ("" when it is not a JWT or names none)."""
    parts = (token or "").strip().split(".")
    if len(parts) != 3 or not parts[0].startswith("eyJ"):
        return ""
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except Exception:
        return ""
    if not isinstance(claims, dict):
        return ""
    for node in [claims] + [v for v in claims.values() if isinstance(v, dict)]:
        for k, v in node.items():
            if isinstance(v, str) and re.sub(r"[_\-]", "", str(k).lower()).rsplit("/", 1)[-1] in _ACCOUNT_EMAIL_KEYS:
                em = _account_email(v)
                if em:
                    return em
    return ""


def _account_email_in_json(data, path: str) -> str:
    """The signed-in user's email in an API reply; "" when none or not clearly one person's."""
    identity_url = bool(_ACCOUNT_PATH_RE.search(path))
    found: dict[str, None] = {}

    def walk(node, owner: bool, depth: int) -> None:
        if depth > 8 or not isinstance(node, dict):
            return
        for k, v in node.items():
            key = re.sub(r"[_\-]", "", str(k).lower())
            if isinstance(v, str):
                if owner and key in _ACCOUNT_EMAIL_KEYS:
                    em = _account_email(v)
                    if em:
                        found[em] = None
            elif key in _ACCOUNT_OWNER_KEYS:
                walk(v, True, depth + 1)
            elif key in _ACCOUNT_WRAPPER_KEYS:
                walk(v, owner, depth + 1)

    for item in (data[:20] if isinstance(data, list) else [data]):
        walk(item, identity_url, 0)
    return next(iter(found)) if len(found) == 1 else ""


def _account_email_in_page(html: str, host: str) -> tuple:
    """(email, sure) of the signed-in user in a site's own page: the only person's address in it."""
    text = html.replace("\\u0040", "@").replace("\\x40", "@").replace("&#64;", "@")
    keyed = {e for e in map(_account_email, _ACCOUNT_KEYED_EMAIL_RE.findall(text)) if e}
    if len(keyed) == 1:
        return keyed.pop(), True
    if keyed:
        return "", False
    every = set()
    for at in re.finditer("@", text):  # from each "@" outwards: pages hold megabytes of long random strings
        name = re.search(r"[A-Za-z0-9._%+*\-]{1,64}$", text[max(0, at.start() - 64):at.start()])
        m = name and _ACCOUNT_EMAIL_RE.match(name.group(0) + text[at.start():at.start() + 200])
        em = _account_email(m.group(0)) if m else ""
        # Addresses of the site itself and role mailboxes are contact details, not the user.
        if em and em.split("@", 1)[0] not in _ACCOUNT_ROLE_NAMES and not ("." + host).endswith("." + em.rsplit("@", 1)[1]):
            every.add(em)
    return (every.pop() if len(every) == 1 else ""), False


def _account_credentials(flow: http.HTTPFlow, with_new_cookies: bool = False) -> list:
    """Hashes of what identifies the login of this request, bearer token first."""
    import hashlib

    req = flow.request
    # Google keeps several accounts behind the same cookies and tells them apart by /u/N.
    m = re.search(r"/u/(\d{1,2})(?:/|$)", (req.path or "").split("?", 1)[0])
    slot = m.group(1) if m else (req.headers.get("x-goog-authuser") or "0").strip()[:2]
    values = []
    bearer = (req.headers.get("authorization") or "").strip()
    if bearer.lower().startswith("bearer ") and len(bearer) > 27:
        values.append(bearer[7:].strip())
    cookies = list(req.cookies.items(multi=True))
    if with_new_cookies and flow.response is not None:
        cookies += [(k, v[0]) for k, v in flow.response.cookies.items(multi=True)]
    values += [
        v for k, v in cookies
        if len(v or "") >= 16 and _ACCOUNT_COOKIE_RE.search(k) and not re.search(r"csrf|xsrf|stripe", k, re.I)
    ]
    return [hashlib.sha256(f"{slot}|{v}".encode("utf-8", "ignore")).hexdigest()[:32] for v in values]


def _account_store_path() -> str:
    from guard_platform import data_dir

    return os.path.join(data_dir(), "account_sessions.json")


def _load_accounts() -> None:
    """Logins seen before a Guard restart: pages already open do not name their account again."""
    if _ACCOUNT_STATE["loaded"]:
        return
    _ACCOUNT_STATE["loaded"] = True
    try:
        with open(_account_store_path(), "r", encoding="utf-8") as f:
            rows = json.load(f)
        for key, row in rows.items():
            if time.time() - float(row[1]) < _ACCOUNT_TTL_S:
                _ACCOUNT_BY_CREDENTIAL.setdefault(str(key), [str(row[0]), float(row[1]), len(row) > 2 and bool(row[2])])
    except FileNotFoundError:
        pass
    except Exception as exc:
        print(f"[Gateway Proxy WARNING] saved logins not read: {exc}", flush=True)


def _remember_account(credentials: list, email: str, host: str, sure: bool = True) -> None:
    """sure: the site or the token named its user; not sure: the only address found in a page."""
    now = time.time()
    with _ACCOUNT_LOCK:
        _load_accounts()
        changed = False
        for c in credentials:
            old = _ACCOUNT_BY_CREDENTIAL.get(c) or ["", 0.0, False]
            if old[0] != email and old[2] and not sure:
                continue  # a guess does not replace what the site said
            row = [email, now, sure or (old[0] == email and old[2])]
            changed = changed or [old[0], old[2]] != [row[0], row[2]]
            _ACCOUNT_BY_CREDENTIAL[c] = row
        if not changed:
            return
        for c in sorted(_ACCOUNT_BY_CREDENTIAL, key=lambda x: _ACCOUNT_BY_CREDENTIAL[x][1])[:-_ACCOUNT_MAX]:
            del _ACCOUNT_BY_CREDENTIAL[c]
        try:
            path = _account_store_path()
            fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(_ACCOUNT_BY_CREDENTIAL, f)
            os.replace(path + ".tmp", path)
        except Exception as exc:
            print(f"[Gateway Proxy WARNING] logins not saved: {exc}", flush=True)
    print(f"[Gateway Proxy] ACCOUNT seen | {host} | @{email.rsplit('@', 1)[1]}", flush=True)


def account_email_for_flow(flow: http.HTTPFlow) -> str:
    """Email of the login this request is sent with, "" when not known."""
    return _account_of_flow(flow)[0]


def _account_of_flow(flow: http.HTTPFlow) -> tuple:
    """(email, sure) of the login this request is sent with."""
    bearer = (flow.request.headers.get("authorization") or "").strip()
    if bearer.lower().startswith("bearer "):
        em = _account_email_in_token(bearer[7:])
        if em:
            return em, True
    with _ACCOUNT_LOCK:
        _load_accounts()
        rows = [_ACCOUNT_BY_CREDENTIAL[c] for c in _account_credentials(flow) if c in _ACCOUNT_BY_CREDENTIAL]
    # Newest wins: a cookie that outlives a logout still carries the previous login.
    best = max(rows, key=lambda r: r[1]) if rows else ["", 0.0, False]
    return best[0], best[2]


def account_reply_wanted(flow: http.HTTPFlow) -> bool:
    """A Target site's reply that may name the signed-in user."""
    req, resp = flow.request, flow.response
    if resp is None or resp.status_code != 200 or not _corporate_rule_applies(req.pretty_host or ""):
        return False
    if _ACCOUNT_OTHERS_PATH_RE.search((req.path or "").split("?", 1)[0]):
        return False
    ct = (resp.headers.get("content-type") or "").lower()
    if "text/html" in ct:
        return req.method == "GET" and (req.headers.get("sec-fetch-dest") or "document").lower() == "document"
    return "json" in ct and "ndjson" not in ct


def learn_account_from_reply(flow: http.HTTPFlow, raw: bytes) -> None:
    """Tie the login of this request to the email the site returned for it."""
    host = (flow.request.pretty_host or "").lower()
    path = (flow.request.path or "").split("?", 1)[0]
    email, sure = "", True
    if raw and (b"@" in raw or b"u0040" in raw or b"x40" in raw):
        text = raw.decode("utf-8", errors="ignore")
        if "text/html" in (flow.response.headers.get("content-type") or "").lower():
            email, sure = _account_email_in_page(text, host)
        else:
            start = re.search(r"[{\[]", text[:64])  # some sites put )]}' in front
            try:
                email = _account_email_in_json(json.loads(text[start.start():] if start else text), path)
            except ValueError:
                email = ""
    if email:
        _remember_account(_account_credentials(flow, with_new_cookies=True), email, host, sure)


def carry_account_to_new_cookies(flow: http.HTTPFlow) -> None:
    """A site that renews its login cookie keeps the same user."""
    if "set-cookie" not in flow.response.headers or _ACCOUNT_LOGIN_PATH_RE.search(flow.request.path or ""):
        return
    if not _corporate_rule_applies(flow.request.pretty_host or ""):
        return
    old = set(_account_credentials(flow))
    new = [c for c in _account_credentials(flow, with_new_cookies=True) if c not in old]
    email, sure = _account_of_flow(flow) if new else ("", False)
    if email:
        _remember_account(new, email, flow.request.pretty_host or "", sure)


def _corporate_rule_applies(host: str, domain: str = "") -> bool:
    if not controls_active("enforce_corporate_domains") or not get_control_settings().get("corporate_email_domains"):
        return False
    return any(_control_site_applies(h, "corporate_target_websites") for h in {host, domain} if h)


def corporate_domain_allowed(email_domain: str, allowed: list) -> bool:
    """Same match as the backend: the domain, its subdomains, or a bare name ("acme" = acme.com)."""
    d = (email_domain or "").lower()
    return any(
        d == a or d.endswith("." + a) or ("." not in a and (d.startswith(a + ".") or f".{a}." in d))
        for a in allowed
    )


def corporate_account_block(flow: http.HTTPFlow, domain: str = "") -> tuple:
    """(email, message) when this Send's login is not a company account, else ("", "")."""
    host = (flow.request.pretty_host or "").lower()
    if not _corporate_rule_applies(host, domain):
        return "", ""
    c = get_control_settings()
    allowed = [d for d in (
        p.split("://", 1)[-1].split("/", 1)[0].lstrip("*@.").rstrip(".")
        for p in re.split(r"[,;\s]+", c["corporate_email_domains"].lower())
    ) if d]
    if not allowed or extension_connected_in_this_browser():
        return "", ""  # the extension checks the login itself
    email = account_email_for_flow(flow)
    if not email:
        if not is_duplicate_event(host, "corporate-unknown-account", ttl=60):
            print(f"[Gateway Proxy] ACCOUNT not known yet - Send allowed | {host}", flush=True)
        return "", ""
    email_domain = email.rsplit("@", 1)[1]
    if corporate_domain_allowed(email_domain, allowed):
        return "", ""
    return email, c.get("corporate_block_message") or (
        f"Corporate policy restricts access to authorized domains (@{', @'.join(allowed)}). "
        f"Personal account (@{email_domain}) is blocked."
    )


def log_corporate_account_block(email: str, domain: str, platform: str, client_ip: str, host: str, send_key: str) -> None:
    """One Blocked row per refused Send (sites retry the same one)."""
    _post_browser_control_row(
        f"--corporate account [UNAUTHORIZED DOMAIN] User: {email}", "Unauthorized Personal Account",
        f"corporate|{client_ip}|{email}|{send_key}", 3.0, domain, platform, client_ip, host,
    )


# ── Signing a personal account out of the browser ────────────────────────────
# Same steps on every site: the page helper (or the next page load) reaches Guard's sign-out page,
# whose headers make the browser drop the site's cookies and storage.

# One login for many products: signing out here would also close the user's mail and files.
# On these a personal account is only kept from sending.
_SHARED_LOGIN_DOMAINS = (
    "google.com", "microsoft.com", "microsoftonline.com", "live.com", "office.com", "bing.com", "copilot.com",
    "cloud.microsoft", "github.com", "githubcopilot.com", "x.com", "facebook.com", "notion.so",
)
_SIGNOUT_PATH = "/__yp_guard/signout"

_ACCOUNT_JS = r"""(function(){
  try { if (window.__ypRakshaAccount) return; window.__ypRakshaAccount = true; } catch (e) { return; }
  if (window.top !== window) return;
  var realFetch = window.fetch ? window.fetch.bind(window) : null, leaving = false;
  function leave(){
    if (leaving) return;
    leaving = true;
    var gone = false;
    function go(){ if (!gone) { gone = true; location.replace('/__yp_guard/signout'); } }
    setTimeout(go, 1500);
    // A service worker would answer the sign-out address with the site's own page.
    try {
      navigator.serviceWorker.getRegistrations().then(function(rs){
        return Promise.all(rs.map(function(r){ return r.unregister(); }));
      }).then(go, go);
    } catch (e) { go(); }
  }
  function ask(){
    if (leaving || !realFetch) return;
    realFetch('/__yp_guard/account', { cache: 'no-store', credentials: 'same-origin' })
      .then(function(r){ return r.ok ? r.json() : null; })
      .then(function(a){ if (a && a.signout === true) leave(); })
      .catch(function(){});
  }
  [700, 2000, 4000, 7000].forEach(function(ms){ setTimeout(ask, ms); });
  setInterval(function(){ if (!document.hidden) ask(); }, 10000);
  document.addEventListener('visibilitychange', function(){ if (!document.hidden) ask(); });
  // Sites that keep the login outside cookies: Guard marks the replies given to a personal account.
  try {
    if (realFetch) {
      var siteFetch = window.fetch;
      window.fetch = function(){
        var p = siteFetch.apply(this, arguments);
        p.then(function(r){ try { if (r.headers.get('x-gateway-account')) leave(); } catch (e) {} }, function(){});
        return p;
      };
    }
    var send = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.send = function(){
      this.addEventListener('load', function(){
        try { if (/^x-gateway-account:/im.test(this.getAllResponseHeaders())) leave(); } catch (e) {}
      });
      return send.apply(this, arguments);
    };
  } catch (e) {}
})();"""


def signout_account(flow: http.HTTPFlow) -> tuple:
    """(email, message) when this browser's login must be signed out of the site, else ("", "")."""
    host = (flow.request.pretty_host or "").lower().strip(".")
    if not signout_site(host) or not _account_of_flow(flow)[1]:
        return "", ""
    return corporate_account_block(flow)


def signout_site(host: str) -> bool:
    h = (host or "").lower().strip(".")
    return (
        _corporate_rule_applies(h)
        and not any(h == d or h.endswith("." + d) for d in _SHARED_LOGIN_DOMAINS)
        and not extension_connected_in_this_browser()  # the extension signs out itself
        and not _is_desktop_app_traffic(h)
    )


def note_account_of_token(flow: http.HTTPFlow) -> None:
    """The cookies sent beside a token that names its user belong to that user as well."""
    bearer = (flow.request.headers.get("authorization") or "").strip()
    if not bearer.lower().startswith("bearer eyj") or not _corporate_rule_applies(flow.request.pretty_host or ""):
        return
    email = _account_email_in_token(bearer[7:])
    if email:
        _remember_account(_account_credentials(flow), email, flow.request.pretty_host or "")


def mark_reply_to_personal_account(flow: http.HTTPFlow) -> None:
    """Tell the page helper that this login must go (readable by the page of another subdomain too)."""
    email = signout_account(flow)[0]
    if not email:
        return
    # The sign-out page of a site that keeps its login outside cookies cannot see whose it was.
    page = urllib.parse.urlsplit(flow.request.headers.get("origin") or "").hostname or flow.request.pretty_host
    _MARKED_ACCOUNTS[(get_client_ip(flow), flow.request.headers.get("user-agent") or "", page.lower())] = (email, time.time())
    h = flow.response.headers
    h["X-Gateway-Account"] = "personal"
    exposed = h.get("Access-Control-Expose-Headers") or ""
    if exposed.strip() != "*":
        h["Access-Control-Expose-Headers"] = f"{exposed}, X-Gateway-Account".lstrip(", ")


def make_signout_response(flow: http.HTTPFlow, email: str, message: str) -> None:
    import html as _html
    import secrets as _secrets

    nonce = _secrets.token_urlsafe(16)
    host = (flow.request.pretty_host or "").lower()
    if not email:
        marked = _MARKED_ACCOUNTS.pop((get_client_ip(flow), flow.request.headers.get("user-agent") or "", host), ("", 0.0))
        email = marked[0] if time.time() - marked[1] < 60 else ""
    text = message or get_control_settings().get("corporate_block_message") or (
        "Personal accounts are not allowed on this site. Sign in with your company account.")
    who = f"<p class=who>{_html.escape(email)}</p>" if email else ""
    page = f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>Signed out by company policy</title><style nonce="{nonce}">
body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#f4f5f7;color:#111827;font:16px/1.5 system-ui,Segoe UI,sans-serif}}
main{{max-width:440px;margin:24px;padding:32px;background:#fff;border:1px solid #e5e7eb;border-radius:14px;text-align:center}}
h1{{font-size:21px;margin:0 0 8px}}p{{margin:0 0 16px;color:#4b5563}}.who{{font-weight:600;color:#b91c1c;overflow-wrap:anywhere}}
a{{display:inline-block;padding:11px 20px;border-radius:9px;background:#111827;color:#fff;text-decoration:none;font-weight:600}}
</style></head><body><main><h1>This account was signed out</h1>{who}<p>{_html.escape(text)}</p>
<a href="/" id=again>Sign in with company account</a></main><script nonce="{nonce}">
try{{localStorage.clear()}}catch(e){{}}try{{sessionStorage.clear()}}catch(e){{}}
try{{indexedDB.databases().then(function(l){{l.forEach(function(d){{indexedDB.deleteDatabase(d.name)}})}})}}catch(e){{}}
</script></body></html>"""
    flow.response = http.Response.make(403, page.encode("utf-8"), {
        "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
        "Content-Security-Policy": f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'",
        "Clear-Site-Data": '"cookies", "storage"', "X-Gateway-Blocked": "account",
    })
    # Browsers without Clear-Site-Data: expire the login cookies by name, on this host and its parents.
    labels = host.split(".")
    parents = [".".join(labels[i:]) for i in range(len(labels) - 1)]
    expired = []
    for name in dict.fromkeys(k for k, _v in flow.request.cookies.items(multi=True) if _ACCOUNT_COOKIE_RE.search(k)):
        base = f"{name}=; Path=/; Expires=Thu, 01 Jan 1970 00:00:00 GMT; Max-Age=0; Secure"
        expired.append(base)
        if not name.startswith("__Host-"):
            expired += [f"{base}; Domain={p}" for p in parents]
    if expired:
        flow.response.headers.set_all("Set-Cookie", expired[:80])
    if email and _first_time(_SIGNOUT_ROWS, f"{get_client_ip(flow)}|{host}|{email}", 30.0):
        _t, domain, platform = detect_target(host)
        log_corporate_account_block(email, domain or host, platform or host, get_client_ip(flow), host, "signout")
    print(f"[Gateway Proxy] SIGNED OUT personal account | {host} | @{email.rsplit('@', 1)[-1] or '?'}", flush=True)


_SIGNOUT_ROWS: dict[str, float] = {}
_MARKED_ACCOUNTS: dict[tuple, tuple] = {}  # (client, browser, page host) -> (email, time)


def answer_signout_request(flow: http.HTTPFlow) -> bool:
    """The page helper's question, the sign-out page, and every page opened with a personal login."""
    path = (flow.request.path or "").split("?", 1)[0]
    ours = path in ("/__yp_guard/account", _SIGNOUT_PATH)
    is_page = flow.request.method == "GET" and (flow.request.headers.get("sec-fetch-dest") or "").lower() == "document"
    if not (ours or is_page) or not signout_site(flow.request.pretty_host or ""):
        return False
    email, message = signout_account(flow)
    if path == "/__yp_guard/account":
        flow.response = http.Response.make(
            200, json.dumps({"signout": bool(email)}).encode(), {"Content-Type": "application/json", "Cache-Control": "no-store"})
        return True
    if email or (path == _SIGNOUT_PATH and (flow.request.headers.get("sec-fetch-site") or "").lower() == "same-origin"):
        make_signout_response(flow, email, message)
        return True
    if path == _SIGNOUT_PATH:
        flow.response = http.Response.make(302, b"", {"Location": "/", "Cache-Control": "no-store"})
        return True
    return False
