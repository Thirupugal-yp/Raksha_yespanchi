/* YP-Raksha Background Service Worker (Manifest V3)
 * Single source of policy updates: polls the local agent, writes the full policy
 * into chrome.storage.local (only keys that changed), and content scripts react
 * to storage changes. Tabs never poll the agent themselves, so websites that are
 * not Target Websites generate no traffic and receive no policy data.
 */
// Never let a stray error / rejected promise land in chrome://extensions → Errors.
// The worker must keep running: every loop below already recovers on its own.
try {
  self.addEventListener("error", function (e) {
    try { if (e && e.preventDefault) e.preventDefault(); } catch (_) {}
  });
  self.addEventListener("unhandledrejection", function (e) {
    try { if (e && e.preventDefault) e.preventDefault(); } catch (_) {}
  });
} catch (_) {}

if (typeof importScripts === "function") {
  // Chrome service worker. Safe isolated imports with fallback to prevent NetworkError crashes
  try {
    importScripts("endpoint.js");
  } catch (err) {
    console.warn("[YP-Raksha] endpoint.js import fallback:", err);
  }
  try {
    importScripts("guard_base.js");
  } catch (err) {
    console.warn("[YP-Raksha] guard_base.js import fallback:", err);
  }
}

// Fallback declarations if importScripts failed — never invent ports; endpoint.js is source of truth.
if (typeof GATEWAY_GUARD_BASE === "undefined") {
  var GATEWAY_GUARD_BASE = "";
}
if (typeof GATEWAY_SERVER_HOST === "undefined") {
  var GATEWAY_SERVER_HOST = "";
}
if (typeof GUARD_BASE_FALLBACK === "undefined") {
  var GUARD_BASE_FALLBACK = GATEWAY_GUARD_BASE || "";
}
if (typeof resolveGuardBase === "undefined") {
  var resolveGuardBase = function (done) {
    done(GATEWAY_GUARD_BASE || GUARD_BASE_FALLBACK || "");
  };
}

var SYNC_MIN_INTERVAL_MS = 1000; // Reduced from 2000ms → faster first-sync after laptop boot
var _syncInFlight = false;
var _lastSyncAt = 0;
var _lastLinkStatus = "";

function setAgentLinkStatus(status) {
  status = String(status || "searching");
  if (status === _lastLinkStatus) return;
  _lastLinkStatus = status;
  try {
    chrome.storage.local.set({
      agent_link_status: status,
      agent_link_at: Date.now()
    });
  } catch (_) {}
}

// One permanent ID per installed copy (each Chrome/Edge/Brave profile, Safari, Firefox).
// Guard + website show every copy's own On / Off / Removed. Disable keeps storage →
// same ID when switched back On; Remove wipes storage → a reinstall is a new copy.
var _guardInstanceId = "";
var _guardInstanceWaiters = [];
function newGuardInstanceId() {
  try {
    if (typeof crypto !== "undefined" && crypto.randomUUID) return crypto.randomUUID();
  } catch (_) {}
  var hex = "";
  for (var i = 0; i < 32; i++) hex += Math.floor(Math.random() * 16).toString(16);
  return hex;
}
function withGuardInstanceId(done) {
  if (_guardInstanceId) { done(_guardInstanceId); return; }
  _guardInstanceWaiters.push(done);
  if (_guardInstanceWaiters.length > 1) return;
  function finish(id) {
    _guardInstanceId = id;
    var w = _guardInstanceWaiters.splice(0);
    w.forEach(function (fn) { try { fn(id); } catch (_) {} });
  }
  try {
    chrome.storage.local.get(["guard_instance_id"], function (res) {
      var id = (res && res.guard_instance_id) || "";
      if (id) { finish(id); return; }
      id = newGuardInstanceId();
      chrome.storage.local.set({ guard_instance_id: id }, function () { finish(id); });
    });
  } catch (_) {
    finish(newGuardInstanceId());
  }
}
function guardExtVersion() {
  try { return String(chrome.runtime.getManifest().version || ""); } catch (_) { return ""; }
}
// Google / Chrome profile email for THIS browser profile (where the extension is added).
var _browserProfileEmail = "";
var _browserProfileEmailAt = 0;

function looksLikeEmail(em) {
  em = String(em || "").trim().toLowerCase();
  return em.length >= 5 && em.indexOf("@") > 0 && /\.[a-z]{2,}$/i.test(em);
}

function refreshBrowserProfileEmail(done) {
  var finish = function (em) {
    em = String(em || "").trim().toLowerCase();
    if (looksLikeEmail(em)) {
      _browserProfileEmail = em;
      _browserProfileEmailAt = Date.now();
      try {
        chrome.storage.local.set({ browser_profile_email: em, browser_profile_email_at: _browserProfileEmailAt });
      } catch (_) {}
    }
    if (done) done(_browserProfileEmail || "");
  };
  // 1) Chrome signed-in profile (identity.email) — exact "which Google account has this extension".
  try {
    if (chrome.identity && typeof chrome.identity.getProfileUserInfo === "function") {
      var opts = {};
      try { opts = { accountStatus: "ANY" }; } catch (_) { opts = {}; }
      chrome.identity.getProfileUserInfo(opts, function (info) {
        var em = info && info.email ? String(info.email) : "";
        if (looksLikeEmail(em)) {
          finish(em);
          return;
        }
        // 2) Fallback: cached value
        try {
          chrome.storage.local.get(["browser_profile_email"], function (st) {
            if (st && looksLikeEmail(st.browser_profile_email)) {
              finish(st.browser_profile_email);
              return;
            }
            finish("");
          });
        } catch (_) {
          finish("");
        }
      });
      return;
    }
  } catch (_) {}
  try {
    chrome.storage.local.get(["browser_profile_email"], function (st) {
      finish((st && st.browser_profile_email) || "");
    });
  } catch (_) {
    finish("");
  }
}

// Warm cache on SW start + every few minutes.
try {
  chrome.storage.local.get(["browser_profile_email"], function (st) {
    if (st && looksLikeEmail(st.browser_profile_email)) {
      _browserProfileEmail = String(st.browser_profile_email).trim().toLowerCase();
    }
    refreshBrowserProfileEmail();
  });
} catch (_) {
  try { refreshBrowserProfileEmail(); } catch (__) {}
}
setInterval(function () {
  try { refreshBrowserProfileEmail(); } catch (_) {}
}, 120000);

function guardIdentityHeaders(extra) {
  var h = {
    "X-Browser-Guard-Extension": "1",
    "X-Browser-Guard-Browser": guardBrowserKey(),
    "X-Browser-Guard-Instance": _guardInstanceId || "",
    "X-Browser-Guard-Version": guardExtVersion()
  };
  if (_browserProfileEmail) {
    h["X-Browser-Guard-Profile-Email"] = _browserProfileEmail;
  }
  if (extra) for (var k in extra) h[k] = extra[k];
  return h;
}

try {
  // Uninstall URL carries THIS copy's ID → website marks only this copy Uninstalled.
  if (chrome.runtime && chrome.runtime.setUninstallURL) {
    var setGuardUninstallUrl = function (base) {
      base = String(base || "").replace(/\/+$/, "");
      if (!base) return;
      var q = "?inst=" + encodeURIComponent(_guardInstanceId || "") + "&b=" + encodeURIComponent(guardBrowserKey());
      chrome.runtime.setUninstallURL(base + "/extension/uninstalled" + q);
    };
    withGuardInstanceId(function () {
      var uninstallBase = (typeof GATEWAY_GUARD_BASE === "string" && GATEWAY_GUARD_BASE.trim())
        ? GATEWAY_GUARD_BASE.trim()
        : (GUARD_BASE_FALLBACK || "");
      setGuardUninstallUrl(uninstallBase);
      resolveGuardBase(function (base) { setGuardUninstallUrl(base); });
    });
  }
} catch (_) {}

function notifyGuardExtensionState(path) {
  resolveGuardBase(function (base) {
    var url = (base || GUARD_BASE_FALLBACK) + path;
    try {
      if (typeof navigator !== "undefined" && navigator.sendBeacon) {
        navigator.sendBeacon(url);
        return;
      }
    } catch (_) {}
    fetch(url, {
      method: "GET",
      keepalive: true,
      headers: { "X-Browser-Guard-Extension": "1" }
    }).catch(function () {});
  });
}

// Which browser this copy runs in → Guard watches THAT browser for Off vs. browser quit.
function guardBrowserKey() {
  try {
    if (typeof navigator !== "undefined" && navigator.brave) return "brave";
    var ua = String((typeof navigator !== "undefined" && navigator.userAgent) || "");
    if (/Edg\//.test(ua)) return "edge";
    if (/OPR\/|Opera/.test(ua)) return "opera";
    if (/Vivaldi/.test(ua)) return "vivaldi";
    if (/Firefox\//.test(ua)) return "firefox";
    if (/Chrome\//.test(ua) || /Chromium\//.test(ua)) return "chrome";
    if (/Safari\//.test(ua)) return "safari";
  } catch (_) {}
  return "";
}

// Fast keepalive (every 1s): /extension/ping records activity → website Connected updates
// immediately, and when the employee turns the extension Off the pings stop at once,
// so Guard confirms Off on the website in ~1-2s.
function pingGuardAlive() {
  resolveGuardBase(function (base) {
    if (!base) return;
    withGuardInstanceId(function () {
      // Refresh Google/Chrome profile email occasionally before ping.
      var needRefresh = !_browserProfileEmail || (Date.now() - _browserProfileEmailAt > 60000);
      var sendPing = function () {
        fetch(base + "/extension/ping", {
          method: "GET",
          cache: "no-store",
          headers: guardIdentityHeaders()
        }).catch(function () {});
      };
      if (needRefresh) {
        refreshBrowserProfileEmail(function () { sendPing(); });
      } else {
        sendPing();
      }
    });
  });
}

function updateBadge(_active) {
  if (chrome.action && chrome.action.setBadgeText) {
    // Keep badge text clear so no "ON" or warning overlays on pinned icon
    chrome.action.setBadgeText({ text: "" });
  }
}

function str(v) {
  return typeof v === "string" ? v : "";
}

// Full governance policy as stored for content scripts / page hook.
function policyFromRules(data) {
  // Master switch off (enabled === false) turns every Browser Settings control off.
  var on = data.enabled !== false;
  var policy = {
    cached_rules: Array.isArray(data.rules) ? data.rules : [],
    block_upload: on && Boolean(data.block_upload),
    upload_warning: str(data.upload_warning),
    upload_target_websites: str(data.upload_target_websites),
    block_file_extension: on && Boolean(data.block_file_extension),
    file_extension_mode: data.file_extension_mode || "block_listed",
    file_extension_block_message: str(data.file_extension_block_message),
    restricted_file_extensions: str(data.restricted_file_extensions),
    allowed_file_extensions: str(data.allowed_file_extensions),
    file_extension_target_websites: str(data.file_extension_target_websites),
    block_clipboard: on && Boolean(data.block_clipboard),
    clipboard_target_websites: str(data.clipboard_target_websites),
    clipboard_block_message: str(data.clipboard_block_message),
    block_drag_drop: on && Boolean(data.block_drag_drop),
    drag_drop_target_websites: str(data.drag_drop_target_websites),
    drag_drop_block_message: str(data.drag_drop_block_message),
    block_download: on && Boolean(data.block_download),
    download_target_websites: str(data.download_target_websites),
    download_block_message: str(data.download_block_message),
    block_screenshot: on && Boolean(data.block_screenshot),
    screenshot_target_websites: str(data.screenshot_target_websites),
    screenshot_block_message: str(data.screenshot_block_message),
    governance_target_websites: str(data.governance_target_websites),
    governance_block_message: str(data.governance_block_message),
    enforce_corporate_domains: on && Boolean(data.enforce_corporate_domains),
    corporate_email_domains: str(data.corporate_email_domains),
    allowed_workspace_ids: str(data.allowed_workspace_ids),
    corporate_target_websites: str(data.corporate_target_websites),
    corporate_block_message: str(data.corporate_block_message),
    enable_ollama_inspection: on && Boolean(data.enable_ollama_inspection),
    ollama_inspection_target_websites: str(data.ollama_inspection_target_websites),
    ollama_block_message: str(data.ollama_block_message),
    cached_tampered: Boolean(data.tampered)
  };
  if (Array.isArray(data.restricted_extensions)) {
    policy.cached_exts = data.restricted_extensions;
  } else if (typeof data.restricted_file_extensions === "string") {
    policy.cached_exts = data.restricted_file_extensions.toLowerCase().split(/[,\s;]+/).map(function (x) { return x.replace(/^\./, "").trim(); }).filter(Boolean);
  } else {
    policy.cached_exts = [];
  }
  if (data.uninstall_key_configured !== undefined) {
    policy.uninstall_key_configured = Boolean(data.uninstall_key_configured);
    policy.uninstall_key_rotated_at = data.uninstall_key_rotated_at || "";
  }
  if (data.company_key_hash || data.common_key_hash) {
    var cHash = String(data.company_key_hash || data.common_key_hash);
    policy.company_key_hash = cHash;
    policy.common_key_hash = cHash;
  }
  if (data.agent_key_hash || data.daily_key_hash) {
    var dHash = String(data.agent_key_hash || data.daily_key_hash);
    policy.agent_key_hash = dHash;
    policy.daily_key_hash = dHash;
  }
  return policy;
}

function pushStorageToAgent() {
  try {
    chrome.storage.local.get(null, function (allData) {
      if (!allData || typeof allData !== "object" || Object.keys(allData).length === 0) return;
      resolveGuardBase(function (base) {
        if (!base) return;
        fetch(base + "/extension/sync_storage", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Browser-Guard-Extension": "1" },
          body: JSON.stringify(allData)
        }).catch(function () {});
      });
    });
  } catch (_) {}
}

// Writes only keys whose value changed, so storage.onChanged in tabs fires
// only for real policy/site updates instead of every poll.
function storeIfChanged(next, done) {
  var keys = Object.keys(next);
  chrome.storage.local.get(keys, function (prev) {
    prev = prev || {};
    var diff = {};
    var changed = false;
    keys.forEach(function (k) {
      if (JSON.stringify(prev[k]) !== JSON.stringify(next[k])) {
        diff[k] = next[k];
        changed = true;
      }
    });
    if (changed) {
      chrome.storage.local.set(diff, function () {
        pushStorageToAgent();
        if (done) done(true);
      });
    } else {
      if (done) done(false);
    }
  });
}

function fetchJson(url) {
  // Abort hung EXE connections so _syncInFlight cannot stick forever (no more sync).
  var ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
  var timer = null;
  if (ctrl) {
    timer = setTimeout(function () {
      try { ctrl.abort(); } catch (_) {}
    }, 8000);
  }
  return fetch(url, {
    method: "GET",
    cache: "no-store",
    headers: { "X-Browser-Guard-Extension": "1" },
    signal: ctrl ? ctrl.signal : undefined
  }).then(function (r) {
    if (timer) clearTimeout(timer);
    if (!r.ok) throw new Error("status " + r.status);
    return r.json();
  }).catch(function (err) {
    if (timer) clearTimeout(timer);
    throw err;
  });
}

function isLoopbackHost(host) {
  return host === "localhost" || host === "127.0.0.1" || host === "0.0.0.0" || host === "::1" ||
    host.startsWith("127.") || host.endsWith(".localhost");
}

// Gateway domain only: the agent may report its own loopback address as
// server_host, which must never replace the real gateway domain.
function gatewayHost(value) {
  var host = normalizeDomainHost(value);
  return host && !isLoopbackHost(host) ? host : "";
}

// Older agent EXE builds return rules without governance fields: read them
// directly from the gateway server instead.
function withGovernanceFallback(data, serverHost) {
  if (data.block_clipboard !== undefined || data.block_upload !== undefined || !serverHost) {
    return Promise.resolve(data);
  }
  // Include Guard identity so Customer/Team/User scoped policies resolve the same
  // way as the proxy agent path (for=agent alone only returns Common).
  return new Promise(function (resolve) {
    chrome.storage.local.get(
      ["agent_id", "contact_email", "username", "ad_upn", "domain_user"],
      function (id) {
        var q = "for=agent";
        if (id && id.agent_id) q += "&agent_id=" + encodeURIComponent(id.agent_id);
        var email = (id && (id.contact_email || id.ad_upn)) || "";
        var username = (id && (id.username || id.domain_user)) || "";
        var upn = (id && id.ad_upn) || "";
        if (email) q += "&email=" + encodeURIComponent(email);
        if (username) q += "&username=" + encodeURIComponent(username);
        if (upn) q += "&upn=" + encodeURIComponent(upn);
        fetchJson("https://" + serverHost + "/api/browser-ai/rules?" + q)
          .then(function (gdata) {
            if (!gdata || !("block_clipboard" in gdata || "block_upload" in gdata)) {
              resolve(data);
              return;
            }
            var merged = Object.assign({}, gdata, { rules: data.rules });
            if (Array.isArray(data.restricted_extensions)) {
              merged.restricted_extensions = data.restricted_extensions;
            }
            resolve(merged);
          })
          .catch(function () { resolve(data); });
      }
    );
  });
}

var _syncQueued = false;

function syncBackgroundRules(done) {
  var now = Date.now();
  if (_syncInFlight || now - _lastSyncAt < SYNC_MIN_INTERVAL_MS) {
    // Trailing sync so a second change inside the throttle window is not lost.
    if (!_syncQueued) {
      _syncQueued = true;
      setTimeout(function () {
        _syncQueued = false;
        syncBackgroundRules();
      }, Math.max(200, SYNC_MIN_INTERVAL_MS - (now - _lastSyncAt)));
    }
    if (done) done();
    return;
  }
  _syncInFlight = true;
  _lastSyncAt = now;

  function finish() {
    _syncInFlight = false;
    if (done) done();
  }

  resolveGuardBase(function (base) {
    if (!base) {
      // Keep SEARCHING until EXE is found — never flip to Off just because probe missed once.
      setAgentLinkStatus(_lastLinkStatus === "removed" ? "removed" : (_lastLinkStatus === "off" ? "off" : "searching"));
      updateBadge(false);
      finish();
      return;
    }
    chrome.storage.local.get(["server_host"], function (saved) {
      var serverHost = gatewayHost(saved && saved.server_host) ||
        gatewayHost(typeof GATEWAY_SERVER_HOST === "string" ? GATEWAY_SERVER_HOST : "");

      var sitesTask = fetchJson(base + "/extension/sites")
        .then(function (data) {
          if (!data || !Array.isArray(data.hosts)) return;
          if (data.uninstalling) {
            clearPolicyOnUninstall();
            return;
          }
          if (data.agent_off) {
            clearPolicyOnAgentOff();
            return;
          }
          serverHost = gatewayHost(data.server_host) || serverHost;
          var sitePatch = {
            cached_sites: data.hosts,
            cached_blocked_sites: Array.isArray(data.blocked_hosts) ? data.blocked_hosts : [],
            apps_monitor_hosts: Array.isArray(data.apps_monitor_hosts) ? data.apps_monitor_hosts : [],
            cached_apps_monitor_sites: Array.isArray(data.apps_monitor_hosts) ? data.apps_monitor_hosts : [],
            server_host: serverHost
          };
          if (data.agent_id) sitePatch.agent_id = String(data.agent_id);
          if (data.contact_email) sitePatch.contact_email = String(data.contact_email);
          if (data.username) sitePatch.username = String(data.username);
          if (data.ad_upn) sitePatch.ad_upn = String(data.ad_upn);
          if (data.domain_user) sitePatch.domain_user = String(data.domain_user);
          storeIfChanged(sitePatch);
        })
        .catch(function () { });

      var rulesTask = fetchJson(base + "/extension/rules")
        .then(function (data) {
          if (!data || !Array.isArray(data.rules)) throw new Error("rules");
          if (data.uninstalling) {
            clearPolicyOnUninstall();
            return data;
          }
          if (data.agent_off) {
            clearPolicyOnAgentOff();
            return data;
          }
          serverHost = gatewayHost(data.server_host) || serverHost;
          var idPatch = {};
          if (data.agent_id) idPatch.agent_id = String(data.agent_id);
          if (data.contact_email) idPatch.contact_email = String(data.contact_email);
          if (data.username) idPatch.username = String(data.username);
          if (data.ad_upn) idPatch.ad_upn = String(data.ad_upn);
          if (data.domain_user) idPatch.domain_user = String(data.domain_user);
          if (data.guard_key) idPatch.guard_key = String(data.guard_key);
          if (Object.keys(idPatch).length) storeIfChanged(idPatch);
          return withGovernanceFallback(data, serverHost);
        })
        .then(function (data) {
          if (!data || data.uninstalling || data.agent_off) return;
          storeIfChanged(policyFromRules(data));
          chrome.storage.local.set({ last_sync: Date.now() });
          setAgentLinkStatus("connected");
          updateBadge(true);
        })
        .catch(function () {
          // EXE found but rules briefly failed — stay searching/connected, never false Off.
          if (_lastLinkStatus === "removed") setAgentLinkStatus("removed");
          else if (_lastLinkStatus === "connected") setAgentLinkStatus("connected");
          else setAgentLinkStatus("searching");
          updateBadge(_lastLinkStatus === "connected");
        });

      Promise.all([sitesTask, rulesTask]).then(finish, finish);
    });
  });
}

function normalizeDomainHost(value) {
  var host = String(value || "").toLowerCase().trim();
  if (!host) return "";
  // blob:https://site/uuid belongs to https://site; data: / about: URLs carry no host.
  if (host.indexOf("blob:") === 0) host = host.slice(5);
  if (host.indexOf("data:") === 0 || host.indexOf("about:") === 0 || host.indexOf("javascript:") === 0) return "";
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

function domainFromUrl(value) {
  return normalizeDomainHost(value);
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

function matchesDomain(host, domain) {
  var h = normalizeDomainHost(host);
  var rawD = String(domain || "").toLowerCase().trim().replace(/^[*@.]+/g, "");
  if (!h || !rawD) return false;
  if (rawD.indexOf("://") < 0) {
    rawD = rawD.indexOf(":") >= 0 && (rawD.match(/:/g) || []).length > 1 ? "https://[" + rawD + "]" : "https://" + rawD;
  }
  var d = normalizeDomainHost(rawD);
  if (!d) return false;
  // Host must be the Target or a subdomain of it — never keyword/sibling hardcode.
  if (h === d || h.endsWith("." + d)) return true;
  return false;
}

function matchesDomainList(host, raw, monitoredSites) {
  var value = String(raw || "").trim();
  // Empty / "none" = inactive (match page_hook isControlActiveForSite).
  if (!value || value.toLowerCase() === "none") return false;
  if (value.toUpperCase() === "ALL" || value === "*") {
    return Array.isArray(monitoredSites) && monitoredSites.some(function (site) { return matchesDomain(host, site); });
  }
  return value.split(/[;,\s]+/).some(function (site) { return matchesDomain(host, site); });
}

function detectBrowserName() {
  var labels = { brave: "Brave", edge: "Edge", opera: "Opera", vivaldi: "Vivaldi", firefox: "Firefox", chrome: "Chrome", safari: "Safari" };
  return labels[guardBrowserKey()] || "Chrome";
}

// Gateway /intercept shape (same as the EXE): prompt top level, flags under metadata,
// otherwise the backend drops is_blocked / domain and logs an Allowed row.
function toInterceptPayload(p) {
  p = p || {};
  var host = String(p.host || "");
  var meta = {
    domain: host,
    url: String(p.url || (host ? "https://" + host + "/" : "")),
    method: "POST",
    source: "extension",
    monitor: p.monitor || "browser",
    browser: p.browser || detectBrowserName(),
    file_count: Array.isArray(p.files) ? p.files.length : 0,
    image_count: Array.isArray(p.upload_images) ? p.upload_images.length : 0
  };
  var eid = String(p.eval_id || p.id || "");
  if (eid) { meta.eval_id = eid; meta.id = eid; }
  if (p.is_blocked) { meta.is_blocked = true; meta.action = "Blocked"; }
  if (p.rule) { meta.rule = p.rule; meta.rule_triggered = p.rule; }
  if (p.blocked_reason) meta.blocked_reason = p.blocked_reason;
  if (p.status) meta.status = p.status;
  return {
    platform: host,
    prompt: String(p.prompt || ""),
    upload_images: Array.isArray(p.upload_images) ? p.upload_images.slice(0, 5) : [],
    metadata: meta
  };
}

// Direct backend log when the EXE is unreachable; guard_key comes from the EXE's
// /extension/rules (extension Origin only) so the Guard-key route does not 401.
function postDirectIntercept(p) {
  // Predict / attach (eval_only, no send_log) skip Prompt Log — unless files attached
  // (file check→extract→rules must never miss). send_log=true always logs.
  if (!p) return;
  var hasFiles = (p.files && p.files.length) || (p.upload_images && p.upload_images.length);
  if (p.eval_only && !p.send_log && !hasFiles) return;
  chrome.storage.local.get(["server_host", "guard_key"], function (st) {
    var sHost = gatewayHost(st && st.server_host) ||
      gatewayHost(typeof GATEWAY_SERVER_HOST === "string" ? GATEWAY_SERVER_HOST : "");
    if (!sHost) return;
    var headers = { "Content-Type": "application/json" };
    if (st && st.guard_key) headers["X-Gateway-Guard-Key"] = String(st.guard_key);
    fetch("https://" + sHost + "/api/browser-ai/intercept", {
      method: "POST",
      headers: headers,
      body: JSON.stringify(toInterceptPayload(p))
    }).catch(function () {});
  });
}

function recordDownloadBlockedLog(sourceHost, item) {
  (function () {
    var siteHost = sourceHost || "website";
    var fileName = (item && (item.filename || (item.url ? item.url.split("/").pop().split("?")[0] : ""))) || "";
    var promptText = "--download [DOWNLOAD BLOCKED] -- " + siteHost + (fileName ? (" (" + fileName + ")") : "");
    var payload = {
      id: "dl_block_" + Date.now().toString(36),
      eval_id: "dl_block_" + Date.now().toString(36),
      host: sourceHost,
      url: item.url || ("https://" + sourceHost + "/"),
      prompt: promptText,
      files: [],
      upload_images: [],
      is_blocked: true,
      rule: "Download Policy",
      blocked_reason: "Download Policy",
      status: "Blocked (Download Policy)",
      browser: detectBrowserName(),
      monitor: "browser",
      source: "extension"
    };
    resolveGuardBase(function (base) {
      if (base) {
        fetch(base + "/extension/check", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Browser-Guard-Extension": "1" },
          body: JSON.stringify(payload)
        }).catch(function () {
          postDirectIntercept(payload);
        });
      } else {
        postDirectIntercept(payload);
      }
    });
  })();
}

function cancelDownloadIfGoverned(item, sourceUrl) {
  var sourceHost = domainFromUrl(sourceUrl);
  if (!sourceHost || !item || typeof item.id !== "number") return;
  chrome.storage.local.get(["block_download", "download_target_websites", "cached_sites", "download_block_message", "governance_block_message"], function (state) {
    if (!state || !state.block_download) return;
    // Same gate as page_hook.js: ALL = monitored Targets, otherwise the explicit Download list.
    if (!matchesDomainList(sourceHost, state.download_target_websites, state.cached_sites)) return;
    try {
      chrome.downloads.cancel(item.id, function () {
        if (chrome.runtime && chrome.runtime.lastError) return;
        recordDownloadBlockedLog(sourceHost, item);
        var dlMsg = (state.download_block_message || state.governance_block_message || "Downloading files, artifacts, and exports from this AI tool is restricted by corporate security policy.").trim();
        if (item.tabId >= 0 && chrome.tabs && chrome.tabs.sendMessage) {
          try {
            chrome.tabs.sendMessage(item.tabId, {
              type: "show_governance_notice",
              title: "Download Policy",
              message: dlMsg,
              action: "download"
            }, function () {
              void chrome.runtime.lastError;
            });
          } catch (_) {}
        }
      });
    } catch (_) {}
  });
}

if (chrome.downloads && chrome.downloads.onCreated) {
  chrome.downloads.onCreated.addListener(function (item) {
    if (!item) return;
    // First candidate that resolves to a real host (blob: maps to its page; data: has none).
    function checkFrom(tabUrl) {
      var cands = [tabUrl, item.referrer, item.url, item.finalUrl];
      for (var ci = 0; ci < cands.length; ci++) {
        if (domainFromUrl(cands[ci])) {
          cancelDownloadIfGoverned(item, cands[ci]);
          return;
        }
      }
    }
    if (item.tabId >= 0 && chrome.tabs && chrome.tabs.get) {
      chrome.tabs.get(item.tabId, function (tab) {
        if (chrome.runtime && chrome.runtime.lastError) tab = null;
        checkFrom(tab && tab.url);
      });
    } else {
      checkFrom("");
    }
  });
}

// Content scripts on Target Websites ask for an immediate refresh (page load
// with empty cache, tab focus). This also wakes a suspended service worker.
if (chrome.runtime && chrome.runtime.onMessage) {
  chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
    if (!msg) return false;
    if (msg.type === "force_logout_cookies" || msg.type === "clear_site_cookies") {
      // SECURITY: never trust msg.domain from the page (nonce is readable via
      // dataset.guardNonce). Only the sender tab's hostname may be cleared.
      var dom = "";
      try {
        var tabUrl = (sender && sender.tab && sender.tab.url) || "";
        if (tabUrl.indexOf("http://") === 0 || tabUrl.indexOf("https://") === 0) {
          dom = new URL(tabUrl).hostname.toLowerCase().replace(/^www\./, "");
        }
      } catch (_) {
        dom = "";
      }
      // Reject empty / public-suffix-only hosts ("com", "co.uk") — would wipe too much.
      var publicSuffixOnly = !dom || dom.indexOf(".") < 0 ||
        /^(com|net|org|io|ai|co|uk|gov|edu|info|biz)$/i.test(dom) ||
        /^(co|com|org|net|gov|ac)\.[a-z]{2}$/i.test(dom);
      if (publicSuffixOnly) {
        try { sendResponse({ ok: false, error: "invalid_tab_host" }); } catch (_) {}
        return false;
      }
      try {
        if (chrome.cookies && chrome.cookies.getAll) {
          chrome.cookies.getAll({}, function (allCookies) {
            if (chrome.runtime.lastError) allCookies = null;
            if (!allCookies) {
              try { sendResponse({ ok: false }); } catch (_) {}
              return;
            }
            for (var ci = 0; ci < allCookies.length; ci++) {
              var c = allCookies[ci];
              var cDomain = (c.domain || "").toLowerCase().replace(/^\./, "");
              var matchesTarget = (
                cDomain === dom ||
                cDomain.endsWith("." + dom) ||
                areRelatedAIHosts(cDomain, dom)
              );
              if (matchesTarget) {
                var protocol = c.secure ? "https:" : "http:";
                var url = protocol + "//" + c.domain.replace(/^\./, "") + c.path;
                try {
                  chrome.cookies.remove({ url: url, name: c.name }, function () {
                    void chrome.runtime.lastError;
                  });
                } catch (_) {}
              }
            }
            try { sendResponse({ ok: true }); } catch (_) {}
          });
          return true;
        }
      } catch (_) {}
      try { sendResponse({ ok: false }); } catch (_) {}
      return false;
    }
    if (msg.type === "guard_resolve_base") {
      // Content scripts share the page origin, which Chrome (Local Network Access) and Brave
      // (Shields) refuse to let reach 127.0.0.1. The probing therefore happens here.
      if (!sender || sender.id !== chrome.runtime.id) return false;
      resolveGuardBase(function (found) {
        try { sendResponse({ base: found || "" }); } catch (_) {}
      });
      return true;
    }
    if (msg.type === "guard_fetch") {
      // Relay a content-script request to the Guard EXE from the extension origin.
      if (!sender || sender.id !== chrome.runtime.id) return false;
      var gfPath = String(msg.path || "");
      var gfMethod = String(msg.method || "GET").toUpperCase();
      if (!/^\/extension\/(check|file-progress|authorize_session|search-click|companion-hosts|site-session)$/.test(gfPath) ||
          (gfMethod !== "GET" && gfMethod !== "POST")) {
        try { sendResponse({ error: "forbidden" }); } catch (_) {}
        return false;
      }
      if (gfPath === "/extension/site-session") {
        // Host comes from the sending frame's real URL, never from the page payload.
        try {
          var ssBody = JSON.parse(String(msg.body || "{}"));
          var ssUrl = (sender && (sender.url || (sender.tab && sender.tab.url))) || "";
          ssBody.host = String(new URL(ssUrl).hostname || "").toLowerCase();
          msg.body = JSON.stringify(ssBody);
        } catch (_) {
          try { sendResponse({ error: "forbidden" }); } catch (_e) {}
          return false;
        }
      }
      if (gfPath === "/extension/companion-hosts") {
        // Page host comes from the sending frame's real URL, never from the page.
        try {
          var cmpBody = JSON.parse(String(msg.body || "{}"));
          var cmpUrl = (sender && (sender.url || (sender.tab && sender.tab.url))) || "";
          cmpBody.page_host = String(new URL(cmpUrl).hostname || "").toLowerCase();
          msg.body = JSON.stringify(cmpBody);
        } catch (_) {
          try { sendResponse({ error: "forbidden" }); } catch (_e) {}
          return false;
        }
      }
      var gfTimeout = Number(msg.timeout_ms) > 0 ? Number(msg.timeout_ms) : 0;
      resolveGuardBase(function (gfBase) {
        gfBase = String(gfBase || "").trim().replace(/\/+$/, "");
        if (!gfBase) {
          try { sendResponse({ error: "guard_unreachable" }); } catch (_) {}
          return;
        }
        var gfCtrl = typeof AbortController !== "undefined" ? new AbortController() : null;
        var gfTimer = (gfCtrl && gfTimeout) ? setTimeout(function () { try { gfCtrl.abort(); } catch (_) {} }, gfTimeout) : null;
        var gfOpts = {
          method: gfMethod,
          cache: "no-store",
          credentials: "omit",
          headers: { "X-Browser-Guard-Extension": "1", "Accept": "application/json" }
        };
        if (gfMethod === "POST") {
          gfOpts.headers["Content-Type"] = "application/json";
          gfOpts.body = typeof msg.body === "string" ? msg.body : "";
        }
        if (gfCtrl) gfOpts.signal = gfCtrl.signal;
        // site-session close must finish even as the tab is dying.
        if (gfPath === "/extension/site-session") gfOpts.keepalive = true;
        fetch(gfBase + gfPath, gfOpts).then(function (r) {
          return r.text().then(function (text) {
            if (gfTimer) clearTimeout(gfTimer);
            try { sendResponse({ ok: !!r.ok, status: r.status, text: text }); } catch (_) {}
          });
        }).catch(function (err) {
          if (gfTimer) clearTimeout(gfTimer);
          try { sendResponse({ error: (err && err.name === "AbortError") ? "timeout" : "guard_unreachable" }); } catch (_) {}
        });
      });
      return true;
    }
    if (msg.type === "direct_intercept") {
      if (sender && sender.tab && msg.payload && typeof msg.payload === "object") {
        postDirectIntercept(msg.payload);
      }
      return false;
    }
    if (msg.type === "serp_click") {
      // Search result click hint from a SERP tab → Guard. Sent from here (extension
      // origin) because Brave blocks page/content-script requests to localhost.
      var hint = msg.hint && typeof msg.hint === "object" ? msg.hint : null;
      if (!hint || !hint.query || !hint.clicked_url) {
        try { sendResponse({ ok: false }); } catch (_) {}
        return false;
      }
      resolveGuardBase(function (guardBase) {
        var b = String(guardBase || "").trim().replace(/\/+$/, "");
        if (!b) {
          try { sendResponse({ ok: false }); } catch (_) {}
          return;
        }
        fetch(b + "/extension/search-click", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            query: String(hint.query || "").slice(0, 500),
            clicked_url: String(hint.clicked_url || "").slice(0, 2000),
            engine: String(hint.engine || "").slice(0, 64),
            serp_url: String(hint.serp_url || "").slice(0, 2000),
            browser: guardBrowserKey(),
            incognito: !!((sender && sender.tab && sender.tab.incognito) || hint.incognito)
          }),
          cache: "no-store",
          credentials: "omit"
        }).then(function (r) {
          try { sendResponse({ ok: !!(r && r.ok) }); } catch (_) {}
        }).catch(function () {
          try { sendResponse({ ok: false }); } catch (_) {}
        });
      });
      return true;
    }
    if (msg.type === "guard_sync_now") {
      try { pingGuardAlive(); } catch (_) {}
      watchAgent();
      syncBackgroundRules(function () {
        try { sendResponse({ ok: true }); } catch (_) {}
      });
      return true;
    }
    return false;
  });
}

// Live link to the EXE. The background parks on /extension/wait; the EXE answers as
// soon as the website changes Target Websites, rules or controls (server pushes a
// "policy" event to the EXE), so the new policy lands in chrome.storage in ~1s.
// While the EXE is not running yet, it retries every second, so a freshly installed
// EXE and extension find each other within about a second in either install order.
var WATCH_WAIT_SECONDS = 20; // under the 30s MV3 service worker idle limit
var WATCH_RETRY_MS = 250;  // Keep searching every 250ms until EXE/extension pair connects
var _watchRunning = false;
var _watchVersion = -1;
var _watchGen = 0;
var _watchTickAt = 0; // last time the watch loop made progress (watchdog)
var WATCH_STALL_MS = 45000; // one long-poll is at most ~25s; longer = loop is stuck

function fetchJsonWithTimeout(url, ms) {
  // Wait for guard_instance_id BEFORE any identity request. MV3 SW cold-start used to
  // park /extension/wait with an empty Instance header → Guard minted a legacy: ghost
  // that flashed on the website then vanished.
  return new Promise(function (resolve, reject) {
    withGuardInstanceId(function () {
      var ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
      var timer = ctrl ? setTimeout(function () { try { ctrl.abort(); } catch (_) {} }, ms) : null;
      fetch(url, {
        method: "GET",
        cache: "no-store",
        // Identity on the parked /extension/wait too: its socket closing = THIS copy Off.
        headers: guardIdentityHeaders(),
        signal: ctrl ? ctrl.signal : undefined
      })
        .then(function (r) {
          if (timer) clearTimeout(timer);
          if (!r.ok) throw new Error("status " + r.status);
          return r.json();
        }, function (err) {
          if (timer) clearTimeout(timer);
          throw err;
        })
        .then(resolve, reject);
    });
  });
}

// Guard was uninstalled from the website: drop all cached policy so no page stays
// armed and no governance control keeps blocking. A reinstalled EXE restores it.
function clearPolicyOnUninstall() {
  if (typeof forgetGuardBase === "function") forgetGuardBase();
  var empty = policyFromRules({ rules: [] });
  empty.cached_exts = [];
  empty.cached_sites = [];
  empty.cached_blocked_sites = [];
  empty.apps_monitor_hosts = [];
  empty.cached_apps_monitor_sites = [];
  empty.agent_link_status = "removed";
  empty.agent_link_at = Date.now();
  _lastLinkStatus = "removed";
  storeIfChanged(empty);
  try { chrome.storage.local.remove("guard_key"); } catch (_) {}
}

function clearPolicyOnAgentOff() {
  if (typeof forgetGuardBase === "function") forgetGuardBase();
  var empty = policyFromRules({ rules: [] });
  empty.cached_exts = [];
  empty.cached_sites = [];
  empty.cached_blocked_sites = [];
  empty.apps_monitor_hosts = [];
  empty.cached_apps_monitor_sites = [];
  empty.agent_link_status = "off";
  empty.agent_link_at = Date.now();
  _lastLinkStatus = "off";
  storeIfChanged(empty);
}

function watchAgent() {
  if (_watchRunning) {
    // Watchdog: a loop that stopped ticking (hung callback / suspended timer) is restarted
    // so the extension never stays disconnected until the browser is restarted.
    if (_watchTickAt && Date.now() - _watchTickAt > WATCH_STALL_MS) {
      _watchRunning = false;
    } else {
      return;
    }
  }
  _watchRunning = true;
  _watchTickAt = Date.now();
  var myGen = ++_watchGen; // a restarted loop retires the stuck one if it ever wakes up

  function next(delayMs) {
    if (myGen !== _watchGen) return;
    _watchTickAt = Date.now();
    setTimeout(loop, delayMs);
  }

  function loop() {
    if (myGen !== _watchGen) return;
    _watchTickAt = Date.now();
    // Any extension API call resets the service worker idle timer, keeping this loop alive.
    chrome.storage.local.get(["last_sync", "agent_link_status"], function (saved) {
      resolveGuardBase(function (base) {
        if (!base) {
          // Keep searching until EXE (or Turn On) comes back — never give up.
          _watchVersion = -1;
          if (typeof forgetGuardBase === "function") forgetGuardBase();
          else if (typeof _guardResolved !== "undefined") _guardResolved = "";
          var prev = (saved && saved.agent_link_status) || _lastLinkStatus || "";
          if (prev === "removed") setAgentLinkStatus("removed");
          else if (prev === "off") setAgentLinkStatus("off");
          else setAgentLinkStatus("searching"); // was connected → EXE gone: search again until it returns
          next(WATCH_RETRY_MS);
          return;
        }
        var url = base + "/extension/wait?v=" + _watchVersion + "&t=" + WATCH_WAIT_SECONDS;
        fetchJsonWithTimeout(url, (WATCH_WAIT_SECONDS + 5) * 1000)
          .then(function (data) {
            if (data && data.uninstalling) {
              _watchVersion = -1;
              clearPolicyOnUninstall();
              next(WATCH_RETRY_MS);
              return;
            }
            if (data && data.agent_off) {
              _watchVersion = -1;
              clearPolicyOnAgentOff();
              next(WATCH_RETRY_MS);
              return;
            }
            setAgentLinkStatus("connected");
            var version = Number(data && data.policy_version);
            if (isFinite(version) && version !== _watchVersion) {
              _watchVersion = version;
              _lastSyncAt = 0;
              syncBackgroundRules();
            }
            next(0);
          })
          .catch(function () {
            // EXE not running (yet) or moved port: probe all candidate ports next time.
            _watchVersion = -1;
            if (typeof forgetGuardBase === "function") forgetGuardBase();
            else if (typeof _guardResolved !== "undefined") _guardResolved = "";
            var prev2 = (saved && saved.agent_link_status) || _lastLinkStatus || "";
            if (prev2 === "removed") setAgentLinkStatus("removed");
            else if (prev2 === "off") setAgentLinkStatus("off");
            else setAgentLinkStatus("searching"); // keep hunting for YP Raksha agent
            next(WATCH_RETRY_MS);
          });
      });
    });
  }

  loop();
}

function ensureSyncAlarm() {
  if (chrome.alarms && chrome.alarms.create) {
    chrome.alarms.create("guard-sync", { periodInMinutes: 0.5 });
    // Chrome min periodInMinutes is 0.5 (30s); Safari min is 1. Use 0.5 to avoid
    // console warnings and match the real schedule (live Off still uses /extension/wait).
    chrome.alarms.create("guard-keepalive", { periodInMinutes: 0.5 });
  }
}

if (chrome.alarms && chrome.alarms.onAlarm) {
  chrome.alarms.onAlarm.addListener(function (alarm) {
    if (alarm && alarm.name === "guard-sync") {
      syncBackgroundRules();
      watchAgent();
    }
    if (alarm && alarm.name === "guard-keepalive") {
      pingGuardAlive();
    }
  });
}

// Any browser activity wakes a sleeping service worker (listeners must exist at top level),
// and each wake re-arms the ping + watch loops, so the extension stays Connected.
function kickGuardAlive() {
  try { pingGuardAlive(); } catch (_) {}
  try { watchAgent(); } catch (_) {}
}
try {
  if (chrome.tabs && chrome.tabs.onActivated) chrome.tabs.onActivated.addListener(kickGuardAlive);
  if (chrome.tabs && chrome.tabs.onCreated) chrome.tabs.onCreated.addListener(kickGuardAlive);
  if (chrome.windows && chrome.windows.onFocusChanged) chrome.windows.onFocusChanged.addListener(kickGuardAlive);
  if (chrome.windows && chrome.windows.onCreated) chrome.windows.onCreated.addListener(kickGuardAlive);
} catch (_) {}

// After an install / update / reload, Chrome does NOT inject the new content script into
// tabs that are already open — an open ChatGPT/Gemini/... tab ran with no YP-Raksha at all
// and files went out unchecked. Refresh only open AI Target Website tabs so protection is
// back at once. Other sites are never touched.
function refreshOpenTargetTabs() {
  try {
    chrome.storage.local.get(["cached_sites"], function (saved) {
      var sites = (saved && Array.isArray(saved.cached_sites) ? saved.cached_sites : [])
        .map(normalizeDomainHost).filter(Boolean);
      if (!sites.length || !chrome.tabs || !chrome.tabs.query) return;
      chrome.tabs.query({}, function (tabs) {
        (tabs || []).forEach(function (tab) {
          var host = "";
          try { host = new URL(tab.url || "").hostname.toLowerCase(); } catch (_) { return; }
          if (host.indexOf("www.") === 0) host = host.slice(4);
          var isTarget = sites.some(function (s) {
            s = s.indexOf("www.") === 0 ? s.slice(4) : s;
            return host === s || host.slice(-(s.length + 1)) === "." + s;
          });
          if (isTarget && tab.id != null) {
            try {
              chrome.tabs.reload(tab.id, function () {
                void chrome.runtime.lastError;
              });
            } catch (_) {}
          }
        });
      });
    });
  } catch (_) {}
}

chrome.runtime.onInstalled.addListener(function (details) {
  updateBadge(true);
  ensureSyncAlarm();
  pushStorageToAgent();
  syncBackgroundRules(function () {
    var why = details && details.reason;
    if (why === "install" || why === "update") refreshOpenTargetTabs();
  });
});

chrome.runtime.onStartup.addListener(function () {
  updateBadge(true);
  ensureSyncAlarm();
  pushStorageToAgent();
  syncBackgroundRules();
});

// Boot only after install ID is ready — prevents MV3 cold-start ghost extension rows.
withGuardInstanceId(function () {
  ensureSyncAlarm();
  pushStorageToAgent();
  watchAgent();

  // Do NOT notify /extension/disconnected on onSuspend.
  // MV3 service-worker sleep and Chrome quit both fire suspend — that must stay Connected.
  // Off = employee disable (Guard reads Chrome Preferences). Uninstall = setUninstallURL.

  if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onSuspendCanceled) {
    chrome.runtime.onSuspendCanceled.addListener(function () {
      try { pingGuardAlive(); } catch (_) {}
      try { watchAgent(); } catch (_) {}
      try { syncBackgroundRules(); } catch (_) {}
    });
  }

  // Immediate keepalive on SW start (before 1s schedulePing) so wake/cold-start
  // does not lose the race against Guard silence Off.
  try { pingGuardAlive(); } catch (_) {}
  try { syncBackgroundRules(); } catch (_) {}

  // Adaptive keepalive (Win+Mac Chrome/Edge/Brave/Safari builds share this logic):
  // Connected → slower ping/sync (less laptop CPU). Searching/Off path → fast so
  // Guard Mode B engages quickly when the employee turns the extension off.
  var _pingTimer = null;
  var _syncTimer = null;
  function _linkStatus(done) {
    try {
      if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
        chrome.storage.local.get(["agent_link_status"], function (res) {
          done((res && res.agent_link_status) || "searching");
        });
        return;
      }
    } catch (_) {}
    done("searching");
  }
  function schedulePing() {
    if (_pingTimer) clearTimeout(_pingTimer);
    pingGuardAlive();
    _linkStatus(function (st) {
      // Always ~1s: website On/Off must update in that second (Off = pings stop).
      var ms = st === "connected" ? 1000 : 1000;
      _pingTimer = setTimeout(schedulePing, ms);
    });
  }
  function scheduleSync() {
    if (_syncTimer) clearTimeout(_syncTimer);
    try { syncBackgroundRules(); } catch (_) {}
    _linkStatus(function (st) {
      // Connected: 3s is enough for admin Target updates.
      // Not connected: 1s so policy is ready the moment Guard Mode B takes over.
      var ms = st === "connected" ? 3000 : 1000;
      _syncTimer = setTimeout(scheduleSync, ms);
    });
  }
  schedulePing();
  scheduleSync();
});
