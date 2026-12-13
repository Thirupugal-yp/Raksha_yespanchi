/* YP-Raksha Extension Content Script (Isolated World)
 * Manages communication between page hook, local agent (PAC_HTTP_PORT from .env / endpoint.js), and local storage cache.
 * Implements anti-tamper nonces and offline rule persistence.
 */
(function () {
  var base = (typeof GATEWAY_GUARD_BASE === "string" && GATEWAY_GUARD_BASE.trim())
    ? GATEWAY_GUARD_BASE.trim().replace(/\/+$/, "")
    : "";
  if (!base) {
    console.error("[YP-Raksha] GATEWAY_GUARD_BASE missing — run configure_env.py");
  }

  var nonceBytes = new Uint8Array(24);
  crypto.getRandomValues(nonceBytes);
  var guardNonce = "yp_" + Array.prototype.map.call(nonceBytes, function (b) { return b.toString(16).padStart(2, "0"); }).join("");

  function normalizeDomainHost(value) {
    var host = String(value || "").toLowerCase().trim();
    if (!host) return "";
    if (host.indexOf("://") >= 0) {
      try {
        host = new URL(host).hostname;
      } catch (_) {
        host = host.split("://", 2)[1] || host;
      }
    }
    host = host.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0];
    if ((host.match(/:/g) || []).length === 1 && /:\d+$/.test(host)) {
      host = host.replace(/:\d+$/, "");
    }
    if (host.charAt(0) === "[" && host.indexOf("]") >= 0) {
      host = host.slice(1, host.indexOf("]"));
    }
    return host.replace(/^[*@.]+/g, "").replace(/^www\./, "").replace(/^[*@.]+/g, "").replace(/\.+$/, "");
  }

  function isLoopbackHost(host) {
    return host === "localhost" || host === "127.0.0.1" || host === "0.0.0.0" || host === "::1" ||
      host.startsWith("127.") || host.endsWith(".localhost");
  }

  var serverHost = (typeof GATEWAY_SERVER_HOST === "string" && GATEWAY_SERVER_HOST.trim()) ? normalizeDomainHost(GATEWAY_SERVER_HOST) : "";
  function isServerHost(host) {
    if (!host) return false;
    host = normalizeDomainHost(host);
    if (host === "localhost" || host === "127.0.0.1" || host === "0.0.0.0" || host === "::1") return true;
    if (serverHost && (host === serverHost || host.endsWith("." + serverHost))) return true;
    return false;
  }

  // EARLY RETURN: Never run or hook inside our product dashboard, local UI, or gateway portal!
  if (isServerHost(location.hostname)) {
    return;
  }

  function isExtensionValid() {
    try {
      if (typeof chrome === "undefined" || !chrome.runtime || !chrome.runtime.id) {
        return false;
      }
      return true;
    } catch (_) {
      return false;
    }
  }

  // Every call to the local Guard EXE goes through the background worker. A content script
  // runs with the PAGE origin, and Chrome (Local Network Access) / Brave (Shields) refuse
  // page-origin requests to 127.0.0.1 — printing a console error on every Target website.
  // Resolves like fetch(): { ok, status, json(), text() }. Rejects with name "AbortError" on
  // timeout, or a plain Error when the EXE is unreachable (callers already handle both).
  function guardFetch(path, init) {
    init = init || {};
    return new Promise(function (resolve, reject) {
      function direct() {
        // Degraded path only (messaging unavailable): the old page-origin request.
        if (!base) {
          reject(new Error("guard_unreachable"));
          return;
        }
        var opts = { method: init.method || "GET", headers: init.headers || {}, cache: "no-store" };
        if (init.body !== undefined) opts.body = init.body;
        if (init.keepalive) opts.keepalive = true;
        fetch(base + path, opts).then(resolve, reject);
      }
      var canRelay = false;
      try {
        canRelay = Boolean(chrome && chrome.runtime && chrome.runtime.id && chrome.runtime.sendMessage);
      } catch (_) {
        canRelay = false;
      }
      if (!canRelay) {
        direct();
        return;
      }
      try {
        chrome.runtime.sendMessage({
          type: "guard_fetch",
          path: path,
          method: init.method || "GET",
          body: typeof init.body === "string" ? init.body : undefined,
          timeout_ms: init.timeoutMs || 0
        }, function (resp) {
          var lastErr = null;
          try { lastErr = chrome.runtime.lastError; } catch (_) { lastErr = { message: "context invalidated" }; }
          if (lastErr || !resp) {
            direct();
            return;
          }
          if (resp.error) {
            var e = new Error(resp.error);
            if (resp.error === "timeout") e.name = "AbortError";
            reject(e);
            return;
          }
          var text = typeof resp.text === "string" ? resp.text : "";
          resolve({
            ok: Boolean(resp.ok),
            status: resp.status || 0,
            text: function () { return Promise.resolve(text); },
            json: function () {
              try { return Promise.resolve(JSON.parse(text)); } catch (parseErr) { return Promise.reject(parseErr); }
            }
          });
        });
      } catch (_) {
        direct();
      }
    });
  }

  // Intercept and cleanly suppress harmless orphan context errors when extension is updated/reloaded
  if (typeof window !== "undefined") {
    window.addEventListener("error", function (e) {
      var msg = (e && (e.message || (e.error && e.error.message))) || "";
      if (typeof msg === "string" && msg.indexOf("Extension context invalidated") !== -1) {
        try {
          if (e.preventDefault) e.preventDefault();
          if (e.stopPropagation) e.stopPropagation();
          if (e.stopImmediatePropagation) e.stopImmediatePropagation();
        } catch (_) {}
        return true;
      }
    }, true);
    window.addEventListener("unhandledrejection", function (e) {
      var reason = (e && (e.reason && (e.reason.message || e.reason))) || "";
      if (typeof reason === "string" && reason.indexOf("Extension context invalidated") !== -1) {
        try {
          if (e.preventDefault) e.preventDefault();
        } catch (_) {}
      }
    }, true);
  }

  var monitoredSitesForPolicy = [];
  var clipboardPolicy = { enabled: false, targetSites: "", message: "", monitoredSites: [] };

  // Wipe AI-site unsent composer drafts only (never auth/session keys).
  // Prevents ChatGPT/Claude/Gemini from restoring old typed text after block → unblock reload.
  function purgeAiComposerDrafts() {
    try {
      var KEEP = /auth|token|session|cookie|login|user|account|csrf|device|consent|theme|locale|i18n|sidebar|settings|oauth|refresh|access|id_token|openid/i;
      var DRAFT = /draft|composer|unsent|prompt.?text|chat.?input|message.?draft|composerDraft|lightweight-web\/composer|pending.?prompt|input.?cache/i;
      function scrub(store) {
        if (!store || !store.length) return;
        var keys = [];
        for (var i = 0; i < store.length; i++) {
          try { keys.push(store.key(i)); } catch (_) {}
        }
        for (var j = 0; j < keys.length; j++) {
          var k = keys[j];
          if (!k) continue;
          var isDraft = DRAFT.test(k);
          if (!isDraft) continue;
          if (KEEP.test(k) && !/composerDraft|unsent|draft/i.test(k)) continue;
          try { store.removeItem(k); } catch (_) {}
        }
      }
      scrub(window.localStorage);
      scrub(window.sessionStorage);
    } catch (_) {}
    try { sessionStorage.setItem("gateway_guard_purge_composer", "1"); } catch (_) {}
  }

  function renderBlockedPage(hostname) {
    try {
      window.stop();
    } catch (e) { }
    try { purgeAiComposerDrafts(); } catch (_) {}
    window.postMessage({ source: "gateway-guard", nonce: guardNonce, type: "disarm" }, "*");
    var displayHost = (hostname || location.hostname || "").toLowerCase().replace(/^www\./, "");
    // Always record Site Block in Prompt Logs when the block screen is shown.
    try {
      recordIsolatedGovernanceLog(
        "[SITE BLOCKED] Access denied to " + displayHost,
        "Site Blocked"
      );
    } catch (_) {}
    var blockHtml = '<!DOCTYPE html>' +
      '<html lang="en">' +
      '<head>' +
      '  <meta charset="utf-8"/>' +
      '  <meta name="viewport" content="width=device-width, initial-scale=1"/>' +
      '  <title>Blocked by YP-Raksha</title>' +
      '  <style>' +
      '    * { box-sizing: border-box; margin: 0; padding: 0; }' +
      '    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0b1220; color: #e2e8f0; display: flex; align-items: center; justify-content: center; min-height: 100vh; padding: 20px; }' +
      '    .card { max-width: 540px; width: 100%; padding: 36px 32px; border: 1px solid #334155; border-radius: 14px; background: #111827; text-align: center; box-shadow: 0 20px 40px rgba(0,0,0,0.6); }' +
      '    .icon { width: 56px; height: 56px; margin: 0 auto 16px; background: rgba(239, 68, 68, 0.15); border: 2px solid #ef4444; border-radius: 50%; display: flex; align-items: center; justify-content: center; color: #ef4444; font-size: 26px; font-weight: bold; }' +
      '    h1 { margin: 0 0 12px; font-size: 22px; color: #f87171; font-weight: 700; }' +
      '    p { margin: 0 0 10px; line-height: 1.6; color: #cbd5e1; font-size: 14px; }' +
      '    code { background: #1e293b; color: #93c5fd; padding: 3px 8px; border-radius: 5px; font-size: 13px; font-weight: 600; word-break: break-all; }' +
      '    .footer { margin-top: 24px; padding-top: 16px; border-top: 1px solid #1e293b; font-size: 12px; color: #64748b; }' +
      '  </style>' +
      '</head>' +
      '<body>' +
      '  <div class="card">' +
      '    <div class="icon">✕</div>' +
      '    <h1>Website Blocked by YP-Raksha</h1>' +
      '    <p>Access to <code>' + displayHost + '</code> is blocked by your organization\'s security policy.</p>' +
      '    <div class="footer">YP-Raksha Enterprise Security</div>' +
      '  </div>' +
      '</body>' +
      '</html>';

    try {
      if (document.documentElement) {
        document.documentElement.innerHTML = blockHtml;
      } else {
        document.write(blockHtml);
      }
    } catch (e) { }
    keepBlockedPage(blockHtml);
  }

  // A running SPA (React etc.) can re-insert its own UI after the block screen is
  // drawn. While blocked, put the block screen back the moment the page changes it.
  var blockKeeper = null;
  function keepBlockedPage(blockHtml) {
    if (blockKeeper || typeof MutationObserver === "undefined") return;
    var restoring = false;
    try {
      blockKeeper = new MutationObserver(function () {
        if (restoring || !pageBlocked) return;
        var root = document.documentElement;
        if (!root) return;
        if (document.title === "Blocked by YP-Raksha" && root.querySelector(".card h1") && root.querySelectorAll("body > *").length === 1) return;
        restoring = true;
        try { window.stop(); } catch (_) {}
        try { root.innerHTML = blockHtml; } catch (_) {}
        restoring = false;
      });
      blockKeeper.observe(document, { childList: true, subtree: true });
    } catch (_) { blockKeeper = null; }
  }
  function releaseBlockedPage() {
    if (!blockKeeper) return;
    try { blockKeeper.disconnect(); } catch (_) {}
    blockKeeper = null;
  }

  var sitesMap = null;
  var lastSitesList = null;
  var blockedSitesMap = null;
  var lastBlockedSitesList = null;

  function buildDomainMap(domains) {
    var map = Object.create(null);
    if (!Array.isArray(domains)) return map;
    for (var i = 0; i < domains.length; i++) {
      var d = normalizeDomainHost(domains[i]);
      if (d) map[d] = true;
    }
    return map;
  }

  function matchDomainInMap(host, map, rawList) {
    host = normalizeDomainHost(host);
    if (!host) return false;

    if (map && map[host]) return true;

    // Fast O(1) parent subdomain traversal (e.g. sub.copilot.cloud.microsoft -> cloud.microsoft)
    var dot = host.indexOf(".");
    while (dot !== -1) {
      var parent = host.substring(dot + 1);
      if (map && map[parent]) return true;
      dot = host.indexOf(".", dot + 1);
    }

    if (Array.isArray(rawList)) {
      for (var j = 0; j < rawList.length; j++) {
        var dom = normalizeDomainHost(rawList[j]);
        if (!dom) continue;
        if (host === dom || host.slice(-(dom.length + 1)) === "." + dom) return true;
      }
    }
    return false;
  }

  // O(1) hash map matcher that scales to 10,000+ target websites with zero latency
  function hostMatches(host, domains) {
    if (!sitesMap || (Array.isArray(domains) && domains !== lastSitesList)) {
      lastSitesList = domains;
      sitesMap = buildDomainMap(domains);
    }
    if (matchDomainInMap(host, sitesMap, domains)) return true;
    if (Array.isArray(domains) && domains.length > 0) {
      return hostInConfiguredSites(host, domains.join(","));
    }
    return false;
  }

  function hostBlockedMatches(host, blockedDomains) {
    if (!blockedSitesMap || (Array.isArray(blockedDomains) && blockedDomains !== lastBlockedSitesList)) {
      lastBlockedSitesList = blockedDomains;
      blockedSitesMap = buildDomainMap(blockedDomains);
    }
    if (matchDomainInMap(host, blockedSitesMap, blockedDomains)) return true;
    if (Array.isArray(blockedDomains) && blockedDomains.length > 0) {
      return hostInConfiguredSites(host, blockedDomains.join(","));
    }
    return false;
  }

  function getRootDomain(host) {
    if (!host) return "";
    var clean = normalizeDomainHost(host).toLowerCase();
    var parts = clean.split(".");
    if (parts.length <= 2) return clean;
    var twoPartTlds = ["co.uk", "org.uk", "com.au", "net.au", "co.in", "co.jp", "com.br", "gov.in"];
    var lastTwo = parts.slice(-2).join(".");
    if (twoPartTlds.indexOf(lastTwo) !== -1 && parts.length > 2) {
      return parts.slice(-3).join(".");
    }
    return parts.slice(-2).join(".");
  }

  function areRelatedAIHosts(h1, h2) {
    if (!h1 || !h2) return false;
    h1 = normalizeDomainHost(h1);
    h2 = normalizeDomainHost(h2);
    // No hardcoded sibling map — Target Websites list is the only source of truth.
    return !!(h1 && h1 === h2);
  }

  function hostInConfiguredSites(host, rawSites) {
    var raw = String(rawSites || "").trim();
    if (!raw) return false;
    if (raw.toUpperCase() === "ALL" || raw === "*") return true;
    if (raw.toLowerCase() === "none") return false;
    var current = normalizeDomainHost(host);
    var parts = raw.split(/[;,\s]+/);
    for (var i = 0; i < parts.length; i++) {
      var item = parts[i].trim().replace(/^\*\./, "").replace(/^\./, "");
      if (!item) continue;
      var itemHost = normalizeDomainHost(item.indexOf("://") >= 0 ? item : item.indexOf(":") >= 0 && (item.match(/:/g) || []).length > 1 ? "https://[" + item + "]" : "https://" + item);
      if (!itemHost) continue;
      // Exact configured target or subdomain of it only — no provider-keyword hardcode.
      if (current === itemHost || current.endsWith("." + itemHost)) return true;
    }
    return false;
  }

  function clipboardPolicyApplies() {
    if (!isExtensionValid()) return false;
    if (!clipboardPolicy.enabled) return false;
    if (isServerHost(location.hostname)) return false;
    var raw = String(clipboardPolicy.targetSites || "").trim();
    if (!raw || raw.toLowerCase() === "none") return false;
    if (raw.toUpperCase() === "ALL" || raw === "*") {
      var monitoredSites = clipboardPolicy.monitoredSites || monitoredSitesForPolicy;
      if (Array.isArray(monitoredSites) && monitoredSites.length > 0) {
        return hostMatches(location.hostname, monitoredSites);
      }
      return false;
    }
    return hostInConfiguredSites(location.hostname, raw);
  }

  function escapeHtml(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function cleanNoticeMessage(msg, fallback) {
    var s = (msg || "").trim();
    if (!s) return fallback || "Action restricted by corporate security policy.";
    s = s.replace(/^\[?custom\]?\s*[:\-–—]?\s*/i, "");
    if (/^drag\s*(&|and)?\s*drop\s*block\s*active$/i.test(s) || /^drag\s*(&|and)?\s*drop\s*restricted$/i.test(s)) {
      return "File drag and drop is restricted by corporate security policy.";
    }
    if (/^clipboard\s*protection\s*active$/i.test(s) || /^copy\s*paste\s*not\s*allowed$/i.test(s)) {
      return "Clipboard copy-paste into AI tools is restricted by corporate security policy.";
    }
    if (/^download\s*block\s*active$/i.test(s)) {
      return "Downloading files, artifacts, and exports from this AI tool is restricted by corporate security policy.";
    }
    if (/^upload\s*block\s*active$/i.test(s) || /^file\s*upload\s*restricted$/i.test(s) || /^upload\s*restricted$/i.test(s)) {
      return "File uploads and attachments to this AI platform are blocked by corporate policy.";
    }
    if (/^screenshot\s*block\s*active$/i.test(s)) {
      return "Screen capture and recording is restricted on this AI workspace by corporate security policy.";
    }
    if (!s || /^block active$/i.test(s) || /^protection active$/i.test(s)) {
      return fallback || "Action restricted by corporate security policy.";
    }
    return s;
  }

  var clipboardNoticeAt = 0;
  function showClipboardBlockedNotice(customTitle, customMessage) {
    var now = Date.now();
    if (now - clipboardNoticeAt < 1000) return;
    clipboardNoticeAt = now;
    if (document.getElementById("yp-raksha-alert-card") || document.getElementById("yp-screenshot-shield") || document.getElementById("yp-blur-curtain")) return;
    try {
      var old = document.getElementById("yp-raksha-isolated-clipboard-notice");
      if (old) old.remove();
      var host = document.createElement("div");
      host.id = "yp-raksha-isolated-clipboard-notice";
      var shadow = host.attachShadow ? host.attachShadow({ mode: "closed" }) : host;
      var box = document.createElement("div");
      box.style.cssText =
        "position:fixed;bottom:95px;left:50%;transform:translateX(-50%);max-width:460px;width:fit-content;min-width:280px;" +
        "z-index:2147483647;background:rgba(15,23,42,0.96);backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);" +
        "color:#f9fafb;border:1px solid #ef4444;border-radius:12px;padding:9px 14px;box-shadow:0 10px 30px rgba(0,0,0,0.5);" +
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;transition:opacity 0.2s ease;pointer-events:none;";
      var heading = escapeHtml(customTitle || "Clipboard Restricted");
      var bodyMsg = escapeHtml(customMessage || cleanNoticeMessage(clipboardPolicy.message, "Clipboard copy-paste into or from AI tools is restricted by corporate security policy."));
      box.innerHTML =
        '<div style="display:flex;align-items:center;gap:6px;margin-bottom:3px;">' +
          '<span style="font-size:13px;line-height:1;">🛡️</span>' +
          '<strong style="font-size:11px;font-weight:700;letter-spacing:0.03em;text-transform:uppercase;color:#f87171;">' + heading + '</strong>' +
        '</div>' +
        '<div style="font-size:12.5px;line-height:1.4;color:#e2e8f0;font-weight:400;">' +
          bodyMsg +
        '</div>';
      shadow.appendChild(box);
      (document.documentElement || document).appendChild(host);
      setTimeout(function () {
        try {
          box.style.opacity = "0";
          setTimeout(function () { try { host.remove(); } catch (_) {} }, 150);
        } catch (e) {}
      }, 3000);
    } catch (e) {}
  }

  // Direct backend fallback when the EXE is unreachable. The background worker sends it:
  // it holds the guard key and its host permission is not blocked by the page's CORS.
  function directInterceptFallback(payload) {
    // Predict / attach (eval_only without send_log) must not write a Prompt Log row —
    // including file attaches (those used to create filename-only orphan rows).
    // Real Enter/Send uses send_log=true — only those persist to Prompt Logs.
    if (!payload) return;
    if (payload.eval_only && !payload.send_log) return;
    try {
      if (isExtensionValid() && chrome.runtime && chrome.runtime.sendMessage) {
        chrome.runtime.sendMessage({ type: "direct_intercept", payload: payload }, function () {
          void chrome.runtime.lastError;
        });
      }
    } catch (_) {}
  }

  function recordIsolatedGovernanceLog(promptText, ruleName) {
    if (!isExtensionValid()) return;
    var now = Date.now();
    // Every user governance action must reach Prompt Logs (no 2s type debounce skip).
    var checkPayload = {
      id: "gov_" + now.toString(36) + "_" + Math.random().toString(36).slice(2),
      eval_id: "gov_" + now.toString(36) + "_" + Math.random().toString(36).slice(2),
      host: location.hostname,
      url: location.href,
      prompt: promptText,
      files: [],
      upload_images: [],
      is_blocked: true,
      rule: ruleName,
      blocked_reason: ruleName,
      status: "Blocked (" + ruleName + ")",
      browser: detectCurrentBrowser(),
      monitor: "browser",
      source: "extension"
    };
    withBase(function () {
      if (base) {
        guardFetch("/extension/check", {
          method: "POST",
          body: JSON.stringify(checkPayload)
        }).catch(function () {
          if (serverHost) {
            directInterceptFallback(checkPayload);
          }
        });
      } else if (serverHost) {
        directInterceptFallback(checkPayload);
      }
    });
  }

  function enforceActiveElementRollback() {
    try {
      var activeEl = document.activeElement;
      if (!activeEl) return;
      var isInput = activeEl.tagName === "INPUT" || activeEl.tagName === "TEXTAREA";
      var isContentEditable = activeEl.isContentEditable || activeEl.getAttribute("contenteditable") === "true";
      if (!isInput && !isContentEditable) {
        var editableParent = activeEl.closest ? activeEl.closest("[contenteditable='true'], textarea, input, [role='textbox']") : null;
        if (editableParent) {
          activeEl = editableParent;
          isInput = activeEl.tagName === "INPUT" || activeEl.tagName === "TEXTAREA";
          isContentEditable = true;
        }
      }
      if (!isInput && !isContentEditable) return;

      var prevVal = isInput ? activeEl.value : activeEl.innerHTML;
      var prevText = isInput ? activeEl.value : (activeEl.innerText || activeEl.textContent || "");

      var delays = [0, 4, 16, 40, 100];
      for (var d = 0; d < delays.length; d++) {
        (function (delay) {
          setTimeout(function () {
            try {
              if (isInput) {
                if (activeEl.value !== prevVal) {
                  activeEl.value = prevVal;
                  activeEl.dispatchEvent(new Event("input", { bubbles: true }));
                }
              } else if (isContentEditable) {
                var currText = activeEl.innerText || activeEl.textContent || "";
                if (currText !== prevText) {
                  try { document.execCommand("undo", false, null); } catch (_) {}
                  var postUndoText = activeEl.innerText || activeEl.textContent || "";
                  if (postUndoText !== prevText) {
                    activeEl.innerHTML = prevVal;
                    try {
                      activeEl.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "deleteContentBackward" }));
                    } catch (_) {
                      activeEl.dispatchEvent(new Event("input", { bubbles: true }));
                    }
                  }
                }
              }
            } catch (_) {}
          }, delay);
        })(delays[d]);
      }
    } catch (_) {}
  }

  function blockClipboardEvent(ev) {
    if (!isExtensionValid()) return;
    if (!clipboardPolicyApplies()) return;
    if (document.getElementById("yp-blur-curtain") || document.getElementById("yp-screenshot-shield")) {
      ev.preventDefault();
      ev.stopPropagation();
      ev.stopImmediatePropagation();
      return;
    }
    var type = (ev.type || "").toLowerCase();
    var isPaste = type.indexOf("paste") >= 0;
    var isCopy = type.indexOf("copy") >= 0 || type.indexOf("cut") >= 0;
    if (!isPaste && !isCopy) return;

    if (isCopy && ev.clipboardData) {
      try {
        ev.clipboardData.clearData();
        ev.clipboardData.setData("text/plain", cleanNoticeMessage(clipboardPolicy.message, "[Clipboard copying from this AI tool is restricted by corporate security policy.]"));
        ev.clipboardData.setData("text/html", "");
      } catch (_) {}
    }
    try {
      var sel = window.getSelection();
      if (sel) {
        if (sel.removeAllRanges) sel.removeAllRanges();
        if (sel.empty) sel.empty();
      }
      if (document.activeElement && typeof document.activeElement.selectionStart === "number") {
        document.activeElement.selectionEnd = document.activeElement.selectionStart;
      }
    } catch (_) {}
    try {
      ev.preventDefault();
      ev.stopPropagation();
      ev.stopImmediatePropagation();
    } catch (_) {}
    if (isPaste) {
      enforceActiveElementRollback();
    }
    if (!document.getElementById("yp-raksha-alert-card")) {
      if (isCopy) {
        showClipboardBlockedNotice("Clipboard Copy Restricted", cleanNoticeMessage(clipboardPolicy.message, "Clipboard copying from this AI tool is restricted by corporate security policy."));
      } else {
        showClipboardBlockedNotice("Clipboard Paste Restricted", cleanNoticeMessage(clipboardPolicy.message, "Clipboard pasting into this AI tool is restricted by corporate security policy."));
      }
    }
    var logPrompt = isCopy ? "--copy paste [CLIPBOARD COPY]" : "--copy paste [CLIPBOARD PASTE]";
    recordIsolatedGovernanceLog(logPrompt, "Clipboard Policy");
  }

  function handleBeforeInputEvent(ev) {
    if (!isExtensionValid()) return;
    if (document.getElementById("yp-blur-curtain") || document.getElementById("yp-screenshot-shield")) return;
    var inputType = (ev.inputType || "").toLowerCase();
    if (inputType === "insertfromdrop") {
      // Text dropped into an editor is a drag & drop action, governed by the Drag & Drop policy.
      if (!dragDropPolicyApplies()) return;
      ev.preventDefault();
      ev.stopPropagation();
      ev.stopImmediatePropagation();
      showDragDropBlockedNotice();
      recordIsolatedGovernanceLog("--drag drop [DRAG & DROP BLOCKED] (text drop)", "Drag & Drop Policy");
      return;
    }
    if (!clipboardPolicyApplies()) return;
    var isPasteInput =
      inputType === "insertfrompaste" ||
      inputType === "insertfrompasteasquotation" ||
      inputType === "insertreplacementtext" ||
      inputType === "insertfromyank" ||
      inputType.indexOf("paste") >= 0;

    if (isPasteInput) {
      ev.preventDefault();
      ev.stopPropagation();
      ev.stopImmediatePropagation();
      enforceActiveElementRollback();
      if (!document.getElementById("yp-raksha-alert-card")) {
        showClipboardBlockedNotice("Clipboard Paste Restricted", cleanNoticeMessage(clipboardPolicy.message, "Clipboard pasting into this AI tool is restricted by corporate security policy."));
      }
      recordIsolatedGovernanceLog("--copy paste [CLIPBOARD PASTE]", "Clipboard Policy");
    }
  }

  function handleClipboardKeys(e) {
    if (!isExtensionValid()) return;
    if (!clipboardPolicyApplies()) return;
    if (document.getElementById("yp-blur-curtain") || document.getElementById("yp-screenshot-shield")) return;
    var isCtrlOrMeta = e.ctrlKey || e.metaKey;
    var isPaste = (isCtrlOrMeta && (e.key === "v" || e.key === "V" || e.code === "KeyV")) ||
                  (e.shiftKey && (e.key === "Insert" || e.code === "Insert"));
    var isCopy = (isCtrlOrMeta && (e.key === "c" || e.key === "C" || e.code === "KeyC" || e.key === "x" || e.key === "X" || e.code === "KeyX")) ||
                 (isCtrlOrMeta && (e.key === "Insert" || e.code === "Insert"));

    if (isPaste || isCopy) {
      try {
        e.preventDefault();
        e.stopPropagation();
        e.stopImmediatePropagation();
      } catch (_) {}
      if (isPaste) {
        enforceActiveElementRollback();
      }
      if (isCopy) {
        try {
          var sel = window.getSelection();
          if (sel) {
            if (sel.removeAllRanges) sel.removeAllRanges();
            if (sel.empty) sel.empty();
          }
          if (document.activeElement && typeof document.activeElement.selectionStart === "number") {
            document.activeElement.selectionEnd = document.activeElement.selectionStart;
          }
        } catch (_) {}
      }
      if (!document.getElementById("yp-raksha-alert-card")) {
        if (isCopy) {
          showClipboardBlockedNotice("Clipboard Copy Restricted", cleanNoticeMessage(clipboardPolicy.message, "Clipboard copying from this AI tool is restricted by corporate security policy."));
        } else {
          showClipboardBlockedNotice("Clipboard Paste Restricted", cleanNoticeMessage(clipboardPolicy.message, "Clipboard pasting into this AI tool is restricted by corporate security policy."));
        }
      }
      var logPrompt = isCopy ? "--copy paste [CLIPBOARD COPY KEY]" : "--copy paste [CLIPBOARD PASTE KEY]";
      recordIsolatedGovernanceLog(logPrompt, "Clipboard Policy");
    }
  }

  // Prevent right-click copy and paste via context menu
  function handleContextMenuEvent(ev) {
    if (!isExtensionValid()) return;
    if (!clipboardPolicyApplies()) return;
    // Only the copy / paste menu is a clipboard action: selected text, or an editable target.
    var ctxTarget = ev && ev.target;
    var ctxEditable = !!(ctxTarget && ((ctxTarget.tagName === "INPUT" || ctxTarget.tagName === "TEXTAREA") || ctxTarget.isContentEditable ||
      (ctxTarget.closest && ctxTarget.closest("input, textarea, [contenteditable='true'], [role='textbox']"))));
    var ctxSel = "";
    try { ctxSel = String(window.getSelection() || "").trim(); } catch (_) {}
    if (!ctxSel && !ctxEditable) return;
    try {
      if (ev && ev.preventDefault) ev.preventDefault();
      if (ev && ev.stopPropagation) ev.stopPropagation();
      if (ev && ev.stopImmediatePropagation) ev.stopImmediatePropagation();
      var sel = window.getSelection();
      if (sel) {
        if (sel.removeAllRanges) sel.removeAllRanges();
        if (sel.empty) sel.empty();
      }
      if (!document.getElementById("yp-raksha-alert-card")) {
        showClipboardBlockedNotice(
          "Clipboard Restricted",
          cleanNoticeMessage(clipboardPolicy.message, "Clipboard copying and pasting from this AI tool is restricted by corporate security policy.")
        );
      }
      recordIsolatedGovernanceLog("--copy paste [CLIPBOARD CONTEXT MENU BLOCKED]", "Clipboard Policy");
    } catch (_) {}
  }

  // Prevent selection of AI output text when clipboard policy is active
  function handleSelectStartEvent(ev) {
    if (!isExtensionValid()) return;
    if (!clipboardPolicyApplies()) return;
    var t = ev.target;
    var tag = (t && t.tagName || "").toLowerCase();
    var isEditable = tag === "input" || tag === "textarea" || (t && t.isContentEditable) || (t && t.closest && t.closest("input, textarea, [contenteditable='true']"));
    if (!isEditable) {
      try {
        ev.preventDefault();
      } catch (_) {}
      try {
        var sel = window.getSelection();
        if (sel && sel.removeAllRanges) sel.removeAllRanges();
      } catch (_) {}
    }
  }

  ["paste", "beforepaste", "copy", "beforecopy", "cut", "beforecut"].forEach(function (type) {
    window.addEventListener(type, blockClipboardEvent, true);
    document.addEventListener(type, blockClipboardEvent, true);
  });
  window.addEventListener("beforeinput", handleBeforeInputEvent, true);
  document.addEventListener("beforeinput", handleBeforeInputEvent, true);
  window.addEventListener("keydown", handleClipboardKeys, true);
  document.addEventListener("keydown", handleClipboardKeys, true);
  window.addEventListener("contextmenu", handleContextMenuEvent, true);
  document.addEventListener("contextmenu", handleContextMenuEvent, true);
  document.addEventListener("selectstart", handleSelectStartEvent, true);

  // Intercept clicks, mousedown, pointerdown on AI "Copy" and "Copy code" buttons in isolated world
  function handleCopyButtonIsolated(ev) {
    if (!isExtensionValid()) return;
    if (!clipboardPolicyApplies()) return;
    var target = (ev.composedPath && ev.composedPath()[0]) || ev.target;
    var el = (target && target.closest) ? target.closest("button, [role='button'], a, [aria-label*='copy' i], [title*='copy' i], [data-testid*='copy' i], [class*='copy' i], [id*='copy' i], [data-tooltip*='copy' i]") : null;
    if (!el && target) {
      var curr = target;
      for (var depth = 0; curr && depth < 5; depth++) {
        var a = ((curr.getAttribute && curr.getAttribute("aria-label")) || "").toLowerCase();
        var ti = ((curr.getAttribute && curr.getAttribute("title")) || "").toLowerCase();
        var cl = String(curr.className || "").toLowerCase();
        if (a.indexOf("copy") >= 0 || ti.indexOf("copy") >= 0 || cl.indexOf("copy") >= 0) {
          el = curr;
          break;
        }
        curr = curr.parentElement;
      }
    }
    if (!el) return;
    var aria = (el.getAttribute("aria-label") || "").toLowerCase();
    var title = (el.getAttribute("title") || "").toLowerCase();
    var testid = (el.getAttribute("data-testid") || "").toLowerCase();
    var tooltip = (el.getAttribute("data-tooltip") || el.getAttribute("data-tooltip-id") || el.getAttribute("mattooltip") || "").toLowerCase();
    var biId = (el.getAttribute("data-bi-id") || "").toLowerCase();
    var className = String(el.className || "").toLowerCase();
    var text = (el.innerText || el.textContent || "").toLowerCase().trim();
    var hasCopySvg = !!(el.querySelector && el.querySelector("svg[class*='copy' i], svg[aria-label*='copy' i], [class*='copy-icon' i], [class*='icon-copy' i]"));
    var isCopyBtn =
      aria.includes("copy") ||
      title.includes("copy") ||
      testid.includes("copy") ||
      tooltip.includes("copy") ||
      biId.includes("copy") ||
      className.includes("copy") ||
      hasCopySvg ||
      text === "copy" ||
      text === "copy code" ||
      text === "copy text" ||
      text === "copy response" ||
      text === "copy prompt" ||
      text === "copy to clipboard" ||
      text.startsWith("copy ");
    if (isCopyBtn) {
      try {
        ev.preventDefault();
        ev.stopPropagation();
        ev.stopImmediatePropagation();
      } catch (_) {}
      try {
        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
          navigator.clipboard.writeText("").catch(function () {});
        }
      } catch (_) {}
      try {
        var sel = window.getSelection();
        if (sel) {
          if (sel.removeAllRanges) sel.removeAllRanges();
          if (sel.empty) sel.empty();
        }
      } catch (_) {}
      if (!document.getElementById("yp-raksha-alert-card")) {
        showClipboardBlockedNotice("Clipboard Copy Restricted", cleanNoticeMessage(clipboardPolicy.message, "Clipboard copying from this AI tool is restricted by corporate security policy."));
      }
      recordIsolatedGovernanceLog("--copy paste [CLIPBOARD COPY BUTTON]", "Clipboard Policy");
    }
  }

  ["pointerdown", "mousedown", "click"].forEach(function (evt) {
    document.addEventListener(evt, handleCopyButtonIsolated, true);
    window.addEventListener(evt, handleCopyButtonIsolated, true);
  });

  function applyClipboardPolicyState(state) {
    state = state || {};
    if (Array.isArray(state.cached_sites)) monitoredSitesForPolicy = state.cached_sites;
    clipboardPolicy = {
      enabled: typeof state.block_clipboard === "boolean" ? state.block_clipboard : clipboardPolicy.enabled,
      targetSites: typeof state.clipboard_target_websites === "string"
        ? (state.clipboard_target_websites.trim() || (typeof state.governance_target_websites === "string" ? state.governance_target_websites : ""))
        : clipboardPolicy.targetSites,
      message: typeof state.clipboard_block_message === "string"
        ? state.clipboard_block_message
        : (typeof state.governance_block_message === "string" ? state.governance_block_message : clipboardPolicy.message),
      monitoredSites: monitoredSitesForPolicy
    };
    applyScreenshotPolicyState(state);
    applyDragDropPolicyState(state);
    applyCorporatePolicyState(state);
  }

  var corporatePolicy = { enabled: false, targetSites: "", emailDomains: "", blockMessage: "", monitoredSites: [] };
  function corporatePolicyApplies() {
    if (!isExtensionValid()) return false;
    if (!corporatePolicy.enabled) return false;
    if (isServerHost(location.hostname)) return false;
    var raw = String(corporatePolicy.targetSites || "").trim();
    // Match server AuthorizeAISession: empty / "none" = do NOT enforce.
    if (!raw || raw.toLowerCase() === "none") {
      return false;
    }
    if (raw.toUpperCase() === "ALL" || raw === "*") {
      var monitoredSites = corporatePolicy.monitoredSites || monitoredSitesForPolicy;
      if (Array.isArray(monitoredSites) && monitoredSites.length > 0) {
        return hostMatches(location.hostname, monitoredSites);
      }
      return false;
    }
    return hostInConfiguredSites(location.hostname, raw);
  }

  function applyCorporatePolicyState(state) {
    state = state || {};
    corporatePolicy = {
      enabled: typeof state.enforce_corporate_domains === "boolean" ? state.enforce_corporate_domains : corporatePolicy.enabled,
      targetSites: typeof state.corporate_target_websites === "string" ? state.corporate_target_websites : corporatePolicy.targetSites,
      emailDomains: typeof state.corporate_email_domains === "string" ? state.corporate_email_domains : corporatePolicy.emailDomains,
      blockMessage: typeof state.corporate_block_message === "string"
        ? state.corporate_block_message
        : (typeof state.governance_block_message === "string" ? state.governance_block_message : corporatePolicy.blockMessage),
      monitoredSites: monitoredSitesForPolicy
    };
  }

  var dragDropPolicy = { enabled: false, targetSites: "", message: "", monitoredSites: [] };
  function dragDropPolicyApplies() {
    if (!isExtensionValid()) return false;
    if (!dragDropPolicy.enabled) return false;
    if (isServerHost(location.hostname)) return false;
    var raw = String(dragDropPolicy.targetSites || "").trim();
    if (!raw || raw.toLowerCase() === "none") return false;
    if (raw.toUpperCase() === "ALL" || raw === "*") {
      var monitoredSites = dragDropPolicy.monitoredSites || monitoredSitesForPolicy;
      if (Array.isArray(monitoredSites) && monitoredSites.length > 0) {
        return hostMatches(location.hostname, monitoredSites);
      }
      return false;
    }
    return hostInConfiguredSites(location.hostname, raw);
  }

  function applyDragDropPolicyState(state) {
    state = state || {};
    dragDropPolicy = {
      enabled: typeof state.block_drag_drop === "boolean" ? state.block_drag_drop : dragDropPolicy.enabled,
      targetSites: typeof state.drag_drop_target_websites === "string" ? state.drag_drop_target_websites : dragDropPolicy.targetSites,
      message: typeof state.drag_drop_block_message === "string"
        ? state.drag_drop_block_message
        : (typeof state.governance_block_message === "string" ? state.governance_block_message : dragDropPolicy.message),
      monitoredSites: monitoredSitesForPolicy
    };
  }

  var dragDropNoticeAt = 0;
  function showDragDropBlockedNotice() {
    var now = Date.now();
    if (now - dragDropNoticeAt < 1000) return;
    dragDropNoticeAt = now;
    if (document.getElementById("yp-raksha-alert-card") || document.getElementById("yp-screenshot-shield") || document.getElementById("yp-blur-curtain")) return;
    try {
      var old = document.getElementById("yp-raksha-isolated-dragdrop-notice");
      if (old) old.remove();
      var host = document.createElement("div");
      host.id = "yp-raksha-isolated-dragdrop-notice";
      var shadow = host.attachShadow ? host.attachShadow({ mode: "closed" }) : host;
      var box = document.createElement("div");
      box.style.cssText =
        "position:fixed;bottom:95px;left:50%;transform:translateX(-50%);max-width:460px;width:fit-content;min-width:280px;" +
        "z-index:2147483647;background:rgba(15,23,42,0.96);backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);" +
        "color:#f9fafb;border:1px solid #ef4444;border-radius:12px;padding:9px 14px;box-shadow:0 10px 30px rgba(0,0,0,0.5);" +
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;transition:opacity 0.2s ease;pointer-events:none;";
      var bodyMsg = escapeHtml(cleanNoticeMessage(dragDropPolicy.message, "File drag and drop is restricted by corporate security policy."));
      box.innerHTML =
        '<div style="display:flex;align-items:center;gap:6px;margin-bottom:3px;">' +
          '<span style="font-size:13px;line-height:1;">🛡️</span>' +
          '<strong style="font-size:11px;font-weight:700;letter-spacing:0.03em;text-transform:uppercase;color:#f87171;">Drag & Drop Restricted</strong>' +
        '</div>' +
        '<div style="font-size:12.5px;line-height:1.4;color:#e2e8f0;font-weight:400;">' +
          bodyMsg +
        '</div>';
      shadow.appendChild(box);
      (document.documentElement || document).appendChild(host);
      setTimeout(function () {
        try {
          box.style.opacity = "0";
          setTimeout(function () { try { host.remove(); } catch (_) {} }, 150);
        } catch (e) {}
      }, 3000);
    } catch (e) {}
  }

  function blockDragDropEvent(ev) {
    if (!isExtensionValid()) return;
    if (!dragDropPolicyApplies()) return;
    var dt = ev.dataTransfer;
    var hasFiles = dt && dt.files && dt.files.length > 0;
    var hasItems = dt && dt.items && dt.items.length > 0;
    var droppedSummary = "";
    if (dt) {
      var names = [];
      if (dt.files && dt.files.length > 0) {
        for (var i = 0; i < dt.files.length; i++) {
          if (dt.files[i] && dt.files[i].name) names.push(dt.files[i].name);
        }
      }
      if (!names.length && dt.items && dt.items.length > 0) {
        for (var j = 0; j < dt.items.length; j++) {
          var item = dt.items[j];
          if (item && item.kind === "file") {
            try {
              var f = typeof item.getAsFile === "function" ? item.getAsFile() : null;
              if (f && f.name) names.push(f.name);
            } catch (_) {}
          }
        }
      }
      if (names.length) {
        droppedSummary = "Files: " + names.join(", ");
      } else {
        try {
          var t = dt.getData("text/plain") || dt.getData("text/uri-list");
          if (t) droppedSummary = "Text: " + t.trim().slice(0, 300);
        } catch (_) {}
      }
    }
    // Same rule as page_hook.js handleDropBlock: nothing being dragged = nothing to block.
    if (!hasFiles && !hasItems && !droppedSummary) return;
    if (dt) {
      dt.dropEffect = "none";
      try { dt.clearData(); } catch (_) {}
    }
    ev.preventDefault();
    ev.stopPropagation();
    ev.stopImmediatePropagation();
    if (ev.type === "drop") {
      if (!document.getElementById("yp-raksha-alert-card")) {
        showDragDropBlockedNotice();
      }
      var sum = droppedSummary || (hasFiles ? "Files" : (hasItems ? "Items" : "Data"));
      recordIsolatedGovernanceLog("--drag drop [DRAG & DROP BLOCKED] " + sum, "Drag & Drop Policy");
    }
  }

  ["dragenter", "dragover", "drop"].forEach(function (type) {
    window.addEventListener(type, blockDragDropEvent, true);
    document.addEventListener(type, blockDragDropEvent, true);
  });

  var screenshotPolicy = { enabled: false, targetSites: "", message: "", monitoredSites: [] };
  function screenshotPolicyApplies() {
    if (!isExtensionValid()) return false;
    if (!screenshotPolicy.enabled) return false;
    if (isServerHost(location.hostname)) return false;
    var raw = String(screenshotPolicy.targetSites || "").trim();
    if (!raw || raw.toLowerCase() === "none") return false;
    if (raw.toUpperCase() === "ALL" || raw === "*") {
      var monitoredSites = screenshotPolicy.monitoredSites || monitoredSitesForPolicy;
      if (Array.isArray(monitoredSites) && monitoredSites.length > 0) {
        return hostMatches(location.hostname, monitoredSites);
      }
      return false;
    }
    return hostInConfiguredSites(location.hostname, raw);
  }

  function applyScreenshotPolicyState(state) {
    state = state || {};
    screenshotPolicy = {
      enabled: typeof state.block_screenshot === "boolean" ? state.block_screenshot : screenshotPolicy.enabled,
      targetSites: typeof state.screenshot_target_websites === "string" ? state.screenshot_target_websites : screenshotPolicy.targetSites,
      message: typeof state.screenshot_block_message === "string"
        ? state.screenshot_block_message
        : (typeof state.governance_block_message === "string" ? state.governance_block_message : screenshotPolicy.message),
      monitoredSites: monitoredSitesForPolicy
    };
  }

  function dismissAllClipboardNotices() {
    try {
      var oldBubble = document.getElementById("yp-raksha-alert-card");
      if (oldBubble) oldBubble.remove();
    } catch (_) {}
    try {
      var clipNotice = document.getElementById("yp-raksha-isolated-clipboard-notice");
      if (clipNotice) clipNotice.remove();
    } catch (_) {}
    try {
      var dragNotice = document.getElementById("yp-raksha-isolated-dragdrop-notice");
      if (dragNotice) dragNotice.remove();
    } catch (_) {}
  }

  function checkDismissIsolatedNotice(e) {
    var clip = document.getElementById("yp-raksha-isolated-clipboard-notice");
    var drag = document.getElementById("yp-raksha-isolated-dragdrop-notice");
    if (!clip && !drag) return;
    var now = Date.now();
    // Do not dismiss fresh notices within 2.5s grace period
    if (now - clipboardNoticeAt < 2500 || now - dragDropNoticeAt < 2500) return;
    var target = (e && e.target) || document.activeElement;
    if (target) {
      var val = typeof target.value === "string" ? target.value.trim() : "";
      var text = (target.isContentEditable || (target.getAttribute && target.getAttribute("contenteditable") === "true"))
        ? (target.innerText || target.textContent || "").trim()
        : "";
      if (!val && !text) {
        dismissAllClipboardNotices();
      }
    }
  }

  ["input", "change"].forEach(function (evName) {
    document.addEventListener(evName, checkDismissIsolatedNotice, true);
    window.addEventListener(evName, checkDismissIsolatedNotice, true);
  });

  function applyIsolatedCurtain() {
    if (!isExtensionValid()) return;
    if (!screenshotPolicyApplies()) return;
    dismissAllClipboardNotices();
    var curtain = document.getElementById("yp-blur-curtain");
    if (!curtain) {
      curtain = document.createElement("div");
      curtain.id = "yp-blur-curtain";
      curtain.style.cssText = "position:fixed;inset:0;width:100vw;height:100vh;background:#0a0f1d;opacity:0.98;backdrop-filter:blur(30px);-webkit-backdrop-filter:blur(30px);z-index:2147483646;pointer-events:none;display:flex;align-items:center;justify-content:center;color:#f87171;font-family:-apple-system,BlinkMacSystemFont,sans-serif;font-size:20px;font-weight:700;";
      var sMsg = escapeHtml(cleanNoticeMessage(screenshotPolicy.message, "Screen capture and recording is restricted on this AI workspace by corporate security policy."));
      curtain.innerHTML =
        '<div style="display:flex;flex-direction:column;align-items:center;gap:10px;text-align:center;max-width:480px;padding:24px;">' +
          '<div style="display:flex;align-items:center;gap:10px;">' +
            '<span style="font-size:28px;">🛡️</span>' +
            '<span style="font-size:18px;letter-spacing:0.04em;">SCREEN CAPTURE RESTRICTED</span>' +
          '</div>' +
          '<div style="font-size:13.5px;color:#cbd5e1;font-weight:400;line-height:1.5;">' + sMsg + '</div>' +
        '</div>';
      (document.body || document.documentElement).appendChild(curtain);
    }
  }

  function removeIsolatedCurtain() {
    var curtain = document.getElementById("yp-blur-curtain");
    if (curtain) curtain.remove();
  }

  // Screen capture protection is triggered on capture keys (PrintScreen, Win+Shift+S, Mac capture shortcuts)
  // or screen recording API calls, NEVER on normal window blur, focus, or tab switching.

  function handleIsolatedCaptureKeys(e) {
    if (!isExtensionValid()) return;
    if (!screenshotPolicyApplies()) return;
    var isPrtScn = e.key === "PrintScreen" || e.keyCode === 44 || e.code === "PrintScreen";
    var isCaptureKeyS = (e.key === "s" || e.key === "S" || e.code === "KeyS") && e.shiftKey && (e.ctrlKey || e.metaKey || e.altKey);
    var isMacCapture = e.metaKey && e.shiftKey && (e.key === "3" || e.key === "4" || e.key === "5" || e.code === "Digit3" || e.code === "Digit4" || e.code === "Digit5");
    var isPrint = (e.ctrlKey || e.metaKey) && (e.key === "p" || e.key === "P" || e.code === "KeyP");

    if (isPrtScn || isCaptureKeyS || isMacCapture || isPrint) {
      dismissAllClipboardNotices();
      try {
        e.preventDefault();
        e.stopPropagation();
        e.stopImmediatePropagation();
      } catch (_) {}
      applyIsolatedCurtain();
      recordIsolatedGovernanceLog("--screenshot [SCREEN CAPTURE RESTRICTED] Capture Shortcut Detected", "Screen Capture Policy");
      setTimeout(removeIsolatedCurtain, 2500);
    }
  }

  window.addEventListener("keydown", handleIsolatedCaptureKeys, true);
  document.addEventListener("keydown", handleIsolatedCaptureKeys, true);
  window.addEventListener("keyup", function (e) {
    if (!isExtensionValid()) return;
    if (!screenshotPolicyApplies()) return;
    if (e.key === "PrintScreen" || e.keyCode === 44 || e.code === "PrintScreen") {
      applyIsolatedCurtain();
      setTimeout(removeIsolatedCurtain, 2500);
    }
  }, true);

  if (isExtensionValid() && chrome.storage && chrome.storage.local) {
    try {
      chrome.storage.local.get([
        "cached_sites", "block_clipboard", "clipboard_target_websites", "clipboard_block_message", "governance_block_message",
        "block_screenshot", "screenshot_target_websites", "screenshot_block_message",
        "block_drag_drop", "drag_drop_target_websites", "drag_drop_block_message",
        "enforce_corporate_domains", "corporate_email_domains", "allowed_workspace_ids", "corporate_target_websites", "corporate_block_message",
        "governance_target_websites"
      ], function (res) {
        if (!isExtensionValid()) return;
        applyClipboardPolicyState(res);
      });
    } catch (_) {}
  }

  // Accurate client-side browser detector across Chrome, Edge, Safari, Firefox, Brave, Opera, Vivaldi
  function detectCurrentBrowser() {
    try {
      if (navigator.brave && typeof navigator.brave.isBrave === "function") return "Brave";
      var ua = navigator.userAgent || "";
      if (/edg\//i.test(ua)) return "Edge";
      if (/opr\/|opera/i.test(ua)) return "Opera";
      if (/firefox\/|fxios\//i.test(ua)) return "Firefox";
      if (/vivaldi/i.test(ua)) return "Vivaldi";
      if (/safari/i.test(ua) && !/chrome|chromium|crios/i.test(ua)) return "Safari";
      if (/chrome|chromium|crios/i.test(ua)) return "Chrome";
    } catch (e) { }
    return "Browser";
  }

  var hookInjected = false;
  function injectHook(done) {
    if (!isExtensionValid()) {
      if (done) done();
      return;
    }
    if (hookInjected) {
      if (done) done();
      return;
    }
    try {
      var parent = document.documentElement || document.head || document.body;
      if (!parent) {
        if (document.readyState === "loading") {
          document.addEventListener("DOMContentLoaded", function () { injectHook(done); }, { once: true });
          return;
        }
        if (done) done();
        return;
      }
      hookInjected = true;
      var hookUrl = "";
      try { hookUrl = chrome.runtime.getURL("page_hook.js"); } catch (_) { hookUrl = ""; }
      if (!hookUrl) {
        hookInjected = false;
        if (done) done();
        return;
      }
      function finish(ok) {
        if (!ok) hookInjected = false;
        if (done) done();
      }
      // Prefer classic WAR <script src> (works with page CSP). On fetch failure
      // ("An unknown error occurred when fetching the script"), retry once via blob.
      // Cache-bust so site open never reuses a stale page_hook.js (old Processing card).
      var hookVer = "";
      try {
        hookVer = String((chrome.runtime.getManifest && chrome.runtime.getManifest().version) || "");
      } catch (_) {}
      var bust = "v=" + encodeURIComponent(hookVer || "1") + "&t=" + String(Date.now());
      var hookUrlBust = hookUrl + (hookUrl.indexOf("?") >= 0 ? "&" : "?") + bust;
      // Kill leftover overlays from any previously injected old hook before loading fresh.
      try {
        var stale = document.querySelectorAll(
          "#yp-raksha-progress-card, #yp-raksha-alert-card, [id^='yp-raksha-progress'], .yp-raksha-pct"
        );
        for (var si = 0; si < stale.length; si++) {
          try { stale[si].remove(); } catch (_) {}
        }
      } catch (_) {}
      var s = document.createElement("script");
      s.src = hookUrlBust;
      s.dataset.guardNonce = guardNonce;
      s.onload = function () { try { s.remove(); } catch (_) {} finish(true); };
      s.onerror = function () {
        try { s.remove(); } catch (_) {}
        try {
          fetch(hookUrlBust, { cache: "no-store" })
            .then(function (r) { if (!r.ok) throw new Error("hook " + r.status); return r.text(); })
            .then(function (code) {
              var b = new Blob([code], { type: "text/javascript" });
              var u = URL.createObjectURL(b);
              var s2 = document.createElement("script");
              s2.src = u;
              s2.dataset.guardNonce = guardNonce;
              s2.onload = function () {
                try { URL.revokeObjectURL(u); } catch (_) {}
                try { s2.remove(); } catch (_) {}
                finish(true);
              };
              s2.onerror = function () {
                try { URL.revokeObjectURL(u); } catch (_) {}
                try { s2.remove(); } catch (_) {}
                finish(false);
              };
              parent.appendChild(s2);
            })
            .catch(function () { finish(false); });
        } catch (_) {
          finish(false);
        }
      };
      parent.appendChild(s);
    } catch (e) {
      hookInjected = false;
      if (done) done();
    }
  }

  function withBase(run) {
    if (typeof resolveGuardBase === "function") {
      resolveGuardBase(function (found) {
        if (found) base = found;
        run();
      });
      return;
    }
    run();
  }

  // Policy keys written by background.js and forwarded to the page hook.
  var POLICY_KEYS = [
    "cached_rules", "cached_exts",
    "block_upload", "upload_warning", "upload_target_websites",
    "file_extension_mode", "restricted_file_extensions", "allowed_file_extensions",
    "block_file_extension", "file_extension_block_message", "file_extension_target_websites",
    "block_clipboard", "block_drag_drop", "block_download", "governance_target_websites", "governance_block_message",
    "clipboard_target_websites", "drag_drop_target_websites", "download_target_websites",
    "clipboard_block_message", "drag_drop_block_message", "download_block_message",
    "block_screenshot", "screenshot_block_message", "screenshot_target_websites",
    "enforce_corporate_domains", "corporate_email_domains", "allowed_workspace_ids",
    "corporate_target_websites", "corporate_block_message",
    "enable_ollama_inspection", "ollama_inspection_target_websites", "ollama_block_message"
  ];
  var SITE_KEYS = ["cached_sites", "cached_blocked_sites", "server_host"];
  var CLIPBOARD_KEYS = [
    "cached_sites", "block_clipboard", "clipboard_target_websites", "clipboard_block_message", "governance_block_message",
    "block_screenshot", "screenshot_target_websites", "screenshot_block_message",
    "block_drag_drop", "drag_drop_target_websites", "drag_drop_block_message",
    "enforce_corporate_domains", "corporate_email_domains", "allowed_workspace_ids", "corporate_target_websites", "corporate_block_message",
    "governance_target_websites",
    "block_upload", "upload_target_websites",
    "block_file_extension", "file_extension_target_websites",
    "block_download", "download_target_websites"
  ];

  var armedHere = false;
  // Stable per-tab id so Guard only clears prompt/file caches when the LAST Target tab closes.
  var siteTabToken = "";
  try {
    siteTabToken = sessionStorage.getItem("yp_raksha_tab") || "";
    if (!siteTabToken) {
      siteTabToken = "t_" + Math.random().toString(36).slice(2) + "_" + Date.now().toString(36);
      sessionStorage.setItem("yp_raksha_tab", siteTabToken);
    }
  } catch (_) {
    siteTabToken = "t_" + Math.random().toString(36).slice(2) + "_" + Date.now().toString(36);
  }

  var isTopFrame = true;
  try { isTopFrame = window.top === window; } catch (_) { isTopFrame = false; }

  function notifySiteSession(action, force) {
    if (!isExtensionValid()) return;
    // Only the tab's top frame owns the site session. Same-origin iframes share its
    // sessionStorage token, so an iframe being removed used to look like "last tab closed"
    // and wiped the host's upload verdicts / file bytes mid-compose.
    if (!isTopFrame) return;
    var host = String(location.hostname || "").toLowerCase();
    if (!host) return;
    var body = JSON.stringify({
      action: action || "close",
      host: host,
      tab: siteTabToken,
      force: !!force
    });
    withBase(function () {
      if (!base) return;
      guardFetch("/extension/site-session", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Browser-Guard-Extension": "1" },
        body: body,
        keepalive: true,
        timeoutMs: 2500
      }).catch(function () {});
    });
  }
  var pageBlocked = false;

  function policyMessage(res) {
    res = res || {};
    var msg = {
      source: "gateway-guard",
      nonce: guardNonce,
      type: "sync_rules",
      rules: Array.isArray(res.cached_rules) ? res.cached_rules : [],
      restricted_extensions: Array.isArray(res.cached_exts) ? res.cached_exts : [],
      file_extension_mode: res.file_extension_mode || "block_listed"
    };
    POLICY_KEYS.forEach(function (key) {
      if (key === "cached_rules" || key === "cached_exts" || key === "file_extension_mode") return;
      if (key === "enable_ollama_inspection" || key === "enforce_corporate_domains" || (key.indexOf("block_") === 0 && key.slice(-8) !== "_message")) {
        msg[key] = Boolean(res[key]);
      } else {
        msg[key] = res[key] || "";
      }
    });
    return msg;
  }

  // Policy reaches the page only while this frame is an armed Target Website.
  function postPolicyToPage() {
    if (!isExtensionValid() || !armedHere || !chrome.storage || !chrome.storage.local) return;
    try {
      chrome.storage.local.get(POLICY_KEYS, function (res) {
        if (!isExtensionValid() || !armedHere) return;
        window.postMessage(policyMessage(res), "*");
      });
    } catch (_) {}
  }

  // A site listed only under Upload / File type / Download must still arm the page hook.
  function controlListApplies(on, rawSites, monitoredSites) {
    if (!on || isServerHost(location.hostname)) return false;
    var raw = String(rawSites || "").trim();
    if (!raw || raw.toLowerCase() === "none") return false;
    if (raw.toUpperCase() === "ALL" || raw === "*") return hostMatches(location.hostname, monitoredSites || []);
    return hostInConfiguredSites(location.hostname, raw);
  }

  function disarmPage() {
    if (!armedHere) return;
    armedHere = false;
    // No site-session close here: disarm also runs on policy re-evaluation while the
    // tab stays open. Only a real pagehide (below) ends the session.
    window.postMessage({ source: "gateway-guard", nonce: guardNonce, type: "disarm" }, "*");
  }

  function evaluateSite(state) {
    if (!isExtensionValid()) return;
    state = state || {};
    // The agent may report its own loopback address; never let it replace the gateway domain.
    var storedHost = normalizeDomainHost(state.server_host);
    if (storedHost && !isLoopbackHost(storedHost)) serverHost = storedHost;
    if (isServerHost(location.hostname)) {
      disarmPage();
      return;
    }
    var blockedSites = Array.isArray(state.cached_blocked_sites) ? state.cached_blocked_sites : [];
    if (hostBlockedMatches(location.hostname, blockedSites)) {
      armedHere = false;
      if (!pageBlocked) {
        pageBlocked = true;
        renderBlockedPage(location.hostname);
      }
      return;
    }
    // If the page was previously blocked, but now it is UNBLOCKED:
    if (pageBlocked) {
      pageBlocked = false;
      releaseBlockedPage();
      try { purgeAiComposerDrafts(); } catch (_) {}
      location.reload();
      return;
    }
    var sites = Array.isArray(state.cached_sites) ? state.cached_sites : [];
    var isTarget = hostMatches(location.hostname, sites) || clipboardPolicyApplies() || dragDropPolicyApplies() || screenshotPolicyApplies() || corporatePolicyApplies() ||
      controlListApplies(state.block_upload, state.upload_target_websites, sites) ||
      controlListApplies(state.block_file_extension, state.file_extension_target_websites, sites) ||
      controlListApplies(state.block_download, state.download_target_websites, sites);
    if (!isTarget) {
      // Not a Target Website or Governance Policy site: stay passive.
      disarmPage();
      return;
    }
    if (armedHere) return;
    injectHook(function () {
      armedHere = true;
      window.postMessage({ source: "gateway-guard", nonce: guardNonce, type: "arm" }, "*");
      postPolicyToPage();
      // Wakes a sleeping background worker so its live link to the EXE is running.
      requestBackgroundSync();
      try { notifySiteSession("open"); } catch (_) {}
    });
  }

  // Tab/site closed or navigated away → wipe page caches + tell Guard (last tab clears MitM).
  try {
    window.addEventListener("pagehide", function (ev) {
      if (!armedHere) return;
      // persisted = page kept in back/forward cache, not really gone.
      if (ev && ev.persisted) return;
      try {
        window.postMessage({
          source: "gateway-guard",
          nonce: guardNonce,
          type: "clear_session_caches"
        }, "*");
      } catch (_) {}
      try { notifySiteSession("close"); } catch (_) {}
    });
  } catch (_) {}

  var lastSyncRequestAt = 0;
  function requestBackgroundSync() {
    if (!isExtensionValid()) return;
    var now = Date.now();
    if (now - lastSyncRequestAt < 2000) return; // Reduced from 5000ms → faster policy pickup
    lastSyncRequestAt = now;
    try {
      chrome.runtime.sendMessage({ type: "guard_sync_now" }, function () {
        try {
          if (!isExtensionValid() || chrome.runtime.lastError) return;
        } catch (_) {}
      });
    } catch (e) { }
  }

  function armIfMonitored() {
    if (!isExtensionValid() || !chrome.storage || !chrome.storage.local) return;
    try {
      chrome.storage.local.get(SITE_KEYS.concat(CLIPBOARD_KEYS), function (res) {
        if (!isExtensionValid()) return;
        res = res || {};
        if (Array.isArray(res.cached_sites)) {
          monitoredSitesForPolicy = res.cached_sites;
          applyClipboardPolicyState(res);
        } else {
          // First run, nothing cached yet: background fills storage and onChanged arms us.
          requestBackgroundSync();
        }
        evaluateSite(res);
      });
    } catch (_) {}
  }

  // All updates arrive through storage written by background.js.
  if (isExtensionValid() && chrome.storage && chrome.storage.onChanged) {
    try {
      chrome.storage.onChanged.addListener(function (changes, areaName) {
        if (!isExtensionValid() || areaName !== "local") return;
        var clipboardState = {};
        CLIPBOARD_KEYS.forEach(function (key) {
          if (changes[key]) clipboardState[key] = changes[key].newValue;
        });
        if (Object.keys(clipboardState).length) {
          clipboardState.cached_sites = clipboardState.cached_sites || monitoredSitesForPolicy;
          applyClipboardPolicyState(clipboardState);
        }
        var sitesChanged = SITE_KEYS.some(function (key) { return Boolean(changes[key]); });
        var clipChanged = CLIPBOARD_KEYS.some(function (key) { return Boolean(changes[key]); });
        if (sitesChanged || clipChanged) {
          // site check

          try {
            chrome.storage.local.get(SITE_KEYS.concat(CLIPBOARD_KEYS), function (res) {
              if (!isExtensionValid()) return;
              evaluateSite(res);
              if (armedHere && POLICY_KEYS.some(function (key) { return Boolean(changes[key]); })) postPolicyToPage();
            });
          } catch (_) {}
          return;
        }
        if (armedHere && POLICY_KEYS.some(function (key) { return Boolean(changes[key]); })) {
          postPolicyToPage();
        }
      });
    } catch (_) {}
  }

  window.addEventListener("focus", function () {
    if (!isExtensionValid()) return;
    // Always wake BG keepalive (even when already armed) so Guard silence clocks reset.
    requestBackgroundSync();
  });

  // On laptop wake/resume: tab becomes visible again → re-arm + force Guard ping/sync
  document.addEventListener("visibilitychange", function () {
    if (!isExtensionValid()) return;
    if (document.visibilityState === "visible") {
      lastSyncRequestAt = 0; // bypass throttle after sleep
      requestBackgroundSync();
      armIfMonitored();
    }
  });

  if (isExtensionValid() && chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener(function (msg) {
      if (!isExtensionValid()) return;
      if (msg && msg.type === "show_governance_notice") {
        window.postMessage({
          source: "gateway-guard",
          nonce: guardNonce,
          type: "show_bubble",
          title: msg.title || "Governance Policy",
          message: msg.message || "Action restricted by corporate security policy."
        }, "*");
      }
    });
  }


  // Text-only on purpose. page_hook already drops network telemetry (by REQUEST url) before it
  // asks; every message reaching here carries the PAGE url (msg.url = location.href), so a URL
  // test here silently dropped real prompts (no check, no Prompt Log) on any page whose address
  // contains /uc/, /lat/, /analytics ..., and the "ok"/"me"/"true" crumb test dropped real
  // one-word prompts. Never fail-open a typed prompt on those.
  function isTelemetryOrNoise(text) {
    if (!text) return false;
    var t = String(text).trim();
    if (!t) return false;
    var low = t.toLowerCase();
    if (low.startsWith("{") && t.length >= 40 && (
      low.includes('"app_name"') ||
      low.includes('"has_web_push') ||
      low.includes('"web_push_') ||
      low.includes('"is_dark_mode"') ||
      low.includes('"screen_height"') ||
      low.includes('"screen_width"') ||
      low.includes('"pixel_ratio"') ||
      low.includes('"notification_permission"') ||
      low.includes('"device_pixel_ratio"')
    )) {
      return true;
    }
    return false;
  }

  window.addEventListener("message", function (ev) {
    if (!isExtensionValid()) return;
    if (ev.source !== window || !ev.data || ev.data.source !== "gateway-guard-page") return;
    var msg = ev.data;
    // Verify anti-tamper nonce
    if (!msg.nonce || msg.nonce !== guardNonce) return;

    if (msg.type === "force_logout_cookies") {
      // Never forward page-supplied domain — attacker can spoof msg.domain after reading
      // dataset.guardNonce. Background uses sender.tab URL host only.
      try {
        chrome.runtime.sendMessage({
          type: "force_logout_cookies"
        }, function () {
          void (chrome.runtime && chrome.runtime.lastError);
        });
      } catch (_) {}
      return;
    }

    if (msg.type === "companion_hosts") {
      // Cross-host API/upload hosts seen on this Target tab. page_host is taken from
      // this frame's own location — never from the page message. Guard re-checks it.
      try {
        var compHosts = [];
        (Array.isArray(msg.hosts) ? msg.hosts : []).slice(0, 20).forEach(function (h) {
          var hn = String((h && h.host) || "").toLowerCase().slice(0, 200);
          var kd = String((h && h.kind) || "").slice(0, 8);
          if (/^[a-z0-9.-]+$/.test(hn)) compHosts.push({ host: hn, kind: kd });
        });
        if (!compHosts.length) return;
        withBase(function () {
          if (!base) return;
          guardFetch("/extension/companion-hosts", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Browser-Guard-Extension": "1" },
            body: JSON.stringify({
              page_host: String(location.hostname || "").toLowerCase(),
              hosts: compHosts
            })
          }).catch(function () {});
        });
      } catch (_) {}
      return;
    }

    if (msg.type === "file_progress") {
      function sendProg(files) {
        window.postMessage({
          source: "gateway-guard",
          nonce: guardNonce,
          type: "file_progress_result",
          id: msg.id || "",
          files: Array.isArray(files) ? files : []
        }, "*");
      }
      withBase(function () {
        if (!base) {
          sendProg([]);
          return;
        }
        guardFetch("/extension/file-progress", { method: "GET" })
          .then(function (r) { return r.json(); })
          .then(function (j) { sendProg((j && j.files) || []); })
          .catch(function () { sendProg([]); });
      });
      return;
    }

    if (msg.type === "authorize_ai_session") {
      function sendAuthResult(result) {
        window.postMessage({
          source: "gateway-guard",
          nonce: guardNonce,
          type: "session_authorization_result",
          id: msg.id,
          result: result || {
            decision: "block",
            reason_code: "FAIL_CLOSED_DISCONNECTED",
            message: "Corporate Domain Validation could not be verified. Sign-in blocked until Guard reconnects."
          }
        }, "*");
      }

      var authPayload = {
        action: "authorize_ai_session",
        provider: msg.provider || "",
        email_domain: msg.email_domain || "",
        user_email: msg.user_email || "",
        workspace_id: msg.workspace_id || "",
        page_url: msg.page_url || location.href,
        policy_version: msg.policy_version || 1
      };

      // Always report AI login email to Guard (Agents → Email → Secondary),
      // even when corporate domain enforcement is OFF / site not in target list.
      var enforceCorp = Boolean(corporatePolicy.enabled);
      var targetSites = String(corporatePolicy.targetSites || "").trim();
      var targetRestricted = Boolean(
        enforceCorp &&
        targetSites &&
        targetSites.toLowerCase() !== "none" &&
        (targetSites.toUpperCase() === "ALL" || targetSites === "*" || hostInConfiguredSites(location.hostname, targetSites))
      );

      function fallbackGatewayDirect() {
        if (!enforceCorp || !targetRestricted) {
          sendAuthResult({ decision: "allow", reason_code: enforceCorp ? "TARGET_NOT_RESTRICTED" : "POLICY_NOT_ENFORCED" });
          return;
        }
        var endpoints = [];
        if (serverHost) {
          endpoints.unshift("https://" + serverHost + "/api/browser-ai/session/authorize");
        }
        var idx = 0;
        function tryNext() {
          if (idx >= endpoints.length) {
            // Prefer fail-closed when we already know the email domain is unauthorized locally.
            var ed = String(msg.email_domain || "").trim().toLowerCase();
            var allowed = String(corporatePolicy.emailDomains || "").toLowerCase();
            var knownBad = ed && allowed && allowed.indexOf(ed) < 0 && allowed.indexOf("@" + ed) < 0;
            if (knownBad) {
              sendAuthResult({
                decision: "block",
                reason_code: "FAIL_CLOSED_DISCONNECTED",
                message: corporatePolicy.blockMessage || ("Corporate policy restricts personal accounts (@" + ed + ").")
              });
              return;
            }
            // Design: when Domain Validation is ON but EXE/gateway unreachable and we
            // cannot classify the email locally, fail-closed (block) — personal accounts
            // must not slip through while corporate enforcement is configured.
            sendAuthResult({
              decision: "block",
              reason_code: "FAIL_CLOSED_DISCONNECTED",
              message: corporatePolicy.blockMessage ||
                "Corporate Domain Validation could not be verified. Sign-in blocked until Guard reconnects."
            });
            return;
          }
          var ep = endpoints[idx++];
          fetch(ep, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(authPayload)
          })
            .then(function (r) {
              if (!r.ok) throw new Error("status " + r.status);
              return r.json();
            })
            .then(function (res) {
              if (res && res.decision) {
                sendAuthResult(res);
              } else {
                tryNext();
              }
            })
            .catch(function () {
              tryNext();
            });
        }
        tryNext();
      }

      withBase(function () {
        guardFetch("/extension/authorize_session", {
          method: "POST",
          body: JSON.stringify(authPayload)
        })
          .then(function (r) {
            if (!r.ok) throw new Error("agent endpoint " + r.status);
            return r.json();
          })
          .then(function (result) {
            if (!enforceCorp || !targetRestricted) {
              sendAuthResult({ decision: "allow", reason_code: enforceCorp ? "TARGET_NOT_RESTRICTED" : "POLICY_NOT_ENFORCED" });
              return;
            }
            if (result && result.decision) {
              sendAuthResult(result);
            } else {
              fallbackGatewayDirect();
            }
          })
          .catch(function () {
            fallbackGatewayDirect();
          });
      });
      return;
    }

    if (isTelemetryOrNoise(msg.prompt)) {
      window.postMessage({ source: "gateway-guard", nonce: guardNonce, type: "decision", id: msg.id, decision: { blocked: false, passthrough: true } }, "*");
      return;
    }

    var hasContent = Boolean(
      (msg.prompt && msg.prompt.trim()) ||
      (Array.isArray(msg.files) && msg.files.length) ||
      (Array.isArray(msg.upload_images) && msg.upload_images.length)
    );
    if (!hasContent) {
      window.postMessage({ source: "gateway-guard", nonce: guardNonce, type: "decision", id: msg.id, decision: { blocked: false, passthrough: true } }, "*");
      return;
    }

    // Governance actions (clipboard / drag / screenshot / download): never drop the log.
    // Each page_hook postMessage already carries a unique id per user attempt.

    // Prompt Logs: always prefer original text. Masked/redacted text is for site send only.
    var logOriginal = String(msg.original_prompt || "").trim();
    var logPrompt = String(msg.prompt || "").trim();
    if (logOriginal && (!logPrompt || /^\[REDACTED\]/i.test(logPrompt) || /X{3,}|\*{3,}/i.test(logPrompt))) {
      logPrompt = logOriginal;
    } else if (!logOriginal) {
      logOriginal = logPrompt;
    }
    // Never trust page-supplied host — spoofable after nonce read (cookie wipe already fixed).
    var tabHost = location.hostname || "";
    var checkPayload = {
      id: msg.id || "",
      eval_id: msg.id || msg.eval_id || "",
      host: tabHost,
      url: msg.url || location.href,
      prompt: logPrompt || msg.prompt || "",
      original_prompt: logOriginal || msg.original_prompt || msg.prompt || "",
      redacted_prompt: msg.redacted_prompt || "",
      action: msg.action || "",
      files: msg.files || [],
      upload_images: msg.upload_images || [],
      is_blocked: Boolean(msg.is_blocked),
      block_masked: Boolean(msg.block_masked),
      rule: msg.rule || "",
      blocked_reason: msg.blocked_reason || msg.rule || "",
      eval_only: Boolean(msg.eval_only),
      send_log: Boolean(msg.send_log),
      extract_only: Boolean(msg.extract_only),
      excluded_files: Array.isArray(msg.excluded_files) ? msg.excluded_files : [],
      excluded_verdict: msg.excluded_verdict || "",
      user_email: msg.user_email || "",
      browser: detectCurrentBrowser(),
      monitor: "browser",
      source: "extension"
    };

    // Record prompt check in chrome.storage.local (middle-box persistence)
    if (isExtensionValid() && chrome.storage && chrome.storage.local) {
      try {
        chrome.storage.local.set({
          last_prompt_check: {
            timestamp: Date.now(),
            host: checkPayload.host,
            // Never keep typed text in extension storage: it would outlive the page (old text
            // must not be recoverable after the site is reopened). Nothing reads this field.
            prompt_length: (checkPayload.prompt || "").length,
            file_count: checkPayload.files.length,
            image_count: checkPayload.upload_images.length
          }
        });
      } catch (_) {}
    }

    var reqHost = tabHost;
    function failClosedCheckDecision(hasFilesAttached) {
      if (hasFilesAttached) {
        return {
          blocked: true,
          action: "Verification Failed",
          message: "Security checking failed for attached file(s). Not allowed — start Guard EXE and re-attach.",
          rule: "File Verification Failed",
          violating_files: (checkPayload.files || []).map(function (f) { return (f && f.name) || ""; }).filter(Boolean),
          passthrough: false
        };
      }
      // Armed Target text: never fail-open when Guard EXE is unreachable.
      return {
        blocked: true,
        action: "Verification Failed",
        message: "Security check unavailable. Not allowed — start Guard EXE and try again.",
        rule: "Verification Failed",
        passthrough: false
      };
    }
    function doCheck() {
      withBase(function () {
        if (base) {
          var hasFiles = (checkPayload.files && checkPayload.files.length > 0) || (checkPayload.upload_images && checkPayload.upload_images.length > 0);
          // Agent returns local DLP instantly; keep headroom for file OCR / cold cache.
          // Files: 10 min ceiling (page_hook waits 12 min) then fail-closed — never hang forever.
          var GUARD_FILE_CHECK_TIMEOUT_MS = 10 * 60 * 1000;
          var checkTimeout = hasFiles ? GUARD_FILE_CHECK_TIMEOUT_MS : 35000;
          var checkBody;
          try {
            checkBody = JSON.stringify(checkPayload);
          } catch (stringifyErr) {
            // e.g. V8 string limit on a huge file: answer now (fail-closed) instead of leaving the page waiting.
            window.postMessage({ source: "gateway-guard", nonce: guardNonce, type: "decision", id: msg.id, decision: failClosedCheckDecision(hasFiles) }, "*");
            return;
          }
          guardFetch("/extension/check", {
            method: "POST",
            body: checkBody,
            timeoutMs: checkTimeout
          })
            .then(function (r) {
              return r.json();
            })
            .then(function (decision) {
              var dec = decision || { blocked: false };
              // Save EXE evaluation decision into chrome.storage.local
              if (isExtensionValid() && chrome.storage && chrome.storage.local) {
                try {
                  chrome.storage.local.set({
                    last_decision: {
                      timestamp: Date.now(),
                      host: checkPayload.host,
                      blocked: Boolean(dec.blocked),
                      action: dec.action || (dec.blocked ? "Blocked" : "Allowed"),
                      rule: dec.rule || "",
                      message: dec.message || ""
                    }
                  });
                } catch (_) {}
              }
              window.postMessage({ source: "gateway-guard", nonce: guardNonce, type: "decision", id: msg.id, decision: dec }, "*");
            })
            .catch(function (err) {
              // A timeout (AbortError) means the EXE is alive and already logs this check —
              // a direct backend row here would be a duplicate. Only a real "unreachable" writes the fallback row.
              if (serverHost && !(err && err.name === "AbortError")) {
                directInterceptFallback(checkPayload);
              }
              window.postMessage({ source: "gateway-guard", nonce: guardNonce, type: "decision", id: msg.id, decision: failClosedCheckDecision(hasFiles) }, "*");
            });
        } else if (serverHost) {
          directInterceptFallback(checkPayload);
          var hasFilesSrv = (checkPayload.files && checkPayload.files.length > 0) || (checkPayload.upload_images && checkPayload.upload_images.length > 0);
          window.postMessage({ source: "gateway-guard", nonce: guardNonce, type: "decision", id: msg.id, decision: failClosedCheckDecision(hasFilesSrv) }, "*");
        } else {
          var hasFilesNone = (checkPayload.files && checkPayload.files.length > 0) || (checkPayload.upload_images && checkPayload.upload_images.length > 0);
          window.postMessage({ source: "gateway-guard", nonce: guardNonce, type: "decision", id: msg.id, decision: failClosedCheckDecision(hasFilesNone) }, "*");
        }
      });
    }

    if (isExtensionValid() && chrome.storage && chrome.storage.local) {
      try {
        chrome.storage.local.get(["cached_blocked_sites"], function (res) {
          if (!isExtensionValid()) {
            doCheck();
            return;
          }
          var blockedList = (res && Array.isArray(res.cached_blocked_sites)) ? res.cached_blocked_sites : [];
          if (hostBlockedMatches(reqHost, blockedList)) {
            renderBlockedPage(reqHost);
            window.postMessage({
              source: "gateway-guard",
              nonce: guardNonce,
              type: "decision",
              id: msg.id,
              decision: {
                blocked: true,
                action: "Blocked",
                rule: "Site Blocked",
                message: "Access to this website is blocked by your organization's security policy."
              }
            }, "*");
            return;
          }
          doCheck();
        });
      } catch (_) {
        doCheck();
      }
    } else {
      doCheck();
    }
  });

  // ── Search Logs: attribute result clicks to the SERP query on THIS tab ──
  // Guard MitM used to fall back to the latest search session; older-tab clicks
  // then landed on the wrong row. Report the page query + destination before navigate.
  (function installSerpClickReporter() {
    // No hardcoded search-engine host list: a page counts as a SERP when its URL
    // carries a search query parameter (q, query, wd, ...). The "engine" is derived
    // from the page host itself (e.g. www.bing.com -> "Bing", google.co.in -> "Google").
    function hostBrand(host) {
      try {
        var root = getRootDomain(String(host || "").toLowerCase());
        return (root.split(".")[0] || "");
      } catch (_) { return ""; }
    }

    function isSearchEngineHost(host) {
      if (!host) return false;
      return !!serpQueryFromLocation();
    }

    function engineLabel(host) {
      var b = hostBrand(host);
      return b ? b.charAt(0).toUpperCase() + b.slice(1) : "";
    }

    function serpQueryFromLocation() {
      try {
        var u = new URL(location.href);
        var keys = ["q", "query", "as_q", "p", "text", "wd", "word", "k", "search"];
        for (var i = 0; i < keys.length; i++) {
          var v = (u.searchParams.get(keys[i]) || "").trim();
          if (!v) continue;
          if (/^https?:\/\//i.test(v)) continue;
          return v;
        }
      } catch (_) {}
      return "";
    }

    function isEngineClickWrapperPath(path) {
      path = String(path || "").toLowerCase();
      return (
        path.indexOf("/url") === 0 ||
        path.indexOf("/ck/") === 0 ||
        path.indexOf("/l/") === 0 ||
        path.indexOf("/go") === 0 ||
        path.indexOf("/redirect") === 0 ||
        path.indexOf("/out") === 0 ||
        path.indexOf("/click") === 0
      );
    }

    function unwrapResultUrl(href) {
      try {
        var u = new URL(href, location.href);
        var host = (u.hostname || "").toLowerCase();
        var path = (u.pathname || "").toLowerCase();
        // Generic redirect-wrapper unwrap: only for links that stay on the SERP's own
        // brand (e.g. /url?q=, /ck/a?u=, /l/?uddg=, /go/v1?url=) — never per-engine hosts.
        if (hostBrand(host) && hostBrand(host) === hostBrand(location.hostname) && isEngineClickWrapperPath(path)) {
          var keys = ["url", "u", "uddg", "q", "qurl", "r", "target", "to", "dest"];
          for (var ki = 0; ki < keys.length; ki++) {
            var wv = u.searchParams.get(keys[ki]) || "";
            if (!wv) continue;
            if (/^https?%3A/i.test(wv)) { try { wv = decodeURIComponent(wv); } catch (_) {} }
            if (wv.indexOf("//") === 0) wv = "https:" + wv;
            if (/^https?:\/\//i.test(wv)) return wv;
          }
        }
        return u.href;
      } catch (_) {
        return href || "";
      }
    }

    // Cloaked /go/... links often have no ?url= — pull real destination from the result card.
    function resolveCloakedDest(anchor, href) {
      try {
        var u = new URL(href || (anchor && anchor.href) || "", location.href);
        var path = (u.pathname || "").toLowerCase();
        if (path.indexOf("/go") !== 0) return "";
        var q = u.searchParams.get("url") || u.searchParams.get("u") || u.searchParams.get("target") || "";
        if (q) {
          try { q = decodeURIComponent(q); } catch (_) {}
          if (q.indexOf("//") === 0) q = "https:" + q;
          if (/^https?:\/\//i.test(q)) return q;
        }
        if (!anchor || !anchor.closest) return "";
        var card = anchor.closest("article, li, .snippet, [data-type], [class*='result'], [class*='snippet'], div");
        if (!card) return "";
        var cite = card.querySelector("cite, .url, [class*='cite'], [class*='site-url'], a[href^='http']:not([href*='" + String(location.hostname || "").replace(/[^a-z0-9.\-]/gi, "") + "'])");
        if (cite) {
          var raw = (cite.getAttribute("href") || cite.getAttribute("title") || cite.textContent || "").trim();
          raw = raw.split(/\s+/)[0].replace(/[.,;:]+$/, "");
          if (raw.indexOf("//") === 0) raw = "https:" + raw;
          if (raw && !/^https?:\/\//i.test(raw) && raw.indexOf(".") > 0) raw = "https://" + raw;
          if (/^https?:\/\//i.test(raw)) {
            var rawHost = "";
            try { rawHost = new URL(raw).hostname; } catch (_) {}
            if (rawHost && hostBrand(rawHost) !== hostBrand(location.hostname)) return raw;
          }
        }
        var dataH = anchor.getAttribute("data-href") || anchor.getAttribute("data-url") ||
          card.getAttribute("data-href") || card.getAttribute("data-url") || "";
        if (/^https?:\/\//i.test(dataH)) return dataH;
      } catch (_) {}
      return "";
    }

    function sameSearchHost(destHref) {
      try {
        var u = new URL(destHref, location.href);
        var path = (u.pathname || "").toLowerCase();
        // Cloaked engine redirects are real result clicks (same host as SERP).
        if (isEngineClickWrapperPath(path)) return false;
        var dh = (u.hostname || "").toLowerCase().replace(/^www\./, "");
        var sh = (location.hostname || "").toLowerCase().replace(/^www\./, "");
        if (!dh || !sh) return true;
        if (dh === sh) return true;
        // Stay-on-engine navigations (Images/News/settings) are not result clicks
        if (hostBrand(dh) && hostBrand(dh) === hostBrand(sh)) return true;
        return false;
      } catch (_) {
        return true;
      }
    }

    var lastSent = { key: "", ts: 0 };
    function reportSerpClick(href, anchor) {
      if (!isSearchEngineHost(location.hostname)) return;
      var query = serpQueryFromLocation();
      var dest = unwrapResultUrl(href);
      var fromDom = resolveCloakedDest(anchor, href);
      if (fromDom) dest = fromDom;
      if (!query || !dest || sameSearchHost(dest)) return;
      var key = query + "|" + dest;
      var now = Date.now();
      if (lastSent.key === key && now - lastSent.ts < 1500) return;
      lastSent = { key: key, ts: now };
      var hint = {
        query: query,
        clicked_url: dest,
        engine: engineLabel(location.hostname),
        serp_url: location.href,
        incognito: !!(typeof chrome !== "undefined" && chrome.extension && chrome.extension.inIncognitoContext)
      };
      function sendDirect() {
        if (!base) return;
        try {
          fetch(base + "/extension/search-click", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(hint),
            keepalive: true,
            credentials: "omit"
          }).catch(function () {});
        } catch (_) {}
      }
      // Brave Shields blocks web pages (and content scripts, which share the page
      // origin) from reaching 127.0.0.1. The background worker runs on the
      // extension origin with host_permissions, so it always gets through.
      try {
        if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage && chrome.runtime.id) {
          chrome.runtime.sendMessage({ type: "serp_click", hint: hint }, function (resp) {
            var err = chrome.runtime.lastError;
            if (err || !resp || !resp.ok) sendDirect();
          });
          return;
        }
      } catch (_) {}
      sendDirect();
    }

    function onSerpPointer(e) {
      try {
        if (!isSearchEngineHost(location.hostname)) return;
        // Left / middle click only — right-click (copy link) is not a visit.
        if (e && typeof e.button === "number" && e.button > 1) return;
        var t = e && e.target;
        if (!t || !t.closest) return;
        var a = t.closest("a[href]");
        if (!a || !a.href) return;
        reportSerpClick(a.href, a);
      } catch (_) {}
    }

    document.addEventListener("pointerdown", onSerpPointer, true);
    document.addEventListener("mousedown", onSerpPointer, true);
    document.addEventListener("click", onSerpPointer, true);
    document.addEventListener("auxclick", onSerpPointer, true);
  })();

  armIfMonitored();
  if (typeof setInterval !== "undefined") {
    setInterval(function () {
      if (!isExtensionValid()) {
        try {
          window.postMessage({ source: "gateway-guard", nonce: guardNonce, type: "disarm" }, "*");
        } catch (_) {}
      }
    }, 1500);
  }
})();
