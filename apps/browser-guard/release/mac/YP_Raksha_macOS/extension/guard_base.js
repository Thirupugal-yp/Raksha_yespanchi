/* Finds the local Guard EXE using GATEWAY_GUARD_BASE from endpoint.js
 * (written by sync_config_from_env.py from PAC_HTTP_HOST / PAC_HTTP_PORT).
 * Optional nearby ports: PAC_HTTP_PORT+1 and +2 only when GATEWAY_GUARD_BASE is set.
 * Never invents a default port. Keeps searching until a live /extension/ping answers. */
var GUARD_BASE_FALLBACK = (typeof GATEWAY_GUARD_BASE === "string" && GATEWAY_GUARD_BASE.trim())
  ? GATEWAY_GUARD_BASE.trim().replace(/\/+$/, "")
  : "";
var _guardResolved = "";
var _guardResolvedAt = 0;
var _guardWaiters = null;
var GUARD_RESOLVE_TTL_MS = 4000; // short — Off/Uninstall must flip status this second
var GUARD_PROBE_MS = 400;

function forgetGuardBase() {
  _guardResolved = "";
  _guardResolvedAt = 0;
  try {
    if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.id && chrome.storage && chrome.storage.local) {
      chrome.storage.local.remove(["guard_base"], function () {
        try {
          if (chrome.runtime && chrome.runtime.lastError) return;
        } catch (_) {}
      });
    }
  } catch (e) {}
}

function guardBaseCandidates(extra) {
  var list = [];
  function add(url) {
    url = String(url || "").trim().replace(/\/+$/, "");
    if (url && list.indexOf(url) < 0) list.push(url);
  }
  if (extra) add(extra);
  if (_guardResolved) add(_guardResolved);
  if (typeof GATEWAY_GUARD_BASE === "string") add(GATEWAY_GUARD_BASE);
  add(GUARD_BASE_FALLBACK);
  // Derive +1/+2 probes from configured base only — never invent a default port.
  try {
    var base = GUARD_BASE_FALLBACK || (typeof GATEWAY_GUARD_BASE === "string" ? GATEWAY_GUARD_BASE : "");
    if (base) {
      var u = new URL(base);
      var port = parseInt(u.port || (u.protocol === "https:" ? "443" : "80"), 10);
      if (port > 0 && port < 65534) {
        add(u.protocol + "//" + u.hostname + ":" + (port + 1));
        add(u.protocol + "//" + u.hostname + ":" + (port + 2));
        if (u.hostname === "127.0.0.1") {
          add(u.protocol + "//localhost:" + port);
          add(u.protocol + "//localhost:" + (port + 1));
          add(u.protocol + "//localhost:" + (port + 2));
        } else if (u.hostname === "localhost") {
          add(u.protocol + "//127.0.0.1:" + port);
          add(u.protocol + "//127.0.0.1:" + (port + 1));
          add(u.protocol + "//127.0.0.1:" + (port + 2));
        }
      }
    }
  } catch (_) {}
  return list;
}

function rememberGuardBase(base) {
  _guardResolved = base;
  _guardResolvedAt = Date.now();
  try {
    if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.id && chrome.storage && chrome.storage.local) {
      chrome.storage.local.set({ guard_base: base }, function () {
        try {
          if (chrome.runtime && chrome.runtime.lastError) return;
        } catch (_) {}
      });
    }
  } catch (e) {}
}

function _finishGuardWaiters(base) {
  var waiters = _guardWaiters || [];
  _guardWaiters = null;
  for (var w = 0; w < waiters.length; w++) {
    try { waiters[w](base || ""); } catch (_) {}
  }
}

// True inside a content script on a web page (http/https). Such a script shares the PAGE
// origin: Chrome's Local Network Access and Brave Shields block page-origin requests to
// 127.0.0.1 and log a console error on every website. Only the extension origin (background
// worker / popup, covered by host_permissions) may talk to the Guard EXE.
function guardIsPageContext() {
  try {
    if (typeof importScripts === "function") return false; // service worker
    return typeof location !== "undefined" && /^https?:$/.test(String(location.protocol || ""));
  } catch (_) {
    return false;
  }
}

// Page context: ask the background worker which Guard EXE base answers (it does the probing).
function resolveGuardBaseViaBackground() {
  var answered = false;
  function finish(base) {
    if (answered) return;
    answered = true;
    base = String(base || "").trim().replace(/\/+$/, "");
    if (base) {
      _guardResolved = base;
      _guardResolvedAt = Date.now();
    } else {
      _guardResolved = "";
      _guardResolvedAt = 0;
    }
    _finishGuardWaiters(base);
  }
  try {
    if (typeof chrome === "undefined" || !chrome.runtime || !chrome.runtime.id || !chrome.runtime.sendMessage) {
      finish("");
      return;
    }
    chrome.runtime.sendMessage({ type: "guard_resolve_base" }, function (resp) {
      var base = "";
      try {
        if (!chrome.runtime.lastError && resp && typeof resp.base === "string") base = resp.base;
      } catch (_) {}
      finish(base);
    });
  } catch (_) {
    finish("");
  }
}

function resolveGuardBase(done) {
  if (_guardResolved && Date.now() - _guardResolvedAt < GUARD_RESOLVE_TTL_MS) {
    done(_guardResolved);
    return;
  }
  if (_guardWaiters) {
    _guardWaiters.push(done);
    return;
  }
  _guardWaiters = [done];

  if (guardIsPageContext()) {
    resolveGuardBaseViaBackground();
    return;
  }

  function startProbe(stored) {
    // Probe the known base first (stored / last resolved / configured). Only when none of
    // them answers, probe the neighbouring ports — a refused connection is a console error,
    // so the normal case must be exactly one request.
    var primary = [];
    [stored, _guardResolved, typeof GATEWAY_GUARD_BASE === "string" ? GATEWAY_GUARD_BASE : "", GUARD_BASE_FALLBACK]
      .forEach(function (u) {
        u = String(u || "").trim().replace(/\/+$/, "");
        if (u && primary.indexOf(u) < 0) primary.push(u);
      });
    var all = guardBaseCandidates(stored);
    var secondary = all.filter(function (u) { return primary.indexOf(u) < 0; });
    probeRound(primary, function (found) {
      if (found) return;
      if (!secondary.length) {
        failAll();
        return;
      }
      probeRound(secondary, function (found2) {
        if (!found2) failAll();
      });
    });
  }

  function failAll() {
    forgetGuardBase();
    _finishGuardWaiters("");
  }

  function probeRound(cands, onDone) {
    if (!cands.length) {
      onDone(false);
      return;
    }
    // Parallel probe — first live /extension/ping wins (instant connect when EXE appears).
    var settled = false;
    var pending = cands.length;
    function failRound() {
      pending -= 1;
      if (!settled && pending <= 0) {
        settled = true;
        onDone(false);
      }
    }
    function win(base) {
      if (settled) return;
      settled = true;
      rememberGuardBase(base);
      _finishGuardWaiters(base);
      onDone(true);
    }
    for (var i = 0; i < cands.length; i++) {
      (function (base) {
        // Timeout and the aborted fetch's rejection both report; count each candidate once.
        var probeDone = false;
        function failOne() {
          if (probeDone) return;
          probeDone = true;
          failRound();
        }
        var ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
        var timer = setTimeout(function () {
          try { if (ctrl) ctrl.abort(); } catch (_) {}
          failOne();
        }, GUARD_PROBE_MS);
        var opts = {
          method: "GET",
          cache: "no-store",
          headers: { "X-Browser-Guard-Extension": "1" }
        };
        if (ctrl) opts.signal = ctrl.signal;
        fetch(base + "/extension/ping", opts).then(function (r) {
          clearTimeout(timer);
          if (r && r.ok) {
            win(base);
            return;
          }
          failOne();
        }).catch(function () {
          clearTimeout(timer);
          failOne();
        });
      })(cands[i]);
    }
  }

  try {
    if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
      chrome.storage.local.get(["guard_base"], function (res) {
        var stored = "";
        try {
          if (!chrome.runtime || !chrome.runtime.lastError) {
            stored = (res && res.guard_base) || "";
          }
        } catch (_) {}
        startProbe(stored);
      });
      return;
    }
  } catch (_) {}
  startProbe("");
}
