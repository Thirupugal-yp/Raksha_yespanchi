"""
OS-specific helpers for Gateway Guard (Windows + macOS).
Shared agent imports this module so Windows and Mac stay one product.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import time
import uuid

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

if IS_WIN:
    import ctypes
    import winreg
else:
    ctypes = None  # type: ignore
    winreg = None  # type: ignore


def data_dir() -> str:
    """Writable per-user data (PAC, logs, agent_id)."""
    if IS_WIN:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    elif IS_MAC:
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    path = os.path.join(base, "Gateway", "Guard")
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        pass
    return path

# ---------------------------------------------------------------------------
# YP-Raksha popup (macOS) — ONE look for every app and every website.
# Used by the agent (desktop apps + extension-OFF browser hook) AND the proxy
# (all target sites), so a Send never shows different / stacked warnings.
# Floating, all Spaces, non-activating (never steals the chat app's focus),
# ✕ + OK, closes itself after GUARD_POPUP_SECONDS (or on click).
# ---------------------------------------------------------------------------
GUARD_POPUP_SECONDS = 4.0


def guard_popups_enabled() -> bool:
    """Real Guard toasts stay on. Offline test scripts must not paint the desktop.

    Tests load the proxy in-process and block with sample rules such as Codename.
    Those blocks are checks, not a user Send, so the HUD must stay quiet.
    """
    flag = (os.environ.get("GATEWAY_GUARD_NO_POPUP") or "").strip().lower()
    if flag in ("1", "true", "yes", "on"):
        return False
    if (os.environ.get("PYTEST_CURRENT_TEST") or "").strip():
        return False
    for arg in sys.argv:
        raw = str(arg or "").replace("\\", "/")
        base = os.path.basename(raw)
        if base.startswith("test_") and base.endswith(".py"):
            return False
    return True

_MAC_HUD_JS = r"""
ObjC.import('Cocoa');
function run(argv) {
  var rawTitle = argv[0] || 'YP-Raksha', body = argv[1] || '', kind = argv[2] || 'block';
  var secs = parseFloat(argv[3] || '4');
  var renderTo = argv[4] || '';  // preview/test only: draw to PNG instead of showing
  if (!(secs > 0)) secs = 4;
  var app = $.NSApplication.sharedApplication;
  app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);

  // Channels clamped below 1.0: JXA crashes bridging .CGColor of exact-white sRGB colours.
  function rgba(r, g, b, a) {
    function k(x) { return Math.min(0.999, Math.max(0.001, x)); }
    return $.NSColor.colorWithSRGBRedGreenBlueAlpha(k(r), k(g), k(b), a);
  }
  var THEME = {
    block:  {c: [0.94, 0.30, 0.30], sym: 'xmark.octagon.fill',            glyph: '✕', okText: [1, 1, 1]},
    warn:   {c: [0.98, 0.72, 0.16], sym: 'exclamationmark.triangle.fill', glyph: '!',      okText: [0.12, 0.10, 0.04]},
    redact: {c: [0.30, 0.60, 0.98], sym: 'eye.slash.fill',                glyph: '•', okText: [1, 1, 1]}
  };
  var th = THEME[kind] || THEME.block, c = th.c;

  // "YP-Raksha - Blocked: File Policy" → brand line + "Blocked: File Policy" headline.
  var head = String(rawTitle).replace(/^\s*YP[-\s]?Raksha\s*[-–—:·]\s*/i, '').trim() || 'YP-Raksha';
  // Keep deliberate newlines (file-check sections); only collapse horizontal runs.
  var msg = String(body).replace(/\r\n/g, '\n').replace(/\r/g, '\n')
    .split('\n').map(function (line) { return line.replace(/[ \t]+/g, ' ').replace(/\s+$/g, ''); })
    .join('\n').replace(/\n{3,}/g, '\n\n').replace(/^\n+|\n+$/g, '');

  var W = 400, PAD = 16, ICON = 30, GAP = 12;
  var textX = PAD + ICON + GAP, textW = W - textX - PAD - 18;
  var bodyX = textX, bodyW = W - bodyX - PAD;
  var BTN_H = 24, BAR_H = 3, GAP_BTN = 10, PAD_BOT = 12;

  function makeLabel(text, size, weight, rgb, alpha, wrap) {
    var t = $.NSTextField.alloc.initWithFrame($.NSMakeRect(0, 0, 100, 20));
    t.setStringValue(text);
    t.setBezeled(false); t.setDrawsBackground(false); t.setEditable(false); t.setSelectable(false);
    t.setFont(weight ? $.NSFont.systemFontOfSizeWeight(size, weight) : $.NSFont.systemFontOfSize(size));
    t.setTextColor(rgba(rgb[0], rgb[1], rgb[2], alpha));
    if (wrap) {
      t.cell.setWraps(true);
      t.cell.setLineBreakMode($.NSLineBreakByWordWrapping);
      t.cell.setTruncatesLastVisibleLine(true);
    } else {
      t.cell.setLineBreakMode($.NSLineBreakByTruncatingTail);
    }
    return t;
  }
  function fitHeight(t, width, maxH) {
    var s = t.cell.cellSizeForBounds($.NSMakeRect(0, 0, width, 10000));
    return Math.min(Math.ceil(s.height), maxH);
  }

  var brand = makeLabel('YP-RAKSHA', 10, 0.4, [1, 1, 1], 0.50, false);
  var title = makeLabel(head, 14, 0.4, [1, 1, 1], 0.97, true);
  var text = makeLabel(msg, 12.5, 0, [1, 1, 1], 0.80, true);
  var titleH = fitHeight(title, textW, 38);
  // File-check FULL STOP bodies need more vertical room than one packed line.
  var bodyH = msg ? fitHeight(text, bodyW, 220) : 0;

  var headerH = Math.max(ICON, 14 + 2 + titleH);
  var H = PAD + headerH + (msg ? 6 + bodyH : 0) + GAP_BTN + BTN_H + PAD_BOT + BAR_H;

  var scr = $.NSScreen.mainScreen.visibleFrame;
  var rect = $.NSMakeRect(scr.origin.x + scr.size.width - W - 16, scr.origin.y + scr.size.height - H - 12, W, H);
  var p = $.NSPanel.alloc.initWithContentRectStyleMaskBackingDefer(rect, 128, $.NSBackingStoreBuffered, false);
  p.setLevel(1000);
  p.setCollectionBehavior(1 | 16 | 256);
  p.setHidesOnDeactivate(false);
  p.setOpaque(false);
  p.setBackgroundColor($.NSColor.clearColor);
  p.setHasShadow(true);

  var v = p.contentView;
  v.setWantsLayer(true);
  v.layer.setCornerRadius(14);
  v.layer.setMasksToBounds(true);
  v.layer.setBackgroundColor(rgba(0.115, 0.115, 0.13, 0.98).CGColor);
  v.layer.setBorderWidth(1);
  v.layer.setBorderColor(rgba(1, 1, 1, 0.09).CGColor);

  // y grows upward in AppKit: lay out from the top edge down.
  var top = H - PAD;

  // Icon badge: tinted circle + SF Symbol (falls back to a glyph on old macOS).
  var badge = $.NSView.alloc.initWithFrame($.NSMakeRect(PAD, top - ICON, ICON, ICON));
  badge.setWantsLayer(true);
  badge.layer.setCornerRadius(ICON / 2);
  badge.layer.setBackgroundColor(rgba(c[0], c[1], c[2], 0.18).CGColor);
  v.addSubview(badge);
  var img = null;
  try { img = $.NSImage.imageWithSystemSymbolNameAccessibilityDescription(th.sym, $()); } catch (e) { img = null; }
  if (img && !img.isNil()) {
    try {
      var cfg = $.NSImageSymbolConfiguration.configurationWithPointSizeWeight(15, 0.3);
      img = img.imageWithSymbolConfiguration(cfg);
    } catch (e) {}
    var iv = $.NSImageView.alloc.initWithFrame($.NSMakeRect(PAD, top - ICON, ICON, ICON));
    iv.setImage(img);
    iv.setImageScaling(0);  // proportionally down
    try { iv.setContentTintColor(rgba(c[0], c[1], c[2], 1)); } catch (e) {}
    v.addSubview(iv);
  } else {
    var g = makeLabel(th.glyph, 15, 0.6, c, 1, false);
    g.setAlignment(1);
    g.setFrame($.NSMakeRect(PAD, top - ICON + 6, ICON, 20));
    v.addSubview(g);
  }

  brand.setFrame($.NSMakeRect(textX - 2, top - 14, textW, 14));
  v.addSubview(brand);
  title.setFrame($.NSMakeRect(textX - 2, top - 16 - titleH, textW + 4, titleH));
  v.addSubview(title);

  // ✕ (top-right, muted).
  var XS = 20, xX = W - PAD - XS + 4, xY = H - PAD - XS + 4;
  var xb = makeLabel('✕', 11.5, 0.4, [1, 1, 1], 0.45, false);
  xb.setAlignment(1);
  xb.setFrame($.NSMakeRect(xX, xY + 2, XS, XS - 4));
  v.addSubview(xb);
  var hits = [[xX - 8, xY - 8, xX + XS + 8, xY + XS + 8]];

  var y = top - headerH;
  if (msg) {
    y -= 6 + bodyH;
    text.setFrame($.NSMakeRect(bodyX - 2, y, bodyW + 4, bodyH));
    v.addSubview(text);
  }

  // OK button (accent fill, right aligned).
  var okW = 64, okX = W - PAD - okW, okY = BAR_H + PAD_BOT;
  var okBg = $.NSView.alloc.initWithFrame($.NSMakeRect(okX, okY, okW, BTN_H));
  okBg.setWantsLayer(true);
  okBg.layer.setCornerRadius(7);
  okBg.layer.setBackgroundColor(rgba(c[0], c[1], c[2], 1).CGColor);
  v.addSubview(okBg);
  var ok = makeLabel('OK', 12.5, 0.4, th.okText, 1, false);
  ok.setAlignment(1);
  ok.setFrame($.NSMakeRect(okX, okY + 4, okW, 16));
  v.addSubview(ok);
  hits.push([okX - 3, okY - 3, okX + okW + 3, okY + BTN_H + 3]);

  // Auto-dismiss countdown (thin accent line along the bottom edge).
  var track = $.NSView.alloc.initWithFrame($.NSMakeRect(0, 0, W, BAR_H));
  track.setWantsLayer(true);
  track.layer.setBackgroundColor(rgba(1, 1, 1, 0.06).CGColor);
  v.addSubview(track);
  var bar = $.NSView.alloc.initWithFrame($.NSMakeRect(0, 0, W, BAR_H));
  bar.setWantsLayer(true);
  bar.layer.setBackgroundColor(rgba(c[0], c[1], c[2], 0.85).CGColor);
  v.addSubview(bar);

  if (renderTo) {
    // Preview: render the card (on a neutral backdrop) to PNG and exit.
    // Show off-screen (never visible), let AppKit draw, then grab the window's own backing.
    p.setFrameOrigin($.NSMakePoint(-10000, -10000));
    p.orderFrontRegardless;
    p.display;
    var rep = v.bitmapImageRepForCachingDisplayInRect(v.bounds);
    v.cacheDisplayInRectToBitmapImageRep(v.bounds, rep);
    var png = rep.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $());
    png.writeToFileAtomically(renderTo, true);
    p.orderOut(null);
    return;
  }

  app.finishLaunching;
  p.orderFrontRegardless;
  // NOT $.NSEventMaskAny: in JXA it is 2^63-1 → rounds to 2^63 as a JS double → the mask
  // matched NO event, so OK / ✕ clicks were never dequeued and the toast only timed out.
  var ANY_EVENT_MASK = 9007199254740991;  // 2^53-1: exact in a double, covers every event type
  var t0 = $.NSDate.date;
  var end = $.NSDate.dateWithTimeIntervalSinceNow(secs);
  while ($.NSDate.date.compare(end) < 0) {
    var left = Math.max(0, 1 - (-t0.timeIntervalSinceNow) / secs);
    bar.setFrame($.NSMakeRect(0, 0, Math.round(W * left), BAR_H));
    var ev = app.nextEventMatchingMaskUntilDateInModeDequeue(
      ANY_EVENT_MASK, $.NSDate.dateWithTimeIntervalSinceNow(0.05), $.NSDefaultRunLoopMode, true);
    if (ev && !ev.isNil()) {
      if (ev.type == $.NSEventTypeLeftMouseDown && ev.window && !ev.window.isNil() && ev.window.isEqual(p)) {
        var pt = ev.locationInWindow;
        for (var i = 0; i < hits.length; i++) {
          var box = hits[i];
          if (pt.x >= box[0] && pt.x <= box[2] && pt.y >= box[1] && pt.y <= box[3]) {
            p.orderOut(null);
            return;
          }
        }
      }
      app.sendEvent(ev);
    }
  }
  p.orderOut(null);
}
"""


GUARD_APP_NAMES = {
    "chatgpt.com": "ChatGPT", "chat.openai.com": "ChatGPT", "openai.com": "ChatGPT",
    "claude.ai": "Claude", "anthropic.com": "Claude",
    "gemini.google.com": "Gemini", "bard.google.com": "Gemini",
    "www.google.com": "Google Ask", "google.com": "Google Ask",
    "copilot.microsoft.com": "Microsoft Copilot", "copilot.cloud.microsoft": "Microsoft Copilot",
    "copilot.com": "Microsoft Copilot",
    "sydney.bing.com": "Microsoft Copilot", "edgeservices.bing.com": "Microsoft Copilot",
    "substrate.office.com": "Microsoft Copilot",
    "cr.m365copilotapp.svc.cloud.microsoft": "Microsoft Copilot",
    "m365copilotapp.svc.cloud.microsoft": "Microsoft Copilot",
}


# One user-facing Block→mask headline (toast + internal marker).
GUARD_BLOCK_MASK_HEADLINE = "Sensitive data hidden - only the masked message was sent."


def guard_app_name(host: str) -> str:
    dom = (host or "").strip().lower().lstrip("*.")
    if dom.startswith("www."):
        dom = dom[4:]
    if not dom:
        return "This app"
    if dom in GUARD_APP_NAMES:
        return GUARD_APP_NAMES[dom]
    for d, name in GUARD_APP_NAMES.items():
        if dom.endswith("." + d):
            return name
    return dom.split(".")[0].capitalize()


def guard_popup_color_kind(title: str = "", message: str = "", hint: str = "") -> str:
    """HUD accent color: redact=blue, warn=yellow, block=red.

    Title always wins (Redacted / Warning). Body words like "restricted" never flip colour.
    """
    t = (title or "").lower()
    # Title labels first — never let body / hint flip Redacted→red or Warning→red.
    if "warning" in t or t.startswith("yp-raksha - warn"):
        return "warn"
    if "redact" in t and "fail" not in t:
        return "redact"
    if "warn" in t:
        return "warn"
    if "blocked" in t or t.startswith("yp-raksha - block"):
        return "block"
    h = (hint or "").strip().lower()
    if h in ("warn", "warning", "alert", "warned"):
        return "warn"
    if h in ("redact", "redacted"):
        return "redact"
    if h in ("block", "blocked", "block_masked", "file", "site"):
        return "block"
    return "block"


def guard_popup_title(kind: str, rule: str = "") -> str:
    """Canonical toast title: 'YP-Raksha - Blocked: Pin' (no middle-dot / paren variants)."""
    k = (kind or "block").strip().lower()
    if k in ("alert", "warned"):
        k = "warn"
    if k == "redacted":
        k = "redact"
    labels = {
        "block": "Blocked",
        "block_masked": "Blocked",
        "warn": "Warning",
        "redact": "Redacted",
        "file": "Blocked",
        "site": "Blocked",
        "governance": "Blocked",
        "redact_fail": "Redaction Failed",
        "corporate": "Corporate Account Required",
        "application": "Application Blocked",
        "degraded": "Protection Degraded",
        "file_check": "File check on send",
    }
    label = labels.get(k, "Blocked")
    r = (rule or "").strip()
    # Special titles stay without a rule suffix (desktop legacy names).
    if k in ("corporate", "application", "degraded", "file_check"):
        return f"YP-Raksha - {label}"
    if k == "redact_fail":
        return f"YP-Raksha - {label}"
    if r:
        return f"YP-Raksha - {label}: {r}"
    return f"YP-Raksha - {label}"


# The proxy registers a lookup "rule name -> the admin's block message" here, so a block popup
# can show exactly what the Guard Rule says (the agent process has no rule cache of its own).
_block_message_resolvers: list = []


def set_block_message_resolver(fn) -> None:
    """Register a lookup (process-wide; several may exist: proxy cache, agent cache)."""
    if fn is not None and fn not in _block_message_resolvers:
        _block_message_resolvers.append(fn)


_GENERIC_BLOCK_REASONS = (
    "restricted content",
    "this message contains restricted content.",
    "your message was not sent.",
    "message blocked - not sent.",
    "evaluation failed",
)


def guard_block_message(rule: str = "", reason: str = "") -> str:
    """The text a Guard Rule BLOCK popup shows: the rule's own block message, nothing else.

    Order: admin message of the rule -> a specific reason the caller already has ->
    short default naming the rule.
    """
    r = (rule or "").strip()
    if r:
        for _fn in list(_block_message_resolvers):
            try:
                admin = (_fn(r) or "").strip()
            except Exception:
                admin = ""
            if admin:
                return admin
    why = " ".join((reason or "").replace("\u26d4", " ").split())
    low = why.lower()
    if why and low not in _GENERIC_BLOCK_REASONS and "evaluation failed" not in low:
        return why
    if r and r.lower() not in ("security policy", "guard rule"):
        return f"Blocked by YP-Raksha ({r})."
    return "Blocked by YP-Raksha."


def guard_notice_text(kind: str, host: str = "", rule: str = "", reason: str = "", files: str = "") -> str:
    """Popup body shared by desktop apps (agent) and browser sites (proxy).

    kind: block | block_masked | warn | redact | file | site | corporate | governance | redact_fail
    """
    k = (kind or "block").strip().lower()
    if k in ("alert", "warned"):
        k = "warn"
    if k == "redacted":
        k = "redact"
    if k in ("block", "block_masked"):
        # Guard Rule block: ONLY the rule's block message (no headline / app / tip lines).
        return guard_block_message(rule, reason)
    app = guard_app_name(host)
    headline = {
        "block": "Message blocked - not sent.",
        "block_masked": GUARD_BLOCK_MASK_HEADLINE,
        "file": "File blocked - not sent.",
        "site": f"{app} is blocked by company policy.",
        "corporate": "Please use your company account.",
        "governance": "This action is blocked by company policy.",
        "redact_fail": "Message not sent - sensitive data could not be hidden.",
        "warn": "Warning: this message may contain restricted content.",
        "redact": "Sensitive details were hidden before sending.",
    }.get(k, "Blocked by company policy.")
    tip = {
        "block": "Remove the sensitive details and try again.",
        "file": "Remove the restricted file and try again.",
        "site": "Use a company-approved AI tool.",
        "corporate": "Sign in with your company email and try again.",
        "governance": "Contact IT if you need this for work.",
        "redact_fail": "Remove the sensitive details and try again.",
        "warn": "Make sure this is allowed before you share it.",
    }.get(k, "")
    meta = app
    if rule:
        meta += f" | Rule: {rule}"
    lines = [headline, "", meta]
    r = (reason or "").strip()
    if k != "site" and r and r.lower() not in (rule or "").lower() and r.lower() != headline.lower() and len(r) < 160:
        lines.append(f"Reason: {r}")
    if files:
        lines.append(f"File: {files[:80]}")
    if tip:
        lines += ["", tip]
    return "\n".join(lines)


def guard_popup_parts(
    kind: str, host: str = "", rule: str = "", reason: str = "", files: str = ""
) -> tuple[str, str]:
    """Canonical (title, body) for every Guard toast — agent + MitM."""
    return guard_popup_title(kind, rule), guard_notice_text(kind, host, rule, reason, files)


def _hud_files() -> tuple[str, str]:
    d = data_dir()
    return os.path.join(d, "hud.pid"), os.path.join(d, "hud_last.txt")


def mark_guard_popup_shown() -> None:
    """Stamp a Guard popup so agent + MitM worker share one-on-screen (Win+Mac). Never raises."""
    try:
        _, stamp_file = _hud_files()
        with open(stamp_file, "w", encoding="utf-8") as f:
            f.write(f"{time.time():.3f}")
    except Exception:
        pass


# Windows WinForms toast — same layout as Mac HUD (accent bar, OK + ✕, auto-close).
# Placeholders __TITLE_B64__ / __BODY_B64__ / __KIND__ / __SECS__ are filled at launch.
_WIN_HUD_PS = r"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$ErrorActionPreference = 'Stop'
[Windows.Forms.Application]::EnableVisualStyles()
function Dec([string]$b) {
  if (-not $b) { return '' }
  return [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b))
}
$rawTitle = Dec '__TITLE_B64__'
# Keep deliberate newlines (file-check sections); only collapse horizontal runs.
$bodyRaw = Dec '__BODY_B64__'
$body = (($bodyRaw -replace "`r`n", "`n" -replace "`r", "`n" -split "`n" | ForEach-Object {
  ($_ -replace '[ \t]+', ' ').TrimEnd()
}) -join "`n").Trim()
$body = [regex]::Replace($body, "(`n){3,}", "`n`n")
$kind  = '__KIND__'
$secs  = [double]'__SECS__'
if ($secs -lt 1) { $secs = 4 }
# Same look as the macOS HUD: icon badge, brand line, headline, wrapped body, OK, countdown.
$themes = @{
  block  = @{ c = [Drawing.Color]::FromArgb(240, 77, 77);  glyph = [char]0xE711; okText = [Drawing.Color]::White }
  warn   = @{ c = [Drawing.Color]::FromArgb(250, 184, 41); glyph = [char]0xE7BA; okText = [Drawing.Color]::FromArgb(31, 26, 10) }
  redact = @{ c = [Drawing.Color]::FromArgb(77, 153, 250); glyph = [char]0xED1A; okText = [Drawing.Color]::White }
}
$th = $themes[$kind]; if (-not $th) { $th = $themes['block'] }
$accent = $th.c
$bg = [Drawing.Color]::FromArgb(29, 29, 33)
$head = ($rawTitle -replace '^\s*YP[-\s]?Raksha\s*[-–—:·]\s*', '').Trim()
if (-not $head) { $head = 'YP-Raksha' }

$W = 400; $PAD = 16; $ICON = 30; $GAP = 12
$textX = $PAD + $ICON + $GAP; $textW = $W - $textX - $PAD - 18; $bodyW = $W - $textX - $PAD
$BTN_H = 26; $BAR_H = 3; $GAP_BTN = 10; $PAD_BOT = 12
$fBrand = New-Object Drawing.Font('Segoe UI Semibold', 7.5)
$fTitle = New-Object Drawing.Font('Segoe UI Semibold', 10.5)
$fBody  = New-Object Drawing.Font('Segoe UI', 9.5)
# TextBoxControl honors embedded newlines (file-check sections).
$wrap = [Windows.Forms.TextFormatFlags]::WordBreak -bor [Windows.Forms.TextFormatFlags]::NoPadding -bor [Windows.Forms.TextFormatFlags]::TextBoxControl
$titleH = [Math]::Min(40, [Windows.Forms.TextRenderer]::MeasureText($head, $fTitle, (New-Object Drawing.Size($textW, 1000)), $wrap).Height)
$bodyH = 0
# File-check FULL STOP bodies need more vertical room than one packed line.
if ($body) { $bodyH = [Math]::Min(220, [Windows.Forms.TextRenderer]::MeasureText($body, $fBody, (New-Object Drawing.Size($bodyW, 1000)), $wrap).Height) }
$headerH = [Math]::Max($ICON, 16 + $titleH)
$H = $PAD + $headerH + $(if ($body) { 6 + $bodyH } else { 0 }) + $GAP_BTN + $BTN_H + $PAD_BOT + $BAR_H

$form = New-Object Windows.Forms.Form
$form.FormBorderStyle = 'None'
$form.StartPosition = 'Manual'
$form.ShowInTaskbar = $false
$form.TopMost = $true
$form.BackColor = $bg
$form.Size = New-Object Drawing.Size($W, $H)
$wa = [Windows.Forms.Screen]::PrimaryScreen.WorkingArea
$form.Location = New-Object Drawing.Point(($wa.Right - $W - 16), ($wa.Top + 12))
function RoundRegion([int]$w, [int]$h, [int]$r) {
  $gp = New-Object Drawing.Drawing2D.GraphicsPath
  $d = $r * 2
  $gp.AddArc(0, 0, $d, $d, 180, 90); $gp.AddArc($w - $d, 0, $d, $d, 270, 90)
  $gp.AddArc($w - $d, $h - $d, $d, $d, 0, 90); $gp.AddArc(0, $h - $d, $d, $d, 90, 90)
  $gp.CloseFigure()
  return New-Object Drawing.Region($gp)
}
$form.Region = RoundRegion $W $H 14

function Blend($a, $b, [double]$t) {
  return [Drawing.Color]::FromArgb([int]($a.R * $t + $b.R * (1 - $t)), [int]($a.G * $t + $b.G * (1 - $t)), [int]($a.B * $t + $b.B * (1 - $t)))
}
$badge = New-Object Windows.Forms.Label
$badge.Text = $th.glyph
$badge.Font = New-Object Drawing.Font('Segoe MDL2 Assets', 11)
$badge.ForeColor = $accent
$badge.BackColor = Blend $accent $bg 0.20
$badge.TextAlign = 'MiddleCenter'
$badge.Location = New-Object Drawing.Point($PAD, $PAD)
$badge.Size = New-Object Drawing.Size($ICON, $ICON)
$badge.Region = RoundRegion $ICON $ICON 15
$form.Controls.Add($badge)

function AddLabel([string]$text, $font, $color, [int]$x, [int]$y, [int]$w, [int]$h) {
  $l = New-Object Windows.Forms.Label
  $l.Text = $text; $l.Font = $font; $l.ForeColor = $color; $l.BackColor = $bg
  $l.UseMnemonic = $false; $l.AutoSize = $false
  $l.Location = New-Object Drawing.Point($x, $y); $l.Size = New-Object Drawing.Size($w, $h)
  $form.Controls.Add($l)
  return $l
}
[void](AddLabel 'YP-RAKSHA' $fBrand ([Drawing.Color]::FromArgb(140, 140, 146)) $textX ($PAD - 1) $textW 14)
[void](AddLabel $head $fTitle ([Drawing.Color]::FromArgb(247, 247, 249)) $textX ($PAD + 14) $textW ($titleH + 2))
$y = $PAD + $headerH
if ($body) {
  [void](AddLabel $body $fBody ([Drawing.Color]::FromArgb(206, 206, 212)) $textX ($y + 6) ($bodyW + 2) ($bodyH + 2))
}

$xb = AddLabel ([string][char]0x2715) (New-Object Drawing.Font('Segoe UI', 9)) ([Drawing.Color]::FromArgb(130, 130, 136)) ($W - $PAD - 18) ($PAD - 4) 22 22
$xb.TextAlign = 'MiddleCenter'
$xb.Cursor = [Windows.Forms.Cursors]::Hand
$xb.Add_Click({ $form.Close() })

$ok = New-Object Windows.Forms.Button
$ok.Text = 'OK'
$ok.FlatStyle = 'Flat'
$ok.FlatAppearance.BorderSize = 0
$ok.FlatAppearance.MouseOverBackColor = Blend $accent ([Drawing.Color]::White) 0.88
$ok.BackColor = $accent
$ok.ForeColor = $th.okText
$ok.Font = New-Object Drawing.Font('Segoe UI Semibold', 9)
$ok.Size = New-Object Drawing.Size(64, $BTN_H)
$ok.Location = New-Object Drawing.Point(($W - $PAD - 64), ($H - $BAR_H - $PAD_BOT - $BTN_H))
$ok.Region = RoundRegion 64 $BTN_H 7
$ok.Cursor = [Windows.Forms.Cursors]::Hand
$ok.Add_Click({ $form.Close() })
$form.Controls.Add($ok)

$track = New-Object Windows.Forms.Panel
$track.BackColor = Blend ([Drawing.Color]::White) $bg 0.06
$track.Location = New-Object Drawing.Point(0, ($H - $BAR_H)); $track.Size = New-Object Drawing.Size($W, $BAR_H)
$bar = New-Object Windows.Forms.Panel
$bar.BackColor = $accent
$bar.Location = New-Object Drawing.Point(0, 0); $bar.Size = New-Object Drawing.Size($W, $BAR_H)
$track.Controls.Add($bar)
$form.Controls.Add($track)

$sw = [Diagnostics.Stopwatch]::StartNew()
$timer = New-Object Windows.Forms.Timer
$timer.Interval = 50
$timer.Add_Tick({
  $left = 1 - ($sw.Elapsed.TotalSeconds / $secs)
  if ($left -le 0) { $timer.Stop(); $form.Close(); return }
  $bar.Width = [int]($W * $left)
})
$form.Add_Shown({ $timer.Start() })
[void]$form.ShowDialog()
"""


def should_show_guard_notice(host: str = "") -> bool:
    """True only when Target site tab or matching desktop AI app is frontmost.

    Thin wrapper so MitM/proxy can gate toasts without importing agent_desktop_apps
    at module load. Fail-closed (no toast) if focus check is unavailable.
    """
    try:
        from agent_desktop_apps import should_show_guard_notice as _fn

        return bool(_fn(host or ""))
    except Exception:
        return False


def show_guard_popup(title: str, message: str, kind: str = "block", secs: float = 0) -> bool:
    """Show the YP-Raksha toast (Mac + Windows). Same format/colours/OK+✕/4s.

    Replaces any popup still on screen from ANY Guard process — never a stack.
    True when shown. Never raises.
    """
    # True = handled. Test callers then skip the osascript / MessageBox fallback.
    if not guard_popups_enabled():
        return True
    if not (IS_MAC or IS_WIN):
        return False
    try:
        dur = float(secs or GUARD_POPUP_SECONDS)
        dur = max(1.0, min(15.0, dur))
        pid_file, _stamp_file = _hud_files()
        color = guard_popup_color_kind(title, message, kind)
        if color not in ("block", "redact", "warn"):
            color = "block"
        ttl = (title or "YP-Raksha")[:120]
        # Preserve newlines for file-check sections; trim ends only.
        body = (message or "").strip()
        if len(body) > 900:
            body = body[:900].rstrip() + "…"

        # Replace any prior Guard toast (agent + MitM must not stack).
        try:
            with open(pid_file, "r", encoding="utf-8") as f:
                old = int((f.read() or "0").strip() or 0)
            if old > 0:
                if IS_MAC:
                    r = subprocess.run(
                        ["/bin/ps", "-p", str(old), "-o", "command="],
                        capture_output=True, text=True, timeout=2, check=False,
                    )
                    if "osascript" in (r.stdout or ""):
                        os.kill(old, 15)
                elif IS_WIN:
                    # powershell HUD child — best-effort close
                    subprocess.run(
                        ["taskkill", "/PID", str(old), "/F", "/T"],
                        capture_output=True, timeout=3, check=False,
                        creationflags=int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)),
                    )
        except Exception:
            pass

        if IS_MAC:
            proc = subprocess.Popen(
                ["/usr/bin/osascript", "-l", "JavaScript", "-e", _MAC_HUD_JS,
                 ttl, body, color, f"{dur:.1f}"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                with open(pid_file, "w", encoding="utf-8") as f:
                    f.write(str(proc.pid))
                mark_guard_popup_shown()
            except Exception:
                pass
            return True

        # Windows: prefer WinForms HUD via PowerShell; if locked-down policy blocks
        # PowerShell, fall back to MessageBoxTimeoutW so Dell/HP/Lenovo/etc. still toast.
        import base64

        def _b64(s: str) -> str:
            return base64.b64encode((s or "").encode("utf-8")).decode("ascii")

        def _win_messagebox_fallback() -> bool:
            if ctypes is None:
                return False
            try:
                # MB_OK | icon by kind (error / info / warn)
                icon = 0x10 if color == "block" else (0x30 if color == "warn" else 0x40)
                u_type = 0x0 | icon | 0x40000  # MB_OK | MB_TOPMOST
                t_ms = int(max(1000, min(15000, dur * 1000)))
                user32 = ctypes.windll.user32  # type: ignore[union-attr]
                if hasattr(user32, "MessageBoxTimeoutW"):
                    user32.MessageBoxTimeoutW(None, body or ttl, ttl, u_type, 0, t_ms)
                else:
                    user32.MessageBoxW(None, body or ttl, ttl, u_type)
                mark_guard_popup_shown()
                return True
            except Exception as mb_exc:
                print(f"[Gateway Guard] MessageBox fallback failed ({mb_exc})", flush=True)
                return False

        ps = (
            _WIN_HUD_PS
            .replace("__TITLE_B64__", _b64(ttl))
            .replace("__BODY_B64__", _b64(body))
            .replace("__KIND__", color)
            .replace("__SECS__", f"{dur:.1f}")
        )
        # -EncodedCommand (UTF-16LE) avoids quoting/newline breakage on Windows.
        enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
        flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
        try:
            proc = subprocess.Popen(
                [
                    "powershell.exe", "-NoProfile", "-NonInteractive", "-STA",
                    "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                start_new_session=True,
            )
        except Exception as ps_exc:
            print(f"[Gateway Guard] PowerShell HUD unavailable ({ps_exc}) — MessageBox fallback", flush=True)
            return _win_messagebox_fallback()
        # If PowerShell exits instantly (policy block), use native MessageBox.
        try:
            time.sleep(0.15)
            if proc.poll() is not None and int(proc.returncode or 0) != 0:
                print(
                    f"[Gateway Guard] PowerShell HUD exit {proc.returncode} — MessageBox fallback",
                    flush=True,
                )
                return _win_messagebox_fallback()
        except Exception:
            pass
        try:
            with open(pid_file, "w", encoding="utf-8") as f:
                f.write(str(proc.pid))
            mark_guard_popup_shown()
        except Exception:
            pass
        return True
    except Exception as exc:
        print(f"[Gateway Guard] popup failed ({exc})", flush=True)
        # Last-chance Windows notice so locked OEM images still get a Block toast.
        if IS_WIN and ctypes is not None:
            try:
                ctypes.windll.user32.MessageBoxW(  # type: ignore[union-attr]
                    0, (message or title or "YP-Raksha")[:500], (title or "YP-Raksha")[:120], 0x10 | 0x40000
                )
                return True
            except Exception:
                pass
        return False


def guard_popup_recent(window_s: float = 5.0) -> bool:
    """True when a Guard popup was shown in the last `window_s` seconds (any process).

    Shared stamp file — works on Windows and macOS so agent EXE + MitM worker
    never stack 2–4 Block dialogs for one Send.
    """
    try:
        with open(_hud_files()[1], "r", encoding="utf-8") as f:
            at = float((f.read() or "0").strip() or 0)
        return 0 <= time.time() - at < window_s
    except Exception:
        return False



def log_hint_path() -> str:
    if IS_WIN:
        return r"%LOCALAPPDATA%\Gateway\Guard"
    if IS_MAC:
        return "~/Library/Application Support/Gateway/Guard"
    return "~/.local/share/Gateway/Guard"


def _guid_from_transport(raw: str) -> str:
    import re

    m = re.search(
        r"\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}",
        raw or "",
    )
    return m.group(0).upper() if m else ""


def detect_mac_and_transport() -> tuple[str, str]:
    """Physical MAC + optional adapter id."""
    if IS_WIN:
        try:
            completed = subprocess.run(
                ["getmac"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=8,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
            )
            for line in (completed.stdout or "").splitlines():
                raw = line.strip()
                if not raw or raw.lower().startswith("physical") or set(raw) <= {"=", " ", "-"}:
                    continue
                if "media disconnected" in raw.lower():
                    continue
                parts = raw.split()
                if len(parts) < 2:
                    continue
                mac = parts[0].strip().upper()
                transport = _guid_from_transport(raw[len(parts[0]) :].strip())
                if mac.count("-") == 5 or mac.count(":") == 5:
                    return mac, transport
        except Exception:
            pass
    elif IS_MAC:
        # Prefer networksetup: ifconfig often redacts to 02:00:00:00:00:00 under
        # macOS Local Network / privacy restrictions, which collapses every laptop
        # onto one fake MAC and breaks agent identity / seat matching.
        try:
            mac, transport = _mac_hardware_port_mac()
            if mac:
                return mac, transport
        except Exception:
            pass
        try:
            completed = subprocess.run(
                ["ifconfig"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=8,
                check=False,
            )
            import re

            # Internal Apple interfaces to skip (not real network adapters)
            _SKIP_IFACE_PREFIXES = ("anpi", "bridge", "llw", "awdl", "utun", "lo", "gif", "stf", "ap1", "nan")

            lines = (completed.stdout or "").splitlines()
            current_iface = ""
            # Collect all candidates: list of (mac, transport, iface)
            candidates: list[tuple[str, str, str]] = []
            for line in lines:
                if line and not line[0].isspace():
                    current_iface = line.split(":", 1)[0].strip()
                m = re.search(r"ether\s+([0-9a-f:]{17})", line, re.I)
                if m:
                    if any(current_iface.startswith(p) for p in _SKIP_IFACE_PREFIXES):
                        continue
                    mac = m.group(1).upper().replace(":", "-")
                    if not _mac_is_usable(mac):
                        continue
                    transport = _mac_iface_to_service_name(current_iface) or current_iface
                    candidates.append((mac, transport, current_iface))

            if candidates:
                # Priority 1: Wi-Fi
                for mac, transport, iface in candidates:
                    if "wi-fi" in transport.lower() or transport.lower() == "wi-fi":
                        return mac, transport
                # Priority 2: Plain "Ethernet" (not numbered)
                for mac, transport, iface in candidates:
                    if transport.lower() == "ethernet":
                        return mac, transport
                # Priority 3: Any known named service (not raw interface name)
                for mac, transport, iface in candidates:
                    if transport and transport != iface:
                        return mac, transport
                # Fallback: first candidate
                return candidates[0][0], candidates[0][1]
        except Exception:
            pass
    try:
        node = uuid.getnode()
        mac = "-".join(f"{(node >> ele) & 0xFF:02X}" for ele in range(40, -1, -8))
        if _mac_is_usable(mac):
            return mac, ""
    except Exception:
        pass
    return "", ""


def _mac_is_usable(mac: str) -> bool:
    """Reject empty, all-zero, and macOS privacy placeholders (02:00:00:00:00:00)."""
    m = (mac or "").strip().upper().replace(":", "-")
    if not m or m.count("-") != 5:
        return False
    if m in ("00-00-00-00-00-00", "02-00-00-00-00-00", "FF-FF-FF-FF-FF-FF"):
        return False
    if m.startswith("00-00") or m.startswith("02-00-00"):
        return False
    return True


def _mac_hardware_port_mac() -> tuple[str, str]:
    """Read stable MACs from `networksetup -listallhardwareports` (not privacy-redacted)."""
    import re

    completed = subprocess.run(
        ["networksetup", "-listallhardwareports"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=8,
        check=False,
    )
    port = ""
    device = ""
    rows: list[tuple[str, str, str]] = []
    for line in (completed.stdout or "").splitlines():
        low = line.strip()
        if low.startswith("Hardware Port:"):
            port = low.split(":", 1)[1].strip()
            device = ""
        elif low.startswith("Device:"):
            device = low.split(":", 1)[1].strip()
        elif low.startswith("Ethernet Address:"):
            raw = low.split(":", 1)[1].strip()
            mac = raw.upper().replace(":", "-")
            if _mac_is_usable(mac) and port:
                rows.append((mac, port, device))
    if not rows:
        return "", ""
    for mac, transport, _dev in rows:
        if transport.lower() == "wi-fi" or "wi-fi" in transport.lower():
            return mac, transport
    for mac, transport, _dev in rows:
        if transport.lower() == "ethernet":
            return mac, transport
    for mac, transport, _dev in rows:
        if "ethernet" in transport.lower() and "thunderbolt" not in transport.lower():
            return mac, transport
    return rows[0][0], rows[0][1]


def _mac_iface_to_service_name(iface: str) -> str:
    """Map macOS interface (en0, en1, …) to human-readable network service name (Wi-Fi, Ethernet, …)."""
    if not iface:
        return ""
    try:
        completed = subprocess.run(
            ["networksetup", "-listallhardwareports"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=8,
            check=False,
        )
        # Output looks like:
        #   Hardware Port: Wi-Fi
        #   Device: en0
        #   Ethernet Address: ...
        current_service = ""
        for line in (completed.stdout or "").splitlines():
            line = line.strip()
            if line.startswith("Hardware Port:"):
                current_service = line.split(":", 1)[1].strip()
            elif line.startswith("Device:"):
                device = line.split(":", 1)[1].strip()
                if device == iface:
                    return current_service
    except Exception:
        pass
    return ""


def ensure_single_instance(mutex_name: str = "Gateway_Guard_Agent") -> bool:
    if IS_WIN:
        kernel32 = ctypes.windll.kernel32  # type: ignore[union-attr]
        handle = kernel32.CreateMutexW(None, False, f"Global\\{mutex_name}")
        if kernel32.GetLastError() == 183:
            return False
        ensure_single_instance._handle = handle  # type: ignore[attr-defined]
        return True
    # Unix: flock on a lockfile
    lock_path = os.path.join(data_dir(), "guard.lock")
    try:
        import fcntl
    except Exception:
        return False
    # An update / restart starts us while the old Guard is still shutting down (mitm
    # teardown takes a few seconds). Wait for its lock instead of exiting at once —
    # otherwise the update left NO Guard running.
    deadline = time.time() + 20.0
    while True:
        try:
            fp = open(lock_path, "w", encoding="utf-8")
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            ensure_single_instance._fp = fp  # type: ignore[attr-defined]
            return True
        except Exception:
            try:
                fp.close()
            except Exception:
                pass
            if time.time() >= deadline:
                return False
            time.sleep(0.5)


def hide_console_window() -> None:
    """Detach/hide any console so key uninstall never flashes a terminal on employee laptops."""
    if not IS_WIN or ctypes is None:
        return
    try:
        # Own console (rare for windowed EXE, common when launched from cmd/bat).
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()  # type: ignore[union-attr]
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)  # type: ignore[union-attr]  # SW_HIDE
        ctypes.windll.kernel32.FreeConsole()  # type: ignore[union-attr]
    except Exception:
        pass


def show_message(title: str, text: str, error: bool = False) -> None:
    if IS_WIN:
        try:
            # MB_TOPMOST | MB_SETFOREGROUND: never open behind Control Panel / Settings.
            flags = (0x10 if error else 0x40) | 0x00040000 | 0x00010000
            ctypes.windll.user32.MessageBoxW(0, text, title, flags)  # type: ignore[union-attr]
            return
        except Exception as e:
            print(f"[Gateway Guard] Message: {title}: {text} ({e})")
            return
    if IS_MAC:
        # Same timed-dialog model as Windows MessageBox (install/lifecycle notices).
        icon = "0" if error else "2"  # numeric: `stop` clashes with System Events terms (-2741)
        safe_title = (
            (title or "YP-Raksha")
            .replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\r", " ")
            .replace("\n", " ")
        )[:200]
        raw = (text or "")[:1800].replace("\r\n", "\n").replace("\r", "\n")
        parts = []
        for line in raw.split("\n")[:40]:
            esc = line.replace("\\", "\\\\").replace('"', '\\"').replace("\t", " ")
            parts.append(f'"{esc}"')
        body_expr = parts[0] if len(parts) == 1 else " & return & ".join(parts or ['""'])
        try:
            script = (
                'tell application "System Events"\n'
                "    try\n"
                "        set frontmost of first process whose frontmost is true to true\n"
                "    end try\n"
                "    activate\n"
                f'    display dialog {body_expr} with title "{safe_title}" '
                f'buttons {{"OK"}} default button 1 with icon {icon} '
                f"giving up after 12\n"
                "end tell"
            )
            subprocess.run(
                ["osascript", "-e", script],
                check=False,
                timeout=30,
                capture_output=True,
            )
            return
        except Exception as e:
            print(f"[Gateway Guard] Message: {title}: {text} ({e})")
            return
    print(f"[Gateway Guard] {title}: {text}")


def prompt_uninstall_key() -> str | None:
    if IS_WIN:
        script = r"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
$form = New-Object System.Windows.Forms.Form
$form.Text = 'Gateway Guard Uninstall'
$form.Size = New-Object System.Drawing.Size(460,185)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$form.TopMost = $true
$form.ShowInTaskbar = $true

$label = New-Object System.Windows.Forms.Label
$label.Location = New-Object System.Drawing.Point(20,16)
$label.Size = New-Object System.Drawing.Size(410,32)
$label.Text = 'Enter company or device uninstall key to remove Gateway Guard:'
$label.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$form.Controls.Add($label)

$box = New-Object System.Windows.Forms.TextBox
$box.Location = New-Object System.Drawing.Point(20,52)
$box.Size = New-Object System.Drawing.Size(405,24)
$box.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$form.Controls.Add($box)

$ok = New-Object System.Windows.Forms.Button
$ok.Text = 'Uninstall'
$ok.DialogResult = [System.Windows.Forms.DialogResult]::OK
$ok.Location = New-Object System.Drawing.Point(235,95)
$ok.Size = New-Object System.Drawing.Size(95,30)
$ok.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$form.Controls.Add($ok)

$cancel = New-Object System.Windows.Forms.Button
$cancel.Text = 'Cancel'
$cancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
$cancel.Location = New-Object System.Drawing.Point(340,95)
$cancel.Size = New-Object System.Drawing.Size(85,30)
$cancel.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$form.Controls.Add($cancel)

$form.AcceptButton = $ok
$form.CancelButton = $cancel
$form.WindowState = 'Normal'
$form.Add_Shown({ $form.Visible = $true; $form.TopMost = $true; $form.BringToFront(); $form.Activate(); $box.Focus() })
$result = $form.ShowDialog()
if ($result -ne [System.Windows.Forms.DialogResult]::OK) { exit 3 }
[Console]::Out.Write($box.Text.Trim())
"""
        try:
            # CREATE_NO_WINDOW alone already gives PowerShell no console (no black flash).
            # Do NOT pass STARTUPINFO SW_HIDE or -WindowStyle Hidden here: Windows applies the
            # startup show-state to the process's first window, so the key dialog was created
            # but stayed invisible ("Uninstall" in Control Panel looked like it did nothing).
            flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
            completed = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-STA",
                    "-Command",
                    script,
                ],
                capture_output=True,
                text=True,
                timeout=300,
                creationflags=flags,
                stdin=subprocess.DEVNULL,
            )
            if completed.returncode == 3:
                return None
            return (completed.stdout or "").strip()
        except Exception as e:
            print(f"[Gateway Guard ERROR] Uninstall prompt failed: {e}")
            return None
    if IS_MAC:
        script = (
            'try\n'
            'set r to display dialog "Enter company uninstall key provided by your administrator to uninstall Gateway Guard:" '
            'default answer "" with title "Gateway Guard Uninstall" '
            'buttons {"Cancel", "Uninstall"} default button "Uninstall"\n'
            'return text returned of r\n'
            'on error\n'
            'return "__CANCEL__"\n'
            'end try'
        )
        try:
            completed = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
            out = (completed.stdout or "").strip()
            if out == "__CANCEL__" or completed.returncode != 0:
                return None
            return out
        except Exception as e:
            print(f"[Gateway Guard ERROR] Uninstall prompt failed: {e}")
            return None
    return ""


def _mitm_ca_paths() -> tuple[str, str, str]:
    """Return (mitm_dir, pem_path, preferred_cer_path)."""
    mitm_dir = os.path.expanduser("~/.mitmproxy")
    pem = os.path.join(mitm_dir, "mitmproxy-ca-cert.pem")
    cer = os.path.join(mitm_dir, "mitmproxy-ca-cert.cer")
    return mitm_dir, pem, cer


def _mitm_ca_sha1_thumbprint() -> str:
    """SHA1 thumbprint of the active ~/.mitmproxy CA (uppercase hex), or ''."""
    _, pem, _ = _mitm_ca_paths()
    if not os.path.isfile(pem):
        return ""
    try:
        import hashlib
        from cryptography import x509
        from cryptography.hazmat.backends import default_backend
        from cryptography.hazmat.primitives.serialization import Encoding

        with open(pem, "rb") as f:
            cert = x509.load_pem_x509_certificate(f.read(), default_backend())
        der = cert.public_bytes(Encoding.DER)
        return hashlib.sha1(der).hexdigest().upper()
    except Exception as e:
        print(f"[Gateway Guard WARNING] Could not hash mitmproxy CA: {e}")
        return ""


_WIN_CA_TRUST_CACHE: tuple[str, bool, float] = ("", False, 0.0)  # thumb, trusted, monotonic


def _win_root_store_text() -> str:
    try:
        completed = subprocess.run(
            ["certutil.exe", "-user", "-store", "Root"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=12,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
        return ((completed.stdout or "") + (completed.stderr or ""))
    except Exception:
        return ""


def _win_root_has_thumbprint(thumb: str) -> bool:
    """Fast path: certutil by hash; cache positive hits ~90s so install/health stay snappy."""
    global _WIN_CA_TRUST_CACHE
    if not thumb:
        return False
    needle = thumb.replace(" ", "").upper()
    now = time.monotonic()
    cached_thumb, cached_ok, cached_at = _WIN_CA_TRUST_CACHE
    if cached_thumb == needle and (now - cached_at) < 90.0:
        return cached_ok
    # Prefer hash-scoped store lookup (seconds) over dumping the whole Root store.
    try:
        completed = subprocess.run(
            ["certutil.exe", "-user", "-store", "Root", needle],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
        out = ((completed.stdout or "") + (completed.stderr or ""))
        compact = out.replace(" ", "").replace("\r", "").replace("\n", "").upper()
        if completed.returncode == 0 and needle in compact and "FAILED" not in out.upper():
            _WIN_CA_TRUST_CACHE = (needle, True, now)
            return True
    except Exception:
        pass
    out = _win_root_store_text()
    if not out:
        _WIN_CA_TRUST_CACHE = (needle, False, now)
        return False
    compact = out.replace(" ", "").replace("\r", "").replace("\n", "").upper()
    ok = needle in compact
    _WIN_CA_TRUST_CACHE = (needle, ok, now)
    return ok


def invalidate_win_ca_trust_cache() -> None:
    global _WIN_CA_TRUST_CACHE
    _WIN_CA_TRUST_CACHE = ("", False, 0.0)


def _win_is_elevated() -> bool:
    """True when this process can write LocalMachine\\Root (admin / elevated)."""
    if not IS_WIN or ctypes is None:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[union-attr]
    except Exception:
        return False


def _win_machine_root_has_thumbprint(thumb: str) -> bool:
    """True when Guard CA is in LocalMachine\\Root (Mac System keychain equivalent)."""
    if not thumb:
        return False
    needle = thumb.replace(" ", "").upper()
    try:
        completed = subprocess.run(
            ["certutil.exe", "-store", "Root", needle],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
        out = (completed.stdout or "") + (completed.stderr or "")
        compact = out.replace(" ", "").replace("\r", "").replace("\n", "").upper()
        return completed.returncode == 0 and needle in compact and "FAILED" not in out.upper()
    except Exception:
        return False


def _win_ensure_machine_root_ca(target_cert: str, thumb: str = "") -> bool:
    """Install Guard CA into LocalMachine\\Root when elevated.

    ChatGPT / Claude / Gemini / Copilot desktop are Chromium/Electron: they trust the
    Windows *machine* Root store the way Mac apps trust System keychain. User-only
    Root (-user) is enough for some browsers but Electron often still rejects MitM
    with 'certificate unknown' until LocalMachine\\Root has the CA.
    """
    if not IS_WIN or not target_cert or not os.path.isfile(target_cert):
        return False
    if not _win_is_elevated():
        print(
            "[Gateway Guard] Desktop AI CA: LocalMachine\\Root skipped (Guard not elevated). "
            "ChatGPT/Claude may reject MitM until Turn On / Setup runs as Admin.",
            flush=True,
        )
        return False
    if thumb and _win_machine_root_has_thumbprint(thumb):
        print("[Gateway Guard] Desktop AI CA already in LocalMachine\\Root (Mac System keychain parity).")
        return True
    # Purge stale machine-store mitmproxy CAs, then add current.
    for name in ("mitmproxy", "mitmproxy CA", "Gateway Guard", "YP Raksha"):
        for _ in range(12):
            try:
                done = subprocess.run(
                    ["certutil.exe", "-delstore", "Root", name],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    check=False,
                    timeout=20,
                )
            except Exception:
                break
            if done.returncode != 0:
                break
    completed = subprocess.run(
        ["certutil.exe", "-addstore", "Root", target_cert],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=False,
        timeout=20,
    )
    out = ((completed.stdout or "") + (completed.stderr or "")).strip()
    ok = completed.returncode == 0 or "already in store" in out.lower()
    if thumb:
        ok = ok and _win_machine_root_has_thumbprint(thumb)
    if ok:
        print(
            "[Gateway Guard] Desktop AI CA installed into LocalMachine\\Root "
            "(Mac System keychain equivalent for Electron apps)."
        )
        return True
    print(f"[Gateway Guard WARNING] LocalMachine\\Root CA install failed: {out}", flush=True)
    return False


def _win_purge_stale_mitmproxy_cas(keep_thumb: str = "") -> None:
    """Remove mitmproxy Root CA entries that are not the active Guard CA.

    Old/wrong CAs left in the store make ca_trusted() false-positive and Chrome
    shows NET::ERR_CERT_AUTHORITY_INVALID while MitM uses the new CA.
    """
    # certutil -delstore by common name removes matching Subject CNs.
    # certutil removes ONE matching certificate per call: repeat until none is left, otherwise several old CAs
    # accumulate in the Root store (the Windows twin of the "many certificates" problem).
    for name in ("mitmproxy", "mitmproxy CA", "Gateway Guard", "YP Raksha"):
        for _ in range(12):
            try:
                done = subprocess.run(
                    ["certutil.exe", "-user", "-delstore", "Root", name],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    check=False,
                    timeout=20,
                )
            except Exception:
                break
            if done.returncode != 0:
                break
    # If keep_thumb is already present we will re-add after purge; callers reinstall.
    _ = keep_thumb


def _mac_keychain_sha1_hashes_for_cn(cn: str, keychain: str = "") -> list[str]:
    """SHA-1 hashes for certificates matching common name in a keychain (or default search)."""
    hashes: list[str] = []
    if not cn:
        return hashes
    cmd = ["security", "find-certificate", "-a", "-c", cn, "-Z"]
    if keychain:
        cmd.append(keychain)
    try:
        completed = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=20,
            check=False,
        )
        for line in (completed.stdout or "").splitlines():
            if "SHA-1 hash:" in line:
                h = line.split(":", 1)[-1].strip().replace(" ", "").upper()
                if h and h not in hashes:
                    hashes.append(h)
    except Exception:
        pass
    return hashes


def _mac_has_ca_thumbprint(thumb: str) -> bool:
    """True when the current Guard CA SHA-1 is present in login or System keychain."""
    if not thumb:
        return False
    needle = thumb.replace(" ", "").upper()
    login = os.path.expanduser("~/Library/Keychains/login.keychain-db")
    if not os.path.exists(login):
        login = os.path.expanduser("~/Library/Keychains/login.keychain")
    system_kc = "/Library/Keychains/System.keychain"
    for cn in ("mitmproxy", "mitmproxy CA", "Gateway Guard", "YP Raksha"):
        for kc in ("", login, system_kc):
            for h in _mac_keychain_sha1_hashes_for_cn(cn, kc):
                if h == needle:
                    return True
    return False


_MAC_CA_COMMON_NAMES = ("mitmproxy", "mitmproxy CA", "Gateway Guard", "YP Raksha")
_MAC_SYSTEM_KEYCHAIN = "/Library/Keychains/System.keychain"


def _mac_login_keychain_path() -> str:
    login = os.path.expanduser("~/Library/Keychains/login.keychain-db")
    if not os.path.exists(login):
        login = os.path.expanduser("~/Library/Keychains/login.keychain")
    return login


def _mac_ca_hashes_in(keychain: str) -> list[str]:
    """SHA-1 of every Guard / mitmproxy CA stored in ONE keychain (deduplicated)."""
    out: list[str] = []
    for cn in _MAC_CA_COMMON_NAMES:
        for h in _mac_keychain_sha1_hashes_for_cn(cn, keychain):
            if h and h not in out:
                out.append(h)
    return out


def _mac_system_cleanup_commands(hashes: list) -> list:
    """Shell commands (root) that remove CAs from the System keychain.

    Plain delete only — never ``remove-trusted-cert -d`` or ``delete-certificate -t``.
    Those touch SecTrustSettings and pop a separate "Certificate Trust Settings"
    password dialog per certificate (the multi-prompt bug on pkg reinstall).
    Orphaned trust-settings rows for deleted hashes are harmless.
    """
    cmds: list = []
    for h in hashes:
        cmds.append(
            f'security delete-certificate -Z {h} "{_MAC_SYSTEM_KEYCHAIN}" >/dev/null 2>&1 || true'
        )
    return cmds


def _mac_run_admin_commands(cmds: list, timeout: int = 120) -> tuple:
    """Run shell commands as root through ONE macOS admin prompt (never one prompt per certificate)."""
    if not cmds:
        return 0, ""
    script = "; ".join(cmds)
    esc = script.replace("\\", "\\\\").replace('"', '\\"')
    try:
        done = subprocess.run(
            ["osascript", "-e", f'do shell script "{esc}" with administrator privileges'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout, check=False,
        )
        return done.returncode, ((done.stdout or "") + (done.stderr or "")).strip()
    except Exception as exc:
        return 1, str(exc)


def _mac_admin_trusts(thumb: str) -> bool:
    """True when the machine-wide (admin-domain) trust settings contain this certificate thumbprint.

    The login-keychain copy may only be dropped once the System keychain copy is really trusted: a copy that
    is merely present (e.g. the admin trust dialog was cancelled) would leave the Mac with NO working trust.
    """
    import tempfile

    t = (thumb or "").replace(" ", "").upper()
    if not t:
        return False
    fd, path = tempfile.mkstemp(prefix="yp_ts_", suffix=".plist")
    os.close(fd)
    try:
        done = subprocess.run(
            ["security", "trust-settings-export", "-d", path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20, check=False,
        )
        if done.returncode != 0:
            return False
        with open(path, "rb") as fh:
            return t.encode() in fh.read().upper()
    except Exception:
        return False
    finally:
        try:
            os.remove(path)
        except Exception:
            pass


def _mac_purge_stale_mitmproxy_cas(keep_thumb: str = "", *, allow_admin: bool = False) -> int:
    """Leave exactly ONE Guard CA on this Mac: the current one (keep_thumb), in ONE keychain.

    - login keychain: user-level deletes, never needs admin.
    - System keychain: root (pkg postinstall) deletes directly; otherwise ONE admin prompt, and only when
      allow_admin is True (install / uninstall time). Health retries never prompt.
    - When the current CA sits in both System and login keychain, the login copy is dropped.
    Returns the number of stale Guard CAs still left in the System keychain.
    """
    keep = (keep_thumb or "").replace(" ", "").upper()
    login = _mac_login_keychain_path()

    system_hashes = _mac_ca_hashes_in(_MAC_SYSTEM_KEYCHAIN)
    login_hashes = _mac_ca_hashes_in(login)

    def _del_login(h: str) -> None:
        # Plain delete only — ``-t`` triggers Certificate Trust Settings UI per cert.
        try:
            subprocess.run(
                ["security", "delete-certificate", "-Z", h, login],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15, check=False,
            )
        except Exception:
            pass

    for h in login_hashes:
        if not keep or h != keep:
            _del_login(h)
        elif h in system_hashes and _mac_admin_trusts(h):
            _del_login(h)  # same CA already trusted machine-wide: do not keep a second copy

    stale = [h for h in system_hashes if not keep or h != keep]
    if not stale:
        return 0
    cmds = _mac_system_cleanup_commands(stale)
    try:
        is_root = os.geteuid() == 0
    except Exception:
        is_root = False
    if is_root:
        for c in cmds:
            try:
                subprocess.run(["/bin/bash", "-c", c], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, check=False)
            except Exception:
                pass
    elif allow_admin:
        _mac_run_admin_commands(cmds, timeout=60)
    else:
        print(
            f"[Gateway Guard] {len(stale)} old Guard CA(s) remain in the System keychain "
            "(removed at the next install / uninstall admin approval).",
            flush=True,
        )
    return len(_mac_ca_hashes_in(_MAC_SYSTEM_KEYCHAIN)) - (1 if keep and keep in _mac_ca_hashes_in(_MAC_SYSTEM_KEYCHAIN) else 0)


def ca_trusted(status_path: str) -> bool:
    """True only when the *current* mitmproxy CA is trusted for SSL (thumbprint match)."""
    mitm_dir, pem, _ = _mitm_ca_paths()

    if IS_WIN:
        thumb = _mitm_ca_sha1_thumbprint()
        if not thumb:
            return False
        if _win_root_has_thumbprint(thumb):
            return True
        # Stale OK / any other mitmproxy CN must NOT count — wrong CA = Chrome privacy error.
        try:
            if os.path.isfile(status_path):
                with open(status_path, "w", encoding="utf-8") as f:
                    f.write("STALE: trusted store missing current CA thumbprint\n")
        except Exception:
            pass
        return False

    if IS_MAC:
        # Same contract as Windows: SSL verify AND current CA thumbprint in keychain.
        # A different trusted mitmproxy must NOT count (wrong CA → privacy / leaf errors).
        thumb = _mitm_ca_sha1_thumbprint()
        if not thumb or not os.path.isfile(pem):
            return False
        ssl_ok = False
        try:
            completed = subprocess.run(
                ["security", "verify-cert", "-c", pem, "-p", "ssl"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=12,
                check=False,
            )
            ssl_ok = completed.returncode == 0
        except Exception:
            ssl_ok = False
        if ssl_ok and _mac_has_ca_thumbprint(thumb):
            return True
        try:
            if os.path.isfile(status_path):
                with open(status_path, "r", encoding="utf-8", errors="replace") as f:
                    if f.read().strip().upper().startswith("OK"):
                        with open(status_path, "w", encoding="utf-8") as wf:
                            if not ssl_ok:
                                wf.write("STALE: cert present but SSL trust not verified\n")
                            else:
                                wf.write("STALE: trusted store missing current CA thumbprint\n")
        except Exception:
            pass
        return False

    try:
        if os.path.isfile(status_path):
            with open(status_path, "r", encoding="utf-8", errors="replace") as f:
                return f.read().strip().upper().startswith("OK")
    except Exception:
        pass
    return False


def install_ca_certificate(status_path: str, *, allow_ui_prompt: bool = False) -> bool:
    """Install mitmproxy CA into the user trust store (Windows Root / macOS login keychain).

    allow_ui_prompt: Mac admin password / MessageBox only when True (installer / --trust-ca).
    Health retries and daily Guard starts must leave this False so trust is never re-asked.
    """
    try:
        from pathlib import Path
        from mitmproxy.certs import CertStore

        mitm_dir = Path(os.path.expanduser("~/.mitmproxy"))
        mitm_dir.mkdir(parents=True, exist_ok=True)
        CertStore.from_store(path=mitm_dir, basename="mitmproxy", key_size=2048)
    except Exception as e:
        print(f"[Gateway Guard WARNING] Could not ensure mitm certs: {e}")

    mitm_dir = os.path.expanduser("~/.mitmproxy")
    candidates = [
        os.path.join(mitm_dir, "mitmproxy-ca-cert.cer"),
        os.path.join(mitm_dir, "mitmproxy-ca-cert.pem"),
        os.path.join(mitm_dir, "mitmproxy-ca-cert.crt"),
    ]
    target_cert = next((p for p in candidates if os.path.exists(p)), "")
    if not target_cert:
        msg = "CA cert file not found yet — HTTPS intercept will fail until cert exists."
        print(f"[Gateway Guard ERROR] {msg}")
        try:
            with open(status_path, "w", encoding="utf-8") as f:
                f.write("FAILED: " + msg + "\n")
        except Exception:
            pass
        return False

    try:
        if IS_WIN:
            thumb = _mitm_ca_sha1_thumbprint()
            if thumb and _win_root_has_thumbprint(thumb):
                print(f"[Gateway Guard] Current CA already trusted (thumb={thumb[:12]}…).")
                # Still mirror into LocalMachine\\Root when elevated — required for
                # ChatGPT/Claude/Electron (Mac System keychain parity).
                _win_ensure_machine_root_ca(target_cert, thumb)
                set_desktop_ai_environment(target_cert)
                with open(status_path, "w", encoding="utf-8") as f:
                    f.write(f"OK thumb={thumb}\n")
                return True

            # Purge ANY prior mitmproxy Root entries (wrong CA → Chrome privacy errors),
            # then install the CA that MitM will actually use.
            print("[Gateway Guard] Replacing Windows Trusted Root mitmproxy CA with current Guard CA...")
            invalidate_win_ca_trust_cache()
            _win_purge_stale_mitmproxy_cas(keep_thumb=thumb)
            completed = subprocess.run(
                ["certutil.exe", "-user", "-addstore", "Root", target_cert],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
                timeout=15,
            )
            out = ((completed.stdout or "") + (completed.stderr or "")).strip()
            invalidate_win_ca_trust_cache()
            if completed.returncode != 0 and "already in store" not in out.lower():
                print(f"[Gateway Guard ERROR] CA install failed (code={completed.returncode}): {out}")
                with open(status_path, "w", encoding="utf-8") as f:
                    f.write(f"FAILED code={completed.returncode}\n{out}\n")
                return False
            if thumb and not _win_root_has_thumbprint(thumb):
                # Retry once: some Windows builds need PEM → CER via certutil -encode
                print("[Gateway Guard WARNING] Thumbprint not in store after add — retrying once…")
                invalidate_win_ca_trust_cache()
                _win_purge_stale_mitmproxy_cas(keep_thumb=thumb)
                completed2 = subprocess.run(
                    ["certutil.exe", "-user", "-addstore", "Root", target_cert],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    check=False,
                    timeout=15,
                )
                out2 = ((completed2.stdout or "") + (completed2.stderr or "")).strip()
                invalidate_win_ca_trust_cache()
                if thumb and not _win_root_has_thumbprint(thumb):
                    print(f"[Gateway Guard ERROR] CA trust verify failed after install: {out2 or out}")
                    with open(status_path, "w", encoding="utf-8") as f:
                        f.write(f"FAILED verify thumb={thumb}\n{out2 or out}\n")
                    return False
            # Mac System keychain parity: Electron desktops need machine Root.
            _win_ensure_machine_root_ca(target_cert, thumb or "")
            print(f"[Gateway Guard] Certificate trust step completed (thumb={thumb[:12] if thumb else '?'}…).")
            set_desktop_ai_environment(target_cert)
            with open(status_path, "w", encoding="utf-8") as f:
                f.write(f"OK thumb={thumb}\n")
            return True
        elif IS_MAC:
            print("[Gateway Guard] Installing mitmproxy CA into macOS Keychain (Windows Trusted Root equivalent)...")
            keychain = os.path.expanduser("~/Library/Keychains/login.keychain-db")
            if not os.path.exists(keychain):
                keychain = os.path.expanduser("~/Library/Keychains/login.keychain")
            system_keychain = "/Library/Keychains/System.keychain"
            thumb = _mitm_ca_sha1_thumbprint()
            is_root = False
            try:
                is_root = os.geteuid() == 0
            except Exception:
                is_root = False
            # SILENT_CA: suppress MessageBox only (installer still allows admin dialog).
            # allow_ui_prompt=False: never elevate / never MessageBox (post-install retries).
            silent_ca = (os.environ.get("GATEWAY_GUARD_SILENT_CA") or "").strip() in ("1", "true", "yes")
            can_prompt = bool(allow_ui_prompt) and not silent_ca

            def _ssl_ok() -> bool:
                try:
                    v = subprocess.run(
                        ["security", "verify-cert", "-c", target_cert, "-p", "ssl"],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        timeout=12,
                        check=False,
                    )
                    if v.returncode != 0:
                        return False
                except Exception:
                    return False
                # Thumbprint match required (stale mitmproxy must not count as trusted).
                if thumb and not _mac_has_ca_thumbprint(thumb):
                    return False
                return True

            def _add_trusted(with_admin_flag: bool, *, system: bool = False) -> tuple[int, str]:
                kc = system_keychain if system else keychain
                cmd = [
                    "security",
                    "add-trusted-cert",
                    "-r",
                    "trustRoot",
                    "-p",
                    "ssl",
                    "-p",
                    "basic",
                    "-k",
                    kc,
                    target_cert,
                ]
                # Prefer non-admin first (login keychain). -d pops Certificate Trust Settings;
                # calling -d without a live auth UI → "authorization was denied…" error.
                if with_admin_flag or system:
                    cmd.insert(2, "-d")
                completed = subprocess.run(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=120,
                    check=False,
                )
                out = ((completed.stdout or "") + (completed.stderr or "")).strip()
                # Never surface / retry this as a user-facing Certificate Trust "error" loop.
                if "authorization was denied" in out.lower() or "no user interaction was possible" in out.lower():
                    print(
                        "[Gateway Guard] Certificate Trust skipped (no interactive auth) — "
                        "run Trust_Certificate.command once.",
                        flush=True,
                    )
                return completed.returncode, out

            def _shlex_quote(s: str) -> str:
                return "'" + str(s).replace("'", "'\"'\"'") + "'"

            def _add_trusted_system_via_osascript() -> tuple[int, str]:
                """Same role as Windows certutil Root: System keychain via ONE admin prompt.

                The same prompt also removes every stale Guard / mitmproxy CA from the System keychain, so a
                reinstall never leaves a pile of old certificates behind.
                """
                keep_u = (thumb or "").replace(" ", "").upper()
                stale = [h for h in _mac_ca_hashes_in(system_keychain) if not keep_u or h != keep_u]
                cmds = _mac_system_cleanup_commands(stale)
                cmds.append(
                    "security add-trusted-cert -d -r trustRoot -p ssl -p basic "
                    f"-k {_shlex_quote(system_keychain)} {_shlex_quote(target_cert)}"
                )
                return _mac_run_admin_commands(cmds, timeout=180)

            # Already SSL-trusted with current thumb → never re-prompt.
            if _ssl_ok():
                print(f"[Gateway Guard] CA already SSL-trusted (thumb={thumb[:12] if thumb else '?'}…).")
                with open(status_path, "w", encoding="utf-8") as f:
                    f.write(f"OK thumb={thumb}\n" if thumb else "OK\n")
                set_desktop_ai_environment(target_cert)
                # Trusted already: still collapse old / duplicate copies (admin prompt only at install time).
                try:
                    _mac_purge_stale_mitmproxy_cas(keep_thumb=thumb, allow_admin=bool(can_prompt and not is_root))
                except Exception:
                    pass
                return True

            # Purge stale mitmproxy CAs before install (Windows Root purge parity).
            print("[Gateway Guard] Replacing macOS Keychain mitmproxy CA with current Guard CA...")
            # Root purges the System keychain directly; the interactive path folds it into its single admin
            # prompt below, so no extra prompt here.
            _mac_purge_stale_mitmproxy_cas(keep_thumb=thumb, allow_admin=False)

            # Root (pkg postinstall): write straight into System keychain — no password UI.
            if is_root:
                code, out = _add_trusted(True, system=True)
                if code != 0 and "already" not in out.lower() and "exists" not in out.lower():
                    print(f"[Gateway Guard ERROR] Root System keychain trust failed: {out}")
                    with open(status_path, "w", encoding="utf-8") as f:
                        f.write(f"FAILED root\n{out}\n")
                    return False
            elif allow_ui_prompt:
                # Install / --trust-ca only: ONE System-keychain elevation (osascript).
                # Never call add-trusted-cert -d again after that — a second -d without UI
                # yields: "SecTrustSettingsSetTrustSettings: The authorization was denied
                # since no user interaction was possible" (Certificate Trust dialog error).
                print("[Gateway Guard] Elevating to System keychain (SSL trust)...")
                code3, out3 = _add_trusted_system_via_osascript()
                if not _ssl_ok():
                    # Login keychain only (no -d / no second Certificate Trust prompt).
                    code, out = _add_trusted(False)
                    if not _ssl_ok():
                        print(f"[Gateway Guard ERROR] CA install failed: {out3 or out}")
                        with open(status_path, "w", encoding="utf-8") as f:
                            f.write(f"FAILED\n{out3}\n{out}\n")
                        return False
            else:
                # Post-install retries: never re-prompt admin. Try non-interactive login add only.
                # Never add-trusted-cert -d here — that is the Certificate Trust error path.
                print("[Gateway Guard] CA not trusted — silent retry (no admin prompt)…")
                _add_trusted(False)
                if not _ssl_ok():
                    with open(status_path, "w", encoding="utf-8") as f:
                        f.write("FAILED: CA not trusted (silent retry; run Trust_Certificate.command once)\n")
                    return False

            if not _ssl_ok():
                print(
                    "[Gateway Guard WARNING] CA added but SSL trust not verified yet — "
                    "run Trust_Certificate.command once (admin password)."
                )
                # Still arm Node/Electron CA env so relaunch can work after Trust_Certificate.
                try:
                    set_desktop_ai_environment(target_cert)
                except Exception:
                    pass
                # Install-time only: MessageBox once. Never during health/PAC retries.
                # Quiet install (GATEWAY_GUARD_QUIET) skips the extra yes/OK dialog — speed.
                quiet_ca = (os.environ.get("GATEWAY_GUARD_QUIET") or "").strip().lower() in (
                    "1",
                    "true",
                    "yes",
                )
                if can_prompt and not is_root and not quiet_ca:
                    try:
                        import threading as _thr

                        _thr.Thread(
                            target=show_message,
                            args=(
                                "YP Raksha — Trust Certificate",
                                "One admin approval is needed so browsers trust YP Raksha HTTPS.\n\n"
                                "Run Trust_Certificate.command from the install package "
                                "(enter your Mac password when asked).\n\n"
                                "After that, fully quit and reopen Safari/Chrome/Edge "
                                "and ChatGPT / Claude / Cursor.",
                            ),
                            kwargs={"error": True},
                            name="ca-trust-msg",
                            daemon=True,
                        ).start()
                    except Exception:
                        pass
                with open(status_path, "w", encoding="utf-8") as f:
                    # Fleet contract: never soft-OK as PARTIAL — installers treat this as FAILED.
                    f.write("FAILED: installed but SSL trust not verified\n")
                return False
            print(f"[Gateway Guard] Certificate trust step completed (thumb={thumb[:12] if thumb else '?'}…).")
            set_desktop_ai_environment(target_cert)
            with open(status_path, "w", encoding="utf-8") as f:
                f.write(f"OK thumb={thumb}\n" if thumb else "OK\n")
            return True
        else:
            print("[Gateway Guard WARNING] Auto CA install not supported on this OS — trust mitmproxy CA manually.")
            with open(status_path, "w", encoding="utf-8") as f:
                f.write("MANUAL\n")
            return False

        print("[Gateway Guard] Certificate trust step completed.")
        set_desktop_ai_environment(target_cert)
        with open(status_path, "w", encoding="utf-8") as f:
            f.write("OK\n")
        return True
    except Exception as e:
        print(f"[Gateway Guard ERROR] Could not auto-install CA Cert: {e}")
        try:
            with open(status_path, "w", encoding="utf-8") as f:
                f.write(f"FAILED: {e}\n")
        except Exception:
            pass
        return False


def mac_ca_admin_commands() -> list:
    """Root shell commands that remove EVERY Guard CA (and its trust settings) from the macOS System keychain.

    Lets the uninstall cleanup script fold the CA removal into its single admin prompt (app removal + CA).
    """
    if not IS_MAC:
        return []
    try:
        return _mac_system_cleanup_commands(_mac_ca_hashes_in(_MAC_SYSTEM_KEYCHAIN))
    except Exception:
        return []


def remove_ca_certificate(allow_admin: bool = True) -> None:
    """Best-effort remove mitmproxy CA from OS trust store after authorized uninstall.

    Windows: certutil -delstore Root (user store).
    macOS: delete login-keychain identities matching mitmproxy / Gateway Guard / YP Raksha.
    Never raises — uninstall must keep cleaning even if Keychain prompts fail.
    """
    try:
        clean_desktop_ai_environment()
    except Exception:
        pass

    mitm_dir = os.path.expanduser("~/.mitmproxy")
    try:
        if IS_WIN:
            # Common friendly names mitmproxy uses; ignore failures.
            for name in ("mitmproxy", "mitmproxy CA", "Gateway Guard", "YP Raksha"):
                for _ in range(12):  # one certificate per call: repeat until none is left
                    try:
                        done = subprocess.run(
                            ["certutil.exe", "-user", "-delstore", "Root", name],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            text=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            check=False,
                            timeout=20,
                        )
                    except Exception:
                        break
                    if done.returncode != 0:
                        break
        elif IS_MAC:
            # Purge login + System keychain (Windows -delstore Root parity). System keychain = ONE admin prompt
            # for all certificates (never one per certificate); no GUI session -> the prompt fails fast.
            try:
                _mac_purge_stale_mitmproxy_cas(keep_thumb="", allow_admin=allow_admin)
            except Exception:
                pass
            for cn in _MAC_CA_COMMON_NAMES:
                try:
                    lk = _mac_login_keychain_path()
                    for _ in range(20):
                        if not any(
                            subprocess.run(
                                ["security", "delete-certificate", "-c", cn, *extra, lk],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15, check=False,
                            ).returncode == 0
                            for extra in (["-t"], [])
                        ):
                            break
                except Exception:
                    pass
        # Local mitmproxy store (private key + cert) — safe to drop after uninstall.
        if os.path.isdir(mitm_dir):
            import shutil

            shutil.rmtree(mitm_dir, ignore_errors=True)
        print("[Gateway Guard] CA / Keychain cleanup attempted after uninstall.")
    except Exception as exc:
        print(f"[Gateway Guard WARNING] CA cleanup: {exc}")


def _broadcast_environment_change() -> None:
    """Tell running Windows apps that HKCU\\Environment changed."""
    if not IS_WIN:
        return
    try:
        HWND_BROADCAST = 0xFFFF
        WM_SETTINGCHANGE = 0x001A
        SMTO_ABORTIFHUNG = 0x0002
        res = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(
            HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment", SMTO_ABORTIFHUNG, 1000, ctypes.byref(res)
        )
    except Exception:
        pass


_DESKTOP_CA_ENV_VARS = (
    "NODE_EXTRA_CA_CERTS",
    "REQUESTS_CA_BUNDLE",
    "SSL_CERT_FILE",
    "CURL_CA_BUNDLE",
)
_DESKTOP_PROXY_ENV_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
# CA-bundle style vars REPLACE the trust store (Python/curl/Rust/Codex), so they must point at
# system roots + Guard CA — a lone Guard CA breaks every site that is not MitM'd.
_DESKTOP_CA_BUNDLE_ENV_VARS = ("REQUESTS_CA_BUNDLE", "SSL_CERT_FILE", "CURL_CA_BUNDLE", "CODEX_CA_CERTIFICATE")
_DESKTOP_NO_PROXY = "localhost,127.0.0.1,::1,*.local,169.254.0.0/16"


def build_desktop_ca_bundle(guard_cert: str) -> str:
    """Write <data_dir>/desktop_ca_bundle.pem = system/public roots + Guard CA. Returns path or ''."""
    try:
        with open(guard_cert, "r", encoding="utf-8") as f:
            guard_pem = f.read().strip()
    except Exception:
        return ""
    roots = ""
    if IS_MAC:
        for kc in ("/System/Library/Keychains/SystemRootCertificates.keychain", "/Library/Keychains/System.keychain"):
            try:
                r = subprocess.run(["security", "find-certificate", "-a", "-p", kc],
                                   capture_output=True, text=True, timeout=20, check=False)
                roots += r.stdout or ""
            except Exception:
                pass
    if "BEGIN CERTIFICATE" not in roots:
        try:
            import certifi  # bundled with requests in the frozen app

            with open(certifi.where(), "r", encoding="utf-8") as f:
                roots = f.read()
        except Exception:
            roots = ""
    if "BEGIN CERTIFICATE" not in roots:
        return ""
    out = os.path.join(data_dir(), "desktop_ca_bundle.pem")
    try:
        tmp = out + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(roots.rstrip() + "\n" + guard_pem + "\n")
        os.replace(tmp, out)
        return os.path.normpath(os.path.abspath(out))
    except Exception:
        return ""


def _ca_value_for(name: str, cert: str, bundle: str) -> str:
    return bundle if (bundle and name in _DESKTOP_CA_BUNDLE_ENV_VARS) else cert
_MAC_CA_ENV_LAUNCHAGENT = "com.yespanchi.raksha.caenv.plist"


def _mac_ca_env_plist_path() -> str:
    return os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents", _MAC_CA_ENV_LAUNCHAGENT)


def _persist_mac_ca_env_launchagent(norm_cert: str, bundle: str = "") -> None:
    """Login-time LaunchAgent that re-applies launchctl setenv for Node/Claude Code.

    Dock/Finder apps do not inherit Guard's own job EnvironmentVariables. Session-wide
    `launchctl setenv` is required; this agent re-arms it at every login so Claude Code
    / Cursor / Electron pick up mitmproxy CA without UNABLE_TO_VERIFY_LEAF_SIGNATURE.
    """
    agents = os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents")
    os.makedirs(agents, exist_ok=True)
    plist_path = _mac_ca_env_plist_path()
    # Escape for embedding inside a bash -c single-quoted string in the plist.
    def _q(v: str) -> str:
        return v.replace("'", "'\"'\"'")

    setenv_parts = " ; ".join(
        f"launchctl setenv {name} '{_q(_ca_value_for(name, norm_cert, bundle))}'"
        for name in _DESKTOP_CA_ENV_VARS + ("CODEX_CA_CERTIFICATE",)
    )
    # No proxy unset here: launchctl session env never survives logout, and this agent is
    # (re)loaded while Guard runs — unsetting would wipe the HTTPS_PROXY Guard just armed.
    bash_cmd = setenv_parts
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.yespanchi.raksha.caenv</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>-c</string>
    <string>{bash_cmd}</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
</dict>
</plist>
"""
    with open(plist_path, "w", encoding="utf-8") as f:
        f.write(plist)
    uid = os.getuid()
    domain = f"gui/{uid}"
    label = "com.yespanchi.raksha.caenv"
    job = f"{domain}/{label}"
    # Refresh job definition without killing unrelated apps.
    subprocess.run(["launchctl", "bootout", job], check=False, capture_output=True)
    boot = subprocess.run(
        ["launchctl", "bootstrap", domain, plist_path],
        check=False,
        capture_output=True,
    )
    if boot.returncode != 0:
        subprocess.run(["launchctl", "load", "-w", plist_path], check=False, capture_output=True)
    # Run once now so this session gets CA env without waiting for next login.
    subprocess.run(["launchctl", "kickstart", "-k", job], check=False, capture_output=True)


def _remove_mac_ca_env_launchagent() -> None:
    plist_path = _mac_ca_env_plist_path()
    try:
        uid = os.getuid()
        job = f"gui/{uid}/com.yespanchi.raksha.caenv"
        subprocess.run(["launchctl", "bootout", job], check=False, capture_output=True)
        subprocess.run(["launchctl", "unload", plist_path], check=False, capture_output=True)
    except Exception:
        pass
    try:
        if os.path.isfile(plist_path):
            os.remove(plist_path)
    except Exception:
        pass


def set_desktop_ai_environment(cert_path: str) -> None:
    """Configure CA trust env vars for Desktop AI apps / IDEs / CLI tools.

    Does NOT set HTTP(S)_PROXY. A sticky proxy URL to 127.0.0.1:PORT breaks every
    Node/Electron/Python app (Cursor ECONNREFUSED) whenever MitM is down. Proxy env
    is applied only while the local port is listening — see set_desktop_http_proxy_env.
    """
    if not cert_path or not os.path.exists(cert_path):
        return
    norm_cert = os.path.normpath(os.path.abspath(cert_path))
    if IS_WIN:
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_SET_VALUE)
            _bundle = build_desktop_ca_bundle(norm_cert)
            for name in _DESKTOP_CA_ENV_VARS + ("CODEX_CA_CERTIFICATE",):
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, _ca_value_for(name, norm_cert, _bundle))
            # Never leave a dead proxy pointer from older Guard builds.
            for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
            winreg.CloseKey(key)

            for name in _DESKTOP_CA_ENV_VARS + ("CODEX_CA_CERTIFICATE",):
                os.environ[name] = _ca_value_for(name, norm_cert, _bundle)
            for name in _DESKTOP_PROXY_ENV_VARS:
                os.environ.pop(name, None)

            _broadcast_environment_change()
            print(f"[Gateway Guard] Desktop AI & IDE CA environment configured (NODE_EXTRA_CA_CERTS -> {norm_cert})")
        except Exception as e:
            print(f"[Gateway Guard WARNING] Failed to set Desktop AI environment: {e}")
    elif IS_MAC:
        try:
            # Stable path under Application Support — ~/.mitmproxy can rotate; Node/Electron
            # need a durable PEM that survives login LaunchAgent re-setenv.
            stable_cert = norm_cert
            try:
                import shutil

                support = os.path.join(data_dir(), "mitmproxy-ca-cert.pem")
                os.makedirs(os.path.dirname(support), exist_ok=True)
                if os.path.normpath(norm_cert) != os.path.normpath(support):
                    shutil.copy2(norm_cert, support)
                if os.path.isfile(support):
                    stable_cert = os.path.normpath(os.path.abspath(support))
            except Exception as ce:
                print(f"[Gateway Guard WARNING] Could not mirror CA to Application Support: {ce}")
            _bundle = build_desktop_ca_bundle(stable_cert)
            for name in _DESKTOP_CA_ENV_VARS + ("CODEX_CA_CERTIFICATE",):
                val = _ca_value_for(name, stable_cert, _bundle)
                os.environ[name] = val
                subprocess.run(["launchctl", "setenv", name, val], check=False)
            # Proxy env is owned by set_desktop_http_proxy_env (armed only while MitM listens
            # and a Target App is ON) — do not wipe it here on every CA refresh.
            try:
                _persist_mac_ca_env_launchagent(stable_cert, _bundle)
            except Exception as pe:
                print(f"[Gateway Guard WARNING] CA env LaunchAgent persist failed: {pe}")
            print(
                "[Gateway Guard] macOS Desktop AI CA environment configured via launchctl + "
                f"login LaunchAgent (NODE_EXTRA_CA_CERTS -> {stable_cert}). "
                "Fully Quit Claude Code / Claude.app / Cursor / ChatGPT then reopen so Node picks up the CA."
            )
        except Exception as e:
            print(f"[Gateway Guard WARNING] Failed to set macOS Desktop AI environment: {e}")


def _desktop_http_proxy_opt_in() -> bool:
    """Arm system HTTP(S)_PROXY when any Target App (Apps Monitor / App Block) is ON.

    Many desktop AI apps ignore the PAC (ChatGPT's Codex backend, parts of Copilot,
    Cursor) — HTTPS_PROXY is the only way their prompts reach Guard. Non-target hosts
    from non-browser apps are TLS-passthrough in the proxy (no MitM, no cert change).
    GATEWAY_DESKTOP_HTTP_PROXY=0 forces OFF, =1 forces ON; unset = automatic.
    """
    raw = (os.environ.get("GATEWAY_DESKTOP_HTTP_PROXY") or "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    try:
        from agent_extension import apps_monitor_hosts, blocked_app_hosts

        return bool(apps_monitor_hosts() or blocked_app_hosts())
    except Exception:
        return False


_desktop_proxy_armed_state: str | None = None


def _proxy_port_is_listening() -> bool:
    """True only when local MitM accepts TCP — never arm HTTP_PROXY otherwise."""
    try:
        from agent_config import PROXY_ADDR, proxy_listen_port

        p_addr = (PROXY_ADDR or os.environ.get("GATEWAY_PROXY_ADDR") or "").strip()
        host = "127.0.0.1"
        port = int(proxy_listen_port())
        if p_addr and ":" in p_addr:
            host_part, port_part = p_addr.rsplit(":", 1)
            if port_part.isdigit():
                host = host_part.strip() or host
                port = int(port_part)
        import socket

        with socket.create_connection((host, port), timeout=0.4):
            return True
    except Exception:
        return False


def purge_stale_proxy_leftovers() -> None:
    """Boot/uninstall safety: wipe hard ProxyServer + sticky HTTP_PROXY leftovers.

    Older Guard builds left these behind → ECONNREFUSED on every app until cleared.
    Safe to call any time; PAC is re-applied separately when MitM is healthy.
    """
    set_desktop_http_proxy_env(False)
    if not IS_WIN:
        return
    try:
        key = winreg.OpenKey(  # type: ignore
            winreg.HKEY_CURRENT_USER,  # type: ignore
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            0,
            winreg.KEY_SET_VALUE,  # type: ignore
        )
        winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)  # type: ignore
        for dead in ("ProxyServer", "ProxyOverride"):
            try:
                winreg.DeleteValue(key, dead)  # type: ignore
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)  # type: ignore
        try:
            ctypes.windll.Wininet.InternetSetOptionW(0, 39, 0, 0)  # type: ignore
            ctypes.windll.Wininet.InternetSetOptionW(0, 37, 0, 0)  # type: ignore
        except Exception:
            pass
        print("[Gateway Guard] Purged stale ProxyServer / HTTP_PROXY leftovers (fail-open safe).")
    except Exception as e:
        print(f"[Gateway Guard WARNING] purge_stale_proxy_leftovers: {e}")


def set_desktop_http_proxy_env(enable: bool) -> None:
    """Point desktop/IDE HTTP clients at MitM only when explicitly opted in AND listening.

    Node/Electron (Cursor, Antigravity, Copilot) honor HTTP_PROXY with NO PAC
    DIRECT fallback. Default is OFF so sites/apps never die on a dead MitM port.
    """
    global _desktop_proxy_armed_state
    if enable:
        if not _desktop_http_proxy_opt_in():
            # Still wipe any leftover from older builds — never leave a dead pointer.
            enable = False
        elif not _proxy_port_is_listening():
            print("[Gateway Guard] MitM not listening — refuse to arm HTTP_PROXY (fail-open).")
            enable = False

    if enable:
        try:
            from agent_config import PROXY_ADDR
            p_addr = (PROXY_ADDR or os.environ.get("GATEWAY_PROXY_ADDR") or "").strip()
        except Exception:
            p_addr = (os.environ.get("GATEWAY_PROXY_ADDR") or "").strip()
        if not p_addr:
            print("[Gateway Guard WARNING] PROXY_ADDR missing — skip desktop HTTP_PROXY")
            return
        proxy_url = f"http://{p_addr}"
        if _desktop_proxy_armed_state == proxy_url:
            return  # already armed — periodic re-check must not spam setenv
        if IS_WIN:
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_SET_VALUE)
                winreg.SetValueEx(key, "HTTP_PROXY", 0, winreg.REG_SZ, proxy_url)
                winreg.SetValueEx(key, "HTTPS_PROXY", 0, winreg.REG_SZ, proxy_url)
                winreg.SetValueEx(key, "NO_PROXY", 0, winreg.REG_SZ, _DESKTOP_NO_PROXY)
                winreg.CloseKey(key)
                os.environ["HTTP_PROXY"] = proxy_url
                os.environ["HTTPS_PROXY"] = proxy_url
                _broadcast_environment_change()
                _desktop_proxy_armed_state = proxy_url
                print(f"[Gateway Guard] Desktop HTTP(S)_PROXY enabled -> {proxy_url}")
            except Exception as e:
                print(f"[Gateway Guard WARNING] Failed to set desktop HTTP_PROXY: {e}")
        elif IS_MAC:
            try:
                for name, val in (("HTTP_PROXY", proxy_url), ("HTTPS_PROXY", proxy_url),
                                  ("http_proxy", proxy_url), ("https_proxy", proxy_url),
                                  ("NO_PROXY", _DESKTOP_NO_PROXY), ("no_proxy", _DESKTOP_NO_PROXY)):
                    os.environ[name] = val
                    subprocess.run(["launchctl", "setenv", name, val], check=False)
                _desktop_proxy_armed_state = proxy_url
                print(f"[Gateway Guard] macOS Desktop HTTP(S)_PROXY enabled -> {proxy_url} "
                      "(Target Apps ON). Quit & reopen desktop AI apps once.")
            except Exception as e:
                print(f"[Gateway Guard WARNING] Failed to set macOS HTTP_PROXY: {e}")
        return

    # disable / fail-open clear
    for name in _DESKTOP_PROXY_ENV_VARS:
        os.environ.pop(name, None)
    if _desktop_proxy_armed_state == "":
        return  # already cleared
    if IS_WIN:
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_SET_VALUE)
            _desktop_proxy_armed_state = ""
            for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
            winreg.CloseKey(key)
            _broadcast_environment_change()
            print("[Gateway Guard] Desktop HTTP(S)_PROXY cleared (sites/apps go DIRECT).")
        except Exception as e:
            print(f"[Gateway Guard WARNING] Failed to clear desktop HTTP_PROXY: {e}")
    elif IS_MAC:
        try:
            for name in _DESKTOP_PROXY_ENV_VARS + ("NO_PROXY", "no_proxy"):
                subprocess.run(["launchctl", "unsetenv", name], check=False)
            _desktop_proxy_armed_state = ""
            print("[Gateway Guard] macOS Desktop HTTP(S)_PROXY cleared (sites/apps go DIRECT).")
        except Exception as e:
            print(f"[Gateway Guard WARNING] Failed to clear macOS HTTP_PROXY: {e}")


def clean_desktop_ai_environment() -> None:
    """Remove Desktop AI environment variables on agent shutdown or uninstall."""
    env_vars = _DESKTOP_CA_ENV_VARS + ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
    for v in _DESKTOP_PROXY_ENV_VARS:
        os.environ.pop(v, None)
    for v in _DESKTOP_CA_ENV_VARS:
        os.environ.pop(v, None)
    if IS_WIN:
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_SET_VALUE)
            for v in env_vars:
                try:
                    winreg.DeleteValue(key, v)
                except FileNotFoundError:
                    pass
            winreg.CloseKey(key)
            _broadcast_environment_change()
            print("[Gateway Guard] Cleaned Desktop AI environment variables.")
        except Exception:
            pass
    elif IS_MAC:
        try:
            for v in env_vars:
                subprocess.run(["launchctl", "unsetenv", v], check=False)
            _remove_mac_ca_env_launchagent()
        except Exception:
            pass


def _mac_network_services() -> list[str]:
    try:
        completed = subprocess.run(
            ["networksetup", "-listallnetworkservices"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
            check=False,
        )
        services = []
        for line in (completed.stdout or "").splitlines():
            line = line.strip()
            if not line or line.startswith("An asterisk") or line.startswith("*"):
                # "*Ethernet" means disabled — skip disabled
                if line.startswith("*"):
                    continue
                continue
            if line.startswith("*"):
                continue
            services.append(line)
        # Also include lines that don't start with asterisk from first skip logic
        services = []
        for line in (completed.stdout or "").splitlines():
            s = line.strip()
            if not s or "asterisk" in s.lower():
                continue
            if s.startswith("*"):
                continue
            services.append(s)
        return services
    except Exception as e:
        print(f"[Gateway Guard WARNING] list network services: {e}")
        return ["Wi-Fi", "Ethernet"]


def set_system_proxy_pac(enable: bool, pac_url: str, silent: bool = False) -> bool:
    """Enable/disable system PAC (Windows Internet Settings / macOS networksetup)."""
    if IS_WIN:
        return _set_windows_proxy_pac(enable, pac_url, silent)
    if IS_MAC:
        return _set_mac_proxy_pac(enable, pac_url, silent)
    print("[Gateway Guard WARNING] System PAC not implemented for this OS.")
    return False


def _set_windows_proxy_pac(enable: bool, pac_url: str, silent: bool) -> bool:
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE)  # type: ignore
        if enable:
            # PAC-only. Never set ProxyEnable=1 + ProxyServer=127.0.0.1:PORT —
            # that hard pointer has NO DIRECT fallback, so Cursor/Claude/Node
            # die with ECONNREFUSED / proxyconnect whenever MitM is restarting
            # or Guard is killed. PAC returns "PROXY …; DIRECT" and fails open.
            winreg.SetValueEx(key, "AutoConfigURL", 0, winreg.REG_SZ, pac_url)  # type: ignore
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)  # type: ignore
            for dead in ("ProxyServer", "ProxyOverride"):
                try:
                    winreg.DeleteValue(key, dead)  # type: ignore
                except FileNotFoundError:
                    pass
            if not silent:
                print(f"[Gateway Guard] Windows PAC ENABLED (no hard ProxyServer) -> {pac_url}")
        else:
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)  # type: ignore
            for dead in ("ProxyServer", "AutoConfigURL", "ProxyOverride"):
                try:
                    winreg.DeleteValue(key, dead)  # type: ignore
                except FileNotFoundError:
                    pass
            if not silent:
                print("[Gateway Guard] Windows Proxy / PAC DISABLED.")
        winreg.CloseKey(key)  # type: ignore
        if not enable:
            # WinHTTP clients (some Electron/Node paths) also need an explicit reset.
            try:
                subprocess.run(
                    ["netsh", "winhttp", "reset", "proxy"],
                    capture_output=True,
                    timeout=8,
                    check=False,
                )
            except Exception:
                pass
        try:
            ctypes.windll.Wininet.InternetSetOptionW(0, 39, 0, 0)  # type: ignore
            ctypes.windll.Wininet.InternetSetOptionW(0, 37, 0, 0)  # type: ignore
        except Exception as _ie_err:
            # Non-critical: browsers re-read registry on next navigation anyway.
            print(f"[Gateway Guard DEBUG] InternetSetOptionW notify skipped: {_ie_err}")
        return True
    except Exception as e:
        print(f"[Gateway Guard ERROR] Failed to update Windows Proxy settings: {e}")
        return False


def _mac_pac_already_set(service: str, pac_url: str) -> bool:
    """True when this network service already uses exactly this PAC URL."""
    got = subprocess.run(
        ["networksetup", "-getautoproxyurl", service],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=15,
        check=False,
    )
    lines = {ln.strip() for ln in (got.stdout or "").splitlines()}
    return f"URL: {pac_url}" in lines and "Enabled: Yes" in lines


def _set_mac_proxy_pac(enable: bool, pac_url: str, silent: bool) -> bool:
    ok_any = False
    changed = False
    for service in _mac_network_services():
        try:
            # Writing the same value again still makes every browser re-read its proxy.
            if enable and _mac_pac_already_set(service, pac_url):
                ok_any = True
                continue
            changed = True
            if enable:
                set_url = subprocess.run(
                    ["networksetup", "-setautoproxyurl", service, pac_url],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=15,
                    check=False,
                )
                set_state = subprocess.run(
                    ["networksetup", "-setautoproxystate", service, "on"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=15,
                    check=False,
                )
                if set_url.returncode != 0:
                    err = ((set_url.stderr or "") + (set_url.stdout or "")).strip()
                    print(f"[Gateway Guard WARNING] setautoproxyurl '{service}' failed: {err or set_url.returncode}")
                    continue
                if set_state.returncode != 0:
                    err = ((set_state.stderr or "") + (set_state.stdout or "")).strip()
                    print(f"[Gateway Guard WARNING] setautoproxystate '{service}' failed: {err or set_state.returncode}")
                    continue
                # Confirm URL stuck on the interface (false OK previously ignored setautoproxyurl failures).
                got = subprocess.run(
                    ["networksetup", "-getautoproxyurl", service],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=15,
                    check=False,
                )
                got_out = (got.stdout or "").strip()
                if pac_url.split("?")[0] not in got_out.replace("URL:", "").replace(" ", ""):
                    # Soft check — some macOS versions print multi-line; accept if URL substring present.
                    pac_port_str = os.environ.get("PAC_HTTP_PORT") or ""
                    if not str(pac_port_str).isdigit():
                        from agent_config import PAC_HTTP_PORT as _p

                        pac_port_str = str(_p)
                    if pac_url not in got_out and f":{pac_port_str}" not in got_out and pac_port_str not in got_out:
                        print(f"[Gateway Guard WARNING] PAC URL not confirmed on '{service}': {got_out[:200]}")
                        continue
                ok_any = True
            else:
                completed = subprocess.run(
                    ["networksetup", "-setautoproxystate", service, "off"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=15,
                    check=False,
                )
                if completed.returncode == 0:
                    ok_any = True
        except Exception as e:
            print(f"[Gateway Guard WARNING] PAC on '{service}': {e}")
    if enable and not silent and (changed or not ok_any):
        print(f"[Gateway Guard] macOS auto-proxy PAC {'ENABLED' if ok_any else 'FAILED'} -> {pac_url}")
    elif not enable and not silent:
        print("[Gateway Guard] macOS auto-proxy PAC DISABLED.")
    return ok_any


def firefox_profiles_dirs() -> list[str]:
    dirs: list[str] = []
    if IS_WIN:
        roaming = os.environ.get("APPDATA") or ""
        base = os.path.join(roaming, "Mozilla", "Firefox") if roaming else ""
    elif IS_MAC:
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Firefox")
    else:
        base = os.path.join(os.path.expanduser("~"), ".mozilla", "firefox")
    if not base or not os.path.isdir(base):
        return dirs
    ini = os.path.join(base, "profiles.ini")
    if os.path.isfile(ini):
        try:
            with open(ini, "r", encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except Exception:
            lines = []
        current: dict[str, str] = {}

        def flush() -> None:
            path = current.get("Path")
            if not path:
                return
            is_rel = current.get("IsRelative", "1") != "0"
            full = path if not is_rel else os.path.join(base, path.replace("/", os.sep))
            if os.path.isdir(full):
                dirs.append(full)

        for raw in lines:
            line = raw.strip()
            if line.startswith("[") and line.endswith("]"):
                flush()
                current = {}
                continue
            if "=" in line:
                k, v = line.split("=", 1)
                current[k.strip()] = v.strip()
        flush()
    profiles = os.path.join(base, "Profiles")
    if os.path.isdir(profiles):
        for name in os.listdir(profiles):
            p = os.path.join(profiles, name)
            if os.path.isdir(p):
                dirs.append(p)
    out: list[str] = []
    seen: set[str] = set()
    for d in dirs:
        n = os.path.normcase(os.path.abspath(d))
        if n not in seen:
            seen.add(n)
            out.append(d)
    return out


def _register_autostart_task_scheduler(exe_path: str) -> bool:
    """Register EXE via Windows Task Scheduler for instant startup at login (no delay).

    Task Scheduler starts the EXE at the highest possible priority immediately
    after user logon — much faster than the Registry Run key which is throttled
    by Windows startup sequencing.  Returns True on success.
    """
    if not IS_WIN:
        return False
    task_name = "YP_Raksha_Guard"
    try:
        # Delete any old task first so we always register fresh with latest exe_path
        subprocess.run(
            ["schtasks", "/Delete", "/TN", task_name, "/F"],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,  # type: ignore[attr-defined]
        )
        # /SC ONLOGON  — runs at user logon
        # /RL HIGHEST  — highest privilege level (no UAC prompt for non-elevated)
        # /DELAY 0000:00 — zero delay after logon
        # /F           — force overwrite if exists
        result = subprocess.run(
            [
                "schtasks", "/Create",
                "/TN", task_name,
                "/TR", f'"{exe_path}"',
                "/SC", "ONLOGON",
                "/RL", "HIGHEST",
                "/DELAY", "0000:00",
                "/F",
            ],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,  # type: ignore[attr-defined]
        )
        if result.returncode == 0:
            print("[YP Raksha] Autostart registered (Task Scheduler ONLOGON, no delay, HIGHEST priority).")
            return True
        print(f"[YP Raksha WARNING] schtasks failed (rc={result.returncode}): {result.stderr.strip()}")
        return False
    except Exception as e:
        print(f"[YP Raksha WARNING] Task Scheduler register failed: {e}")
        return False


def register_autostart(exe_path: str) -> None:
    """Register Guard to start at user login.

    Strategy (Windows):
      1. Try Windows Task Scheduler (ONLOGON, HIGHEST priority, 0-second delay) —
         fastest possible startup; EXE is ready before the user opens any browser.
      2. Fall back to HKCU Run registry key if schtasks is unavailable.
    """
    if IS_WIN:
        # Primary: Task Scheduler for instant, high-priority autostart
        if _register_autostart_task_scheduler(exe_path):
            # Also set the Run key as a belt-and-suspenders fallback for restricted
            # environments where Task Scheduler service may be disabled.
            try:
                key = winreg.OpenKey(  # type: ignore
                    winreg.HKEY_CURRENT_USER,  # type: ignore
                    r"Software\Microsoft\Windows\CurrentVersion\Run",
                    0,
                    winreg.KEY_SET_VALUE,  # type: ignore
                )
                winreg.SetValueEx(key, "YP_Raksha", 0, winreg.REG_SZ, f'"{exe_path}"')  # type: ignore
                try:
                    winreg.DeleteValue(key, "Gateway_Guard")  # type: ignore
                except Exception:
                    pass
                winreg.CloseKey(key)  # type: ignore
            except Exception:
                pass  # Run key is just a fallback; Task Scheduler already registered
            return

        # Fallback: Registry Run key
        try:
            key = winreg.OpenKey(  # type: ignore
                winreg.HKEY_CURRENT_USER,  # type: ignore
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,  # type: ignore
            )
            winreg.SetValueEx(key, "YP_Raksha", 0, winreg.REG_SZ, f'"{exe_path}"')  # type: ignore
            try:
                winreg.DeleteValue(key, "Gateway_Guard")  # type: ignore
            except Exception:
                pass
            winreg.CloseKey(key)  # type: ignore
            print("[YP Raksha] Autostart registered (Windows Run key fallback).")
        except Exception as e:
            print(f"[YP Raksha WARNING] Autostart register failed: {e}")
        return
    if IS_MAC:
        agents = os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents")
        os.makedirs(agents, exist_ok=True)
        plist_path = os.path.join(agents, "com.yespanchi.raksha.plist")
        # Prefer .app Contents/MacOS binary when frozen as app bundle
        program = exe_path

        plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.yespanchi.raksha</string>
  <key>ProgramArguments</key>
  <array>
    <string>{program}</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <!-- Always restart (EXE Task Scheduler parity). Turn_Off/Uninstall remove this plist. -->
  <key>KeepAlive</key>
  <true/>
  <!-- 1s relaunch after crash/kill (was 5s — Admin UI looked Offline after restart). -->
  <key>ThrottleInterval</key>
  <integer>1</integer>
  <key>StandardOutPath</key>
  <string>{os.path.join(data_dir(), "launchd.out.log")}</string>
  <key>StandardErrorPath</key>
  <string>{os.path.join(data_dir(), "launchd.err.log")}</string>
</dict>
</plist>
"""
        try:
            with open(plist_path, "w", encoding="utf-8") as f:
                f.write(plist)
            # Remove legacy LaunchAgent if present
            old_plist = os.path.join(agents, "com.gateway.guard.plist")
            if os.path.isfile(old_plist):
                subprocess.run(["launchctl", "unload", old_plist], check=False, capture_output=True)
                os.remove(old_plist)
            # Activate now (Windows registers + enables Task Scheduler immediately).
            # CRITICAL: never bootout/unload our own label while we are that job —
            # bootout kills this process and left Mac Guard flapping (EXE stays up).
            try:
                uid = os.getuid()
                domain = f"gui/{uid}"
                label = "com.yespanchi.raksha"
                job = f"{domain}/{label}"
                already = subprocess.run(
                    ["launchctl", "print", job],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if already.returncode == 0 and "state = running" in (already.stdout or ""):
                    print(f"[YP Raksha] Autostart plist updated (LaunchAgent already running): {plist_path}")
                else:
                    boot = subprocess.run(
                        ["launchctl", "bootstrap", domain, plist_path],
                        check=False,
                        capture_output=True,
                    )
                    if boot.returncode != 0:
                        subprocess.run(
                            ["launchctl", "load", "-w", plist_path],
                            check=False,
                            capture_output=True,
                        )
                    subprocess.run(
                        ["launchctl", "enable", job],
                        check=False,
                        capture_output=True,
                    )
                    print(f"[YP Raksha] Autostart registered + loaded (LaunchAgent KeepAlive): {plist_path}")
            except Exception as load_err:
                print(
                    f"[YP Raksha] Autostart plist written (load deferred): {plist_path} ({load_err})"
                )
        except Exception as e:
            print(f"[YP Raksha WARNING] LaunchAgent register failed: {e}")


def clear_autostart() -> None:
    if IS_WIN:
        # Remove Task Scheduler task (primary autostart method)
        for task_name in ("YP_Raksha_Guard", "Gateway_Guard"):
            try:
                subprocess.run(
                    ["schtasks", "/Delete", "/TN", task_name, "/F"],
                    capture_output=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,  # type: ignore[attr-defined]
                )
                print(f"[YP Raksha] Task Scheduler task removed: {task_name}")
            except Exception as e:
                print(f"[YP Raksha WARNING] Could not remove Task Scheduler task {task_name}: {e}")
        # Remove Registry Run key (fallback autostart method)
        try:
            key = winreg.OpenKey(  # type: ignore
                winreg.HKEY_CURRENT_USER,  # type: ignore
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,  # type: ignore
            )
            for val in ("YP_Raksha", "Gateway_Guard"):
                try:
                    winreg.DeleteValue(key, val)  # type: ignore
                except FileNotFoundError:
                    pass
            winreg.CloseKey(key)  # type: ignore
        except Exception as e:
            print(f"[YP Raksha WARNING] Could not clear autostart Run key: {e}")
        return
    if IS_MAC:
        try:
            uid = os.getuid()
            for label in ("com.yespanchi.raksha", "com.gateway.guard"):
                subprocess.run(
                    ["launchctl", "bootout", f"gui/{uid}/{label}"],
                    check=False,
                    capture_output=True,
                )
        except Exception:
            pass
        for p_name in ("com.yespanchi.raksha.plist", "com.gateway.guard.plist"):
            plist_path = os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents", p_name)
            try:
                subprocess.run(["launchctl", "unload", plist_path], check=False, capture_output=True)
                if os.path.isfile(plist_path):
                    os.remove(plist_path)
                print(f"[YP Raksha] LaunchAgent removed: {p_name}")
            except Exception as e:
                print(f"[YP Raksha WARNING] Could not clear LaunchAgent: {e}")


def register_windows_uninstall_entry(exe_path: str) -> None:
    """Ensure YP Raksha is registered in Windows Control Panel & Settings (Installed Apps)."""
    if not IS_WIN or not exe_path:
        return
    try:
        from agent_config import AGENT_VERSION, GATEWAY_BACKEND_URL
        sub_key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{8F3C2A91-6B4E-4D2F-9A71-A1B2C3D4E5F6}"
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, sub_key)  # type: ignore
        install_dir = os.path.dirname(os.path.abspath(exe_path))
        # Prefer hidden bat via wscript — Apps & Features must never open a black terminal.
        bat = os.path.join(install_dir, "Uninstall_YP_Raksha.bat")
        vbs = os.path.join(install_dir, "run_hidden.vbs")
        if os.path.isfile(bat) and os.path.isfile(vbs):
            uninstall_cmd = f'wscript.exe //B //Nologo "{vbs}" "{bat}"'
            quiet_cmd = uninstall_cmd
        else:
            uninstall_cmd = f'"{exe_path}" --uninstall-prompt'
            quiet_cmd = f'"{exe_path}" --uninstall'
        publisher = (
            os.environ.get("GATEWAY_COMPANY_SHORT_NAME")
            or os.environ.get("GATEWAY_COMPANY_NAME")
            or ""
        ).strip() or "Company"
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "YP Raksha")  # type: ignore
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, AGENT_VERSION)  # type: ignore
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, publisher)  # type: ignore
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, exe_path)  # type: ignore
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, install_dir)  # type: ignore
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, uninstall_cmd)  # type: ignore
        winreg.SetValueEx(key, "QuietUninstallString", 0, winreg.REG_SZ, quiet_cmd)  # type: ignore
        winreg.SetValueEx(key, "HelpLink", 0, winreg.REG_SZ, GATEWAY_BACKEND_URL)  # type: ignore
        winreg.SetValueEx(key, "URLInfoAbout", 0, winreg.REG_SZ, GATEWAY_BACKEND_URL)  # type: ignore
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)  # type: ignore
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)  # type: ignore
        winreg.CloseKey(key)  # type: ignore
        print("[Gateway Guard] Windows Control Panel / Installed Apps uninstall entry registered.")
    except Exception as e:
        print(f"[Gateway Guard WARNING] Could not register uninstall entry: {e}")


def os_label() -> str:
    return platform.platform()


_mac_policy_denied_roots: set[str] = set()
_mac_profile_install_logged = False

# Chromium preference domains that honor QuicAllowed / ProxyPacUrl / DnsOverHttpsMode.
_MAC_CHROMIUM_POLICY_DOMAINS = (
    "com.google.Chrome",
    "com.google.Chrome.beta",
    "com.google.Chrome.canary",
    "com.microsoft.Edge",
    "com.microsoft.Edge.Beta",
    "com.brave.Browser",
    "com.brave.Browser.beta",
    "com.operasoftware.Opera",
    "com.operasoftware.OperaGX",
    "com.vivaldi.Vivaldi",
    "company.thebrowser.Browser",  # Arc
    "org.chromium.Chromium",
)


def _mac_chromium_policy_dict(pac_url: str) -> dict:
    return {
        "ProxyMode": "pac_script",
        "ProxyPacUrl": pac_url,
        "QuicAllowed": False,
        "DnsOverHttpsMode": "off",
    }


def _write_mac_managed_preference_plists(enable: bool, pac_url: str) -> int:
    """Best-effort write of Managed Preferences plists Chrome actually reads.

    Prefers /Library/Managed Preferences (needs admin). Falls back to the user's
    Library/Managed Preferences. Returns how many domains were written.
    """
    if not IS_MAC:
        return 0
    import plistlib
    import uuid as _uuid

    # User prefs first (always writable). System path only when running as admin —
    # otherwise PermissionError / race noise filled the Guard log.
    roots = [
        os.path.join(os.path.expanduser("~"), "Library", "Managed Preferences"),
        "/Library/Managed Preferences",
    ]
    policy = _mac_chromium_policy_dict(pac_url)
    written = 0
    for root in roots:
        if root.startswith("/Library") and not os.access(root, os.W_OK):
            continue
        if not os.path.isdir(root) and root.startswith("/Library"):
            # Cannot create system Managed Preferences without admin.
            continue
        for domain in _MAC_CHROMIUM_POLICY_DOMAINS:
            path = os.path.join(root, f"{domain}.plist")
            try:
                if not enable:
                    if os.path.isfile(path):
                        # Only remove Guard-owned keys — leave other MDM keys alone.
                        try:
                            with open(path, "rb") as f:
                                existing = plistlib.load(f)
                            if isinstance(existing, dict):
                                changed = False
                                for k in ("ProxyMode", "ProxyPacUrl", "QuicAllowed", "DnsOverHttpsMode"):
                                    if k in existing:
                                        del existing[k]
                                        changed = True
                                if changed:
                                    if existing:
                                        with open(path, "wb") as f:
                                            plistlib.dump(existing, f)
                                    else:
                                        os.remove(path)
                        except Exception:
                            pass
                    continue
                os.makedirs(root, exist_ok=True)
                existing: dict = {}
                if os.path.isfile(path):
                    try:
                        with open(path, "rb") as f:
                            loaded = plistlib.load(f)
                        if isinstance(loaded, dict):
                            existing = loaded
                    except Exception:
                        existing = {}
                existing.update(policy)
                # PayloadUUID helps some profile tooling; harmless in a prefs plist.
                existing.setdefault("PayloadUUID", str(_uuid.uuid4()).upper())
                # Unique tmp avoids multi-process replace races (Errno 2 WARNING spam).
                tmp = f"{path}.{os.getpid()}.{_uuid.uuid4().hex[:8]}.tmp"
                with open(tmp, "wb") as f:
                    plistlib.dump(existing, f)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except Exception:
                        pass
                os.replace(tmp, path)
                written += 1
            except PermissionError:
                continue
            except Exception:
                # Best-effort policy write — never spam Guard log (user: no errors).
                continue
        if written:
            break
    return written


def _install_mac_chromium_config_profile(enable: bool, pac_url: str) -> bool:
    """Install a user configuration profile that sticks QuicAllowed/DoH/PAC for Chromium.

    ``profiles install`` is the supported path (App Support JSON is ignored by Chrome).
    """
    global _mac_profile_install_logged
    if not IS_MAC:
        return False
    import uuid as _uuid

    profile_path = os.path.join(data_dir(), "yp_raksha_chromium_proxy.mobileconfig")
    if not enable:
        try:
            # Best-effort remove; ignore failure when profile was never installed.
            subprocess.run(
                ["profiles", "remove", "-identifier", "com.yespanchi.raksha.chromium.proxy"],
                capture_output=True,
                timeout=15,
                check=False,
            )
        except Exception:
            pass
        try:
            if os.path.isfile(profile_path):
                os.remove(profile_path)
        except Exception:
            pass
        return True

    # Build a multi-payload mobileconfig for Chrome / Edge / Brave / Opera / Vivaldi / Arc.
    payloads = []
    for domain in (
        "com.google.Chrome",
        "com.microsoft.Edge",
        "com.brave.Browser",
        "com.operasoftware.Opera",
        "com.vivaldi.Vivaldi",
        "company.thebrowser.Browser",
    ):
        payloads.append(
            f"""    <dict>
      <key>PayloadType</key>
      <string>{domain}</string>
      <key>PayloadIdentifier</key>
      <string>com.yespanchi.raksha.chromium.{domain}</string>
      <key>PayloadUUID</key>
      <string>{str(_uuid.uuid4()).upper()}</string>
      <key>PayloadVersion</key>
      <integer>1</integer>
      <key>PayloadEnabled</key>
      <true/>
      <key>PayloadDisplayName</key>
      <string>YP Raksha {domain}</string>
      <key>ProxyMode</key>
      <string>pac_script</string>
      <key>ProxyPacUrl</key>
      <string>{pac_url}</string>
      <key>QuicAllowed</key>
      <false/>
      <key>DnsOverHttpsMode</key>
      <string>off</string>
    </dict>"""
        )
    relay_payload = f"""    <dict>
      <key>PayloadType</key>
      <string>com.apple.applicationaccess</string>
      <key>PayloadIdentifier</key>
      <string>com.yespanchi.raksha.restrictions.privaterelay</string>
      <key>PayloadUUID</key>
      <string>{str(_uuid.uuid4()).upper()}</string>
      <key>PayloadVersion</key>
      <integer>1</integer>
      <key>PayloadDisplayName</key>
      <string>YP Raksha Private Relay Off</string>
      <key>allowCloudPrivateRelay</key>
      <false/>
    </dict>"""
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>PayloadContent</key>
  <array>
{chr(10).join(payloads)}
{relay_payload}
  </array>
  <key>PayloadDisplayName</key>
  <string>YP Raksha — Browser Proxy + QUIC Off</string>
  <key>PayloadIdentifier</key>
  <string>com.yespanchi.raksha.chromium.proxy</string>
  <key>PayloadRemovalDisallowed</key>
  <false/>
  <key>PayloadType</key>
  <string>Configuration</string>
  <key>PayloadUUID</key>
  <string>{str(_uuid.uuid4()).upper()}</string>
  <key>PayloadVersion</key>
  <integer>1</integer>
</dict>
</plist>
"""
    try:
        os.makedirs(data_dir(), exist_ok=True)
        with open(profile_path, "w", encoding="utf-8") as f:
            f.write(xml)
    except Exception as e:
        print(f"[Gateway Guard WARNING] Could not write Mac Chromium profile: {e}")
        return False

    # User-scoped install (no admin UI in some macOS versions; may still prompt once).
    try:
        r = subprocess.run(
            ["profiles", "install", f"-path={profile_path}", "-type=configuration"],
            capture_output=True,
            timeout=30,
            check=False,
            text=True,
        )
        if r.returncode == 0:
            if not _mac_profile_install_logged:
                _mac_profile_install_logged = True
                print("[Gateway Guard] Mac Chromium config profile installed (QUIC/DoH off + PAC).")
            return True
        # Older macOS / permission: keep the .mobileconfig for the installer / IT.
        if not _mac_profile_install_logged:
            _mac_profile_install_logged = True
            err = ((r.stderr or r.stdout or "")[:180]).strip()
            print(
                "[Gateway Guard] Mac Chromium profile not auto-installed"
                + (f" ({err})" if err else "")
                + f" — double-click {profile_path} once, or deploy via MDM."
            )
    except Exception as e:
        if not _mac_profile_install_logged:
            _mac_profile_install_logged = True
            print(f"[Gateway Guard] Mac profiles install unavailable ({e}) — use {profile_path}")
    return False


_mac_proxy_policy_logged = False


def write_chrome_mac_proxy_policy(enable: bool, pac_url: str, silent: bool = False) -> None:
    """macOS Chromium: Managed Preferences + config profile (PAC + QUIC/DoH off).

    App Support JSON folders are ignored by Chrome — kept as a harmless best-effort
    fallback only. Safari follows system PAC; Private Relay must stay off.
    """
    if not IS_MAC:
        return
    global _mac_proxy_policy_logged
    import json

    note = os.path.join(data_dir(), "mac_browser_note.txt")
    try:
        with open(note, "w", encoding="utf-8") as f:
            f.write(
                "Gateway Guard on macOS uses system Auto Proxy URL (networksetup).\n"
                "Chrome / Edge / Brave / Opera / Firefox: QuicAllowed=false + DoH off via\n"
                "Managed Preferences / configuration profile so Search Logs never skip MitM.\n"
                "Fully quit & reopen browsers after install.\n"
                "Safari: disable iCloud Private Relay for reliable intercept.\n"
                f"PAC: {pac_url if enable else '(cleared)'}\n"
            )
    except Exception:
        pass

    # 1) Real policy path — Managed Preferences plists + configuration profile.
    try:
        n = _write_mac_managed_preference_plists(enable=enable, pac_url=pac_url)
        # Heartbeat re-applies policies often — log once per process, never as WARNING spam.
        if enable and n and not silent and not _mac_proxy_policy_logged:
            _mac_proxy_policy_logged = True
            print(f"[Gateway Guard] Mac Managed Preferences written for {n} Chromium domain(s).")
    except Exception as e:
        if not silent:
            print(f"[Gateway Guard WARNING] Mac Managed Preferences failed: {e}")
    try:
        _install_mac_chromium_config_profile(enable=enable, pac_url=pac_url)
    except Exception as e:
        if not silent:
            print(f"[Gateway Guard WARNING] Mac Chromium profile install failed: {e}")

    # 2) Legacy JSON folders (usually ignored / EPERM) — try once per root.
    policy = _mac_chromium_policy_dict(pac_url)
    app_support = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    managed_roots = [
        os.path.join(app_support, "Google", "Chrome", "policies", "managed"),
        os.path.join(app_support, "Google", "Chrome Canary", "policies", "managed"),
        os.path.join(app_support, "Microsoft Edge", "policies", "managed"),
        os.path.join(app_support, "BraveSoftware", "Brave-Browser", "policies", "managed"),
        os.path.join(app_support, "com.operasoftware.Opera", "policies", "managed"),
        os.path.join(app_support, "Opera Software", "Opera", "policies", "managed"),
        os.path.join(app_support, "Chromium", "policies", "managed"),
    ]
    for root in managed_roots:
        if root in _mac_policy_denied_roots:
            continue
        path = os.path.join(root, "gateway_guard.json")
        try:
            if enable:
                os.makedirs(root, exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(policy, f, indent=2)
            elif os.path.isfile(path):
                os.remove(path)
        except PermissionError:
            _mac_policy_denied_roots.add(root)
        except Exception as e:
            print(f"[Gateway Guard WARNING] Mac Chromium JSON policy write failed ({root}): {e}")

# ── Monitor column: Browser (extension) vs App (desktop EXE) ─────────────────
_DESKTOP_MONITOR_TTL_SEC = 600.0
_desktop_monitor_mem: dict = {}


def mark_desktop_monitor_active(domain: str = "", ttl_sec: float = _DESKTOP_MONITOR_TTL_SEC) -> None:
    """Call when ChatGPT/Claude/etc desktop app is guarded — proxy then tags Monitor=App.

    Domain-scoped only (no global "*") so a prior desktop session cannot mistag
    Chrome/Edge traffic as App for unrelated hosts.
    """
    import time as _time

    now = _time.time()
    exp = now + max(30.0, float(ttl_sec or _DESKTOP_MONITOR_TTL_SEC))
    dom = (domain or "").strip().lower()
    if dom.startswith("www."):
        dom = dom[4:]
    if not dom:
        return
    _desktop_monitor_mem[dom] = exp
    # Drop stale wildcard leftovers from older builds.
    _desktop_monitor_mem.pop("*", None)
    # Persist so mitmworker / agent threads in same EXE stay aligned after reloads.
    path = os.path.join(data_dir(), "desktop_monitor_active.json")
    try:
        payload = {"expires_at": exp, "domains": {}}
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    old = json.load(f)
                if isinstance(old, dict):
                    payload["domains"] = dict(old.get("domains") or {})
            except Exception:
                pass
        payload["expires_at"] = max(float(payload.get("expires_at") or 0), exp)
        payload["domains"][dom] = exp
        payload["domains"].pop("*", None)
        # Drop expired
        payload["domains"] = {
            d: float(t)
            for d, t in payload["domains"].items()
            if str(d) != "*" and float(t or 0) >= now
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f)
    except Exception:
        pass


def clear_desktop_monitor_active(domain: str = "") -> None:
    """Drop sticky Monitor=App for a domain (and family aliases).

    Call when a real browser is frontmost on that Target site so website chats
    stay Monitor=Browser and are not poisoned by an earlier desktop session.
    """
    import time as _time

    dom = (domain or "").strip().lower()
    if dom.startswith("www."):
        dom = dom[4:]
    if not dom:
        return
    aliases = set(_desktop_sticky_aliases(dom) or {dom})
    aliases.add(dom)
    for key in list(_desktop_monitor_mem.keys()):
        k = str(key or "").strip().lower()
        if k in aliases or k == "*":
            _desktop_monitor_mem.pop(key, None)
    path = os.path.join(data_dir(), "desktop_monitor_active.json")
    try:
        if not os.path.isfile(path):
            return
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return
        domains = dict(data.get("domains") or {})
        now = _time.time()
        kept = {}
        for d, t in domains.items():
            dk = str(d or "").strip().lower()
            if dk == "*" or dk in aliases:
                continue
            if float(t or 0) < now:
                continue
            kept[dk] = float(t)
        data["domains"] = kept
        data["expires_at"] = max([0.0] + [float(v) for v in kept.values()]) if kept else 0.0
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass


# Desktop app sticky covers product API siblings (Gemini Ask → googleapis, Copilot → Midgard).
# Without this, Mac ChatGPT/Claude/Gemini traffic to companions is mistagged Monitor=Browser.
_DESKTOP_STICKY_FAMILIES: tuple[frozenset[str], ...] = (
    frozenset(
        {
            "chatgpt.com",
            "chat.openai.com",
            "openai.com",
            "api.openai.com",
            "oaiusercontent.com",
        }
    ),
    frozenset(
        {
            "claude.ai",
            "anthropic.com",
            "api.anthropic.com",
        }
    ),
    frozenset(
        {
            "gemini.google.com",
            "bard.google.com",
            "generativelanguage.googleapis.com",
            "alkalimakersuite-pa.clients6.google.com",
            "content-alkalicore-pa.googleapis.com",
            "aitk.googleapis.com",
            "www.googleapis.com",
            "googleapis.com",
            "clients6.google.com",
            "ogads-pa.clients6.google.com",
        }
    ),
    frozenset(
        {
            "copilot.microsoft.com",
            "copilot.cloud.microsoft",
            "copilot.com",
            "bing.com",
            "www.bing.com",
            "sydney.bing.com",
            "edgeservices.bing.com",
            "substrate.office.com",
            "cr.m365copilotapp.svc.cloud.microsoft",
            "m365copilotapp.svc.cloud.microsoft",
            "svc.cloud.microsoft",
            "cloud.microsoft",
            "res.public.onecdn.static.microsoft",
            "onecdn.static.microsoft",
            "graph.microsoft.com",
            "my.microsoftpersonalcontent.com",
            "microsoftpersonalcontent.com",
            "sharepoint.com",
        }
    ),
)


def _desktop_sticky_aliases(domain: str) -> set[str]:
    """Domains that should share sticky App tag with this host (exact + family)."""
    dom = (domain or "").strip().lower()
    if dom.startswith("www."):
        dom = dom[4:]
    out: set[str] = set()
    if not dom:
        return out
    out.add(dom)
    for fam in _DESKTOP_STICKY_FAMILIES:
        if any(dom == h or dom.endswith("." + h) or h.endswith("." + dom) for h in fam):
            out |= set(fam)
            break
    return out


def is_desktop_monitor_active(domain: str = "") -> bool:
    """True when a desktop AI app was recently active for this Target domain.

    Also true for API siblings (e.g. gemini.google.com sticky → googleapis companion).
    Never uses a global "*" wildcard (that mistagged real browsers as App).
    """
    import time as _time

    now = _time.time()
    dom = (domain or "").strip().lower()
    if dom.startswith("www."):
        dom = dom[4:]
    if not dom:
        return False
    aliases = _desktop_sticky_aliases(dom)

    def _hit(active_key: str) -> bool:
        ak = (active_key or "").strip().lower()
        if not ak or ak == "*":
            return False
        if ak in aliases or dom == ak or dom.endswith("." + ak) or ak.endswith("." + dom):
            return True
        # Family ↔ family (sticky gemini covers request googleapis)
        sticky_aliases = _desktop_sticky_aliases(ak)
        return bool(aliases & sticky_aliases)

    # Memory first
    for mk, mex in list(_desktop_monitor_mem.items()):
        if mk == "*" or float(mex or 0) < now:
            continue
        if _hit(str(mk)):
            return True
    # Disk fallback
    path = os.path.join(data_dir(), "desktop_monitor_active.json")
    try:
        if not os.path.isfile(path):
            return False
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return False
        domains = data.get("domains") or {}
        if not isinstance(domains, dict):
            return False
        for d, t in domains.items():
            if float(t or 0) < now:
                continue
            if _hit(str(d or "")):
                return True
    except Exception:
        pass
    return False


def detect_desktop_app_user_agent(ua: str) -> bool:
    """Heuristic: official AI desktop apps (Electron) vs normal browsers."""
    u = (ua or "").lower()
    if not u:
        return False
    if any(
        tok in u
        for tok in (
            "electron/",
            " electron",
            "chatgpt/",
            "codex/",
            "claude/",
            "anthropic/",
            "gemini/",
            "googlegemini/",
            "google gemini",
            "googleask",
            "google ask",
            "copilot/",
            "microsoft copilot",
            "yp-raksha",
        )
    ):
        return True
    # Electron Chromium often includes "Electron/" ; some builds only drop Edg/Firefox markers
    # and keep Chrome — require Electron token above. Also match app-named Chrome shells:
    brand_tokens = (
        "chatgpt",
        "claude",
        "gemini",
        "copilot",
        "codex",
        "google ask",
    )
    if any(b in u for b in brand_tokens) and "mozilla" in u and "edg/" not in u and "firefox/" not in u:
        if "chrome/" in u:
            return True
    return False
