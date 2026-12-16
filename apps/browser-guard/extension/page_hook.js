/* YP-Raksha Enterprise AI Guard Hook (Page World)

 * Full In-Browser DLP: Prompt Interception, All File Types, Images, Fast-Path Regex & Cloud AI

 */

(function () {

  function isProductHost(host) {

    if (!host) return false;

    var h = String(host || "").toLowerCase().trim();

    if (h.indexOf("://") >= 0) { try { h = new URL(h).hostname; } catch (e) { return false; } }

    else { h = h.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]; if ((h.match(/:/g) || []).length === 1 && /:\d+$/.test(h)) h = h.replace(/:\d+$/, ""); }

    if (h.charAt(0) === "[" && h.indexOf("]") >= 0) h = h.slice(1, h.indexOf("]"));

    h = h.replace(/^www\./, "").replace(/\.$/, "");

    if (h === "localhost" || h === "127.0.0.1" || h === "0.0.0.0" || h === "::1") return true;

    var targetServer = (typeof GATEWAY_SERVER_HOST === "string" && GATEWAY_SERVER_HOST.trim())

      ? GATEWAY_SERVER_HOST.toLowerCase().trim().replace(/^www\./, "").replace(/\.$/, "")

      : "";

    if (targetServer && (h === targetServer || h.endsWith("." + targetServer))) return true;

    return false;

  }

  if (isProductHost(location.hostname)) {

    return;

  }

  // Site open / fresh inject: never keep old Processing overlays or chip % from a prior session.
  try {
    var _staleUi = document.querySelectorAll(
      "#yp-raksha-progress-card, [id^='yp-raksha-progress'], .yp-raksha-pct"
    );
    for (var _su = 0; _su < _staleUi.length; _su++) {
      try { _staleUi[_su].remove(); } catch (_e) {}
    }
  } catch (_e2) {}

  var armed = false; // Armed only when confirmed by extension for monitored AI domains

  var curScript = document.currentScript;

  var guardNonce = (curScript && curScript.dataset && curScript.dataset.guardNonce) || "";

  if (!guardNonce && typeof document !== "undefined" && document.querySelector) {

    try {

      var ns = document.querySelector("script[data-guard-nonce]");

      if (ns && ns.dataset && ns.dataset.guardNonce) {

        guardNonce = ns.dataset.guardNonce;

      }

    } catch (_) {}

  }

  if (typeof window !== "undefined") {
    window.pending = window.pending || {};
    window.pendingEvaluations = window.pendingEvaluations || {};
    window._lastRedactedPromptText = window._lastRedactedPromptText || "";
    window._lastHandledPromptText = window._lastHandledPromptText || "";
    window._lastHandledPromptTime = window._lastHandledPromptTime || 0;
    window._lastBlockedPromptText = window._lastBlockedPromptText || "";
    window._lastBlockedPromptTime = window._lastBlockedPromptTime || 0;
    window._lastRedactedOriginal = window._lastRedactedOriginal || "";
    window._lastRedactedReplacement = window._lastRedactedReplacement || "";
    window._lastRedactedTime = window._lastRedactedTime || 0;
  }
  var passKey = false;
  var passClick = false;
  var _passUntil = 0;
  // One Send press = pointerdown+mousedown × document+window. Without a latch,
  // hard-guard (Copilot/Gemini/…) runs ask()+resend twice → "stopped generating".
  var _earlySendGestureKey = "";
  var _earlySendGestureUntil = 0;
  var _hardGuardBusyUntil = 0;
  var _hardGuardBusyKey = "";
  var _redactResendBusyUntil = 0;
  var pending = (typeof window !== "undefined" && window.pending) || {};
  var pendingEvaluations = (typeof window !== "undefined" && window.pendingEvaluations) || {};

  var stagedFiles = [];

  var stagedFilesCache = {};

  var stagedImages = [];

  var lastCreatedFileName = "";



  function _stageCacheKey(name, size) {
    return _fileKey(name) + "|" + String(Number(size) || 0);
  }

  function compositionSignature() {
    try {
      return (stagedFiles || []).map(function (f) {
        if (!f || !f.name) return "";
        return _stageCacheKey(f.name, f.size);
      }).filter(Boolean).sort().join(";");
    } catch (_) {
      return "";
    }
  }

  function clearDecisionCaches() {
    lastDecisionCache = { text: "", time: 0, decision: null };
    _lastAskSig = "";
    _lastAskTime = 0;
    _lastAskDecision = null;
    _lastBlockedPromptText = "";
    _lastBlockedPromptTime = 0;
  }

  function invalidateRemainingFileVerdicts(reason) {
    // After add/remove: re-extract + re-rule. Keep prior extract meta until the new
    // decision arrives — wiping it caused false "File Verification Failed (0%)" while
    // Prompt Logs still showed the earlier Allowed predict row.
    try {
      for (var i = 0; i < stagedFiles.length; i++) {
        var sf = stagedFiles[i];
        if (!sf || !sf.name) continue;
        sf._prev_verdict = sf.verdict || "";
        sf._prev_verdict_rule = sf.verdict_rule || "";
        sf._prev_verdict_message = sf.verdict_message || "";
        sf._prev_extract_ok = sf.extract_ok;
        var wasHard = (sf._prev_verdict === "blocked" || sf._prev_verdict === "redacted" || !!sf.is_blocked);
        // Keep Block/Redact lock during re-extract — clearing it let Send escape after toast dismiss.
        sf.verdict = wasHard ? sf._prev_verdict : "";
        sf.verdict_rule = wasHard ? (sf._prev_verdict_rule || sf.verdict_rule || "") : "";
        sf.verdict_message = wasHard ? (sf._prev_verdict_message || sf.verdict_message || "") : "";
        sf.is_blocked = wasHard;
        sf.is_warned = false;
        sf.scan_pending = true;
        sf._extract_t0 = Date.now();
        if (sf.base64 || sf.text) {
          try { finishAskRepredict(sf); } catch (_) {}
        } else if (sf._read_failed) {
          // Unreadable file: nothing to re-extract. Keep it Blocked (fail-closed) instead of leaving it
          // "pending" forever, which hung the next Send without any message.
          try {
            setFileVerdict(sf, "blocked", "File Verification Failed", "Could not read this file. Not allowed.");
            sf.scan_pending = false;
          } catch (_) {}
        }
      }
      clearDecisionCaches();
      _excludedSendFiles = {};
      _compositionSig = compositionSignature();
      try { scheduleComposerSendLockSync(); } catch (_) {}
      try { startFileProcessingWatch(); } catch (_) {}
    } catch (_) {}
  }

  function finishAskRepredict(item, _retried) {
    if (!item) return;
    // No previous-verdict cache: a prior Allowed is NEVER restored when the new check fails.
    // One automatic retry covers a transient Guard hiccup; a second failure stays fail-closed.
    function failOrRetry() {
      if (!_retried) { finishAskRepredict(item, true); return; }
      setFileVerdict(item, "blocked", "File Verification Failed", "Security checking failed for this file. Not allowed.");
      item.scan_pending = false;
    }
    askSilently("", [item]).then(function (dec) {
      var act = String((dec && dec.action) || "").toLowerCase();
      var vf = act === "verification failed" || (dec && dec.rule === "File Verification Failed");
      if (vf && !_retried) { finishAskRepredict(item, true); return; }
      applyFileImportDecision(item, dec);
    }).catch(failOrRetry);
  }

  function pushStagedFile(item) {

    if (!item || !item.name) return;

    var now = Date.now();

    item.timestamp = now;

    var key = String(item.name).toLowerCase().trim();
    var ckey = _stageCacheKey(item.name, item.size);

    // Never inherit text/base64/verdict from a prior attach — same name/type can have
    // different content. Old cache bleed caused wrong extract + missing-rule hits.
    // Cache by name|size so two report.docx with different sizes stay distinct.

    stagedFilesCache[ckey] = item;
    stagedFilesCache[key] = item;
    stagedFilesCache[item.name] = item;

    for (var s = 0; s < stagedFiles.length; s++) {

      var ex = stagedFiles[s];
      if (ex === item) return;
      // Same name is NOT the same file when sizes differ: two "report.docx" with different
      // content are both staged and each is predicted separately.
      var sameName = ex.name === item.name || String(ex.name).toLowerCase().trim() === key;
      if (sameName && item.size && ex.size && item.size === ex.size) {

        stagedFiles[s] = item;

        return;

      }
      if (sameName && (!item.size || !ex.size)) {
        // Incomplete metadata update of the same in-flight item — replace slot only
        // when the previous entry was still scanning (same attach), never merge content.
        if (ex.scan_pending && item.scan_pending === false) {
          stagedFiles[s] = item;
          return;
        }
        if (ex === item) return;
      }

    }

    stagedFiles.push(item);

  }



  function clearAllStagedFiles() {

    stagedFiles = [];

    stagedFilesCache = {};

    stagedImages = [];

    _lastAskSig = "";

    _lastAskTime = 0;

    _lastAskDecision = null;

    lastDecisionCache = { text: "", time: 0, decision: null };

    try { _attachmentPillsEverSeen = false; _compositionSig = ""; } catch (_) {}

    try { scheduleComposerSendLockSync(); } catch (_) {}

  }



  function removeStagedFile(name) {

    if (!name) return;

    var key = String(name).toLowerCase().trim();
    var sizeHint = 0;
    try {
      for (var ri = 0; ri < stagedFiles.length; ri++) {
        if (stagedFiles[ri] && _fileKey(stagedFiles[ri].name) === key) {
          sizeHint = Number(stagedFiles[ri].size || 0);
          break;
        }
      }
    } catch (_) {}

    delete stagedFilesCache[key];
    delete stagedFilesCache[name];
    try { delete stagedFilesCache[_stageCacheKey(name, sizeHint)]; } catch (_) {}
    try { delete _excludedSendFiles[key]; } catch (_) {}

    // The removed file's image copy (upload_images) must go too — a leftover data URL was sent to
    // Guard on the next check, matched no staged file, and wrongly marked the remaining files blocked.
    try {
      for (var rmi = 0; rmi < stagedFiles.length; rmi++) {
        var rmf = stagedFiles[rmi];
        if (rmf && rmf._dataUrl && (rmf.name === name || String(rmf.name).toLowerCase().trim() === key)) {
          var rmPos = stagedImages.indexOf(rmf._dataUrl);
          if (rmPos >= 0) stagedImages.splice(rmPos, 1);
        }
      }
    } catch (_) {}

    stagedFiles = stagedFiles.filter(function (f) {

      return f.name !== name && String(f.name).toLowerCase().trim() !== key;

    });

    removeFilePillFromDom(name);

    // Clear decision caches so subsequent submits evaluate remaining files fresh
    clearDecisionCaches();

    if (stagedFiles.length === 0) {

      clearAllStagedFiles();
      _compositionSig = "";

    } else {
      // Remaining files must re-extract + re-rule — no previous Allowed cache.
      invalidateRemainingFileVerdicts("remove");
    }

    // Unlock Send when the last Blocked/Redacted file is gone (same as clearing a blocked prompt).
    try { scheduleComposerSendLockSync(); } catch (_) {}

  }



  var _isRemovingPill = false;

  function removeFilePillFromDom(fileName) {

    if (_isRemovingPill) return;

    _isRemovingPill = true;

    try {

      var inputs = document.querySelectorAll("input[type='file']");

      for (var i = 0; i < inputs.length; i++) {

        try { inputs[i].value = ""; } catch (_) {}

      }

      var fLower = String(fileName || "").toLowerCase().trim();

      var buttons = document.querySelectorAll("button, [role='button']");

      for (var b = 0; b < buttons.length; b++) {

        var btn = buttons[b];

        var aria = (btn.getAttribute("aria-label") || "").toLowerCase();

        var title = (btn.getAttribute("title") || "").toLowerCase();

        var isDismiss =

          aria.includes("remove") || aria.includes("delete") || aria.includes("clear") || aria.includes("dismiss") || aria.includes("close") ||

          title.includes("remove") || title.includes("delete") || title.includes("clear") || title.includes("dismiss") || title.includes("close");

        if (isDismiss) {

          var container = btn.closest("[data-testid*='attachment' i], [data-testid*='file' i], [class*='attachment' i], [class*='file' i], [class*='upload' i], li, div.relative, div.group, fieldset, form") || btn.parentElement;

          if (container && (fLower === "" || (container.textContent || "").toLowerCase().includes(fLower))) {

            passClick = true;

            try { btn.click(); } catch (_) {}

            finally { passClick = false; }

          }

        }

      }

    } catch (_) {}

    finally {

      _isRemovingPill = false;

    }

  }



  // ===================================================================================
  // SEND-TIME PER-FILE FILTER
  //   Upload/attach: every file attaches normally; predict+extract+rules store a verdict.
  //   Send: ANY Blocked or Redacted file → FULL STOP (nothing sent — remove them, Send again).
  //   Warn + Allowed only → send (warning shown). Prompt Log on Send; no duplicate predict.
  // ===================================================================================
  var _excludedSendFiles = {};   // lower name -> { name, verdict, time }
  var _fileIdsByName = {};       // lower name -> [upload ids]
  var _fileSummaryUntil = 0;
  var _sendGuardWaiting = false;
  // True only during a real user Send / Enter attempt. Allowed-file toast
  // must NEVER show on attach / + menu / other composer clicks.
  var _sendUiActive = false;
  var _sendUiActiveUntil = 0;
  // Legacy flag (masked-file swap path removed). Kept so concurrent Send events stay gated if ever set.
  var _sendGuardSwapping = false;
  var EXCLUDE_TTL_MS = 60000;       // blocked/removed file name memory (was 120s)
  // File predict: wait until Guard finishes extract (all pages / all files). Do NOT cut
  // mid-extract on a short timer — incomplete OCR/STT caused missing content + false VF.
  // Practical upper bound only for a truly hung agent (24h), not a normal extract budget.
  var _FILE_PREDICT_WAIT_MS = 24 * 60 * 60 * 1000;
  // A name that was never staged (no File object reached the guard: library/storage file) is not "still
  // extracting" — it never started. Short bound, then fail-closed (visible Blocked), never a silent hang.
  var _UNSTAGED_WAIT_MS = 5000;
  var SCAN_WAIT_MS = _FILE_PREDICT_WAIT_MS;
  // Minimal send-path timings — every Send rechecks; keep only short race/UX windows.
  var _UI_SEND_RACE_MS = 250;       // Gemini pointerdown→fetch same-send race
  var _PASS_RESEND_MS = 600;        // synthetic click/Enter after Redact/Allow
  var _HANDLED_DEDUP_MS = 250;      // same-text double-fire skip
  var _ALLOWED_PASSTHRU_MS = 600;   // fetch pass after UI Allow
  var _REDACT_PASSTHRU_MS = 800;    // fetch pass for already-masked text
  var _BLOCK_TEXT_RACE_MS = 250;    // same blocked text network race
  var _BLOCK_TEXT_RECOVER_MS = 200; // empty-composer recover (near-zero sticky)
  var _ASK_CACHE_TEXT_MS = 200;
  var _ASK_CACHE_FILE_MS = 0;       // never reuse file ask decisions (composition can change)
  var _WARN_DEDUPE_MS = 1200;       // toast spam only
  var _POLICY_HOST_CHECK_MS = 500;
  var _ASK_SILENT_TIMEOUT_MS = 2500;
  var _ASK_TEXT_TIMEOUT_MS = 2500;  // /extension/check text (non-Ollama)
  var _BUBBLE_DISMISS_MS = 3000;    // alert card auto-dismiss
  var _FILE_SUMMARY_MS = 4000;
  var _CHIP_GRACE_MS = 4000;        // brief wait for chip render after attach (not 60s ghost keep)
  var _compositionSig = "";         // sorted name|size — bump clears all remaining verdicts
  // Default clear delays — Copilot needs longer or mid-stream wipe aborts the reply.
  var _REDACT_CLEAR_DELAYS_MS = [2000, 4000];
  var _REDACT_CLEAR_DELAYS_COPILOT_MS = [5000, 8000, 12000];
  var _REDACT_RESEND_DELAY_MS = 80;

  function _fileKey(n) {
    if (!n) return "";
    return String(n)
      .replace(/^['"`\s]+|['"`\s]+$/g, "")
      .replace(/[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]/g, "")
      .replace(/[\u00A0\u202F]/g, " ")
      .replace(/^(?:files?|images?|attachment|upload):\s*/i, "")
      .replace(/\\/g, "/")
      .split("/").pop()
      .replace(/\s*\(\d+\/\d+\)\s*$/, "")
      .replace(/(?:\.\.\.|\u2026)+$/, "")
      .toLowerCase()
      .replace(/\s+/g, " ")
      .trim();
  }

  // Strip camera / screenshot / WhatsApp timestamps from file names before DLP regex
  // (same idea as agent_extension.filename_for_rules) so PIN/phone rules don't false-hit.
  var _FILENAME_STAMP_RES = [
    /(?:19|20)\d{2}[-_.]?(?:0[1-9]|1[0-2])[-_.]?(?:[0-2]\d|3[01])(?:[ _T.-]*\d{2}[.:_-]?\d{2}[.:_-]?\d{2}(?:\d{1,3})?)?/g,
    /\b\d{1,2}[.:]\d{2}(?:[.:]\d{2})?\s*(?:[AaPp][Mm])?\b/g,
    /\bWA\d{3,}\b/gi,
    /\(\d{1,3}\)/g
  ];
  function filenameForRules(name) {
    var base = String(name || "").replace(/\\/g, "/").split("/").pop() || "";
    for (var i = 0; i < _FILENAME_STAMP_RES.length; i++) {
      base = base.replace(_FILENAME_STAMP_RES[i], " ");
    }
    return base.replace(/\s+/g, " ").trim();
  }

  // After a file+prompt Send, skip orphan text-only Prompt Log rows for the same caption.
  var FILE_CAPTION_DEDUPE_MS = 800; // orphan Prompt Log dedupe
  function normalizePromptCaption(t) {
    return String(t || "")
      .replace(/[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]/g, "")
      .replace(/\u00A0/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
  }
  function markFilePromptHandled(caption) {
    _lastHandledFilePromptTime = Date.now();
    _lastHandledFilePromptCaption = normalizePromptCaption(caption);
  }
  function shouldSkipOrphanTextLog(text) {
    var norm = normalizePromptCaption(text);
    if (!norm) return false;
    // Recent file+caption send already logged — do not post a second text-only row.
    if (_lastHandledFilePromptTime && (Date.now() - _lastHandledFilePromptTime < FILE_CAPTION_DEDUPE_MS)) {
      if (norm === _lastHandledFilePromptCaption) return true;
    }
    // Live attachment chips/files only — ghost staged must not suppress text Prompt Logs.
    try {
      var pills = (typeof queryDOMAttachmentPillNames === "function") ? queryDOMAttachmentPillNames() : [];
      if (pills && pills.length > 0) return true;
      if (stagedImages && stagedImages.length > 0) return true;
      var merged = typeof mergeStagedAndDomFiles === "function" ? mergeStagedAndDomFiles() : [];
      if (merged && merged.length > 0) return true;
    } catch (_) {}
    return false;
  }

  // ChatGPT renames a re-uploaded file ("md.docx" -> "md(5).docx" or
  // "md(20261111-031546).docx"; logs show "md_5_.docx" / "md_20261111-031546_.docx").
  // Same file, two names: compare by this alias key.
  // Text normalizer for matching chip / pill text against staged names.
  // Screenshot names use U+202F (narrow no-break space) before "PM"; DOM text often has a plain space.
  function _normMatchText(s) {
    return String(s || "")
      .replace(/[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]/g, "")
      .replace(/[\u00A0\u2007\u202F\u2009]/g, " ")
      .replace(/\s+/g, " ")
      .toLowerCase()
      .trim();
  }

  function _aliasKey(name) {
    return _fileKey(name).replace(/(?:\s*\(\d[\d-]*\)|_\d[\d-]*_)(?=\.[a-z0-9]{1,8}$)/i, "");
  }

  function _stagedByName(name, size) {
    if (!stagedFiles || !stagedFiles.length) return null;
    var k = _fileKey(name);
    var wantSize = Number(size) || 0;

    // Same name, several files: pick the one with the same size (content differs).
    if (k && wantSize) {
      for (var z = 0; z < stagedFiles.length; z++) {
        if (stagedFiles[z] && _fileKey(stagedFiles[z].name) === k && Number(stagedFiles[z].size || 0) === wantSize) {
          return stagedFiles[z];
        }
      }
      // name|size cache
      var ck = stagedFilesCache[_stageCacheKey(name, wantSize)];
      if (ck) return ck;
    }
    if (k && stagedFilesCache[k]) return stagedFilesCache[k];
    if (k) {
      for (var i = 0; i < stagedFiles.length; i++) {
        if (stagedFiles[i] && _fileKey(stagedFiles[i].name) === k) return stagedFiles[i];
      }
      // Renamed by the site: match ONE staged file with the same alias key.
      var ak = _aliasKey(name), hit = null, hits = 0;
      for (var j = 0; j < stagedFiles.length; j++) {
        if (stagedFiles[j] && _aliasKey(stagedFiles[j].name) === ak) { hit = stagedFiles[j]; hits++; }
      }
      if (hits === 1) return hit;
      // Alias collision + size: pick the unique size match among alias hits.
      if (wantSize && hits > 1) {
        var sizeHits = 0, sizeHit = null;
        for (var j2 = 0; j2 < stagedFiles.length; j2++) {
          if (stagedFiles[j2] && _aliasKey(stagedFiles[j2].name) === ak && Number(stagedFiles[j2].size || 0) === wantSize) {
            sizeHit = stagedFiles[j2];
            sizeHits++;
          }
        }
        if (sizeHits === 1) return sizeHit;
      }
      // Prefix / stem match (handles truncation like "Screenshot 202..." or missing extensions)
      var stem = k.replace(/\.[a-z0-9]{1,8}$/i, "");
      if (stem.length >= 4) {
        var stemHit = null, stemHits = 0;
        for (var p = 0; p < stagedFiles.length; p++) {
          var sfName = stagedFiles[p] && stagedFiles[p].name;
          if (!sfName) continue;
          var sfK = _fileKey(sfName);
          var sfStem = sfK.replace(/\.[a-z0-9]{1,8}$/i, "");
          // Fuzzy (prefix/stem) match must never hand one file another file's verdict/bytes:
          // when both sizes are known they must agree (same bytes => same size, even if the site renamed it).
          if (wantSize > 0 && Number(stagedFiles[p].size || 0) > 0 && Number(stagedFiles[p].size || 0) !== wantSize) continue;
          if (sfK === k || sfStem === stem || sfK.indexOf(stem) === 0 || k.indexOf(sfStem) === 0 || (stem.length >= 6 && sfStem.indexOf(stem.slice(0, 8)) === 0)) {
            stemHit = stagedFiles[p];
            stemHits++;
          }
        }
        if (stemHits === 1) return stemHit;
      }
    }
    // Site renamed the chip / network blob ("upload_attachment") — same bytes, different name.
    // Match by UNIQUE size so a Blocked verdict still applies when the filename is wrong.
    if (wantSize > 0) {
      var bySize = null, nSize = 0;
      for (var s = 0; s < stagedFiles.length; s++) {
        if (stagedFiles[s] && Number(stagedFiles[s].size || 0) === wantSize) {
          bySize = stagedFiles[s];
          nSize++;
        }
      }
      if (nSize === 1) return bySize;
      // Prefer the hard Blocked/Redacted twin when several share the size (rare).
      if (nSize > 1) {
        for (var s2 = 0; s2 < stagedFiles.length; s2++) {
          var sf2 = stagedFiles[s2];
          if (!sf2 || Number(sf2.size || 0) !== wantSize) continue;
          var v2 = String(sf2.verdict || "").toLowerCase();
          if (v2 === "blocked" || v2 === "redacted" || sf2.is_blocked) return sf2;
        }
      }
    }
    return null;
  }

  function _verdictToken(raw) {
    var h = String(raw || "").toLowerCase().trim();
    if (h.indexOf("block") === 0) return "blocked";
    if (h.indexOf("verification") === 0 || h.indexOf("file verification") >= 0) return "blocked";
    if (h.indexOf("redact") === 0) return "redacted";
    if (h.indexOf("warn") === 0 || h === "alert") return "warned";
    return "";
  }

  function verdictFromDecision(dec, fileName) {
    if (!dec) return "allowed";
    var fv = dec.file_verdicts;
    if (fv && typeof fv === "object") {
      var k = _fileKey(fileName);
      var ak = _aliasKey(fileName);
      var aliasHit = "";
      var hardOnly = "";
      var hardCount = 0;
      var anyCount = 0;
      for (var n in fv) {
        if (!Object.prototype.hasOwnProperty.call(fv, n)) continue;
        var tok = _verdictToken(fv[n]);
        if (!tok) continue;
        anyCount++;
        if (tok === "blocked" || tok === "redacted") {
          hardCount++;
          hardOnly = tok;
        }
        if (_fileKey(n) === k) return tok;
        if (!aliasHit && _aliasKey(n) === ak) aliasHit = tok;
      }
      if (aliasHit) return aliasHit;
      // Filename wrong/renamed but EXE returned exactly one hard file verdict — honor it.
      if (hardCount === 1 && (k || anyCount === 1)) return hardOnly;
      if (anyCount === 1 && k) {
        for (var n2 in fv) {
          if (Object.prototype.hasOwnProperty.call(fv, n2)) {
            var only = _verdictToken(fv[n2]);
            if (only) return only;
          }
        }
      }
    }
    // violating_files may list the original name while the chip was renamed or truncated.
    if (Array.isArray(dec.violating_files) && dec.violating_files.length) {
      var fk = _fileKey(fileName);
      var fa = _aliasKey(fileName);
      var fStem = fk ? fk.replace(/\.[a-z0-9]{1,8}$/i, "") : "";
      for (var vi = 0; vi < dec.violating_files.length; vi++) {
        var vn = String(dec.violating_files[vi] || "");
        if (!vn) continue;
        var vfk = _fileKey(vn);
        var vfa = _aliasKey(vn);
        var vStem = vfk.replace(/\.[a-z0-9]{1,8}$/i, "");
        if (vfk === fk || vfa === fa || (vStem && fStem && (vStem === fStem || vfk.indexOf(fStem) === 0 || fk.indexOf(vStem) === 0))) {
          var actVf = String(dec.action || "").toLowerCase();
          if (actVf === "redacted" || actVf === "redact") return "redacted";
          return "blocked";
        }
      }
      // Single violating file + this lookup is for an attached file → still block.
      if (dec.violating_files.length === 1 && fk) {
        var actOne = String(dec.action || "").toLowerCase();
        if (actOne === "redacted" || actOne === "redact") return "redacted";
        if (dec.blocked || actOne === "blocked" || actOne === "block" || actOne === "verification failed") {
          return "blocked";
        }
      }
    }
    var act = String(dec.action || "").toLowerCase();
    if (
      dec.blocked ||
      act === "blocked" ||
      act === "block" ||
      act === "verification failed" ||
      act === "verification required"
    ) {
      // EXE returns "Blocked" for a Redact rule on PDF/Office/image (cannot be masked).
      if (String(dec.message || "").toLowerCase().indexOf("cannot be masked") >= 0) return "redacted";
      return "blocked";
    }
    if (act === "redacted" || act === "redact") return "redacted";
    if (act === "warned" || act === "warn" || act === "alert") return "warned";
    return "allowed";
  }

  function setFileVerdict(item, verdict, rule, message) {
    if (!item) return;
    item.verdict = verdict || "allowed";
    item.verdict_rule = rule || "";
    item.verdict_message = message || "";
    item.scan_pending = false;
    // Block OR Redact → hard stop (even if other files are Allowed). User must remove it.
    var notSent = (item.verdict === "blocked") || (item.verdict === "redacted");
    item.is_blocked = notSent;
    item.is_warned = (item.verdict === "warned");
    if (notSent) {
      item.blocked_reason = rule || item.blocked_reason || "";
      item.blocked_message = message || item.blocked_message || "";
    }
    // Clear attach progress chip once verdict lands.
    try { _removeOldProgressCard(); _clearAllChipPercents(); } catch (_) {}
    // Same format as blocked prompt: Blocked/Redacted file → Send button OFF.
    try { scheduleComposerSendLockSync(); } catch (_) {}
  }

  // A Blocked/Redacted verdict belongs to the attachment that produced it. On hard-guard
  // hosts (Gemini / DeepSeek) chip ✕ is not always detected, so the entry used to stay
  // forever and blocked every later prompt. Drop it only when no chip for that file is in
  // the composer and no file input still holds it (fail-closed: unknown = still attached).
  function _stagedNameList(sf) {
    var names = [];
    try {
      if (sf && sf.name) names.push(sf.name);
      if (sf && sf.originalName && names.indexOf(sf.originalName) < 0) names.push(sf.originalName);
      var al = (sf && sf._aliases) || [];
      for (var ai = 0; ai < al.length; ai++) {
        if (al[ai] && names.indexOf(al[ai]) < 0) names.push(al[ai]);
      }
    } catch (_) {}
    return names;
  }

  function _nameMatchesPill(name, pills) {
    if (!name || !pills || !pills.length) return false;
    var cleanName = _normMatchText(name);
    var baseName = cleanName.split("/").pop().split("\\").pop();
    var ak = "";
    try { ak = _aliasKey(name); } catch (_) { ak = ""; }
    for (var i = 0; i < pills.length; i++) {
      var pt = pills[i];
      if (!pt) continue;
      if (pt.indexOf(cleanName) >= 0 || pt.indexOf(baseName) >= 0) return true;
      if (ak && pt.indexOf(ak) >= 0) return true;
    }
    return false;
  }

  function _blockedStagedStillAttached(sf) {
    try {
      if (!sf || !sf.name) return false;
      var names = _stagedNameList(sf);
      for (var ni = 0; ni < names.length; ni++) {
        if (_findChipCardsForFile(names[ni]).length) return true;
      }
      // Match THIS file in file inputs (not "any file present").
      var fin = querySelectorAllDeep("input[type='file']");
      for (var i = 0; i < fin.length; i++) {
        var fl = fin[i] && fin[i].files;
        if (!fl) continue;
        for (var q = 0; q < fl.length; q++) {
          var fn = fl[q] && fl[q].name;
          if (!fn) continue;
          for (var n2 = 0; n2 < names.length; n2++) {
            if (_fileKey(fn) === _fileKey(names[n2]) || _aliasKey(fn) === _aliasKey(names[n2])) return true;
          }
        }
      }
      if (sf._dataUrl && stagedImages && stagedImages.indexOf(sf._dataUrl) >= 0) return true;

      // Readable fileish pills: this hard file stays only if its name appears among them.
      // (Sibling chip visible ≠ this file still attached — that old check created ghosts.)
      if (typeof queryDOMAttachmentPillNames === "function") {
        var anyPill = queryDOMAttachmentPillNames() || [];
        var fileish = [];
        for (var pi = 0; pi < anyPill.length; pi++) {
          var pt0 = _normMatchText(anyPill[pi]);
          if (pt0 && /\.[a-z0-9]{2,8}\b/i.test(pt0)) fileish.push(pt0);
        }
        if (fileish.length > 0) {
          for (var n3 = 0; n3 < names.length; n3++) {
            if (_nameMatchesPill(names[n3], fileish)) return true;
          }
          return false; // pills visible, this file not among them → ghost, drop
        }
      }
    } catch (_) {
      return true;
    }
    // Pills unreadable → fail-closed keep (never unlock Send on flaky DOM).
    return true;
  }

  // Allowed / Warned files: same "still attached?" evidence as Blocked/Redacted (file input,
  // staged image data URL, exact-name chip card) WITHOUT the loose screenshot-prefix chip match.
  // ChatGPT shows image thumbnails with no readable file name, so a pill-name-only check used to
  // prune every Allowed screenshot and the Send card listed only the Blocked one.
  function _softStagedStillAttached(sf) {
    try {
      if (!sf || !sf.name) return false;
      var names = _stagedNameList(sf);
      var fin = querySelectorAllDeep("input[type='file']");
      for (var i = 0; i < fin.length; i++) {
        var fl = fin[i] && fin[i].files;
        if (!fl) continue;
        for (var q = 0; q < fl.length; q++) {
          var fn = fl[q] && fl[q].name;
          if (!fn) continue;
          for (var n2 = 0; n2 < names.length; n2++) {
            if (_fileKey(fn) === _fileKey(names[n2]) || _aliasKey(fn) === _aliasKey(names[n2])) return true;
          }
        }
      }
      if (sf._dataUrl && stagedImages && stagedImages.indexOf(sf._dataUrl) >= 0) return true;
      var root = _composerRootForChips() || document.body;
      var nodes = root.querySelectorAll("[data-testid*='attachment' i], [data-testid*='file' i], [class*='attachment' i], [class*='file-preview' i], [class*='file-tile' i], [class*='file-card' i], [class*='file-pill' i], [class*='upload' i], div.group, div.relative");
      for (var ni = 0; ni < nodes.length; ni++) {
        var el = nodes[ni];
        if (!el || (el.closest && el.closest("[id^='yp-raksha'], user-query, model-response, [data-message-author-role], nav, aside"))) continue;
        var txt = _normMatchText((el.innerText || el.textContent || "") + " " + (el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || ""));
        if (!txt || txt.length > 500) continue;
        for (var n3 = 0; n3 < names.length; n3++) {
          var nk = _normMatchText(_fileKey(names[n3]));
          if (nk && txt.indexOf(nk) >= 0) return true;
        }
      }
    } catch (_) {
      return true;
    }
    return false;
  }

  // ── Ghost files: staged in Guard, but their chip is no longer in the composer ───────────────
  // Removing a chip on the site (Gemini / ChatGPT / Claude ...) does not always reach our ✕ click
  // handler, and chips show truncated names ("YP-Raksha-...chitecture", no extension) so the
  // name-only pill check never pruned. Old files then stayed in the Send card ("previous files")
  // and kept Send locked. Truth = the chips that are in the composer RIGHT NOW (common for every
  // site, nothing host specific).
  var _chipUnitsEverSeenAt = 0;
  var _pruningGhosts = false;

  function _composerChipUnits() {
    var root0 = _composerRootForChips();
    if (!root0) return null; // composer not found → unknown, never prune
    // Some sites draw the chips in a sibling block just above the input: widen the search a
    // little (max 2 levels) only when the composer itself holds no chip.
    var scope = root0, units = [];
    for (var lvl = 0; lvl < 3 && scope && scope !== document.body && scope !== document.documentElement; lvl++) {
      units = _composerChipUnitsIn(scope);
      if (units === null) return null;
      if (units.length) return units;
      scope = scope.parentElement;
    }
    return [];
  }

  function _composerChipUnitsIn(root) {
    var sel =
      "uploader-file-preview, uploader-file-card, file-chip, mat-chip, " +
      "[data-testid*='attachment' i], [data-testid='file-preview'], [class*='file-preview' i], " +
      "[class*='file-card' i], [class*='file-pill' i], [class*='file-tile' i], [class*='file-item' i], " +
      "[class*='attachment' i], [class*='upload-preview' i], [class*='uploaded-file' i]";
    var all = [];
    try { all = Array.prototype.slice.call(root.querySelectorAll(sel)); } catch (_) { return null; }
    var cands = [];
    for (var i = 0; i < all.length; i++) {
      var el = all[i];
      if (!el || el === root) continue;
      var tag = String(el.tagName || "").toUpperCase();
      if (tag === "BUTTON" || tag === "A" || tag === "INPUT" || tag === "TEXTAREA" || tag === "SVG" || tag === "PATH") continue;
      var role = (el.getAttribute && el.getAttribute("role")) || "";
      if (role === "button") continue;
      if (el.closest && el.closest("[id^='yp-raksha'], user-query, model-response, [data-message-author-role], nav, aside")) continue;
      // The composer / a wrapper around it is not a chip.
      try { if (el.querySelector("textarea, [contenteditable='true'], [role='textbox']")) continue; } catch (_) {}
      var tl = (el.textContent || "").length;
      if (tl > 600) continue;
      cands.push(el);
    }
    function hasCandAncestor(el) {
      for (var j = 0; j < cands.length; j++) {
        if (cands[j] !== el && cands[j].contains(el)) return true;
      }
      return false;
    }
    var outer = cands.filter(function (e) { return !hasCandAncestor(e); });
    // A candidate holding 2+ separate candidates is a wrapper around chips: use the inner ones.
    // (If a real chip is split into 2 units we over-count chips — that only keeps files, never drops.)
    function expand(el) {
      var inner = cands.filter(function (c) { return c !== el && el.contains(c); });
      var innerOuter = inner.filter(function (c) {
        for (var k = 0; k < inner.length; k++) { if (inner[k] !== c && inner[k].contains(c)) return false; }
        return true;
      });
      if (innerOuter.length >= 2) {
        var out = [];
        for (var m = 0; m < innerOuter.length; m++) out = out.concat(expand(innerOuter[m]));
        return out;
      }
      return [el];
    }
    var units = [];
    for (var u = 0; u < outer.length; u++) units = units.concat(expand(outer[u]));
    return units;
  }

  function _chipUnitText(el) {
    var parts = [];
    try {
      var tw = document.createTreeWalker(el, 4); // SHOW_TEXT
      var tn;
      while ((tn = tw.nextNode())) {
        var v = (tn.nodeValue || "").trim();
        if (v) parts.push(v);
      }
    } catch (_) { parts.push(el.textContent || ""); }
    try {
      var attrEls = [el].concat(Array.prototype.slice.call(el.querySelectorAll("[aria-label], [title], [alt], [data-filename], [data-file-name], [data-name]")));
      for (var i = 0; i < attrEls.length; i++) {
        var a = attrEls[i];
        ["aria-label", "title", "alt", "data-filename", "data-file-name", "data-name"].forEach(function (an) {
          var av = a.getAttribute && a.getAttribute(an);
          if (av) parts.push(av);
        });
      }
    } catch (_) {}
    return _normMatchText(parts.join("\n")).replace(/ ?\n ?/g, "\n");
  }

  function _chipTextMatchesFile(txt, sf) {
    var names = _stagedNameList(sf);
    for (var i = 0; i < names.length; i++) {
      var n = _normMatchText(String(names[i] || "").replace(/\\/g, "/").split("/").pop());
      if (!n) continue;
      if (txt.indexOf(n) >= 0) return true;
      var stem = n.replace(/\.[a-z0-9]{1,8}$/i, "");
      if (stem.length >= 4 && txt.indexOf(stem) >= 0) return true;
      var ak = "";
      try { ak = _aliasKey(names[i]); } catch (_) { ak = ""; }
      if (ak && ak.length >= 4 && txt.indexOf(ak) >= 0) return true;
      // Truncated chip text: "yp-raksha-…chitecture" / "screenshot 2026-12-...".
      var lines = txt.split("\n");
      for (var li = 0; li < lines.length; li++) {
        var line = lines[li];
        if (!/\u2026|\.\.\./.test(line)) continue;
        var seg = line.split(/\u2026|\.\.\./);
        var P = (seg[0] || "").trim();
        var S = (seg[seg.length - 1] || "").trim();
        if (seg.length < 2 || (P.length + S.length) < 6) continue;
        var okP = !P;
        if (P) {
          // The visible text may carry a type label glued in front ("pdfyp-raksha-"): try suffixes.
          for (var k = 0; k <= P.length - 4; k++) {
            if (n.indexOf(P.slice(k)) === 0) { okP = true; break; }
          }
        }
        var okS = !S || n.indexOf(S, Math.max(0, P.length > 0 ? 1 : 0)) >= 0;
        if (okP && okS) return true;
      }
    }
    return false;
  }

  // The file's own full name, or its name without extension (>=4 chars), is written in the chip text.
  function _chipTextHasExactName(txt, sf) {
    var names = _stagedNameList(sf);
    for (var i = 0; i < names.length; i++) {
      var n = _normMatchText(String(names[i] || "").replace(/\\/g, "/").split("/").pop());
      if (!n) continue;
      if (txt.indexOf(n) >= 0) return true;
      var stem = n.replace(/\.[a-z0-9]{1,8}$/i, "");
      if (stem.length >= 4 && txt.indexOf(stem) >= 0) return true;
    }
    return false;
  }

  /** Staged files whose chip is no longer in the composer (pure: does not change anything). */
  function _findGhostStagedByChips() {
    var staged = (stagedFiles || []).filter(function (f) { return f && f.name; });
    if (!staged.length) return [];
    var units = _composerChipUnits();
    if (units === null) return [];
    var now = Date.now();
    function isHard(f) {
      var v = String(f.verdict || f._prev_verdict || "").toLowerCase();
      return v === "blocked" || v === "redacted" || !!f.is_blocked;
    }
    function young(f) { return now - (f.timestamp || 0) < _CHIP_GRACE_MS || (f.scan_pending && !f.verdict && now - (f.timestamp || 0) < 3 * _CHIP_GRACE_MS); }

    if (!units.length) {
      // Chips were readable on this page before and now there is none: everything left is a ghost.
      if (_chipUnitsEverSeenAt && now - _chipUnitsEverSeenAt > 1500) {
        return staged.filter(function (f) { return !young(f); });
      }
      return [];
    }
    _chipUnitsEverSeenAt = now;

    var texts = units.map(_chipUnitText);
    _ypTrace("chip-units", { staged: staged.map(function (x) { return x.name; }), units: texts.map(function (t) { return String(t).slice(0, 80); }) });
    var cands = staged.map(function (f) {
      var c = [];
      for (var ui = 0; ui < texts.length; ui++) if (_chipTextMatchesFile(texts[ui], f)) c.push(ui);
      return c;
    });
    var namedUnit = {};
    cands.forEach(function (c) { c.forEach(function (ui) { namedUnit[ui] = true; }); });
    var spare = 0; // chips whose text names none of our files (e.g. image thumbnails)
    for (var ti = 0; ti < texts.length; ti++) if (!namedUnit[ti]) spare++;

    // Hard (Blocked/Redacted) files first, then newest-first: they keep their chip.
    var order = staged.map(function (f, idx) { return idx; });
    order.sort(function (a, b) {
      var ha = isHard(staged[a]) ? 0 : 1, hb = isHard(staged[b]) ? 0 : 1;
      if (ha !== hb) return ha - hb;
      return (staged[b].timestamp || 0) - (staged[a].timestamp || 0);
    });
    var claimed = {};
    var ghosts = [];
    var unmatched = [];
    for (var oi = 0; oi < order.length; oi++) {
      var idx = order[oi], f = staged[idx];
      var got = false;
      for (var ci = 0; ci < cands[idx].length; ci++) {
        var unit = cands[idx][ci];
        if (!claimed[unit]) { claimed[unit] = true; got = true; break; }
      }
      if (!got) {
        // One "unit" can hold SEVERAL chips (Gemini: one attachment wrapper whose text is
        // "clean_notes ... sample_pdf"). A file whose own name is spelled out in a unit is attached
        // even if a sibling already claimed that unit - otherwise the 2nd file of every multi-file
        // attach was pruned as a "ghost" and silently left out of the Send check / card / log.
        for (var si2 = 0; si2 < cands[idx].length && !got; si2++) {
          if (_chipTextHasExactName(texts[cands[idx][si2]], f)) got = true;
        }
      }
      if (got) continue;
      if (young(f)) continue; // chip may not be rendered yet
      unmatched.push(f);
    }
    var capacity = spare;
    for (var ui2 = 0; ui2 < unmatched.length; ui2++) {
      var uf = unmatched[ui2];
      // Image thumbnails carry no readable name, and with several chips in ONE wrapper unit there is
      // no "spare" unit either. While the image bytes are still staged (our ✕ handler removes them,
      // and the all-chips-gone case above still prunes) the image is attached: keep it - Blocked or
      // not. (Gemini 7-file attach: the Blocked jpg was pruned and vanished from the Send check.)
      try {
        if (uf._dataUrl && stagedImages && stagedImages.indexOf(uf._dataUrl) >= 0) continue;
      } catch (_) {}
      if (isHard(uf)) {
        // Fail-closed: a spare unnamed chip could be this Blocked file.
        if (capacity > 0) { capacity--; continue; }
        ghosts.push(uf);
      } else {
        if (capacity > 0) { capacity--; continue; }
        // An image whose bytes are still staged was never removed by the user (our ✕ handler
        // drops its data URL). Gemini/ChatGPT thumbnails carry no readable name and may not match
        // the chip selectors, so "no chip found" must not silently remove a verified image from
        // the Send check and the Send card (it used to: PDF listed, image missing).
        try {
          if (uf._dataUrl && stagedImages && stagedImages.indexOf(uf._dataUrl) >= 0) continue;
        } catch (_) {}
        ghosts.push(uf);
      }
    }
    return ghosts;
  }

  // Opt-in diagnostics: localStorage.setItem("yp_debug","1") then reload the page.
  function _ypTrace(tag, data) {
    try {
      if (localStorage.getItem("yp_debug") !== "1") return;
      var _d = ""; try { _d = JSON.stringify(data); } catch (_) { _d = String(data); }
      console.info("[YP-Raksha] " + tag + " " + _d);
    } catch (_) {}
  }

  function _pruneGhostStagedByChips(noCardRefresh) {
    if (_pruningGhosts) return false;
    _pruningGhosts = true;
    try {
      var ghosts = _findGhostStagedByChips();
      if (!ghosts.length) return false;
      _ypTrace("ghost-prune (chip)", ghosts.map(function (g) { return { n: g && g.name, du: !!(g && g._dataUrl), inImgs: !!(g && g._dataUrl && stagedImages.indexOf(g._dataUrl) >= 0), v: g && g.verdict, t: g && g.type, age: g && (Date.now() - (g.timestamp || 0)) }; }).concat([{ stagedImages: stagedImages.length }]));
      for (var gi = 0; gi < ghosts.length; gi++) {
        var g = ghosts[gi];
        var key = String(g.name).toLowerCase().trim();
        try {
          delete stagedFilesCache[key];
          delete stagedFilesCache[g.name];
          delete stagedFilesCache[_stageCacheKey(g.name, g.size)];
          delete stagedFilesCache[_fileKey(g.name)];
          delete _excludedSendFiles[_fileKey(g.name)];
        } catch (_) {}
        try {
          if (g._dataUrl) {
            var pos = stagedImages.indexOf(g._dataUrl);
            if (pos >= 0) stagedImages.splice(pos, 1);
          }
        } catch (_) {}
        try { _removeChipPercentForFile(g.name); } catch (_) {}
      }
      stagedFiles = stagedFiles.filter(function (f) { return ghosts.indexOf(f) < 0; });
      clearDecisionCaches();
      if (stagedFiles.length === 0) {
        clearAllStagedFiles();
      } else {
        invalidateRemainingFileVerdicts("ghost-prune");
        _compositionSig = compositionSignature();
      }
      try { scheduleComposerSendLockSync(); } catch (_) {}
      if (!noCardRefresh) {
        try {
          var _gc = document.getElementById("yp-raksha-alert-card");
          if (_gc && _gc.getAttribute("data-yp-file-card") === "1") refreshFileCardAfterRemoval();
        } catch (_) {}
      }
      return true;
    } catch (_) {
      return false;
    } finally {
      _pruningGhosts = false;
    }
  }

  // Is an attachment with this name still in the composer? Unknown = yes (fail-closed).
  function _unstagedChipPresent(name) {
    try {
      var k = _fileKey(name);
      if (!k) return false;
      if (_findChipCardsForFile(name).length) return true;
      if (typeof mergeStagedAndDomFiles === "function") {
        var merged = mergeStagedAndDomFiles() || [];
        for (var i = 0; i < merged.length; i++) {
          if (merged[i] && merged[i].name && _fileKey(merged[i].name) === k) return true;
        }
      }
      var fin = querySelectorAllDeep("input[type='file']");
      for (var j = 0; j < fin.length; j++) {
        var fl = fin[j].files;
        if (fl) for (var q = 0; q < fl.length; q++) if (fl[q] && _fileKey(fl[q].name) === k) return true;
      }
    } catch (_) {
      return true;
    }
    return false;
  }

  function pruneDetachedBlockedStaged() {
    // Chip truth first: files whose chip is gone (any site) are dropped before anything else
    // looks at them — Send card, Send lock and the Prompt Log all read stagedFiles.
    try { _pruneGhostStagedByChips(); } catch (_) {}
    if (!stagedFiles || !stagedFiles.length) return;
    var now = Date.now();
    var before = stagedFiles.length;
    stagedFiles = stagedFiles.filter(function (sf) {
      if (!sf || !sf.name) return false;
      var v = String(sf.verdict || sf._prev_verdict || "").toLowerCase();
      var isHard = v === "blocked" || v === "redacted" || !!sf.is_blocked;
      if (!isHard) return true;
      if (now - (sf.timestamp || 0) < 2500) return true; // DOM settle grace
      return _blockedStagedStillAttached(sf);
    });
    if (stagedFiles.length !== before) {
      clearDecisionCaches();
      try { scheduleComposerSendLockSync(); } catch (_) {}
    }
  }

  function _fileIsMaskableRedacted(st) {
    if (!st) return false;
    var v = String(st.verdict || "").toLowerCase();
    if (v !== "redacted") return false;
    if (st.masked_b64 && String(st.masked_b64).length > 8) return true;
    if (st.masked_text && String(st.masked_text).trim()) return true;
    return false;
  }

  function hasHardBlockedStagedFiles() {
    try { pruneDetachedBlockedStaged(); } catch (_) {}
    try {
      for (var i = 0; i < stagedFiles.length; i++) {
        var sf = stagedFiles[i];
        if (!sf || !sf.name) continue;
        var v = String(sf.verdict || "").toLowerCase();
        var prev = String(sf._prev_verdict || "").toLowerCase();
        // Any Blocked/Redacted (incl. sticky prev during re-scan) blocks Send until removed.
        if (v === "blocked" || v === "redacted" || sf.is_blocked) return sf;
        if (sf.scan_pending && (prev === "blocked" || prev === "redacted")) return sf;
      }
    } catch (_) {}
    return null;
  }

  function _activeExcluded() {
    var now = Date.now();
    var out = [];
    for (var k in _excludedSendFiles) {
      if (!Object.prototype.hasOwnProperty.call(_excludedSendFiles, k)) continue;
      var e = _excludedSendFiles[k];
      if (!e || now - e.time > EXCLUDE_TTL_MS) {
        delete _excludedSendFiles[k];
        continue;
      }
      out.push({ key: k, name: e.name, ids: (_fileIdsByName[k] || []).slice() });
    }
    return out;
  }

  function isFileExcluded(name) {
    var e = _excludedSendFiles[_fileKey(name)];
    if (e && (Date.now() - e.time) < EXCLUDE_TTL_MS) return true;
    // Site-renamed copy of an excluded file ("md.docx" -> "md(20261111-031546).docx").
    var ak = _aliasKey(name);
    for (var k in _excludedSendFiles) {
      if (!Object.prototype.hasOwnProperty.call(_excludedSendFiles, k)) continue;
      var ex = _excludedSendFiles[k];
      if (ex && (Date.now() - ex.time) < EXCLUDE_TTL_MS && _aliasKey(k) === ak) {
        if (!_excludedSendFiles[_fileKey(name)]) {
          _excludedSendFiles[_fileKey(name)] = { name: name, verdict: ex.verdict, time: ex.time };
          try { removeFilePillPrecise(name); } catch (_) {}
        }
        return true;
      }
    }
    return false;
  }

  function _rememberFileId(name, id) {
    var k = _fileKey(name);
    var sid = String(id || "").trim();
    if (!k || sid.length < 6) return;
    var list = _fileIdsByName[k] || (_fileIdsByName[k] = []);
    if (list.indexOf(sid) < 0) list.push(sid);
  }

  // Learn upload id <-> file name from upload request/response (ChatGPT file-xxx, Claude uuid, ...).
  function learnFileIdsFromUpload(reqBody, respJson) {
    var reqName = "";
    try {
      if (typeof reqBody === "string" && reqBody.charAt(0) === "{") {
        var pr = JSON.parse(reqBody);
        reqName = (pr && (pr.file_name || pr.fileName || pr.filename)) || "";
      } else if (typeof File !== "undefined" && reqBody instanceof File) {
        reqName = reqBody.name || "";
      } else if (typeof FormData !== "undefined" && reqBody instanceof FormData) {
        reqBody.forEach(function (v) {
          if (!reqName && v && typeof v === "object" && typeof v.name === "string" && v.name) reqName = v.name;
        });
      }
    } catch (_) {}
    function scan(o, depth) {
      if (!o || typeof o !== "object" || depth > 4) return;
      if (Array.isArray(o)) {
        for (var a = 0; a < o.length && a < 50; a++) scan(o[a], depth + 1);
        return;
      }
      var n = o.file_name || o.fileName || o.filename || o.name;
      var id = o.file_id || o.fileId || o.file_uuid || o.fileUuid || o.uuid || o.id;
      if (typeof id === "string") {
        if (typeof n === "string" && /\.[a-z0-9]{1,8}$/i.test(n)) _rememberFileId(n, id);
        else if (reqName && (o.file_id || o.fileId || o.file_uuid || o.fileUuid)) _rememberFileId(reqName, id);
      }
      for (var key in o) {
        if (Object.prototype.hasOwnProperty.call(o, key) && o[key] && typeof o[key] === "object") scan(o[key], depth + 1);
      }
    }
    scan(respJson, 0);
  }

  // Backup layer: remove dropped files from the outgoing chat request JSON
  // (in case the site's attachment chip could not be removed from the DOM).
  function stripExcludedFromJsonText(txt) {
    if (typeof txt !== "string" || txt.length < 2) return null;
    var ex = _activeExcluded();
    if (!ex.length) return null;
    var c0 = txt.replace(/^\s+/, "").charAt(0);
    if (c0 !== "{" && c0 !== "[") return null;
    var names = [];
    var ids = [];
    for (var i = 0; i < ex.length; i++) {
      names.push(ex[i].key);
      for (var j = 0; j < ex[i].ids.length; j++) ids.push(String(ex[i].ids[j]).toLowerCase());
    }
    var low = txt.toLowerCase();
    var quick = names.some(function (n) { return n && low.indexOf(n) >= 0; }) ||
      ids.some(function (d) { return d && low.indexOf(d) >= 0; });
    if (!quick) return null;
    var obj;
    try { obj = JSON.parse(txt); } catch (_) { return null; }
    var changed = false;
    function idHit(s) {
      var l = String(s).toLowerCase().trim();
      return ids.some(function (d) { return d && (l === d || (d.length >= 8 && l.indexOf(d) >= 0)); });
    }
    function nameHit(s) {
      var l = String(s).toLowerCase().trim();
      return names.indexOf(l) >= 0;
    }
    function dictHit(o) {
      for (var key in o) {
        if (!Object.prototype.hasOwnProperty.call(o, key)) continue;
        var v = o[key];
        if (typeof v === "string" && (idHit(v) || nameHit(v))) return true;
      }
      return false;
    }
    function walk(node, depth) {
      if (!node || typeof node !== "object" || depth > 12) return;
      if (Array.isArray(node)) {
        for (var a = node.length - 1; a >= 0; a--) {
          var el = node[a];
          if (typeof el === "string" && idHit(el)) {
            node.splice(a, 1);
            changed = true;
          } else if (el && typeof el === "object" && !Array.isArray(el) && dictHit(el)) {
            node.splice(a, 1);
            changed = true;
          } else {
            walk(el, depth + 1);
          }
        }
        return;
      }
      for (var k in node) {
        if (Object.prototype.hasOwnProperty.call(node, k) && node[k] && typeof node[k] === "object") walk(node[k], depth + 1);
      }
    }
    walk(obj, 0);
    if (!changed) return null;
    try {
      console.log("[YP-Raksha] Removed not-sent file(s) from outgoing request:", ex.map(function (e) { return e.name; }).join(", "));
      return JSON.stringify(obj);
    } catch (_) {
      return null;
    }
  }

  // Remove ONE attachment chip: the remove button whose nearest card shows this file name
  // and no other attached file name (never clears the whole composer).
  function removeFilePillPrecise(fileName) {
    var fl = _fileKey(fileName);
    if (!fl) return false;
    var stem = fl.replace(/\.[a-z0-9]{1,8}$/i, "");
    var prefix = stem.length >= 6 ? stem.slice(0, 10) : "";
    var others = [];
    for (var s = 0; s < stagedFiles.length; s++) {
      var on = _fileKey(stagedFiles[s] && stagedFiles[s].name);
      if (on && on !== fl) others.push(on);
    }
    function mentions(txt) {
      return txt.indexOf(fl) >= 0 || (stem.length >= 4 && txt.indexOf(stem) >= 0) || (prefix && txt.indexOf(prefix) >= 0);
    }
    var removed = false;
    var buttons = [];
    try { buttons = querySelectorAllDeep("button, [role='button']"); } catch (_) {
      try { buttons = Array.prototype.slice.call(document.querySelectorAll("button, [role='button']")); } catch (__) { buttons = []; }
    }
    for (var b = 0; b < buttons.length && !removed; b++) {
      var btn = buttons[b];
      if (!btn || (btn.closest && btn.closest("[id^='yp-raksha']"))) continue;
      var aria = ((btn.getAttribute("aria-label") || "") + " " + (btn.getAttribute("title") || "") + " " + (btn.getAttribute("data-testid") || "")).toLowerCase();
      var bt = (btn.textContent || "").trim();
      var isDismiss = /remove|delete|clear|dismiss|close|cancel/.test(aria) || bt === "✕" || bt === "×" || bt === "x";
      if (!isDismiss) continue;
      if (mentions(aria)) {
        passClick = true;
        try { btn.click(); removed = true; } catch (_) {} finally { passClick = false; }
        break;
      }
      var el = btn.parentElement;
      for (var depth = 0; el && depth < 6; depth++, el = el.parentElement) {
        if (el.closest && el.closest("user-query, model-response, [data-message-author-role], [class*='conversation-turn' i]")) break;
        var txt = ((el.innerText || el.textContent || "") + " " + (el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || "")).toLowerCase();
        if (txt.length > 600) break;
        if (!mentions(txt)) continue;
        if (others.some(function (o) { return o && txt.indexOf(o) >= 0; })) break;
        passClick = true;
        try { btn.click(); removed = true; } catch (_) {} finally { passClick = false; }
        break;
      }
    }
    return removed;
  }

  function excludeStagedFile(name, verdict) {
    var k = _fileKey(name);
    if (!k) return;
    var item = _stagedByName(name);
    _excludedSendFiles[k] = { name: name, verdict: verdict || "blocked", time: Date.now() };
    var chipRemoved = removeFilePillPrecise(name);
    if (item && item._dataUrl) {
      stagedImages = stagedImages.filter(function (d) { return d !== item._dataUrl; });
    }
    delete stagedFilesCache[k];
    delete stagedFilesCache[name];
    stagedFiles = stagedFiles.filter(function (f) { return f && _fileKey(f.name) !== k; });
    lastDecisionCache = { text: "", time: 0, decision: null };
    _lastAskSig = "";
    _lastAskTime = 0;
    _lastAskDecision = null;
    _lastBlockedPromptText = "";
    _lastBlockedPromptTime = 0;
    if (!chipRemoved) {
      console.warn("[YP-Raksha] Could not remove chip for '" + name + "' — it will be stripped from the request instead.");
    }
  }

  function showFileSendSummary(groups) {
    // Never list a file whose chip is already gone ("previous files" in the card).
    var _hadHard = !!((groups.blocked && groups.blocked.length) || (groups.redacted && groups.redacted.length));
    try { _pruneGhostStagedByChips(true); } catch (_) {}
    function _stillStaged(item) {
      if (!item || typeof item !== "object") return true; // bare name string (already-sent list)
      if (item.staged && stagedFiles.indexOf(item.staged) >= 0) return true;
      if (item.staged) return false;
      try { return !!_stagedByName(item.name, item.size); } catch (_) { return true; }
    }
    var b = (groups.blocked || []).filter(_stillStaged);
    var r = (groups.redacted || []).filter(_stillStaged);
    var w = (groups.warned || []).filter(_stillStaged);
    var mk = groups.masked || [];
    // Same staging filter as warned/allowed — bare name strings (no .staged) still pass.
    var sent = (groups.sent || []).filter(function (item) {
      if (item == null) return false;
      if (typeof item === "string") return !!item;
      return _stillStaged(item);
    });
    var allowed = (groups.allowed || []).filter(_stillStaged);
    if (!b.length && !r.length && !w.length && !mk.length && !allowed.length && !sent.length) {
      dismissAlertCard();
      return;
    }
    // The Blocked/Redacted file(s) that stopped this Send were removed: nothing is held any more,
    // so do not show an "Allowed (sent)" card for a Send that did not happen.
    if (_hadHard && !b.length && !r.length) {
      dismissAlertCard();
      try { scheduleComposerSendLockSync(); } catch (_) {}
      return;
    }
    _fileSummaryUntil = Date.now() + _FILE_SUMMARY_MS;
    var modalId = "yp-raksha-alert-card";
    var old = document.getElementById(modalId);
    if (old) old.remove();
    var hard = b.length > 0 || r.length > 0;
    var warnOnly = !hard && w.length > 0;
    // Warn-only Send: one Warning section. Never also paint Allowed for the same files
    // (legacy callers passed warned+sent duplicates → dual rows on Gemini/ChatGPT Enter).
    if (warnOnly && !allowed.length) {
      sent = [];
    }
    // Legacy masked-send toast path (file Redact is now hard-stop; mk stays empty on Send).
    var maskedOnly = !hard && mk.length > 0;
    var redactHardOnly = !b.length && r.length > 0;
    var maskRule = "";
    try {
      var _mrSrc = (mk[0] || r[0] || {});
      maskRule = String((_mrSrc && _mrSrc.rule) || (_mrSrc.staged && _mrSrc.staged.verdict_rule) || "").trim();
    } catch (_) { maskRule = ""; }
    var accent = hard
      ? (redactHardOnly ? "#38bdf8" : "#ef4444")
      : (maskedOnly ? "#38bdf8" : (warnOnly ? "#f59e0b" : "#22c55e"));
    var titleColor = hard
      ? (redactHardOnly ? "#38bdf8" : "#f87171")
      : (maskedOnly ? "#38bdf8" : (warnOnly ? "#fbbf24" : "#86efac"));
    var card = document.createElement("div");
    card.id = modalId;
    card.setAttribute("data-yp-file-card", "1");
    card.setAttribute("role", "alertdialog");
    card.style.cssText =
      "all:initial;display:block;box-sizing:border-box;position:fixed;left:50%;bottom:140px;transform:translateX(-50%);max-width:520px;width:fit-content;min-width:300px;max-height:60vh;overflow:auto;" +
      "z-index:2147483647;background:rgba(15,23,42,0.97);color:#f9fafb;border:1px solid " + accent + ";border-radius:12px;padding:10px 14px;" +
      "box-shadow:0 10px 30px rgba(0,0,0,0.5);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;font-size:12.5px;line-height:1.45;";
    var header = document.createElement("div");
    header.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:6px;";
    var title = document.createElement("strong");
    if (maskedOnly) {
      title.textContent = "YP-Raksha - Redacted" + (maskRule ? ": " + maskRule : "");
    } else if (redactHardOnly) {
      title.textContent = "YP-Raksha - Redacted" + (maskRule ? ": " + maskRule : "");
    } else {
      title.textContent = "🛡️ YP-Raksha - File check on send";
    }
    title.style.cssText = "font-size:11px;font-weight:700;letter-spacing:0.03em;text-transform:uppercase;color:" + titleColor + ";";
    var closeBtn = document.createElement("button");
    closeBtn.textContent = "✕";
    closeBtn.style.cssText = "background:none;border:none;color:#9ca3af;font-size:12px;cursor:pointer;padding:0 2px;line-height:1;";
    function _dismissFileSummaryKeepLock() {
      _fileSummaryUntil = 0;
      dismissAlertCard();
      // Dismissing the toast must NOT unlock Send while Block/Redact files remain.
      try { scheduleComposerSendLockSync(); } catch (_) {}
    }
    closeBtn.onclick = function () { _dismissFileSummaryKeepLock(); };
    var okBtn = document.createElement("button");
    okBtn.textContent = "OK";
    okBtn.style.cssText = "background:" + accent + ";border:none;color:#fff;font-size:11px;font-weight:700;cursor:pointer;padding:3px 10px;border-radius:6px;line-height:1.2;";
    okBtn.onclick = function () { _dismissFileSummaryKeepLock(); };
    var hdrRight = document.createElement("div");
    hdrRight.style.cssText = "display:flex;align-items:center;gap:8px;";
    hdrRight.appendChild(okBtn);
    hdrRight.appendChild(closeBtn);
    header.appendChild(title);
    header.appendChild(hdrRight);
    card.appendChild(header);
    if (maskedOnly) {
      var lead = document.createElement("div");
      lead.style.cssText = "color:#e2e8f0;margin-bottom:4px;";
      lead.textContent = "Sensitive data hidden - only the masked file was sent.";
      card.appendChild(lead);
    }
    function extractTag(item) {
      // Format: — 4.2s (100%)  (always show on Send for every file row including Allowed)
      if (!item || typeof item !== "object") return "";
      var st = item.staged || item || {};
      var ms = item.extract_ms != null ? item.extract_ms : st.extract_ms;
      var ok = item.extract_ok != null ? item.extract_ok : st.extract_ok;
      var pct = item.extract_pct != null ? item.extract_pct : st.extract_pct;
      var msN = Number(ms);
      if (!isFinite(msN) || msN < 0) {
        if (st._extract_t0) msN = Math.max(0, Date.now() - Number(st._extract_t0));
        else msN = 0;
      }
      var pctN = Number(pct);
      if (!isFinite(pctN) || pctN < 0) {
        if (ok === false) pctN = 0;
        else if (ok === true) pctN = 100;
        else return " — pending";
      }
      pctN = Math.max(0, Math.min(100, Math.round(pctN)));
      var timePart = msN >= 1000 ? ((msN / 1000).toFixed(msN >= 10000 ? 0 : 1) + "s") : (Math.round(msN) + "ms");
      return " — " + timePart + " (" + pctN + "%)";
    }
    function section(label, color, list) {
      if (!list || !list.length) return;
      var head = document.createElement("div");
      head.textContent = label;
      head.style.cssText = "font-weight:700;color:" + color + ";margin-top:6px;";
      card.appendChild(head);
      for (var i = 0; i < list.length; i++) {
        var item = list[i];
        var nm = typeof item === "string" ? item : (item && item.name) || "";
        var rule = typeof item === "object" && item && item.rule ? item.rule : "";
        if (!nm) continue;
        var row = document.createElement("div");
        row.style.cssText = "padding-left:14px;color:#e2e8f0;word-break:break-all;";
        row.textContent = "• " + nm + (rule ? "  (" + rule + ")" : "") + extractTag(item);
        card.appendChild(row);
      }
    }
    section("⛔ Blocked — remove, then Send again:", "#f87171", b);
    section("✂ Redacted — remove, then Send again:", "#38bdf8", r);
    section(hard ? "⚠ Warning (held — not sent):" : "⚠ Warning (sent):", "#fbbf24", w);
    section("✂ Redacted (masked copy sent):", "#38bdf8", mk);
    // Never list the same file under Allowed if it already appears as Warn/Block/Redact.
    var _policyTaken = {};
    function _markTaken(list) {
      for (var ti = 0; ti < (list || []).length; ti++) {
        var tn = typeof list[ti] === "string" ? list[ti] : (list[ti] && list[ti].name) || "";
        if (tn) _policyTaken[_fileKey(tn)] = true;
      }
    }
    _markTaken(b);
    _markTaken(r);
    _markTaken(w);
    _markTaken(mk);
    function _notPolicyTaken(item) {
      var nm = typeof item === "string" ? item : (item && item.name) || "";
      return nm && !_policyTaken[_fileKey(nm)];
    }
    if (hard) {
      var heldOk = allowed.filter(_notPolicyTaken);
      for (var si = 0; si < sent.length; si++) {
        var sn = typeof sent[si] === "string" ? sent[si] : (sent[si] && sent[si].name) || "";
        if (!sn || _policyTaken[_fileKey(sn)]) continue;
        heldOk.push(typeof sent[si] === "string" ? { name: sn } : sent[si]);
        _policyTaken[_fileKey(sn)] = true;
      }
      section("✅ Allowed (held — not sent):", "#86efac", heldOk);
      var none = document.createElement("div");
      none.style.cssText = "margin-top:8px;color:#94a3b8;";
      none.textContent = "Nothing was sent. Remove Blocked/Redacted files, then press Send again.";
      card.appendChild(none);
    } else if (sent.length || allowed.length) {
      // Prefer full entry objects (with extract_ms) over bare name strings.
      var okList = [];
      if (sent.length) {
        for (var oi = 0; oi < sent.length; oi++) {
          var sx = sent[oi];
          if (typeof sx === "string") {
            if (!_notPolicyTaken(sx)) continue;
            var match = null;
            for (var ai = 0; ai < allowed.length; ai++) {
              var an = typeof allowed[ai] === "string" ? allowed[ai] : (allowed[ai] && allowed[ai].name) || "";
              if (an && _fileKey(an) === _fileKey(sx)) { match = allowed[ai]; break; }
            }
            okList.push(match && typeof match === "object" ? match : { name: sx });
            _policyTaken[_fileKey(sx)] = true;
          } else if (sx && typeof sx === "object" && _notPolicyTaken(sx)) {
            okList.push(sx);
            if (sx.name) _policyTaken[_fileKey(sx.name)] = true;
          }
        }
      } else {
        okList = allowed.filter(_notPolicyTaken);
      }
      if (okList.length) section("✅ Allowed (sent):", "#86efac", okList);
    }
    (document.body || document.documentElement).appendChild(card);
    if (_bubbleDismissTimer) clearTimeout(_bubbleDismissTimer);
    // Maskable file Redact matches text toast timing (4s); hard file-check stays slightly longer.
    var dismissMs = (maskedOnly || redactHardOnly) ? 4000 : Math.max(_BUBBLE_DISMISS_MS, _FILE_SUMMARY_MS);
    _bubbleDismissTimer = setTimeout(function () {
      dismissAlertCard();
      try { scheduleComposerSendLockSync(); } catch (_) {}
    }, dismissMs);
  }

  // Per-file extract % on the file chip name only — NO big Processing popup card.
  var _fileProgressTimer = null;
  var _fileProgressLocal = {};
  var _fileProgressUntil = 0;

  function _removeOldProgressCard() {
    try {
      var old = document.getElementById("yp-raksha-progress-card");
      if (old) old.remove();
      // Legacy / stale overlays from older extension builds
      var all = document.querySelectorAll("[id^='yp-raksha-progress'], [class*='yp-raksha-progress']");
      for (var i = 0; i < all.length; i++) {
        try { all[i].remove(); } catch (_) {}
      }
    } catch (_) {}
  }

  function _requestExeFileProgress(cb) {
    try {
      var id = "prog_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 7);
      var done = false;
      function onMsg(ev) {
        if (!ev || !ev.data || ev.data.source !== "gateway-guard") return;
        if (ev.data.type !== "file_progress_result" || ev.data.id !== id) return;
        done = true;
        try { window.removeEventListener("message", onMsg); } catch (_) {}
        cb(Array.isArray(ev.data.files) ? ev.data.files : []);
      }
      window.addEventListener("message", onMsg);
      window.postMessage({
        source: "gateway-guard-page",
        nonce: guardNonce,
        type: "file_progress",
        id: id
      }, "*");
      setTimeout(function () {
        if (done) return;
        try { window.removeEventListener("message", onMsg); } catch (_) {}
        cb([]);
      }, 1200);
    } catch (_) {
      cb([]);
    }
  }

  function _composerRootForChips() {
    try {
      var active = getDeepActiveElement() || document.activeElement;
      var sels = [
        "form[class*='composer' i]",
        "div[data-testid*='composer' i]",
        "div[class*='composer' i]",
        "div[class*='input-area' i]",
        "div[class*='chat-input' i]",
        "fieldset",
        "form"
      ];
      if (active && active.closest) {
        for (var i = 0; i < sels.length; i++) {
          var f = active.closest(sels[i]);
          if (f) return f;
        }
      }
      for (var j = 0; j < sels.length; j++) {
        var n = document.querySelector(sels[j]);
        if (n) return n;
      }
    } catch (_) {}
    return null;
  }

  function _findChipCardsForFile(fileName) {
    var fl = _fileKey(fileName);
    if (!fl) return [];
    var stem = fl.replace(/\.[a-z0-9]{1,8}$/i, "");
    var prefix = stem.length >= 6 ? stem.slice(0, 10) : "";
    var root = _composerRootForChips() || document.body;
    var out = [];
    var sels =
      "[data-testid*='attachment' i], [data-testid*='file' i], [class*='attachment' i], " +
      "[class*='file-preview' i], [class*='file-tile' i], [class*='file-card' i], " +
      "[class*='file-pill' i], [class*='upload' i], div.group, div.relative";
    var nodes = [];
    try { nodes = Array.prototype.slice.call(root.querySelectorAll(sels)); } catch (_) { nodes = []; }
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      if (!el || (el.closest && el.closest("[id^='yp-raksha']"))) continue;
      if (el.closest && el.closest("user-query, model-response, [data-message-author-role], nav, aside")) continue;
      var txt = ((el.innerText || el.textContent || "") + " " + (el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || "")).toLowerCase();
      if (txt.length > 500) continue;
      if (txt.indexOf(fl) >= 0 || (stem.length >= 4 && txt.indexOf(stem) >= 0) || (prefix && txt.indexOf(prefix) >= 0)) {
        out.push(el);
      }
    }
    // Keep only the innermost matches: a wrapper that contains another match is the
    // composer/form around the chip, and badging it put stray "85%" lines on the page.
    var inner = [];
    for (var a = 0; a < out.length; a++) {
      var hasChild = false;
      for (var b = 0; b < out.length; b++) {
        if (a !== b && out[a] !== out[b] && out[a].contains && out[a].contains(out[b])) { hasChild = true; break; }
      }
      if (!hasChild) inner.push(out[a]);
    }
    return inner;
  }

  function _removeChipPercentForFile(fileName) {
    var k = _fileKey(fileName);
    if (!k) return;
    try {
      var badges = document.querySelectorAll(".yp-raksha-pct");
      for (var i = 0; i < badges.length; i++) {
        if (badges[i].getAttribute("data-yp-pct-file") === k) {
          try { badges[i].remove(); } catch (_) {}
        }
      }
    } catch (_) {}
  }

  function _chipStageDone(stage) {
    var st = String(stage || "").toLowerCase();
    return st === "done" || st === "failed" || st === "blocked" || st === "redacted" || st === "allowed" ||
      st === "error" || st === "complete" || st === "completed" || st === "cancelled" || st === "canceled" ||
      st === "skipped" || st === "removed";
  }

  /** True only while this file is still staged and waiting for its verdict. */
  function _fileStillScanning(fileName) {
    var k = _fileKey(fileName);
    try {
      for (var i = 0; i < (stagedFiles || []).length; i++) {
        var f = stagedFiles[i];
        if (f && f.name && _fileKey(f.name) === k) return !!(f.scan_pending && !f.verdict);
      }
    } catch (_) {}
    return false;
  }

  function _setChipNamePercent(fileName, percent, clear) {
    var fileKey = _fileKey(fileName);
    if (clear || percent >= 100 || !_fileStillScanning(fileName)) {
      _removeChipPercentForFile(fileName);
      return;
    }
    var cards = _findChipCardsForFile(fileName);
    var placed = null;
    for (var c = 0; c < cards.length && !placed; c++) {
      var card = cards[c];
      var badge = null;
      try {
        var existing = card.querySelectorAll(".yp-raksha-pct");
        for (var e = 0; e < existing.length; e++) {
          if (existing[e].getAttribute("data-yp-pct-file") === fileKey) { badge = existing[e]; break; }
        }
      } catch (_) {}
      if (!badge) {
        badge = document.createElement("span");
        badge.className = "yp-raksha-pct";
        badge.setAttribute("data-yp-pct", "1");
        badge.setAttribute("data-yp-pct-file", fileKey);
        badge.style.cssText =
          "display:inline;margin-left:4px;font-size:11px;font-weight:600;color:#0284c7;" +
          "font-variant-numeric:tabular-nums;white-space:nowrap;vertical-align:baseline;";
        // Prefer appending next to a filename-looking text node/span
        var nameEl = null;
        try {
          var spans = card.querySelectorAll("span, p, div, a");
          var fl = _fileKey(fileName);
          var stem = fl.replace(/\.[a-z0-9]{1,8}$/i, "");
          for (var s = 0; s < spans.length; s++) {
            var t = (spans[s].textContent || "").toLowerCase().trim();
            if (!t || t.length > 120) continue;
            if (t.indexOf(fl) >= 0 || (stem.length >= 4 && t.indexOf(stem) >= 0)) {
              nameEl = spans[s];
              break;
            }
          }
        } catch (_) {}
        if (!nameEl || !nameEl.parentNode) continue; // no filename here → never append to a container
        if (nameEl.nextSibling) nameEl.parentNode.insertBefore(badge, nameEl.nextSibling);
        else nameEl.parentNode.appendChild(badge);
      }
      badge.textContent = " " + percent + "%";
      placed = badge;
    }
    // Drop any other badge for this file (old copies left on wrappers / thumbnails).
    try {
      var all = document.querySelectorAll(".yp-raksha-pct");
      for (var x = 0; x < all.length; x++) {
        var b = all[x];
        if (b === placed) continue;
        var bk = b.getAttribute("data-yp-pct-file");
        if (!bk || bk === fileKey) { try { b.remove(); } catch (_) {} }
      }
    } catch (_) {}
  }

  function _clearAllChipPercents() {
    try {
      var badges = document.querySelectorAll(".yp-raksha-pct");
      for (var i = 0; i < badges.length; i++) {
        try { badges[i].remove(); } catch (_) {}
      }
    } catch (_) {}
  }

  function applyFilePercentsOnChips(rows) {
    _removeOldProgressCard();
    var active = {};
    for (var i = 0; i < (rows || []).length; i++) {
      var r = rows[i] || {};
      var nm = String(r.name || "");
      if (!nm) continue;
      var pct = Math.max(0, Math.min(100, parseInt(r.percent, 10) || 0));
      var stage = String(r.stage || "");
      var done = pct >= 100 || _chipStageDone(stage) || !_fileStillScanning(nm);
      active[_fileKey(nm)] = true;
      _setChipNamePercent(nm, pct, done);
    }
    // Clear badges for staged files no longer processing
    try {
      for (var j = 0; j < (stagedFiles || []).length; j++) {
        var f = stagedFiles[j];
        if (!f || !f.name) continue;
        var k = _fileKey(f.name);
        if (!active[k] && (!f.scan_pending || f.verdict)) {
          _setChipNamePercent(f.name, 100, true);
        }
      }
    } catch (_) {}
  }

  function refreshFileProcessingPanel() {
    _removeOldProgressCard();
    var localMap = {};
    try {
      for (var i = 0; i < (stagedFiles || []).length; i++) {
        var f = stagedFiles[i];
        if (!f || !f.name) continue;
        if (f.scan_pending && !f.verdict) {
          var k = _fileKey(f.name);
          if (!localMap[k]) {
            var prev = _fileProgressLocal[k] || { percent: 8, started: Date.now() };
            var elapsed = Date.now() - (prev.started || Date.now());
            var ramp = Math.min(40, 8 + Math.floor(elapsed / 400));
            localMap[k] = { name: f.name, percent: Math.max(prev.percent || 0, ramp), stage: "processing", started: prev.started || Date.now() };
          }
        }
      }
    } catch (_) {}
    _fileProgressLocal = localMap;
    _requestExeFileProgress(function (exeRows) {
      var byKey = {};
      Object.keys(localMap).forEach(function (k) { byKey[k] = localMap[k]; });
      (exeRows || []).forEach(function (r) {
        if (!r || !r.name) return;
        if (_chipStageDone(r.stage) || !_fileStillScanning(r.name)) return;
        var k2 = _fileKey(r.name);
        var cur = byKey[k2] || { name: r.name, percent: 0, stage: "processing" };
        var exePct = parseInt(r.percent, 10) || 0;
        cur.percent = Math.max(cur.percent || 0, exePct);
        if (r.stage) cur.stage = r.stage;
        cur.name = r.name || cur.name;
        byKey[k2] = cur;
      });
      var pending = Object.keys(byKey).map(function (k) { return byKey[k]; });
      if (!pending.length) {
        _clearAllChipPercents();
        _removeOldProgressCard();
        return;
      }
      applyFilePercentsOnChips(pending);
    });
  }

  function startFileProcessingWatch() {
    // ONLY used from Send-wait path — small chip % , never the old big Processing card.
    _removeOldProgressCard();
    refreshFileProcessingPanel();
    if (_fileProgressTimer) return;
    _fileProgressTimer = setInterval(function () {
      var anyPending = false;
      try {
        for (var i = 0; i < (stagedFiles || []).length; i++) {
          var f = stagedFiles[i];
          if (f && f.scan_pending && !f.verdict) { anyPending = true; break; }
        }
      } catch (_) {}
      _removeOldProgressCard();
      refreshFileProcessingPanel();
      if (!anyPending && Date.now() > _fileProgressUntil) {
        clearInterval(_fileProgressTimer);
        _fileProgressTimer = null;
        setTimeout(function () {
          _clearAllChipPercents();
          _removeOldProgressCard();
        }, 600);
      } else if (anyPending) {
        _fileProgressUntil = Date.now() + 1500;
      }
    }, 400);
  }

  // Hard kill any leftover big Processing overlay from older extension builds.
  try {
    _removeOldProgressCard();
    setInterval(function () { _removeOldProgressCard(); }, 800);
  } catch (_) {}

  function postExcludedFilesLog(list, verdict, caption) {
    if (!list || !list.length) return;
    var rules = [];
    for (var i = 0; i < list.length; i++) {
      if (list[i].rule && rules.indexOf(list[i].rule) < 0) rules.push(list[i].rule);
    }
    var ruleTxt = rules.join(", ") || (verdict === "redacted" ? "Guard Rule (Redact)" : "Guard Rule (Block)");
    if (verdict === "redacted") ruleTxt += " — Redact (file not sent)";
    var isVf = /file verification failed/i.test(ruleTxt) || verdict === "verification_failed";
    var actOut = verdict === "redacted" ? "Redacted" : (isVf ? "Verification Failed" : "Blocked");
    try {
      window.postMessage({
        source: "gateway-guard-page",
        nonce: guardNonce,
        id: "file_excl_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
        prompt: caption || "",
        // Send the file content too, so the EXE extracts it and the Prompt Log row shows
        // the real text + View for Blocked / Redacted files (was name only: 17-24 tokens).
        files: _filesForPromptLog(list.map(function (f) {
          var st = f.staged || {};
          return {
            name: f.name,
            originalName: st.originalName || f.originalName || f.name,
            size: f.size || st.size || 0,
            type: f.type || st.type || "",
            text: st.text || "",
            base64: st.base64 || "",
            staged: st
          };
        })),
        upload_images: [],
        host: location.hostname,
        url: location.href,
        is_blocked: true,
        // Persist Prompt Log for Blocked/Redacted/VF Send-stop (file check must not miss).
        eval_only: true,
        send_log: true,
        action: actOut,
        rule: isVf ? "File Verification Failed" : ruleTxt,
        excluded_files: list.map(function (f) { return f.name; }).concat(
          [].concat.apply([], list.map(function (f) { return (f.staged && f.staged._aliases) || []; }))
        ),
        excluded_verdict: actOut
      }, "*");
    } catch (_) {}
  }

  // True when Guard blocked/redacted ONLY because of the prompt text: it answered with an explicit EMPTY
  // violating_files list, no per-file verdicts and it is not a verification failure. Clean attached files
  // must then keep their own verdict (they used to all be re-marked Blocked, locking Send for good files).
  // Anything unclear (no list, verification failed, unmatched names) stays fail-closed.
  function _isPromptOnlyDecision(decision) {
    try {
      if (!decision) return false;
      var a = String(decision.action || "").toLowerCase();
      if (a === "verification failed" || String(decision.rule || "") === "File Verification Failed") return false;
      if (!Array.isArray(decision.violating_files) || decision.violating_files.length) return false;
      if (decision.file_verdicts && typeof decision.file_verdicts === "object" && Object.keys(decision.file_verdicts).length) return false;
      if (decision.redacted_files && typeof decision.redacted_files === "object" && Object.keys(decision.redacted_files).length) return false;
      return true;
    } catch (_) {
      return false;
    }
  }

  // Send-time EXE check said files are bad: mark verdicts and FULL-STOP (do not auto-resend).
  // User must remove Blocked/Redacted chips, then press Send again.
  function autoDropViolatingFiles(decision) {
    if (!decision) return false;
    var act = String(decision.action || "").toLowerCase();
    var bad = decision.blocked || act === "blocked" || act === "block" || act === "redacted" || act === "redact" || act === "verification failed";
    if (!bad) return false;
    var groups = { blocked: [], redacted: [], warned: [], allowed: [], sent: [] };
    var marked = 0;
    var markedKeys = {};
    var vList = Array.isArray(decision.violating_files) ? decision.violating_files : [];
    for (var i = 0; i < vList.length; i++) {
      var vn = vList[i];
      var st = _stagedByName(vn);
      if (!st) continue;
      var v = verdictFromDecision(decision, st.name);
      if (act === "redacted" || act === "redact") v = "redacted";
      if (v !== "blocked" && v !== "redacted") v = "blocked";
      setFileVerdict(st, v, decision.rule || "", decision.message || "");
      var entry = {
        name: st.name,
        rule: st.verdict_rule || decision.rule || "",
        extract_ms: st.extract_ms,
        extract_ok: st.extract_ok,
        extract_pct: st.extract_pct,
        staged: st
      };
      if (v === "redacted") groups.redacted.push(entry);
      else groups.blocked.push(entry);
      markedKeys[_fileKey(st.name)] = true;
      marked++;
    }

    // Fail-closed guarantee: If decision is blocked/bad and files are staged,
    // but filename matching missed (e.g. rename, quotes, truncation) or violating_files was empty:
    // Mark ALL staged files with the bad verdict!
    if (!marked && stagedFiles.length > 0 && !_isPromptOnlyDecision(decision)) {
      for (var sm = 0; sm < stagedFiles.length; sm++) {
        var sfBad = stagedFiles[sm];
        if (!sfBad || !sfBad.name) continue;
        var vBad = (act === "redacted" || act === "redact") ? "redacted" : "blocked";
        setFileVerdict(sfBad, vBad, decision.rule || "", decision.message || "");
        var entryBad = {
          name: sfBad.name,
          rule: sfBad.verdict_rule || decision.rule || "",
          extract_ms: sfBad.extract_ms,
          extract_ok: sfBad.extract_ok,
          extract_pct: sfBad.extract_pct,
          staged: sfBad
        };
        if (vBad === "redacted") groups.redacted.push(entryBad);
        else groups.blocked.push(entryBad);
        markedKeys[_fileKey(sfBad.name)] = true;
        marked++;
      }
    }
    if (!marked) return false;

    for (var s = 0; s < stagedFiles.length; s++) {
      var sf = stagedFiles[s];
      if (!sf || !sf.name) continue;
      if (markedKeys[_fileKey(sf.name)]) continue;
      var sv = sf.verdict || (sf.is_blocked ? "blocked" : (sf.is_warned ? "warned" : "allowed"));
      var se = { name: sf.name, rule: sf.verdict_rule || "", extract_ms: sf.extract_ms, extract_ok: sf.extract_ok, extract_pct: sf.extract_pct, staged: sf };
      if (sv === "warned") groups.warned.push(se);
      else if (sv === "blocked") groups.blocked.push(se);
      else if (sv === "redacted") groups.redacted.push(se);
      else groups.allowed.push(se);
    }

    // Lock composer send button so user cannot send while bad files remain
    try {
      var lockRule = (groups.blocked[0] && (groups.blocked[0].rule || (groups.blocked[0].staged && groups.blocked[0].staged.verdict_rule)))
        || (groups.redacted[0] && (groups.redacted[0].rule || (groups.redacted[0].staged && groups.redacted[0].staged.verdict_rule)))
        || decision.rule
        || "File Security Policy";
      setComposerSendLocked(true, lockRule);
      _lastBlockedPromptTime = Date.now();
    } catch (_) {}

    postExcludedFilesLog(groups.blocked, "blocked", "");
    postExcludedFilesLog(groups.redacted, "redacted", "");
    // Detailed per-file card only — shows ⛔ Blocked — remove, then Send again:
    showFileSendSummary(groups);
    return true;
  }

  function _pickByName(map, name) {
    if (!map || typeof map !== "object") return "";
    var k = _fileKey(name);
    var ak = _aliasKey(name);
    var aliasVal = "";
    var onlyVal = "";
    var onlyCount = 0;
    for (var n in map) {
      if (!Object.prototype.hasOwnProperty.call(map, n)) continue;
      if (_fileKey(n) === k) return map[n];
      if (!aliasVal && _aliasKey(n) === ak) aliasVal = map[n];
      onlyVal = map[n];
      onlyCount++;
    }
    if (aliasVal) return aliasVal;
    // Renamed chip / single-file map — still return the only entry.
    if (onlyCount === 1) return onlyVal;
    return "";
  }

  function _isTextLikeFile(item) {
    var t = String((item && item.type) || "").toLowerCase();
    if (t.indexOf("text/") === 0 || t.indexOf("json") >= 0 || t.indexOf("xml") >= 0 || t.indexOf("csv") >= 0) return true;
    return /\.(txt|csv|tsv|md|markdown|json|jsonl|xml|yaml|yml|log|ini|cfg|conf|env|sql|py|js|ts|java|go|rs|c|cpp|h|cs|php|rb|sh|ps1|bat|html|htm|css)$/i.test(String((item && item.name) || ""));
  }

  function _maskedFileName(name) {
    var m = String(name || "file").match(/^(.*?)(\.[^.]+)?$/);
    return (m[1] || "file") + " (redacted)" + (m[2] || "");
  }

  function _bytesFromB64(b64) {
    var bin = atob(String(b64 || "").split(",").pop()), u = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
    return u;
  }

  function _findComposerFileInput(files) {
    var inputs = [];
    try { inputs = querySelectorAllDeep("input[type='file']"); } catch (_) {
      try { inputs = Array.prototype.slice.call(document.querySelectorAll("input[type='file']")); } catch (__) { inputs = []; }
    }
    var needsDocs = files.some(function (f) { return !/^image\//i.test(f.type || ""); });
    var best = null, bestInForm = false;
    for (var i = 0; i < inputs.length; i++) {
      var inp = inputs[i];
      var acc = (inp.getAttribute("accept") || "").toLowerCase();
      var imageOnly = acc && acc.indexOf("image/") >= 0 && acc.indexOf("application") < 0 && acc.indexOf("*/*") < 0 && acc.indexOf(".") < 0;
      if (needsDocs && imageOnly) continue;
      var inForm = Boolean(inp.closest && inp.closest("form, fieldset, [class*='composer' i]"));
      if (!best || (inForm && !bestInForm)) { best = inp; bestInForm = inForm; }
    }
    return best;
  }

  // Redact rule + maskable file: attach the EXE's masked copy as "<name> (redacted).<ext>",
  // wait for the site to finish uploading it, then call done(true). done(false) = not attached.
  function attachMaskedFiles(entries, done) {
    var files = [];
    var already = 0;
    for (var i = 0; i < entries.length; i++) {
      var st = entries[i].staged;
      var mname = _maskedFileName(st.name);
      // A masked copy of this file was already attached for this Send — never attach a second one.
      var prevMasked = null;
      for (var pm = 0; pm < stagedFiles.length; pm++) {
        var sf = stagedFiles[pm];
        if (sf && sf.masked_from && _aliasKey(sf.masked_from) === _aliasKey(st.name) && Date.now() - (sf.timestamp || 0) < EXCLUDE_TTL_MS) { prevMasked = sf; break; }
      }
      if (prevMasked) {
        entries[i].maskedName = prevMasked.name;
        already++;
        continue;
      }
      try {
        var f = st.masked_b64
          ? new File([_bytesFromB64(st.masked_b64)], mname, { type: st.type || "application/octet-stream", lastModified: Date.now() })
          : new File([st.masked_text], mname, { type: st.type || "text/plain", lastModified: Date.now() });
        files.push(f);
        entries[i].maskedName = mname;
        pushStagedFile({
          name: mname, size: f.size, type: f.type, text: st.masked_text || "", base64: st.masked_b64 || "",
          timestamp: Date.now(), sniffedType: "", scan_pending: false, verdict: "allowed", is_blocked: false,
          pre_action: "Redacted", pre_rule: st.verdict_rule || "", masked_from: st.name
        });
      } catch (_) {}
    }
    if (!files.length && already) { done(true); return; }
    var input = files.length ? _findComposerFileInput(files) : null;
    if (!input) { done(false); return; }
    try {
      input.files = _gwDataTransfer(files).files;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
    } catch (_) { done(false); return; }
    var start = Date.now();
    var poll = setInterval(function () {
      var pills = queryDOMAttachmentPillNames().join(" | ");
      var shown = files.every(function (mf) {
        var k = _fileKey(mf.name);
        return pills.indexOf(k) >= 0 || pills.indexOf(k.replace(/\.[a-z0-9]{1,8}$/i, "").slice(0, 14)) >= 0;
      });
      var ready = Boolean(findComposerSendButton());
      var waited = Date.now() - start;
      if ((shown && ready && waited > 1500) || waited > 25000) {
        clearInterval(poll);
        done(shown);
      }
    }, 400);
  }

  // Tell the EXE/proxy that these original files are not part of the Send (no Prompt Log row).
  function recordExcludedOnly(names, verdict) {
    if (!names || !names.length) return;
    try {
      window.postMessage({
        source: "gateway-guard-page", nonce: guardNonce,
        id: "file_excl_rec_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
        prompt: "", files: names.map(function (n) { return { name: n }; }), upload_images: [],
        host: location.hostname, url: location.href, eval_only: true,
        excluded_files: names, excluded_verdict: verdict || "Redacted"
      }, "*");
    } catch (_) {}
  }

  var _composerSendLocked = false;
  var _composerSendLockReason = "";
  var _composerSendLockTimer = null;
  var _composerSendLockApplying = false;

  // Narrow: only real composer Send controls (never generic submit / page buttons).
  var _SEND_BTN_SELECTOR =
    "button[data-testid='send-button'], button[data-testid='composer-send-button'], button[data-testid*='send-button' i], [data-test-id='send-button-container'] button, [data-testid='send-button-container'] button, button[aria-label='Send message'], button[aria-label='Submit message'], button[aria-label*='Send message' i], button[aria-label*='Submit message' i], button[aria-label*='Send' i], button[class*='send' i], [class*='send-button' i], [class*='SendButton' i], div[role='button'][aria-label*='Send' i], div[role='button'][class*='send' i]";

  function findAllComposerSendButtons() {
    var out = [];
    var seen = [];
    try {
      var sendBtns = querySelectorAllDeep(_SEND_BTN_SELECTOR);
      for (var i = 0; i < sendBtns.length; i++) {
        var sb = sendBtns[i];
        if (!sb || (sb.closest && sb.closest("[id^='yp-raksha']"))) continue;
        if (seen.indexOf(sb) >= 0) continue;
        var lab = ((sb.getAttribute("aria-label") || "") + " " + (sb.getAttribute("data-testid") || "") + " " + (sb.getAttribute("data-test-id") || "") + " " + ((sb.className && sb.className.toString) ? sb.className.toString() : "")).toLowerCase();
        if (lab.indexOf("stop") >= 0 || lab.indexOf("cancel") >= 0 || lab.indexOf("mic") >= 0 || lab.indexOf("attach") >= 0) continue;
        // Must look like a send control — avoid disabling random UI buttons.
        var isSend =
          lab.indexOf("send-button") >= 0 ||
          lab.indexOf("send message") >= 0 ||
          lab.indexOf("submit message") >= 0 ||
          lab.indexOf("send") >= 0 ||
          (sb.closest && sb.closest("[data-test-id='send-button-container'], [data-testid='send-button-container']"));
        if (!isSend) continue;
        seen.push(sb);
        out.push(sb);
      }
      if (!out.length) {
        var iconSend = findIconOnlySendButton();
        if (iconSend) out.push(iconSend);
      }
    } catch (_) {}
    return out;
  }

  // Unlabelled / icon-only Send (generic AI sites): only consulted when no labelled Send exists.
  function findIconOnlySendButton() {
    try {
      var labelled = querySelectorAllDeep("button[aria-label*='submit' i], button[title*='submit' i], [role='button'][aria-label*='submit' i]");
      for (var i = labelled.length - 1; i >= 0; i--) {
        var lb = labelled[i];
        if (!lb || (lb.closest && lb.closest("[id^='yp-raksha']"))) continue;
        var lt = ((lb.getAttribute("aria-label") || "") + " " + (lb.title || "")).toLowerCase();
        if (lt.indexOf("feedback") >= 0 || lt.indexOf("stop") >= 0 || lt.indexOf("cancel") >= 0) continue;
        if (lb.offsetParent !== null) return lb;
      }
      var comp = document.activeElement;
      var isComp = comp && (comp.tagName === "TEXTAREA" || comp.isContentEditable);
      if (!isComp) {
        var vis = querySelectorAllDeep("textarea, [contenteditable='true'], [role='textbox']");
        comp = null;
        for (var v = 0; v < vis.length; v++) {
          if (vis[v] && vis[v].offsetParent !== null) { comp = vis[v]; break; }
        }
      }
      if (!comp) return null;
      var form = comp.closest ? comp.closest("form") : null;
      if (form) {
        var subs = form.querySelectorAll("button[type='submit'], input[type='submit']");
        for (var f = subs.length - 1; f >= 0; f--) {
          if (subs[f] && subs[f].offsetParent !== null) return subs[f];
        }
      }
      var cRect = comp.getBoundingClientRect();
      var nodes = querySelectorAllDeep("button, [role='button']");
      var best = null;
      var bestLeft = -Infinity;
      for (var j = 0; j < nodes.length; j++) {
        var n = nodes[j];
        if (!n || (n.closest && n.closest("[id^='yp-raksha']"))) continue;
        var lab = ((n.getAttribute("aria-label") || "") + " " + (n.title || "") + " " + (n.getAttribute("data-testid") || "")).toLowerCase();
        if (/stop|cancel|attach|upload|mic|voice|new chat|menu|settings|model|plus|add|tool|emoji/.test(lab)) continue;
        if (!n.querySelector("svg")) continue;
        var r = n.getBoundingClientRect();
        if (r.width < 8 || r.height < 8 || r.width > 96 || r.height > 96) continue;
        if (Math.abs((r.top + r.bottom) / 2 - (cRect.top + cRect.bottom) / 2) > 72 && (r.top > cRect.bottom + 72 || r.bottom < cRect.top)) continue;
        if (r.left < cRect.left + cRect.width / 2) continue;
        if (r.left > bestLeft) { best = n; bestLeft = r.left; }
      }
      return best;
    } catch (_) {
      return null;
    }
  }

  function findDeepSeekSendCandidates() {
    var out = [];
    try {
      var tas = querySelectorAllDeep("textarea");
      var ta = null;
      for (var i = 0; i < tas.length; i++) {
        if (tas[i] && tas[i].offsetParent !== null) { ta = tas[i]; break; }
      }
      if (!ta) return out;
      var taRect = ta.getBoundingClientRect();
      var nodes = querySelectorAllDeep("button, [role='button']");
      for (var j = 0; j < nodes.length; j++) {
        var n = nodes[j];
        if (!n || (n.closest && n.closest("[id^='yp-raksha']"))) continue;
        var lab = ((n.getAttribute("aria-label") || "") + " " + (n.title || "")).toLowerCase();
        if (lab.indexOf("stop") >= 0 || lab.indexOf("attach") >= 0 || lab.indexOf("upload") >= 0 ||
            lab.indexOf("mic") >= 0 || lab.indexOf("voice") >= 0 || lab.indexOf("new chat") >= 0) continue;
        var r = n.getBoundingClientRect();
        if (r.width < 8 || r.height < 8 || r.width > 96 || r.height > 96) continue;
        var midY = (r.top + r.bottom) / 2;
        var taMidY = (taRect.top + taRect.bottom) / 2;
        if (Math.abs(midY - taMidY) > 72) continue;
        if (r.left < taRect.left - 8) continue;
        if (!n.querySelector("svg") && lab.indexOf("send") < 0) continue;
        out.push(n);
      }
    } catch (_) {}
    return out;
  }

  function findComposerSendButton() {
    try {
      var sendBtns = findAllComposerSendButtons();
      for (var i = sendBtns.length - 1; i >= 0; i--) {
        var sb = sendBtns[i];
        if (sb && !sb.disabled && sb.getAttribute("aria-disabled") !== "true" && sb.getAttribute("data-yp-send-locked") !== "1") return sb;
      }
      if (sendBtns.length) return sendBtns[sendBtns.length - 1];
    } catch (_) {}
    return null;
  }

  function applyComposerSendLockToEl(el, lock) {
    if (!el) return;
    try {
      if (lock) {
        if (el.getAttribute("data-yp-send-locked") === "1") return; // already locked — avoid churn
        el.setAttribute("data-yp-send-locked", "1");
        el.setAttribute("aria-disabled", "true");
        // Do NOT set el.disabled = true — React/Angular re-render wars freeze ChatGPT/Claude UI.
        el.style.setProperty("pointer-events", "none", "important");
        el.style.setProperty("opacity", "0.45", "important");
        el.style.setProperty("cursor", "not-allowed", "important");
        var wrap = el.closest ? el.closest("[data-test-id='send-button-container'], [data-testid='send-button-container']") : null;
        if (wrap && wrap.getAttribute("data-yp-send-locked") !== "1") {
          wrap.setAttribute("data-yp-send-locked", "1");
          wrap.style.setProperty("pointer-events", "none", "important");
        }
      } else if (el.getAttribute("data-yp-send-locked") === "1") {
        el.removeAttribute("data-yp-send-locked");
        el.removeAttribute("aria-disabled");
        el.style.removeProperty("pointer-events");
        el.style.removeProperty("opacity");
        el.style.removeProperty("cursor");
        var wrap2 = el.closest ? el.closest("[data-test-id='send-button-container'], [data-testid='send-button-container']") : null;
        if (wrap2 && wrap2.getAttribute("data-yp-send-locked") === "1") {
          wrap2.removeAttribute("data-yp-send-locked");
          wrap2.style.removeProperty("pointer-events");
        }
      }
    } catch (_) {}
  }

  function setComposerSendLocked(lock, reason) {
    if (_composerSendLockApplying) return;
    _composerSendLockApplying = true;
    try {
      _composerSendLocked = !!lock;
      _composerSendLockReason = lock ? (reason || _composerSendLockReason || "Security Policy") : "";
      var btns = findAllComposerSendButtons();
      for (var i = 0; i < btns.length; i++) applyComposerSendLockToEl(btns[i], lock);
    } finally {
      _composerSendLockApplying = false;
    }
  }

  function syncComposerSendLockFromText() {
    if (!armed) {
      setComposerSendLocked(false, "");
      return;
    }
    try {
      // Same format as blocked prompt: any Blocked/Redacted file keeps Send OFF
      // until the user removes that file (chip gone + staging cleared).
      var hardFile = hasHardBlockedStagedFiles();
      if (hardFile) {
        setComposerSendLocked(
          true,
          hardFile.verdict_rule || hardFile.blocked_reason || "File Security Policy"
        );
        return;
      }

      var text = stripInvisible(composerFrom(getDeepActiveElement()) || composerFrom(document.activeElement) || composerFrom(null));
      if (!text || !String(text).trim()) {
        setComposerSendLocked(false, "");
        clearUiSendBlockGate();
        return;
      }
      if (isTelemetryOrNoiseText(text)) {
        setComposerSendLocked(false, "");
        clearUiSendBlockGate();
        return;
      }
      var dec = evaluateClientRules(text, []);
      if (dec && dec.blocked) {
        // Silent lock while typing — NO warning toast until Enter/Send.
        // Do NOT start a multi-second network sticky gate — next Send rechecks.
        setComposerSendLocked(true, dec.rule || "Security Policy");
      } else {
        setComposerSendLocked(false, "");
        clearUiSendBlockGate();
      }
    } catch (_) {}
  }

  function scheduleComposerSendLockSync() {
    if (_composerSendLockTimer) clearTimeout(_composerSendLockTimer);
    _composerSendLockTimer = setTimeout(function () {
      _composerSendLockTimer = null;
      syncComposerSendLockFromText();
    }, 120);
  }

  // Gemini/Copilot specials only when Target Domains armed this host.
  function isGeminiChatHost() {
    try {
      if (!armed) return false;
      var h = String((location && location.hostname) || "").toLowerCase();
      return h.indexOf("gemini.google.com") >= 0 || h.indexOf("bard.google.com") >= 0 || h.indexOf("aistudio.google.com") >= 0;
    } catch (_) {
      return false;
    }
  }

  function isCopilotChatHost() {
    try {
      if (!armed) return false;
      var h = String((location && location.hostname) || "").toLowerCase();
      return (
        h.indexOf("copilot.microsoft.com") >= 0 ||
        h.indexOf("copilot.cloud.microsoft") >= 0 ||
        h.indexOf("copilot.com") >= 0 ||
        h.indexOf("githubcopilot.com") >= 0
      );
    } catch (_) {
      return false;
    }
  }

  // Strong upload URL signals only — bare "/files" substring was too broad (mixed APIs).
  function isLikelyPureUploadUrl(url) {
    var low = String(url || "").toLowerCase();
    if (!low) return false;
    if (low.indexOf("blob.core.windows.net") >= 0) return true;
    if (low.indexOf("/backend-api/files") >= 0) return true;
    if (low.indexOf("/media/upload") >= 0) return true;
    if (low.indexOf("/convert_document") >= 0) return true;
    if (low.indexOf("/upload") >= 0) return true;
    if (low.indexOf("/attachments") >= 0 && (low.indexOf("upload") >= 0 || low.indexOf("file") >= 0)) return true;
    // Path segment /files or /files/... — not arbitrary "...files..." substrings.
    if (/\/files(?:\/|\?|$)/.test(low)) return true;
    return false;
  }

  // Generic: EVERY armed Target domain gets the hard-stop + full staged-bytes snapshot Send.
  // No per-site list — a newly added Target must get the same file/prompt guarantees
  // (the old 5-host list left other Targets on a 10s staged-file window → missed files).
  function isHardGuardChatHost() {
    return !!armed;
  }

  function redactClearDelays() {
    return isCopilotChatHost() ? _REDACT_CLEAR_DELAYS_COPILOT_MS : _REDACT_CLEAR_DELAYS_MS;
  }

  function scheduleRedactComposerClear(redactedText) {
    redactClearDelays().forEach(function (d) {
      setTimeout(function () { clearComposerIfRedacted(redactedText); }, d);
    });
  }

  function _dispatchComposerEnter(target) {
    if (!target) return false;
    try { target.focus(); } catch (_) {}
    var ke = { key: "Enter", code: "Enter", bubbles: true, cancelable: true, composed: true, keyCode: 13, which: 13 };
    try { target.dispatchEvent(new KeyboardEvent("keydown", ke)); } catch (_) {}
    try { target.dispatchEvent(new KeyboardEvent("keypress", ke)); } catch (_) {}
    try { target.dispatchEvent(new KeyboardEvent("keyup", ke)); } catch (_) {}
    return true;
  }

  function _findRedactResendComposer(enterTarget) {
    try {
      if (enterTarget && enterTarget.isConnected) return enterTarget;
    } catch (_) {}
    try {
      var active = getDeepActiveElement() || document.activeElement;
      if (active && (active.tagName === "TEXTAREA" || active.tagName === "INPUT" ||
          active.isContentEditable || (active.getAttribute && active.getAttribute("contenteditable") === "true"))) {
        return active;
      }
    } catch (_) {}
    try {
      var deep = querySelectorAllDeep(
        "copilot-composer textarea, copilot-text-input textarea, cib-text-input textarea, " +
        "textarea[placeholder*='Message' i], textarea[aria-label*='Message' i], " +
        "[contenteditable='true'][role='textbox'], textarea"
      );
      for (var i = 0; i < deep.length; i++) {
        var el = deep[i];
        if (!el) continue;
        var r = el.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) return el;
      }
    } catch (_) {}
    return null;
  }

  function finishRedactAndResend(opts) {
    opts = opts || {};
    var original = opts.original || "";
    var redactedText = opts.redactedText || "";
    var btn = opts.btn || null;
    var enterTarget = opts.enterTarget || null;
    var nowFin = Date.now();
    if (nowFin < _redactResendBusyUntil) return;
    _redactResendBusyUntil = nowFin + (isCopilotChatHost() ? 2200 : 1200);
    _lastRedactedOriginal = original;
    _lastRedactedReplacement = redactedText;
    _lastRedactedTime = nowFin;
    _lastRedactedPromptText = redactedText;
    _lastHandledPromptText = redactedText;
    _lastHandledPromptTime = nowFin;
    _lastAskDecision = opts.decision || { action: "Redacted", redacted_prompt: redactedText, blocked: false };
    setComposerText(redactedText);
    if (opts.message) showBubble(opts.message, opts.rule || "Data Redaction", _bmBubbleKind(opts.decision));
    passKey = true;
    passClick = true;
    _passUntil = nowFin + Math.max(_PASS_RESEND_MS, isCopilotChatHost() ? 2500 : _PASS_RESEND_MS);
    var resendDelay = isCopilotChatHost() ? 280 : _REDACT_RESEND_DELAY_MS;
    setTimeout(function () {
      try {
        // Copilot: keyboard Enter path is stable; synthetic Send often becomes Stop.
        if (isCopilotChatHost()) {
          if (_dispatchComposerEnter(_findRedactResendComposer(enterTarget))) return;
        }
        var sb = findComposerSendButton() || (btn && btn.isConnected ? btn : null);
        if ((sb && isStopLikeControl(sb)) || (!sb && btn && isStopLikeControl(btn))) {
          // Already generating — do not click Stop.
        } else if (sb) {
          try { sb.click(); } catch (_) {}
        } else if (btn && btn.isConnected && !isStopLikeControl(btn)) {
          try { btn.click(); } catch (_) {}
        } else {
          _dispatchComposerEnter(_findRedactResendComposer(enterTarget));
        }
      } finally {
        var clearPassMs = isCopilotChatHost() ? 700 : 80;
        setTimeout(function () {
          passClick = false;
          passKey = false;
        }, clearPassMs);
        scheduleRedactComposerClear(redactedText);
      }
    }, resendDelay);
  }

  function isGeminiSendNetworkUrl(url) {
    var u = String(url || "").toLowerCase();
    if (!u) return false;
    if (u.indexOf("streamgenerate") >= 0) return true;
    if (u.indexOf("generatecontent") >= 0) return true;
    if (u.indexOf("bardchatui") >= 0) return true;
    if (u.indexOf("bardfrontendservice") >= 0) return true;
    if (u.indexOf("assistant.lamda") >= 0) return true;
    if (u.indexOf("/_/bscframe") >= 0) return true;
    if (u.indexOf("batchexecute") >= 0 && (u.indexOf("bard") >= 0 || u.indexOf("gemini") >= 0)) return true;
    // Gemini chat host + any /_ / data POST is treated as potential send.
    if (isGeminiChatHost() && (u.indexOf("/_/") >= 0 || u.indexOf("/$rpc/") >= 0)) return true;
    return false;
  }

  function markUiSendBlocked(text, decision) {
    _lastBlockedPromptText = text || _lastBlockedPromptText || "";
    _lastBlockedPromptTime = Date.now();
    // Short same-send race only — next Send always rechecks (no 15s sticky Block).
    _uiSendBlockUntil = Date.now() + _UI_SEND_RACE_MS;
    _lastHandledPromptText = "";
    if (decision) _lastAskDecision = decision;
    setComposerSendLocked(true, (decision && (decision.rule || decision.rule_name)) || "Security Policy");
  }

  function clearUiSendBlockGate() {
    _uiSendBlockUntil = 0;
    if (_lastAskDecision && _lastAskDecision.blocked) _lastAskDecision = null;
  }

  function geminiSyntheticResend(btn) {
    passClick = true;
    passKey = true;
    _passUntil = Date.now() + Math.max(_PASS_RESEND_MS, isCopilotChatHost() ? 2000 : _PASS_RESEND_MS);
    var delay = isCopilotChatHost() ? 280 : 0;
    setTimeout(function () {
      try {
        if (isCopilotChatHost()) {
          if (_dispatchComposerEnter(_findRedactResendComposer(null))) return;
        }
        var sb = findComposerSendButton() || (btn && btn.isConnected ? btn : null);
        if (sb && isStopLikeControl(sb)) return;
        if (sb) {
          try { sb.click(); } catch (_) {}
        } else if (btn && btn.isConnected && !isStopLikeControl(btn)) {
          try { btn.click(); } catch (_) {}
        } else {
          _dispatchComposerEnter(_findRedactResendComposer(null));
        }
      } finally {
        setTimeout(function () {
          passClick = false;
          passKey = false;
        }, isCopilotChatHost() ? 600 : 40);
      }
    }, delay);
  }

  // Prompt Log / ask payloads: always prefer the user's original picker name (site may rename).
  function _filesForPromptLog(list) {
    if (!list || !list.length) return [];
    return list.map(function (f) {
      if (!f || typeof f !== "object") return f;
      var orig = f.originalName || f.original_name || (f.staged && (f.staged.originalName || f.staged.name)) || "";
      var out = {};
      for (var k in f) {
        if (Object.prototype.hasOwnProperty.call(f, k) && k !== "staged") out[k] = f[k];
      }
      if (orig && String(orig).trim()) {
        if (out.name && _fileKey(out.name) !== _fileKey(orig)) {
          out._aliases = (out._aliases || []).concat([out.name]);
        }
        out.originalName = orig;
        out.name = orig;
      }
      return out;
    });
  }

  function logHardGuardPromptDecision(text, effectiveFiles, action, rule, extra) {
    // Always write Prompt Logs on real Gemini send attempts (ChatGPT parity).
    try {
      var payload = {
        source: "gateway-guard-page",
        nonce: guardNonce,
        id: "gem_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
        eval_id: "gem_" + Date.now().toString(36),
        prompt: text || "",
        files: _filesForPromptLog(effectiveFiles || []),
        upload_images: stagedImages || [],
        host: location.hostname,
        url: location.href,
        is_blocked: /^(blocked|block|verification failed)$/i.test(String(action || "").trim()),
        action: action || "Allowed",
        rule: rule || "",
        eval_only: true,
        // Real Send attempt (Enter / Send button). Agent persists Blocked/Redacted rows —
        // they never reach the wire, so the proxy cannot log them (Copilot "log varala").
        send_log: true
      };
      if (extra && typeof extra === "object") {
        for (var k in extra) {
          if (Object.prototype.hasOwnProperty.call(extra, k)) payload[k] = extra[k];
        }
      }
      window.postMessage(payload, "*");
    } catch (_) {}
  }

  // Gemini hard gate: stop native send FIRST, then allow only via synthetic resend.
  function hardGuardSend(e, text, effectiveFiles, btn) {
    stopSendEvent(e);
    // Critical for Copilot: without this, native pointerup/click still sends, then
    // our resend hits Stop → "I've stopped generating".
    swallowNativeSendFollowUp(btn);
    var nowHg = Date.now();
    var hgKey = String(text || "").slice(0, 240) + "#" + String((effectiveFiles || []).length) + "#" + String((stagedImages || []).length);
    if (nowHg < _hardGuardBusyUntil && hgKey === _hardGuardBusyKey) {
      // Same Send gesture debounce — keep native killed. Never open _passUntil here:
      // that let a later Enter skip our keydown guard and send Blocked files.
      return true;
    }
    _hardGuardBusyKey = hgKey;
    _hardGuardBusyUntil = nowHg + 1800;
    // Do NOT set _passUntil until Allowed/Warn synthetic resend (geminiSyntheticResend).
    // Setting it on Block/Redact hard-stop made the next Send bypass keydown/click guards.
    if (sessionBlocked) {
      if (!_corpBannerActive && !_corpLogoutInitiated && !document.getElementById("yp-corp-policy-banner")) {
        showBubble(sessionBlockedReason || "Corporate policy restricts personal accounts. Please sign in with your corporate account.", "Corporate Policy Block", "block");
      }
      markUiSendBlocked(text || "", { blocked: true, action: "Blocked", rule: "Corporate Policy Block" });
      logHardGuardPromptDecision(text, effectiveFiles, "Blocked", "Corporate Policy Block");
      return true;
    }

    // Prefer live staged files for Prompt Logs — Gemini/DeepSeek chips are often invisible
    // to DOM query, so mergeStagedAndDomFiles alone can look empty after a bad reconcile.
    var filesNow = (effectiveFiles || []).slice();
    _ypTrace("send", { effective: filesNow.map(function (x) { return x && x.name; }), staged: (stagedFiles || []).map(function (x) { return x && x.name; }), images: (stagedImages || []).length });
    if (!filesNow.length && stagedFiles && stagedFiles.length) {
      filesNow = stagedFiles.filter(function (f) { return f && f.name; }).slice();
    }
    // An image that is still staged (bytes kept, never removed by the user) but whose thumbnail
    // chip has no readable name can be missing from the DOM-merged list: add it, so it is part of
    // this Send's check, card and Prompt Log (PDF was listed, the image beside it was not).
    try {
      for (var si = 0; si < (stagedFiles || []).length; si++) {
        var sx = stagedFiles[si];
        if (!sx || !sx.name || !sx._dataUrl) continue;
        if (stagedImages.indexOf(sx._dataUrl) < 0) continue;
        if (filesNow.indexOf(sx) >= 0) continue;
        var already = false;
        for (var fj = 0; fj < filesNow.length; fj++) {
          if (filesNow[fj] && _fileKey(filesNow[fj].name) === _fileKey(sx.name)) { already = true; break; }
        }
        if (!already) filesNow.push(sx);
      }
    } catch (_) {}
    // Always run file guard — even with empty filesNow — so Block/Redact after toast dismiss still stops.
    var _gfs = guardFilesBeforeSend(e, text, filesNow, function () {
      try { reconcileStagedFilesWithDOM(); } catch (_) {}
      var again = mergeStagedAndDomFiles();
      if (!again.length && stagedFiles && stagedFiles.length) {
        again = stagedFiles.filter(function (f) { return f && f.name; }).slice();
      }
      hardGuardSend(
        {
          preventDefault: function () {},
          stopPropagation: function () {},
          stopImmediatePropagation: function () {}
        },
        text,
        again,
        btn
      );
    });
    if (_gfs.handled) {
      try { _passUntil = 0; } catch (_) {}
      return true;
    }
    effectiveFiles = _gfs.files || [];
    if (!effectiveFiles.length && filesNow.length) effectiveFiles = filesNow;

    // Same Browser Settings file gates as the generic Send path (upload block + file types).
    if (effectiveFiles && effectiveFiles.length > 0) {
      var hgFileCheck = checkMultipleFilesAllowed(effectiveFiles);
      if (!hgFileCheck.allowed) {
        try { _passUntil = 0; } catch (_) {}
        showBubble(hgFileCheck.message, hgFileCheck.rule, "block");
        var hgViol = hgFileCheck.violating_files || [];
        for (var hv = 0; hv < hgViol.length; hv++) {
          var hvName = String(hgViol[hv]).toLowerCase().trim();
          for (var hs = 0; hs < stagedFiles.length; hs++) {
            if (stagedFiles[hs] && String(stagedFiles[hs].name).toLowerCase().trim() === hvName) {
              setFileVerdict(stagedFiles[hs], "blocked", hgFileCheck.rule || "", hgFileCheck.message || "");
            }
          }
        }
        markUiSendBlocked(text || "", { blocked: true, action: "Blocked", rule: hgFileCheck.rule || "File Upload Policy" });
        logHardGuardPromptDecision(text, effectiveFiles, "Blocked", hgFileCheck.rule || "File Upload Policy");
        return true;
      }
    } else if (govBlockUpload && isControlActiveForSite(govUploadTargetWebsites) && stagedImages && stagedImages.length > 0) {
      try { _passUntil = 0; } catch (_) {}
      showBubble(govUploadWarning || "File uploads and attachments to this AI platform are blocked by corporate policy.", "File Upload Policy", "block");
      clearAllStagedFiles();
      markUiSendBlocked(text || "", { blocked: true, action: "Blocked", rule: "File Upload Policy" });
      logHardGuardPromptDecision(text, [], "Blocked", "File Upload Policy");
      return true;
    }

    // Snapshot for logging — ask() may clear caches; Prompt Log must still show file name(s).
    var logFiles = (effectiveFiles || []).slice();
    if (!logFiles.length && stagedFiles && stagedFiles.length) {
      logFiles = stagedFiles.filter(function (f) { return f && f.name; }).slice();
    }

    ask(text, logFiles, stagedImages).then(function (decision) {
      handleDecision(decision, function (dec) {
        var act = String((dec && dec.action) || "").toLowerCase();
        if (act === "redacted" || act === "redact") {
          var red = (dec && dec.redacted_prompt) || text;
          logHardGuardPromptDecision(text, logFiles, _bmLogAction(dec), (dec && dec.rule) || "", {
            original_prompt: text,
            redacted_prompt: red,
            is_blocked: _bmBlockedFlag(dec),
            block_masked: !!(dec && dec.block_masked)
          });
          // Use Copilot-tuned resend (Enter + Stop guard + busy latch), not delay-0 click.
          finishRedactAndResend({
            original: text,
            redactedText: red,
            btn: btn,
            decision: dec,
            message: (dec && dec.message) || "Sensitive text was redacted before sending.",
            rule: (dec && dec.rule) || "Data Redaction"
          });
          return;
        }
        if (act === "warned" || act === "warn") {
          logHardGuardPromptDecision(text, logFiles, "Warned", (dec && dec.rule) || "");
        } else {
          logHardGuardPromptDecision(text, logFiles, "Allowed", "");
        }
        _lastHandledPromptText = text;
        _lastHandledPromptTime = Date.now();
        if (text && logFiles.length) {
          try { markFilePromptHandled(text); } catch (_) {}
        }
        geminiSyntheticResend(btn);
      });
    }).catch(function () {
      markUiSendBlocked(text || "", { blocked: true, action: "Verification Failed", rule: "File Verification Failed" });
      showBubble("Security checking failed for attached file(s). Not allowed.", "File Verification Failed", "block");
      logHardGuardPromptDecision(text, logFiles, "Verification Failed", "File Verification Failed");
    });
    return true;
  }

  function resolveSendButtonFromEvent(e) {
    try {
      var actualEl = (e && e.composedPath && e.composedPath()[0]) || (e && e.target) || null;
      var btn = (actualEl && actualEl.closest) ? actualEl.closest("button,[role='button']") : null;
      if (!btn && e && e.target && e.target.closest) btn = e.target.closest("button,[role='button']");
      if (!btn && actualEl && actualEl.closest) {
        var container = actualEl.closest("[data-test-id='send-button-container'], [data-testid='send-button-container']");
        if (container) btn = container.querySelector("button,[role='button']") || container;
      }
      return btn;
    } catch (_) {
      return null;
    }
  }

  function beginSendUiGate() {
    _sendUiActive = true;
    _sendUiActiveUntil = Date.now() + Math.max(8000, _FILE_PREDICT_WAIT_MS + 2000);
  }

  function isSendUiActive() {
    if (_sendUiActive && Date.now() <= _sendUiActiveUntil) return true;
    _sendUiActive = false;
    return false;
  }

  function endSendUiGate() {
    _sendUiActive = false;
    _sendUiActiveUntil = 0;
  }

  // ChatGPT/Claude/Gemini "+" / attach / photo picker — never treat as Send.
  // True when `el` is a big layout container that also holds the prompt editor (composer form / input
  // area), NOT a small attachment chip or attach button. Such ancestors often carry "upload", "file",
  // "attachment" or "plus" in a class / data-testid and used to make the real Send button look like an
  // attach/remove control -> the UI Send click skipped every file check (Enter still warned).
  function _holdsComposerEditor(el) {
    try {
      if (!el || !el.querySelector) return false;
      return !!el.querySelector(
        "textarea, [contenteditable='true'], [contenteditable=''], [role='textbox'], input[type='text'], input[type='search'], .ql-editor, .ProseMirror"
      );
    } catch (_) { return false; }
  }

  // The button's OWN accessible name says Send/Submit (and not attach/upload): that is Send, whatever
  // classes / ancestors it has.
  function _ownLabelIsSend(btn) {
    try {
      var own = (
        (btn.getAttribute("aria-label") || "") + " " +
        (btn.getAttribute("title") || "") + " " +
        (btn.getAttribute("data-testid") || "") + " " +
        (btn.getAttribute("data-test-id") || "")
      ).toLowerCase();
      if (!/\bsend\b|send-button|send_button|sendbutton|\bsubmit\b|composer-send/.test(own)) return false;
      if (/attach|upload|add (photo|file)|paperclip|plus|remove|delete|dismiss|cancel|close|clear|\bmic\b|stop/.test(own.replace(/send[ _-]?(message|prompt|button)?/g, ""))) return false;
      return true;
    } catch (_) { return false; }
  }

  function isAttachOrPlusControl(btn) {
    if (!btn) return false;
    if (_ownLabelIsSend(btn)) return false;
    try {
      var label = (
        (btn.getAttribute("aria-label") || "") + " " +
        (btn.getAttribute("title") || "") + " " +
        (btn.getAttribute("data-testid") || "") + " " +
        (btn.getAttribute("data-test-id") || "") + " " +
        ((btn.className && btn.className.toString) ? btn.className.toString() : "") + " " +
        (btn.innerText || btn.textContent || "")
      ).toLowerCase();
      if (
        label.indexOf("attach") >= 0 ||
        label.indexOf("upload") >= 0 ||
        label.indexOf("add photos") >= 0 ||
        label.indexOf("add files") >= 0 ||
        label.indexOf("add photo") >= 0 ||
        label.indexOf("add file") >= 0 ||
        label.indexOf("from library") >= 0 ||
        label.indexOf("from device") >= 0 ||
        label.indexOf("take photo") >= 0 ||
        label.indexOf("plus") >= 0 ||
        label.indexOf("paperclip") >= 0 ||
        label.indexOf("attachment") >= 0 ||
        label.indexOf("open file") >= 0 ||
        label.indexOf("choose file") >= 0 ||
        label.indexOf("browse file") >= 0
      ) {
        // Real Send sometimes says "Send attachment" — keep those as Send.
        if (label.indexOf("send") >= 0 && label.indexOf("attach") < 0 && label.indexOf("upload") < 0) {
          return false;
        }
        if (label.indexOf("send message") >= 0 || label.indexOf("submit message") >= 0) return false;
        return true;
      }
      var tid = String(btn.getAttribute("data-testid") || btn.getAttribute("id") || "").toLowerCase();
      if (
        tid.indexOf("attach") >= 0 ||
        tid.indexOf("upload") >= 0 ||
        tid.indexOf("plus") >= 0 ||
        tid.indexOf("composer-plus") >= 0 ||
        tid.indexOf("file-upload") >= 0
      ) {
        return true;
      }
      // Bare "+" / "＋" composer control (ChatGPT).
      var t = String(btn.innerText || btn.textContent || "").replace(/\s+/g, "").trim();
      if (t === "+" || t === "＋" || t === "➕") return true;
      if (btn.closest) {
        var _attAnc = btn.closest(
          "[data-testid*='attach' i], [data-testid*='upload' i], [data-testid*='plus' i], " +
          "[aria-label*='Add photos' i], [aria-label*='Add files' i], [aria-label*='Attach' i], " +
          "input[type='file']"
        );
        // An ancestor that also holds the prompt editor is the composer, not an attach control.
        if (_attAnc && !_holdsComposerEditor(_attAnc)) return true;
      }
    } catch (_) {}
    return false;
  }

  function isSendLikeControl(btn) {
    if (!btn) return false;
    try {
      if (btn.closest && btn.closest("[id^='yp-raksha']")) return false;
      if (isAttachOrPlusControl(btn)) return false;
      // Own accessible name is Send/Submit -> Send, regardless of ancestor test-ids ("clear", "upload"...)
      // that used to push the real Send button out of detection.
      if (_ownLabelIsSend(btn)) return true;
      var label = (
        (btn.getAttribute("aria-label") || "") + " " +
        (btn.getAttribute("data-testid") || "") + " " +
        (btn.getAttribute("data-test-id") || "") + " " +
        (btn.title || "") + " " +
        ((btn.closest && btn.closest("[data-test-id],[data-testid]"))
          ? ((btn.closest("[data-test-id]") && btn.closest("[data-test-id]").getAttribute("data-test-id")) ||
             (btn.closest("[data-testid]") && btn.closest("[data-testid]").getAttribute("data-testid")) || "")
          : "")
      ).toLowerCase();
      var btnText = (btn.innerText || btn.textContent || "").toLowerCase().trim();
      if (label.indexOf("remove") >= 0 || label.indexOf("delete") >= 0 || label.indexOf("dismiss") >= 0 ||
          label.indexOf("cancel") >= 0 || label.indexOf("close") >= 0 || label.indexOf("clear") >= 0 ||
          label.indexOf("mic") >= 0 ||
          (label.indexOf("upload") >= 0 && label.indexOf("send") < 0)) {
        return false;
      }
      if (btn.closest && btn.closest("[data-test-id='send-button-container'], [data-testid='send-button-container'], [data-testid*='send-button' i], [data-testid='composer-send-button']")) {
        // Container can wrap both + and Send — require send-ish label when attach-ish.
        if (isAttachOrPlusControl(btn)) return false;
        return true;
      }
      if (
        label.indexOf("send") >= 0 ||
        label.indexOf("submit") >= 0 ||
        label.indexOf("send-button") >= 0 ||
        btnText === "send" ||
        btnText === "submit" ||
        btn.getAttribute("type") === "submit" ||
        btn.type === "submit" ||
        btn.getAttribute("data-testid") === "send-button"
      ) {
        return true;
      }
      return false;
    } catch (_) {
      return false;
    }
  }

  function stopSendEvent(e) {
    try { e.preventDefault(); } catch (_) {}
    try { e.stopPropagation(); } catch (_) {}
    try { e.stopImmediatePropagation(); } catch (_) {}
  }

  // A Send stopped on pointerdown still gets the browser's own pointerup/click on the
  // same button. Copilot sends on that click → the message went out natively, and our
  // resend click then landed on the Stop (■) button → "I've stopped generating".
  // Swallow that one native follow-up so only OUR resend reaches the site.
  var _swallowNativeSendUntil = 0;
  var _swallowNativeSendBtn = null;
  function swallowNativeSendFollowUp(btn) {
    _swallowNativeSendUntil = Date.now() + 1500;
    _swallowNativeSendBtn = btn || null;
  }
  function isStopLikeControl(el) {
    try {
      if (!el || !el.getAttribute) return false;
      var lbl = ((el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || "") + " " +
        (el.getAttribute("data-testid") || "") + " " + (el.getAttribute("data-test-id") || "")).toLowerCase();
      return /\bstop\b|stop generating|stop responding|cancel response/.test(lbl);
    } catch (_) { return false; }
  }
  function handleNativeSendFollowUp(e) {
    // Only the user's real (trusted) follow-up is swallowed; our own resend
    // btn.click() is untrusted and must pass even while passClick is on.
    if (!_swallowNativeSendUntil || !e || !e.isTrusted) return;
    if (Date.now() > _swallowNativeSendUntil) { _swallowNativeSendUntil = 0; _swallowNativeSendBtn = null; return; }
    if (e && e.button != null && e.button !== 0) return;
    var b = null;
    try { b = resolveSendButtonFromEvent(e); } catch (_) { b = null; }
    if (!b) {
      try {
        var el = (e.composedPath && e.composedPath()[0]) || e.target;
        b = el && el.closest ? el.closest("button,[role='button']") : null;
      } catch (_) { b = null; }
    }
    if (!b) return;
    var same = _swallowNativeSendBtn && (b === _swallowNativeSendBtn || (b.contains && b.contains(_swallowNativeSendBtn)) || (_swallowNativeSendBtn.contains && _swallowNativeSendBtn.contains(b)));
    if (!same && !isSendLikeControl(b) && !isStopLikeControl(b)) return;
    stopSendEvent(e);
    if (e.type === "click") { _swallowNativeSendUntil = 0; _swallowNativeSendBtn = null; }
  }
  // window capture runs before every document-level handler (ours and the site's).
  window.addEventListener("pointerup", handleNativeSendFollowUp, true);
  window.addEventListener("mouseup", handleNativeSendFollowUp, true);
  window.addEventListener("click", handleNativeSendFollowUp, true);

  // Gemini Material send starts on pointerdown/mousedown — click-only intercept is too late.
  // On Gemini we ALWAYS kill the native event first, then synthetic-resend only if allowed.
  function handleEarlySendPointerGuard(e) {
    if (!armed || passClick || passKey) return;
    if (e && e.button != null && e.button !== 0) return;
    var btn = resolveSendButtonFromEvent(e);
    if (isAttachOrPlusControl(btn)) return;
    if (!isSendLikeControl(btn) && !(btn && btn.getAttribute && btn.getAttribute("data-yp-send-locked") === "1")) return;

    // While a prior Allowed/Warn resend is in flight, keep stopping native follow-ups.
    // If Blocked/Redact files are still attached, clear any stray pass window and hard-stop.
    if (Date.now() < _passUntil || Date.now() < _hardGuardBusyUntil) {
      if (hasHardBlockedStagedFiles()) {
        try { _passUntil = 0; } catch (_) {}
        stopSendEvent(e);
        swallowNativeSendFollowUp(btn);
        try {
          var _hfPtr = hasHardBlockedStagedFiles();
          setComposerSendLocked(true, (_hfPtr && (_hfPtr.verdict_rule || _hfPtr.blocked_reason)) || "File Security Policy");
          showFileSendSummary(_stagedGroupsForSummary());
        } catch (_) {}
        return;
      }
      stopSendEvent(e);
      swallowNativeSendFollowUp(btn);
      return;
    }

    beginSendUiGate();
    var effectiveFiles = isHardGuardChatHost()
      ? filesForHardGuardSend()
      : (reconcileStagedFilesWithDOM(), mergeStagedAndDomFiles());
    var text = stripInvisible(composerFrom(btn) || composerFrom(getDeepActiveElement()) || composerFrom(document.activeElement) || composerFrom(null));
    if (isTelemetryOrNoiseText(text)) return;
    if (!text && effectiveFiles.length === 0 && stagedImages.length === 0) return;

    var nowPtr = Date.now();
    var gestureKey = String(text || "").slice(0, 240) + "#" + String((effectiveFiles || []).length) + "#" + String((stagedImages || []).length);
    if (nowPtr < _earlySendGestureUntil && gestureKey === _earlySendGestureKey) {
      stopSendEvent(e);
      swallowNativeSendFollowUp(btn);
      return;
    }
    _earlySendGestureKey = gestureKey;
    _earlySendGestureUntil = nowPtr + 900;

    // Gemini/DeepSeek/Copilot/ChatGPT (and locked Send): hard-stop native event, then synthetic allow only.
    if (isHardGuardChatHost() || _composerSendLocked) {
      hardGuardSend(e, text, effectiveFiles, btn);
      return;
    }

    if (sessionBlocked) {
      stopSendEvent(e);
      swallowNativeSendFollowUp(btn);
      if (!_corpBannerActive && !_corpLogoutInitiated && !document.getElementById("yp-corp-policy-banner")) {
        showBubble(sessionBlockedReason || "Corporate policy restricts personal accounts. Please sign in with your corporate account.", "Corporate Policy Block", "block");
      }
      markUiSendBlocked("", { blocked: true, action: "Blocked", rule: "Corporate Policy Block" });
      return;
    }

    // All hosts: hold pending/hard files on early pointer (never race unchecked Send).
    if ((effectiveFiles || []).length > 0) {
      var earlyGfs = guardFilesBeforeSend(e, text, effectiveFiles, function () {
        try {
          passClick = true;
          _passUntil = Date.now() + _PASS_RESEND_MS;
          if (btn && btn.click) btn.click();
        } finally {
          passClick = false;
        }
      });
      if (earlyGfs.handled) return;
      effectiveFiles = earlyGfs.files || [];
    }

    var clientDecision = evaluateClientRules(text, effectiveFiles);
    if (clientDecision && clientDecision.blocked) {
      stopSendEvent(e);
      swallowNativeSendFollowUp(btn);
      markUiSendBlocked(text, clientDecision);
      // Every Send attempt logs — no duplicate skip.
      showBubble(clientDecision.message, clientDecision.rule, "block");
      try {
        window.postMessage({
          source: "gateway-guard-page",
          nonce: guardNonce,
          id: "log_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
          eval_id: "ptr_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
          prompt: text,
          files: effectiveFiles || [],
          upload_images: stagedImages || [],
          host: location.hostname,
          url: location.href,
          is_blocked: true,
          action: "Blocked",
          rule: clientDecision.rule || ""
        }, "*");
      } catch (_) {}
      return;
    }

    var earlyAct = String((clientDecision && clientDecision.action) || "").toLowerCase();
    if (earlyAct === "redacted" || earlyAct === "redact") {
      stopSendEvent(e);
      swallowNativeSendFollowUp(btn);
      var earlyRed = (clientDecision && clientDecision.redacted_prompt) || text;
      // UI Send must Prompt-Log like Enter (click handler is skipped under _passUntil).
      try {
        window.postMessage({
          source: "gateway-guard-page",
          nonce: guardNonce,
          id: "redact_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
          prompt: text,
          original_prompt: text,
          redacted_prompt: earlyRed,
          files: effectiveFiles || [],
          upload_images: stagedImages || [],
          host: location.hostname,
          url: location.href,
          is_blocked: _bmBlockedFlag(clientDecision),
          action: _bmLogAction(clientDecision),
          block_masked: !!(clientDecision && clientDecision.block_masked),
          rule: (clientDecision && clientDecision.rule) || ""
        }, "*");
      } catch (_) {}
      finishRedactAndResend({
        original: text,
        redactedText: earlyRed,
        btn: btn,
        decision: clientDecision,
        message: (clientDecision && clientDecision.message) || "Sensitive text was redacted before sending.",
        rule: (clientDecision && clientDecision.rule) || "Data Redaction"
      });
      return;
    }

    // Defer Warn toast to post-Send handleDecision / showFileSendSummary (no early double toast).
  }

  // Returns { handled, files }. handled=true → caller must stop (we prevented the event
  // and will re-send ourselves). files = the files that may still be sent.
  function guardFilesBeforeSend(e, text, effectiveFiles, resendFn) {
    // A Send is already being reworked (files dropped / masked copies attaching).
    // Hold EVERY other Send event (click + submit + Enter fire together) until our own
    // re-send — otherwise it slipped through as a text-only prompt row (all domains).
    if (_sendGuardSwapping) {
      try { e.preventDefault(); } catch (_) {}
      try { e.stopPropagation(); } catch (_) {}
      try { e.stopImmediatePropagation(); } catch (_) {}
      return { handled: true, files: [] };
    }
    function _stopForHardFile(hf) {
      try { e.preventDefault(); } catch (_) {}
      try { e.stopPropagation(); } catch (_) {}
      try { e.stopImmediatePropagation(); } catch (_) {}
      // Toast dismiss / OK is NOT file remove — never open a Send passthrough window.
      try { _passUntil = 0; passClick = false; passKey = false; } catch (_) {}
      try {
        setComposerSendLocked(true, (hf && (hf.verdict_rule || hf.blocked_reason)) || "File Security Policy");
      } catch (_) {}
      try {
        var lgEarly = _stagedGroupsForSummary();
        postExcludedFilesLog(lgEarly.blocked, "blocked", text || "");
        postExcludedFilesLog(lgEarly.redacted, "redacted", text || "");
        showFileSendSummary(lgEarly);
      } catch (_) {}
      return { handled: true, files: [] };
    }
    // Toast dismiss / empty effectiveFiles must NOT let Send through while Block/Redact remains.
    var hardEarly = null;
    try { hardEarly = hasHardBlockedStagedFiles(); } catch (_) {}
    if (hardEarly) return _stopForHardFile(hardEarly);

    var res = { handled: false, files: (effectiveFiles || []).filter(function (f) { return f && f.name && !isFileExcluded(f.name); }) };
    if (!res.files.length) return res;

    var pendingNames = [];
    var _seenStaged = [];
    var groups = { blocked: [], redacted: [], warned: [], allowed: [] };
    for (var i = 0; i < res.files.length; i++) {
      var f = res.files[i];
      var isUploadTwin = /^upload_attachment$/i.test(String(f.name || ""));
      // Nameless network blob ("upload_attachment") OR site-renamed chip: resolve by
      // name/alias/UNIQUE size so a Blocked verdict still wins when the filename is wrong.
      var st = _stagedByName(f.name, f.size || 0);
      if (!st && isUploadTwin) {
        // Size missing on the blob — still bind to a live Blocked/Redacted staged file.
        var hardTwin = hasHardBlockedStagedFiles();
        if (hardTwin) st = hardTwin;
        else continue; // no chip twin → ignore nameless blob
      }
      if (!st) {
        // Not staged yet = predict not finished (or attach race). NEVER treat as Allowed.
        // Hold Send until staged+verdict, or fail-closed Block after the wait ceiling.
        pendingNames.push(f.name || ("file_" + i));
        continue;
      }
      if (_seenStaged.indexOf(st) >= 0) {
        // Same file listed twice (picker name + renamed chip) — remember the alias only.
        if (_fileKey(f.name) !== _fileKey(st.name)) (st._aliases = st._aliases || []).push(f.name);
        continue;
      }
      _seenStaged.push(st);
      if (_fileKey(f.name) !== _fileKey(st.name)) (st._aliases = st._aliases || []).push(f.name);
      if (st.scan_pending && !st.verdict) {
        pendingNames.push(st.name);
        continue;
      }
      if (!st.verdict && !st.is_blocked && !st.is_warned) {
        // Staged but no verdict yet — same as still checking.
        pendingNames.push(st.name || f.name);
        continue;
      }
      var v = st.verdict || (st.is_blocked ? "blocked" : (st.is_warned ? "warned" : "allowed"));
      var entry = {
        name: st.name,
        rule: st.verdict_rule || st.blocked_reason || "",
        size: st.size || 0,
        type: st.type || "",
        file: f,
        staged: st,
        extract_ms: st.extract_ms,
        extract_ok: st.extract_ok,
        extract_pct: st.extract_pct
      };
      if (v === "blocked") groups.blocked.push(entry);
      else if (v === "redacted") groups.redacted.push(entry);
      else if (v === "warned") groups.warned.push(entry);
      else groups.allowed.push(entry);
    }

    function stopEvent() {
      try { e.preventDefault(); } catch (_) {}
      try { e.stopPropagation(); } catch (_) {}
      try { e.stopImmediatePropagation(); } catch (_) {}
    }

    // 1. Some files still being checked → hold Send, then re-send automatically.
    //    Bound wait — after ceiling fail-closed (never strand Send / never send unchecked).
    if (pendingNames.length) {
      stopEvent();
      res.handled = true;
      if (_sendGuardWaiting) return res;
      _sendGuardWaiting = true;
      try { startFileProcessingWatch(); } catch (_) {}
      var lastLeft = pendingNames.length;
      var waitStarted = Date.now();
      var poll = setInterval(function () {
        var unstagedExpired = [];
        var still = pendingNames.filter(function (n) {
          var s2 = _stagedByName(n);
          if (!s2) {
            // Never staged = no File object ever reached the guard (file picked from the site's own
            // library/storage, or the chip was removed). Waiting forever hung Send with no message.
            if (!_unstagedChipPresent(n)) return false; // chip removed -> nothing to wait for
            if (Date.now() - waitStarted >= _UNSTAGED_WAIT_MS) { unstagedExpired.push(n); return false; }
            return true;
          }
          return (s2.scan_pending && !s2.verdict) || (!s2.verdict && !s2.is_blocked && !s2.is_warned);
        });
        if (unstagedExpired.length) {
          // Fail-closed + visible: an attachment whose content cannot be read must never be sent
          // unchecked. Mark it Blocked (user removes the chip, then Send works); the re-send below
          // runs the normal hard stop (summary card, lock, Prompt Log row).
          clearInterval(poll);
          _sendGuardWaiting = false;
          try {
            for (var ue = 0; ue < unstagedExpired.length; ue++) {
              var synName = unstagedExpired[ue];
              var synItem = {
                name: synName, size: 0, type: "", text: "", base64: "", timestamp: Date.now(),
                sniffedType: "", scan_pending: false, _extract_t0: Date.now(),
                extract_ms: 0, extract_pct: 0, extract_ok: false, _no_bytes: true
              };
              pushStagedFile(synItem);
              setFileVerdict(
                synItem, "blocked", "File Verification Failed",
                "This file was attached from the site's library/storage, so its content cannot be read for checking. Remove it and upload it from your computer."
              );
            }
          } catch (_) {}
          try { resendFn(); } catch (_) {}
          return;
        }
        if (still.length) {
          if (Date.now() - waitStarted >= _FILE_PREDICT_WAIT_MS) {
            clearInterval(poll);
            _sendGuardWaiting = false;
            var vfList = [];
            try {
              for (var pi = 0; pi < still.length; pi++) {
                var pst = _stagedByName(still[pi]);
                if (pst) {
                  setFileVerdict(pst, "blocked", "File Verification Failed", "Security checking timed out for attached file(s).");
                  vfList.push({
                    name: pst.name,
                    rule: "File Verification Failed",
                    extract_ms: pst.extract_ms,
                    extract_ok: pst.extract_ok,
                    extract_pct: pst.extract_pct,
                    staged: pst
                  });
                }
              }
            } catch (_) {}
            try {
              setComposerSendLocked(true, "File Verification Failed");
              showBubble("Security checking timed out for attached file(s). Not allowed.", "File Verification Failed", "block");
            } catch (_) {}
            try {
              if (vfList.length) postExcludedFilesLog(vfList, "verification_failed", text || "");
            } catch (_) {}
            return;
          }
          if (still.length !== lastLeft) {
            lastLeft = still.length;
          }
          try { startFileProcessingWatch(); } catch (_) {}
          return;
        }
        clearInterval(poll);
        _sendGuardWaiting = false;
        try { resendFn(); } catch (_) {}
      }, 250);
      return res;
    }

    // Safety: Blocked/Redacted still staged but missing from effectiveFiles (renamed chip
    // / DOM miss) must still FULL-STOP — never Allow-send when a hard file remains.
    try {
      for (var hs = 0; hs < stagedFiles.length; hs++) {
        var hsf = stagedFiles[hs];
        if (!hsf || !hsf.name) continue;
        var hv = String(hsf.verdict || "").toLowerCase();
        if (!(hv === "blocked" || hv === "redacted" || hsf.is_blocked)) continue;
        if (_seenStaged.indexOf(hsf) >= 0) continue;
        var hEntry = {
          name: hsf.name,
          rule: hsf.verdict_rule || hsf.blocked_reason || "",
          size: hsf.size || 0,
          type: hsf.type || "",
          file: null,
          staged: hsf,
          extract_ms: hsf.extract_ms,
          extract_ok: hsf.extract_ok,
          extract_pct: hsf.extract_pct
        };
        if (hv === "redacted") groups.redacted.push(hEntry);
        else groups.blocked.push(hEntry);
        _seenStaged.push(hsf);
      }
    } catch (_) {}

    // Any Blocked or Redacted file → FULL STOP for the whole Send (Allowed siblings wait).
    // User must remove Block/Redact attachment(s), then Send again. No masked-file auto-send.
    var hardRedacted = groups.redacted.slice();
    var sendable = groups.allowed.map(function (a) { return a.file || a; }).concat(
      groups.warned.map(function (w) { return w.file; })
    ).filter(Boolean);
    var hardStop = groups.blocked.length > 0 || hardRedacted.length > 0;

    if (hardStop) {
      stopEvent();
      res.handled = true;
      res.files = [];
      try { _passUntil = 0; passClick = false; passKey = false; } catch (_) {}
      try {
        var lockRule = (groups.blocked[0] && (groups.blocked[0].rule || (groups.blocked[0].staged && groups.blocked[0].staged.verdict_rule)))
          || (hardRedacted[0] && (hardRedacted[0].rule || (hardRedacted[0].staged && hardRedacted[0].staged.verdict_rule)))
          || "File Security Policy";
        setComposerSendLocked(true, lockRule);
      } catch (_) {}
      postExcludedFilesLog(groups.blocked, "blocked", text || "");
      postExcludedFilesLog(hardRedacted, "redacted", text || "");
      showFileSendSummary({
        blocked: groups.blocked,
        redacted: hardRedacted,
        warned: groups.warned,
        allowed: groups.allowed.slice(),
        masked: [],
        sent: []
      });
      return res;
    }

    // Warn + Allowed OR Allowed-only: Do NOT show summary prematurely here.
    // The actual send check (ask) has not finished yet. Allowed summary will be shown
    // by handleDecision once ask() verifies that the prompt + files are truly allowed!
    res.files = sendable;
    return res;
  }



  function getAllFreshStagedFiles() {

    var now = Date.now();

    var result = [];

    var seen = {};

    for (var s = 0; s < stagedFiles.length; s++) {

      var item = stagedFiles[s];

      // Only keep files active for current prompt within 180s (3 minutes)

      // No time window: every file attached since the last Send counts (staged files are
      // cleared on Send and dropped when their chip is removed). A 25s window lost
      // earlier files of large multi-file uploads (4 attached -> 1 logged).
      if (item && item.name) {

        // name + size: same-name files with different content are separate files.
        var key = String(item.name).toLowerCase().trim() + "|" + (item.size || 0);

        if (!seen[key]) {

          seen[key] = true;

          result.push(item);

        }

      }

    }

    return result;

  }



  function getCachedStagedFile(name) {

    if (!name) return null;

    var now = Date.now();

    var clean = String(name).toLowerCase().trim();

    if (stagedFilesCache[clean] && (now - (stagedFilesCache[clean].timestamp || 0) < 180000)) {

      return stagedFilesCache[clean];

    }

    if (stagedFilesCache[name] && (now - (stagedFilesCache[name].timestamp || 0) < 180000)) {

      return stagedFilesCache[name];

    }

    var keys = Object.keys(stagedFilesCache);

    for (var k = 0; k < keys.length; k++) {

      var entry = stagedFilesCache[keys[k]];

      if (entry && (now - (entry.timestamp || 0) < 180000)) {

        var eName = String(entry.name || "").toLowerCase().trim();

        // Exact or path-suffix match; a loose endsWith let "t.pdf" match "report.pdf" (wrong file's bytes).
        // Longer suffix matches are allowed only for names long enough to be unambiguous.
        var _shortN = clean.length <= eName.length ? clean : eName;
        var _longN = clean.length <= eName.length ? eName : clean;
        if (clean === eName || _longN.endsWith("/" + _shortN) || (_shortN.length >= 12 && _longN.endsWith(_shortN))) {

          return entry;

        }

      }

    }

    for (var s = 0; s < stagedFiles.length; s++) {

      if (stagedFiles[s].name === name || String(stagedFiles[s].name).toLowerCase().trim() === clean) {

        return stagedFiles[s];

      }

    }

    var freshEntries = [];

    for (var f = 0; f < keys.length; f++) {

      var fe = stagedFilesCache[keys[f]];

      if (fe && (now - (fe.timestamp || 0) < 90000)) {

        if (!freshEntries.some(function (x) { return x === fe; })) {

          freshEntries.push(fe);

        }

      }

    }

    if (freshEntries.length === 1) {

      var single = freshEntries[0];

      var isGeneric = /^file[-_][a-zA-Z0-9]+$/i.test(name) || /^(upload|attachment|blob|input_file)/i.test(name);

      var nameExt = clean.includes(".") ? clean.split(".").pop() : "";

      var singleExt = String(single.name || "").toLowerCase().includes(".") ? String(single.name || "").toLowerCase().split(".").pop() : "";

      if (isGeneric || (nameExt && nameExt === singleExt)) {

        return single;

      }

    }

    return null;

  }

  var _lastHandledPromptTime = 0;

  var _lastHandledPromptText = "";

  var _lastHandledPromptId = "";

  var _lastHandledFilePromptTime = 0;

  var _lastHandledFilePromptCaption = "";

  var _lastBlockedPromptTime = 0;

  var _lastBlockedPromptText = "";
  var _lastRedactedOriginal = "";
  var _lastRedactedReplacement = "";
  var _lastRedactedTime = 0;
  var _lastRedactedPromptText = "";
  // Same-send race only (Gemini pointerdown→fetch). NEVER a multi-second sticky lock.
  var _uiSendBlockUntil = 0;

  var lastDecisionCache = { text: "", time: 0, decision: null };



  
    function redactAnyBody(body) {
    return body;
  }

  function redactOutgoingPayload(str) {
    return str;
  }

  // Normalize invisible / bidi markers (single definition — used by composer + DLP paths).
  function stripInvisible(str) {
    if (!str || typeof str !== "string") return "";
    return str
      .replace(/[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]/g, "")
      .replace(/\u00A0/g, " ")
      .replace(/\s+/g, " ")
      .trim();
  }



  // Rules come only from the gateway for the armed target site.

  var dynamicRules = [];





  function compileRegex(rawPattern) {
    // Guard Rules are saved as Go RE2. Translate exactly like the agent/proxy
    // (_guard_regex_portable) so a new rule blocks the same everywhere:
    // (?i)/(?s)/(?m) anywhere, (?flags:...), (?P<name>), \z, \A, \Q...\E.
    if (!rawPattern || typeof rawPattern !== "string") return null;
    var p = rawPattern.trim();
    var flags = "i";
    var out = "";
    var i = 0, n = p.length, inClass = false, classOpenAt = -1;
    var flagRe = /^\(\?([imsU]*)(?:-([imsU]*))?(\)|:)/;
    var namedRe = /^\(\?P?<([A-Za-z_][A-Za-z0-9_]*)>/;
    while (i < n) {
      var c = p.charAt(i);
      if (c === "\\" && i + 1 < n) {
        var nx = p.charAt(i + 1);
        if (!inClass && nx === "Q") {
          var j = p.indexOf("\\E", i + 2);
          var lit = j < 0 ? p.slice(i + 2) : p.slice(i + 2, j);
          out += lit.replace(/[.*+?^${}()|[\]\\\/-]/g, "\\$&");
          i = j < 0 ? n : j + 2;
          continue;
        }
        if (!inClass && nx === "z") { out += "$"; i += 2; continue; }
        if (!inClass && nx === "A") { out += "^"; i += 2; continue; }
        out += p.slice(i, i + 2);
        i += 2;
        continue;
      }
      if (inClass) {
        if (c === "]" && i === classOpenAt) {
          out += "\\]"; // RE2 "[]x]" / "[^]x]": literal ] — JS needs it escaped ([^] = any char)
          i++;
          continue;
        }
        if (c === "]") inClass = false;
        out += c;
        i++;
        continue;
      }
      if (c === "[") {
        inClass = true;
        classOpenAt = (i + 1 < n && p.charAt(i + 1) === "^") ? i + 2 : i + 1;
        out += c;
        i++;
        continue;
      }
      if (c === "(" && p.charAt(i + 1) === "?") {
        var rest = p.slice(i);
        var fm = rest.match(flagRe);
        if (fm) {
          var on = fm[1] || "";
          if (on.indexOf("m") >= 0 && flags.indexOf("m") < 0) flags += "m";
          if (on.indexOf("s") >= 0 && flags.indexOf("s") < 0) flags += "s";
          if (fm[3] === ":") out += "(?:";
          i += fm[0].length;
          continue;
        }
        var nm = rest.match(namedRe);
        if (nm) {
          out += "(?<" + nm[1] + ">";
          i += nm[0].length;
          continue;
        }
      }
      out += c;
      i++;
    }
    var body = guardNormalizeAnchors(out);
    try {
      return new RegExp(body, flags);
    } catch (e) {
      console.warn("[Gateway Guard] Invalid pattern from DB:", rawPattern, e);
      return null;
    }
  }

  function guardAnchorPositions(body) {
    var pos = [], i = 0, n = body.length, inClass = false, classOpenAt = -1;
    while (i < n) {
      var c = body.charAt(i);
      if (c === "\\") { i += 2; continue; }
      if (inClass) {
        if (c === "]" && i !== classOpenAt) inClass = false;
      } else if (c === "[") {
        inClass = true;
        classOpenAt = (i + 1 < n && body.charAt(i + 1) === "^") ? i + 2 : i + 1;
      } else if (c === "^" || c === "$") {
        pos.push(i);
      }
      i++;
    }
    return pos;
  }

  // DLP scans whole prompts/files: ^X$ / ^X / X$ mean "X as its own token", not "the
  // whole prompt". Word-edge lookarounds (not \b) so ^\+91... still matches mid-sentence.
  function guardNormalizeAnchors(body) {
    if (body.length < 2) return body;
    var pos = guardAnchorPositions(body);
    var last = body.length - 1;
    var starts = pos.indexOf(0) >= 0;
    var ends = pos.indexOf(last) >= 0;
    if (!starts && !ends) return body;
    for (var k = 0; k < pos.length; k++) {
      if (starts && pos[k] === 0) continue;
      if (ends && pos[k] === last) continue;
      return body; // complex anchoring — keep as written
    }
    var core = body.slice(starts ? 1 : 0, ends ? last : body.length);
    if (!core) return body;
    return (starts ? "(?<![0-9A-Za-z_])" : "") + "(?:" + core + ")" + (ends ? "(?![0-9A-Za-z_])" : "");
  }




  // Non-empty, non-exempt match only — same rule as agent/guard_regex.rule_hit.
  // A zero-width rule (^, \b, (foo)?) must never block every prompt.
  function ruleHitRe(reG, text) {
    if (!reG || !text) return false;
    reG.lastIndex = 0;
    var m;
    while ((m = reG.exec(text)) !== null) {
      var tok = m[0];
      if (tok.length === 0) {
        reG.lastIndex++;
        if (reG.lastIndex > text.length) break;
        continue;
      }
      if (/^[0-9]+$/.test(tok)) {
        var st = m.index;
        if (st > 0 && (text.charAt(st - 1) === "#" || text.charAt(st - 1) === "&")) continue;
        if (st >= 2 && text.slice(st - 2, st).toLowerCase() === "0x") continue;
      }
      return true;
    }
    return false;
  }

  function ruleHit(rule, text) {
    return !!(rule && rule.reG && ruleHitRe(rule.reG, text));
  }

  // Quantified group whose body can backtrack exponentially — (a+)+, (x+x+)+, (a|aa)+, (\w+\s?)*.
  // Python agent/proxy run these on linear-time RE2 (or a time budget); a browser page has no
  // way to stop a regex, so such rules are NOT evaluated in-page (agent/proxy still enforce them).
  function ruleRisky(p) {
    var stack = [], i = 0, n = p.length, inClass = false;
    while (i < n) {
      var c = p.charAt(i);
      if (c === "\\") { i += 2; continue; }
      if (inClass) { if (c === "]") inClass = false; i++; continue; }
      if (c === "[") { inClass = true; i++; if (p.charAt(i) === "^") i++; if (p.charAt(i) === "]") i++; continue; }
      if (c === "(") { stack.push(i); i++; continue; }
      if (c === ")") {
        var open = stack.length ? stack.pop() : -1;
        var q = p.slice(i + 1).match(/^(?:[+*]|\{\d+,\d*\})/);
        if (open >= 0 && q) {
          var body = p.slice(open + 1, i).replace(/\\./g, "").replace(/^\?(?:P?<[A-Za-z_][A-Za-z0-9_]*>|[imsU]*(?:-[imsU]*)?:)/, "");
          if (/[+*|?]/.test(body) || /\{\d+,\d*\}/.test(body)) return true;
        }
      }
      i++;
    }
    return false;
  }

  function setDynamicRules(rules) {

    if (!Array.isArray(rules) || rules.length === 0) {

      dynamicRules = [];

      return;

    }

    var compiled = [];

    for (var i = 0; i < rules.length; i++) {

      var r = rules[i];

      if (!r || !r.pattern || r.active === false) continue;

      var ruleAct = normalizeRuleAction(r.action);

      if (ruleAct === "ALLOW") continue;

      if (ruleRisky(r.pattern) || /\\[pP]\{/.test(r.pattern)) {
        console.warn("[Gateway Guard] rule not evaluated in page (backtracking risk or Unicode class) — agent/proxy enforce it:", r.name);
        continue;
      }

      var rx = compileRegex(r.pattern);

      if (rx) {

        var reason = (r.warning_message || r.description || "").trim();

        compiled.push({

          id: r.id || "",

          name: r.name || "Custom Rule",

          action: ruleAct,

          msg: reason || ("Blocked by security policy: " + (r.name || "Restricted pattern")),

          warning_message: r.warning_message || "",

          description: r.description || "",

          reason: reason,

          re: rx,

          reG: new RegExp(rx.source, rx.flags.replace("g", "") + "g"),

          pattern: r.pattern

        });

      }

    }

    dynamicRules = compiled;

  }



  // Listen for messages from extension content script

  window.addEventListener("message", function (ev) {

    if (ev.source !== window || !ev.data || ev.data.source !== "gateway-guard") return;

    if (!guardNonce || ev.data.nonce !== guardNonce) return;

    if (ev.data.type === "arm") {

      if (isProductOrServerHost(location.hostname)) {

        armed = false;

        return;

      }

      armed = true;

      try { applyScreenshotProtection(); } catch (_) {}

      try { purgeOnAiPageOpen(); } catch (_) {}
      try { maybePurgeRestoredComposer(); } catch (_) {}

    }

    if (ev.data.type === "disarm") {

      armed = false;

      dynamicRules = [];

      lastDecisionCache = { text: "", time: 0, decision: null };

      try { clearAllStagedFiles(); } catch (_) {}
      try { clearDecisionCaches(); } catch (_) {}

      try { applyScreenshotProtection(); } catch (_) {}

    }

    if (ev.data.type === "clear_session_caches") {
      try { purgeAiComposerDraftStorage(); } catch (_) {}
      try { clearAllStagedFiles(); } catch (_) {}
      try { clearDecisionCaches(); } catch (_) {}
      try {
        _lastHandledPromptText = "";
        _lastBlockedPromptText = "";
        _aiUserTypedThisPage = false;
      } catch (_) {}
      return;
    }

    if (ev.data.type === "show_bubble") {

      showBubble(ev.data.message, ev.data.title || "Governance Policy", "block");

      return;

    }

    if (ev.data.type === "sync_rules") {

      lastCheckedKey = "";
      lastCheckedAt = 0;
      lastDecisionCache = { text: "", time: 0, decision: null };
      _lastHandledPromptText = "";
      _lastBlockedPromptText = "";
      _lastHandledFilePromptCaption = "";
      _lastHandledFilePromptTime = 0;
      _lastBlockedPromptTime = 0;
      _lastHandledPromptTime = 0;
      _lastAskDecision = null;

      setTimeout(function () {

        if (armed) {

          detectClaudeSession();

          detectGeminiSession();

          scanStorageForSession();

          scanDOMForSession();

        }

      }, 300);

      setDynamicRules(ev.data.rules || []);

      if (typeof ev.data.block_upload !== "undefined") {

        govBlockUpload = Boolean(ev.data.block_upload);

      }

      if (typeof ev.data.upload_warning === "string") {

        govUploadWarning = ev.data.upload_warning;

      }

      if (typeof ev.data.upload_target_websites === "string") {

        govUploadTargetWebsites = ev.data.upload_target_websites;

      }

      if (typeof ev.data.file_extension_mode === "string") {

        govFileExtensionMode = ev.data.file_extension_mode;

      }

      if (typeof ev.data.restricted_file_extensions === "string") {

        govRestrictedExtensions = parseExtensionList(ev.data.restricted_file_extensions);

      } else if (Array.isArray(ev.data.restricted_extensions)) {

        govRestrictedExtensions = ev.data.restricted_extensions.map(function (x) { return String(x).toLowerCase().replace(/^\./, "").trim(); }).filter(Boolean);

      } else {

        govRestrictedExtensions = [];

      }

      if (typeof ev.data.allowed_file_extensions === "string") {

        govAllowedExtensions = parseExtensionList(ev.data.allowed_file_extensions);

      }

      if (typeof ev.data.block_file_extension !== "undefined") {

        govBlockFileExtension = Boolean(ev.data.block_file_extension);

      }

      if (typeof ev.data.file_extension_block_message === "string") {

        govFileExtensionBlockMessage = ev.data.file_extension_block_message;

      }

      if (typeof ev.data.file_extension_target_websites === "string") {

        govFileExtensionTargetWebsites = ev.data.file_extension_target_websites;

      }

      if (typeof ev.data.block_clipboard !== "undefined") {

        govBlockClipboard = Boolean(ev.data.block_clipboard);

      }

      if (typeof ev.data.block_drag_drop !== "undefined") {

        govBlockDragDrop = Boolean(ev.data.block_drag_drop);

      }

      if (typeof ev.data.block_download !== "undefined") {

        govBlockDownload = Boolean(ev.data.block_download);

      }

      if (typeof ev.data.governance_target_websites === "string") {

        govTargetWebsites = ev.data.governance_target_websites;

      }

      if (typeof ev.data.governance_block_message === "string") {

        govBlockMessage = ev.data.governance_block_message;

      }

      if (typeof ev.data.clipboard_target_websites === "string") {

        govClipboardTargetWebsites = ev.data.clipboard_target_websites;

      }

      if (typeof ev.data.drag_drop_target_websites === "string") {

        govDragDropTargetWebsites = ev.data.drag_drop_target_websites;

      }

      if (typeof ev.data.download_target_websites === "string") {

        govDownloadTargetWebsites = ev.data.download_target_websites;

      }

      if (typeof ev.data.clipboard_block_message === "string") {

        govClipboardBlockMessage = ev.data.clipboard_block_message;

      }

      if (typeof ev.data.drag_drop_block_message === "string") {

        govDragDropBlockMessage = ev.data.drag_drop_block_message;

      }

      if (typeof ev.data.download_block_message === "string") {

        govDownloadBlockMessage = ev.data.download_block_message;

      }

      if (typeof ev.data.screenshot_block_message === "string") {

        govScreenshotBlockMessage = ev.data.screenshot_block_message;

      }

      if (typeof ev.data.screenshot_target_websites === "string") {

        govScreenshotTargetWebsites = ev.data.screenshot_target_websites;

      }

      if (typeof ev.data.block_screenshot !== "undefined") {

        govBlockScreenshot = Boolean(ev.data.block_screenshot);

      }

      applyScreenshotProtection();

      if (typeof ev.data.enforce_corporate_domains !== "undefined") {

        govEnforceCorporateDomains = Boolean(ev.data.enforce_corporate_domains);

      }

      if (typeof ev.data.corporate_email_domains === "string") {

        govCorporateEmailDomains = ev.data.corporate_email_domains;

      }

      if (typeof ev.data.allowed_workspace_ids === "string") {

        govAllowedWorkspaceIds = ev.data.allowed_workspace_ids;

      }

      if (typeof ev.data.corporate_target_websites === "string") {

        govCorporateTargetWebsites = ev.data.corporate_target_websites;

      }

      if (typeof ev.data.corporate_block_message === "string") {

        govCorporateBlockMessage = ev.data.corporate_block_message;

      }

      if (typeof ev.data.enable_ollama_inspection !== "undefined") {
        govEnableOllamaInspection = Boolean(ev.data.enable_ollama_inspection);
      }

      if (typeof ev.data.ollama_inspection_target_websites === "string") {
        govOllamaInspectionTargetWebsites = ev.data.ollama_inspection_target_websites;
      }

      if (typeof ev.data.ollama_block_message === "string") {
        govOllamaBlockMessage = ev.data.ollama_block_message;
      }

      if (detectedEmail) {

        triggerSessionAuth(detectedEmail, detectedWorkspace, true);

      }

    }

    if (ev.data.type === "session_authorization_result") {

      handleSessionAuthDecision(ev.data.result || {});

    }

    if (ev.data.type === "decision") {
      var pStore = (typeof window !== "undefined" && window.pending) || (typeof pending !== "undefined" ? pending : {});
      if (pStore && pStore[ev.data.id]) {
        pStore[ev.data.id](ev.data.decision || { blocked: false });
        delete pStore[ev.data.id];
      }
      var peStore = (typeof window !== "undefined" && window.pendingEvaluations) || (typeof pendingEvaluations !== "undefined" ? pendingEvaluations : {});
      if (peStore && peStore[ev.data.id]) {
        peStore[ev.data.id](ev.data.decision || { blocked: false });
        delete peStore[ev.data.id];
      } else if (ev.data.id && String(ev.data.id).indexOf("eval_") === 0) {
        // Late Guard response after askSilently timeout: still apply extract verdicts to
        // staged chips so false VF (0%) is overwritten when extract actually succeeded.
        try {
          var lateDec = ev.data.decision || {};
          var lateFiles = (lateDec.file_verdicts && typeof lateDec.file_verdicts === "object")
            ? Object.keys(lateDec.file_verdicts)
            : [];
          if (!lateFiles.length && Array.isArray(lateDec.violating_files)) lateFiles = lateDec.violating_files;
          for (var li = 0; li < stagedFiles.length; li++) {
            var lsf = stagedFiles[li];
            if (!lsf || !lsf.name) continue;
            // A late answer that names no file must not be stamped on every chip: it could be
            // the answer for an earlier file and would hand its verdict to the next one.
            var lateHit = lateFiles.length > 0 && lateFiles.some(function (n) {
              return _fileKey(n) === _fileKey(lsf.name) || _aliasKey(n) === _aliasKey(lsf.name);
            });
            if (!lateHit) continue;
            if (String(lsf.verdict_rule || "") === "File Verification Failed" || !lsf.verdict) {
              applyFileImportDecision(lsf, lateDec);
            }
          }
        } catch (_) {}
      }
    }

  });



  // --- Data Governance Controls (Uploads, File Types, Clipboard, Drag & Drop, Downloads, Screenshots, Corporate Domains) ---

  var govBlockUpload = false;

  var govUploadWarning = "";

  var govUploadTargetWebsites = "";

  var govBlockFileExtension = false;

  var govFileExtensionMode = "block_listed";

  var govRestrictedExtensions = [];

  var govAllowedExtensions = [];

  var govFileExtensionBlockMessage = "";

  var govFileExtensionTargetWebsites = "";

  var govBlockClipboard = false;

  var govClipboardTargetWebsites = "";

  var govBlockDragDrop = false;

  var govDragDropTargetWebsites = "";

  var govBlockDownload = false;

  var govDownloadTargetWebsites = "";

  var govTargetWebsites = "";

  var govBlockMessage = "";

  var govClipboardBlockMessage = "";

  var govDragDropBlockMessage = "";

  var govDownloadBlockMessage = "";

  var govBlockScreenshot = false;

  var govScreenshotBlockMessage = "";

  var govScreenshotTargetWebsites = "";

  var govEnforceCorporateDomains = false;

  var govCorporateEmailDomains = "";

  var govAllowedWorkspaceIds = "";

  var govCorporateTargetWebsites = "";

  var govCorporateBlockMessage = "";

  var govEnableOllamaInspection = false;
  var govOllamaInspectionTargetWebsites = "";
  var govOllamaBlockMessage = "";

  function isOllamaActiveForCurrentSite() {
    if (!govEnableOllamaInspection) return false;
    var target = String(govOllamaInspectionTargetWebsites || "").trim().toLowerCase();
    if (target === "none") return false;
    if (!target || target === "all" || target === "*") return true;
    var h = (location.hostname || "").trim().toLowerCase();
    var parts = target.split(/[,;\s]+/);
    for (var i = 0; i < parts.length; i++) {
      var p = parts[i].trim().replace(/^\./, "");
      if (p && (h === p || h.endsWith("." + p) || h.indexOf(p) !== -1 || p.indexOf(h) !== -1)) return true;
    }
    return false;
  }

  function getEffectiveCorporateTargets() {
    var raw = String(govCorporateTargetWebsites || "").trim();
    // Empty / "none" means no sites — never coerce to all sites.
    if (!raw || raw.toLowerCase() === "none") {
      return "none";
    }
    return raw;
  }



  function parseExtensionList(str) {

    if (!str || typeof str !== "string") return [];

    var parts = str.toLowerCase().split(/[,\s;]+/);

    var list = [];

    for (var i = 0; i < parts.length; i++) {

      var item = parts[i].replace(/^\./, "").trim();

      if (item && list.indexOf(item) === -1) {

        list.push(item);

      }

    }

    return list;

  }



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



  function isProductOrServerHost(host) {

    if (!host) return false;

    var h = normalizeDomainHost(host);

    if (h === "localhost" || h === "127.0.0.1" || h === "0.0.0.0" || h === "::1" || h.startsWith("127.") || h.endsWith(".localhost")) return true;

    var targetServer = (typeof GATEWAY_SERVER_HOST === "string" && GATEWAY_SERVER_HOST.trim())

      ? normalizeDomainHost(GATEWAY_SERVER_HOST)

      : "";

    if (targetServer && (h === targetServer || h.endsWith("." + targetServer))) return true;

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



  function isControlActiveForSite(configuredSites) {

    if (isProductOrServerHost(location.hostname)) return false;

    var raw = (configuredSites && typeof configuredSites === "string") ? configuredSites.trim() : "";

    if (!raw || raw.toLowerCase() === "none") return false;

    if (raw.toUpperCase() === "ALL" || raw === "*") {

      return true;

    }

    var currentHost = normalizeDomainHost(location.hostname);

    var parts = raw.toLowerCase().split(/[,\s;]+/);

    for (var i = 0; i < parts.length; i++) {

      var item = parts[i].trim().replace(/^\*\./, "").replace(/^\./, "");

      if (!item) continue;

      if (item.indexOf("://") < 0) {

        item = item.indexOf(":") >= 0 && (item.match(/:/g) || []).length > 1 ? "https://[" + item + "]" : "https://" + item;

      }

      var itemHost = normalizeDomainHost(item);

      if (!itemHost) continue;

      // Exact configured target or subdomain of it only — no provider-keyword / sibling hardcode.

      if (currentHost === itemHost || currentHost.endsWith("." + itemHost)) {

        return true;

      }

    }

    return false;

  }



  function _isGovernanceActiveForSite() {

    return isControlActiveForSite(govTargetWebsites);

  }



  var MIME_TO_EXT_MAP = {

    "application/x-msdownload": "exe",

    "application/x-dosexec": "exe",

    "application/x-executable": "exe",

    "application/x-msdos-program": "exe",

    "application/x-sh": "sh",

    "application/x-bat": "bat",

    "application/zip": "zip",

    "application/x-zip-compressed": "zip",

    "application/x-zip": "zip",

    "application/x-7z-compressed": "7z",

    "application/x-tar": "tar",

    "application/gzip": "gz",

    "application/x-gzip": "gz",

    "application/x-bzip2": "bz2",

    "application/vnd.rar": "rar",

    "application/x-rar-compressed": "rar",

    "application/pdf": "pdf",

    "application/sql": "sql",

    "application/x-sql": "sql",

    "text/x-sql": "sql",

    "text/sql": "sql",

    "application/x-pem-file": "pem",

    "application/x-x509-ca-cert": "pem",

    "application/pkix-cert": "pem",

    "application/json": "json",

    "text/csv": "csv",

    "text/plain": "txt"

  };



  function sniffMagicFileType(bytesOrB64, textContent) {
    // Prefer decoding base64 → byte sniff (avoids UmFy/TVqQ/UklGR text false-positives).
    if (typeof bytesOrB64 === "string" && bytesOrB64.length > 4) {
      try {
        var head = bytesOrB64.indexOf(",") >= 0 ? bytesOrB64.split(",").pop() : bytesOrB64;
        var bin = atob(head.slice(0, 96));
        var u8 = new Uint8Array(bin.length);
        for (var i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
        var fromBytes = sniffMagicFromBytes(u8);
        if (fromBytes) return fromBytes;
      } catch (_) {
        // Fall through to prefix hints only for known-safe prefixes.
      }
      // Safe base64 prefixes only (full magic, not short collisions with text).
      if (bytesOrB64.startsWith("UEsDB") || bytesOrB64.startsWith("UEsBA")) return "zip";
      if (bytesOrB64.startsWith("N3q8")) return "7z"; // 7z\xbc… → N3q8 (NOT N3r8)
      if (bytesOrB64.startsWith("H4sI")) return "gz";
      if (bytesOrB64.startsWith("UmFyIRo")) return "rar"; // Rar!\x1a…
      if (bytesOrB64.startsWith("f0VMR")) return "elf";
      if (bytesOrB64.startsWith("JVBERi")) return "pdf"; // %PDF-
      if (bytesOrB64.startsWith("iVBOR")) return "png";
      if (bytesOrB64.startsWith("/9j/")) return "jpg";
      if (bytesOrB64.startsWith("R0lGOD")) return "gif";
      // MZ / RIFF need byte path — short TVqQ/UklGR collide with ASCII.
    }

    if (typeof textContent === "string" && textContent.length > 5) {
      var s = textContent.trim();
      if (s.indexOf("-----BEGIN ") === 0 || s.indexOf("-----BEGIN RSA PRIVATE KEY") >= 0 ||
          s.indexOf("-----BEGIN PRIVATE KEY") >= 0 || s.indexOf("-----BEGIN CERTIFICATE") >= 0) {
        return "pem";
      }
      // Real SQL only — not CSS/JS block comments or English "Create/Use …" prose.
      if (_looksLikeSqlFile(s)) return "sql";
      // .env-like only — not source that happens to contain password =
      if (_looksLikeEnvFile(s)) return "env";
    }
    return "";
  }

  function _looksLikeEnvFile(text) {
    var lines = String(text || "").split(/\r?\n/).slice(0, 40);
    var kv = 0;
    var codeHint = 0;
    for (var i = 0; i < lines.length; i++) {
      var ln = lines[i].trim();
      if (!ln || ln.charAt(0) === "#") continue;
      if (/^(import |from |def |class |function |const |let |var |package |using )/i.test(ln)) codeHint++;
      if (/^(?:export\s+)?[A-Z][A-Z0-9_]{2,}\s*=\s*\S+/.test(ln)) kv++;
    }
    if (codeHint > 0) return false;
    if (kv < 2) return false;
    var joined = lines.join("\n").toUpperCase();
    return /API_KEY|SECRET|PASSWORD|DATABASE_URL|AWS_ACCESS_KEY|TOKEN/.test(joined);
  }

  function _looksLikeSqlFile(text) {
    var s = String(text || "").trim();
    if (!s) return false;
    // CSS/JS doc comments are not SQL dumps.
    if (/^\/\*[\s\S]*?\*\/\s*/.test(s)) {
      var after = s.replace(/^\/\*[\s\S]*?\*\//, "").trim();
      // Pure comment or stylesheet/script after comment → not SQL.
      if (!after || /^(body|html|:root|\.|#|@|import |export |const |let |var |function )/i.test(after)) {
        return false;
      }
    }
    // mysqldump / pg_dump style header
    if (/^--\s*(MySQL|MariaDB|PostgreSQL|pg_dump|SQLite|Oracle|SQL\s+Manager|Dump)/i.test(s)) return true;
    // Strong SQL DDL/DML at start of a statement line (not "Create a plan" / "Use the following")
    if (/^(?:CREATE\s+(?:TABLE|INDEX|VIEW|DATABASE|SCHEMA|UNIQUE\s+INDEX)|INSERT\s+INTO|DROP\s+(?:TABLE|INDEX|VIEW|DATABASE)|ALTER\s+TABLE|TRUNCATE\s+TABLE|REPLACE\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|LOCK\s+TABLES|UNLOCK\s+TABLES|SELECT\s+[\w\*]+\s+FROM)\b/im.test(s)) {
      return true;
    }
    return false;
  }

  // Byte-header sniff (rename-proof). Prefer this over filename extension.
  function sniffMagicFromBytes(u8) {
    if (!u8 || !u8.length) return "";
    var b0 = u8[0], b1 = u8[1], b2 = u8.length > 2 ? u8[2] : 0, b3 = u8.length > 3 ? u8[3] : 0;
    // MZ / PE — require non-text 3rd byte or PE signature (avoid "MZ hello" text)
    if (b0 === 0x4D && b1 === 0x5A) {
      if (u8.length >= 64) {
        var peOff = u8[0x3C] | (u8[0x3D] << 8) | (u8[0x3E] << 16) | (u8[0x3F] << 24);
        if (peOff > 0 && peOff + 4 < u8.length && u8[peOff] === 0x50 && u8[peOff + 1] === 0x45) return "exe";
      }
      if (b2 < 0x20 || b2 > 0x7E) return "exe";
      return "";
    }
    if (b0 === 0x7F && b1 === 0x45 && b2 === 0x4C && b3 === 0x46) return "elf";
    if (b0 === 0x50 && b1 === 0x4B && (b2 === 0x03 || b2 === 0x05 || b2 === 0x07)) {
      var office = _refineZipOfficeFromBytes(u8);
      return office || "zip";
    }
    if (b0 === 0x37 && b1 === 0x7A && b2 === 0xBC && b3 === 0xAF) return "7z";
    if (b0 === 0x1F && b1 === 0x8B) return "gz";
    // Full Rar! signature — not bare "Rar" / "Rare"
    if (b0 === 0x52 && b1 === 0x61 && b2 === 0x72 && b3 === 0x21 &&
        u8.length >= 7 && u8[4] === 0x1A && u8[5] === 0x07) return "rar";
    if (b0 === 0x25 && b1 === 0x50 && b2 === 0x44 && b3 === 0x46) return "pdf"; // %PDF only at start
    if (b0 === 0x89 && b1 === 0x50 && b2 === 0x4E && b3 === 0x47) return "png";
    if (b0 === 0xFF && b1 === 0xD8 && b2 === 0xFF) return "jpg";
    if (b0 === 0x47 && b1 === 0x49 && b2 === 0x46) return "gif";
    // BMP: BM + DIB header size 12/40/108/124 (avoid "BMW,..." CSV)
    if (b0 === 0x42 && b1 === 0x4D && u8.length >= 14) {
      var dib = u8[14] | (u8[15] << 8) | (u8[16] << 16) | (u8[17] << 24);
      if (dib === 12 || dib === 40 || dib === 108 || dib === 124) return "bmp";
      return "";
    }
    if (b0 === 0x52 && b1 === 0x49 && b2 === 0x46 && b3 === 0x46) {
      if (u8.length >= 12 && u8[8] === 0x57 && u8[9] === 0x45 && u8[10] === 0x42 && u8[11] === 0x50) return "webp";
      if (u8.length >= 12 && u8[8] === 0x57 && u8[9] === 0x41 && u8[10] === 0x56 && u8[11] === 0x45) return "wav";
      if (u8.length >= 12 && u8[8] === 0x41 && u8[9] === 0x56 && u8[10] === 0x49 && u8[11] === 0x20) return "avi";
      return "riff";
    }
    if (b0 === 0xD0 && b1 === 0xCF && b2 === 0x11 && b3 === 0xE0) return "ole"; // refine via filename
    if (b0 === 0x7B && b1 === 0x5C && b2 === 0x72 && b3 === 0x74) return "rtf";
    if (b0 === 0x4F && b1 === 0x67 && b2 === 0x67 && b3 === 0x53) return "ogg";
    if (b0 === 0x66 && b1 === 0x4C && b2 === 0x61 && b3 === 0x43) return "flac";
    if (b0 === 0x49 && b1 === 0x44 && b2 === 0x33) return "mp3";
    if (b0 === 0xFF && (b1 === 0xFB || b1 === 0xF3 || b1 === 0xF2)) return "mp3";
    if (b0 === 0x1A && b1 === 0x45 && b2 === 0xDF && b3 === 0xA3) return "webm";
    // ISO-BMFF: ....ftypXXXX — brand decides mp4/m4a/heic/avif
    if (u8.length >= 12 && u8[4] === 0x66 && u8[5] === 0x74 && u8[6] === 0x79 && u8[7] === 0x70) {
      var brand = String.fromCharCode(u8[8], u8[9], u8[10], u8[11]).replace(/\0/g, "").trim();
      var bLow = brand.toLowerCase();
      if (bLow.indexOf("heic") >= 0 || bLow.indexOf("heif") >= 0 || bLow === "mif1") return "heic";
      if (bLow.indexOf("avif") >= 0 || bLow === "avis") return "avif";
      if (bLow === "m4a" || bLow === "mp4a" || bLow.indexOf("M4A") >= 0) return "m4a";
      return "mp4";
    }
    return "";
  }

  // Local ZIP/OOXML refine from the first ~8KB (enough for local file header names).
  function _refineZipOfficeFromBytes(u8) {
    try {
      var n = Math.min(u8.length, 65536);
      var ascii = "";
      for (var i = 0; i < n; i++) {
        var c = u8[i];
        ascii += (c >= 32 && c < 127) ? String.fromCharCode(c) : " ";
      }
      if (/word\//i.test(ascii)) return "docx";
      if (/xl\//i.test(ascii)) return "xlsx";
      if (/ppt\//i.test(ascii)) return "pptx";
      if (/mimetypeapplication\/vnd\.oasis\.opendocument\.text/i.test(ascii)) return "odt";
      if (/mimetypeapplication\/vnd\.oasis\.opendocument\.spreadsheet/i.test(ascii)) return "ods";
      if (/mimetypeapplication\/vnd\.oasis\.opendocument\.presentation/i.test(ascii)) return "odp";
    } catch (_) {}
    return "";
  }

  function refineMagicWithFileName(magic, fileName) {
    var m = String(magic || "").toLowerCase();
    var ext = "";
    try {
      var base = String(fileName || "").split(/[/\\]/).pop() || "";
      var dot = base.lastIndexOf(".");
      if (dot >= 0) ext = base.slice(dot + 1).toLowerCase();
    } catch (_) {}
    if (m === "ole" || m === "doc") {
      if (ext === "xls" || ext === "xlt") return "xls";
      if (ext === "ppt" || ext === "pot") return "ppt";
      if (ext === "msg") return "msg";
      return "doc";
    }
    // Do NOT upgrade plain zip → docx/xlsx from filename alone (evil.docx bypass).
    // OOXML refine must come from zip contents (_refineZipOfficeFromBytes).
    return m;
  }

  // Allow-list / restrict matching: jpeg↔jpg, docm↔docx, etc.
  function normalizeExtAlias(ext) {
    var e = String(ext || "").replace(/^\./, "").toLowerCase().trim();
    if (e === "jpeg" || e === "jpe") return "jpg";
    if (e === "docm" || e === "dotx" || e === "dotm") return "docx";
    if (e === "xlsm" || e === "xltx" || e === "xltm") return "xlsx";
    if (e === "pptm" || e === "potx" || e === "potm") return "pptx";
    if (e === "htm") return "html";
    if (e === "tif") return "tiff";
    return e;
  }

  function extAllowedInList(candidate, allowedList) {
    var c = normalizeExtAlias(candidate);
    if (!c || !allowedList || !allowedList.length) return false;
    for (var i = 0; i < allowedList.length; i++) {
      if (normalizeExtAlias(allowedList[i]) === c) return true;
    }
    return false;
  }

  var MAGIC_TO_MIME = {
    exe: "application/x-msdownload",
    elf: "application/x-executable",
    zip: "application/zip",
    docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    odt: "application/vnd.oasis.opendocument.text",
    ods: "application/vnd.oasis.opendocument.spreadsheet",
    odp: "application/vnd.oasis.opendocument.presentation",
    "7z": "application/x-7z-compressed",
    gz: "application/gzip",
    rar: "application/vnd.rar",
    pdf: "application/pdf",
    png: "image/png",
    jpg: "image/jpeg",
    gif: "image/gif",
    bmp: "image/bmp",
    webp: "image/webp",
    heic: "image/heic",
    avif: "image/avif",
    wav: "audio/wav",
    doc: "application/msword",
    xls: "application/vnd.ms-excel",
    ppt: "application/vnd.ms-powerpoint",
    msg: "application/vnd.ms-outlook",
    ole: "application/x-ole-storage",
    rtf: "application/rtf",
    ogg: "audio/ogg",
    flac: "audio/flac",
    mp3: "audio/mpeg",
    webm: "video/webm",
    m4a: "audio/mp4",
    mp4: "video/mp4",
    avi: "video/x-msvideo"
  };

  function isMagicBinaryDoc(magic) {
    return /^(pdf|zip|docx|xlsx|pptx|odt|ods|odp|7z|gz|rar|doc|xls|ppt|msg|ole|rtf|exe|elf)$/i.test(String(magic || ""));
  }

  function isMagicImage(magic) {
    return /^(png|jpg|jpeg|gif|bmp|webp|heic|avif)$/i.test(String(magic || ""));
  }

  function isMagicAudio(magic) {
    return /^(wav|ogg|flac|mp3|m4a|riff)$/i.test(String(magic || ""));
  }

  function isMagicVideo(magic) {
    return /^(mp4|webm|avi)$/i.test(String(magic || ""));
  }

  function bodyContainsActualFile(body, url) {

    if (!body) return false;

    // 1. True File instance (e.g. user selected file from disk)

    if (typeof File !== "undefined" && body instanceof File && body.name) {

      return true;

    }

    // 2. FormData containing actual File instances with real file names

    if (typeof FormData !== "undefined" && body instanceof FormData) {

      try {

        var hasRealFile = false;

        body.forEach(function (val, _key) {

          if (typeof File !== "undefined" && val instanceof File && val.name) {

            hasRealFile = true;

          } else if (val && typeof val === "object" && typeof val.name === "string" && val.name && val.size > 0) {

            if (/\.[a-zA-Z0-9]{1,8}$/.test(val.name.trim())) {

              hasRealFile = true;

            }

          }

        });

        return hasRealFile;

      } catch (_) {}

    }

    // 3. Raw binary Blob: ONLY if sent directly to a dedicated file upload endpoint

    if (url && typeof Blob !== "undefined" && body instanceof Blob && !(typeof File !== "undefined" && body instanceof File)) {

      var lowUrl = String(url || "").toLowerCase();

      var isUploadUrl = isLikelyPureUploadUrl(lowUrl);

      var bType = String(body.type || "").toLowerCase();

      var isNonFile = bType.includes("json") || bType.includes("text") || bType.includes("x-www-form-urlencoded");

      if (isUploadUrl && !isNonFile && body.size > 512) {

        return true;

      }

    }

    return false;

  }



  function checkFileUploadAllowed(file, sniffedType) {

    if (!file) return true;

    var fileName = file.name || "";

    var fileType = String(file.type || "").toLowerCase().trim();

    // Check 1: Master upload block - applies to any target domain if govUploadTargetWebsites is empty/all or matches

    if (govBlockUpload && isControlActiveForSite(govUploadTargetWebsites)) {

      var uploadMsg = govUploadWarning || (fileName

        ? ("File '" + fileName + "' upload to this AI platform is blocked by corporate policy.")

        : "File uploads and attachments to this AI platform are blocked by corporate policy.");

      showBubble(uploadMsg, "File Upload Policy", "block");

      return false;

    }

    // Check 2: File extension and true file type restrictions (anti-spoofing)

    var fileExtTarget = govFileExtensionTargetWebsites;

    if (govBlockFileExtension && isControlActiveForSite(fileExtTarget)) {

      var lowerFileName = String(fileName).toLowerCase();

      var mimeExt = MIME_TO_EXT_MAP[fileType] || "";

      var effectiveType = sniffedType || mimeExt || "";

      var hasAllowed = Array.isArray(govAllowedExtensions) && govAllowedExtensions.length > 0;

      var hasRestricted = Array.isArray(govRestrictedExtensions) && govRestrictedExtensions.length > 0;

      if (govFileExtensionMode === "allow_listed") {

        if (!hasAllowed) return true;

        // HEADER wins: sniffed/real type must be allowed. Filename alone cannot
        // pass a renamed restricted binary (virus.exe → report.pdf).
        var realType = normalizeExtAlias(sniffedType || effectiveType || "");
        var nameExt = "";
        try {
          var nd = lowerFileName.lastIndexOf(".");
          if (nd >= 0) nameExt = normalizeExtAlias(lowerFileName.slice(nd + 1));
        } catch (_) {}
        var isAllowed;
        if (realType) {
          isAllowed = extAllowedInList(realType, govAllowedExtensions);
        } else {
          isAllowed = extAllowedInList(nameExt, govAllowedExtensions) ||
            extAllowedInList(mimeExt, govAllowedExtensions);
        }

        if (!isAllowed) {

          var allowedLabel = govAllowedExtensions.map(function (e) {
            return "." + String(e).replace(/^\./, "").toLowerCase().trim();
          }).filter(Boolean).join(", ");
          var msg = govFileExtensionBlockMessage || (hasAllowed

            ? ("File '" + (fileName || "unnamed") + "' is not permitted. Only approved file types (" + allowedLabel + ") may be uploaded. Please remove this file before sending.")

            : ("File '" + (fileName || "unnamed") + "' upload is not permitted by corporate policy."));

          showBubble(msg, "File Extension Policy", "block");

          return false;

        }

      } else {

        if (!hasRestricted) return true;

        var blockedExtension = govRestrictedExtensions.find(function (b) {
          var ext = normalizeExtAlias(b);
          if (!ext) return false;
          var ne = "";
          try {
            var nd2 = lowerFileName.lastIndexOf(".");
            if (nd2 >= 0) ne = normalizeExtAlias(lowerFileName.slice(nd2 + 1));
          } catch (_) {}
          return ne === ext || normalizeExtAlias(effectiveType) === ext ||
            normalizeExtAlias(mimeExt) === ext || normalizeExtAlias(sniffedType) === ext;
        });

        if (blockedExtension) {

          var cleanBlockedExtension = normalizeExtAlias(blockedExtension);

          var isRenamed = sniffedType && normalizeExtAlias(sniffedType) === cleanBlockedExtension &&
            !lowerFileName.endsWith("." + cleanBlockedExtension) &&
            !lowerFileName.endsWith(".jpeg") && !lowerFileName.endsWith(".docm");

          var fLabel = fileName ? ("File '" + fileName + "' (." + cleanBlockedExtension + ")") : ("Files with type '." + cleanBlockedExtension + "'");

          var msg2 = govFileExtensionBlockMessage || (isRenamed

            ? ("File '" + (fileName || "unnamed") + "' matches restricted file type '." + cleanBlockedExtension + "' (file renaming detected). Upload blocked by corporate DLP policy.")

            : (fLabel + " is restricted by corporate DLP policy. Please remove this file before sending."));

          showBubble(msg2, "Restricted File Type (." + cleanBlockedExtension.toUpperCase() + ")", "block");

          return false;

        }

      }

    }

    return true;

  }



  // Named File objects carried by a raw request body (FormData parts or a bare File).
  function _uploadFilesInBody(body) {

    var out = [];

    try {

      if (typeof FormData !== "undefined" && body instanceof FormData) {

        body.forEach(function (v) {

          if (typeof File !== "undefined" && v instanceof File && v.name) out.push(v);

        });

      } else if (typeof File !== "undefined" && body instanceof File && body.name) {

        out.push(body);

      }

    } catch (_) {}

    return out;

  }



  // Network-layer check only judges files whose type is known (extension or MIME);
  // synthetic names ("upload_attachment") were already checked when staged.
  function _filesWithKnownType(files) {

    return (files || []).filter(function (f) {

      if (!f) return false;

      var n = String(f.name || "");

      return (n.lastIndexOf(".") > 0 && n.lastIndexOf(".") < n.length - 1) || !!MIME_TO_EXT_MAP[String(f.type || "").toLowerCase().trim()];

    });

  }



  function checkMultipleFilesAllowed(files) {

    if (!files || !files.length) return { allowed: true };



    // 1. Master upload block

    if (govBlockUpload && isControlActiveForSite(govUploadTargetWebsites)) {

      var allNames = [];

      for (var ni = 0; ni < files.length; ni++) {

        var nItem = files[ni];

        var nName = (nItem && nItem.name) || "";

        if (nName && allNames.indexOf(nName) === -1) allNames.push(nName);

      }

      var nameStr = allNames.length > 1

        ? ("Files '" + allNames.join("', '") + "'")

        : (allNames.length === 1 ? ("File '" + allNames[0] + "'") : "File attachments");

      return {

        allowed: false,

        message: govUploadWarning || (nameStr + " to this AI platform are blocked by corporate policy."),

        rule: "File Upload Policy",

        violating_files: allNames

      };

    }



    // 2. File extension block

    var fileExtTarget = govFileExtensionTargetWebsites;

    if (govBlockFileExtension && isControlActiveForSite(fileExtTarget)) {

      var hasAllowed = Array.isArray(govAllowedExtensions) && govAllowedExtensions.length > 0;

      var violatingFiles = [];

      var violatingExts = [];



      for (var i = 0; i < files.length; i++) {

        var file = files[i];

        if (!file) continue;

        var fName = file.name || ("File " + (i + 1));

        var lowerName = String(fName).toLowerCase();

        var fType = String(file.type || "").toLowerCase().trim();

        var mimeExt = MIME_TO_EXT_MAP[fType] || "";

        var sniffed = file.sniffedType || "";



        var hasRestricted = Array.isArray(govRestrictedExtensions) && govRestrictedExtensions.length > 0;

        if (govFileExtensionMode === "allow_listed") {

          if (!hasAllowed) continue;

          var realTypeM = normalizeExtAlias(sniffed || mimeExt || "");
          var nameExtM = "";
          try {
            var ndM = lowerName.lastIndexOf(".");
            if (ndM >= 0) nameExtM = normalizeExtAlias(lowerName.slice(ndM + 1));
          } catch (_) {}
          var isAllowed;
          if (realTypeM) {
            isAllowed = extAllowedInList(realTypeM, govAllowedExtensions);
          } else {
            isAllowed = extAllowedInList(nameExtM, govAllowedExtensions);
          }

          if (!isAllowed) {

            if (violatingFiles.indexOf(fName) === -1) {

              violatingFiles.push(fName);

            }

          }

        } else {

          if (!hasRestricted) continue;

          var blockedExtension = govRestrictedExtensions.find(function (b) {
            var ext = normalizeExtAlias(b);
            if (!ext) return false;
            var ne = "";
            try {
              var ndR = lowerName.lastIndexOf(".");
              if (ndR >= 0) ne = normalizeExtAlias(lowerName.slice(ndR + 1));
            } catch (_) {}
            return ne === ext || normalizeExtAlias(mimeExt) === ext || normalizeExtAlias(sniffed) === ext;
          });

          if (blockedExtension) {

            var cleanExt = normalizeExtAlias(blockedExtension);

            if (violatingFiles.indexOf(fName) === -1) {

              violatingFiles.push(fName);

            }

            if (violatingExts.indexOf("." + cleanExt) === -1) {

              violatingExts.push("." + cleanExt);

            }

          }

        }

      }



      if (violatingFiles.length > 0) {

        var extTag = violatingExts.join(", ");

        var msg = "";

        if (govFileExtensionBlockMessage) {

          msg = govFileExtensionBlockMessage;

        } else if (govFileExtensionMode === "allow_listed") {

          var allowedTypes = hasAllowed ? (" (" + govAllowedExtensions.map(function (e) {
            return "." + String(e).replace(/^\./, "").toLowerCase().trim();
          }).filter(Boolean).join(", ") + ")") : "";
          if (violatingFiles.length === 1) {

            msg = "File '" + violatingFiles[0] + "' is not permitted. Only approved file types" + allowedTypes + " may be uploaded. Please remove this file before sending.";

          } else {

            msg = "Files '" + violatingFiles.join("', '") + "' are not permitted. Only approved file types" + allowedTypes + " may be uploaded. Please remove these files before sending.";

          }

        } else {

          if (violatingFiles.length === 1) {

            msg = "File '" + violatingFiles[0] + "' (" + extTag + ") is restricted by corporate DLP policy. Please remove this file before sending.";

          } else {

            msg = "Files '" + violatingFiles.join("', '") + "' (" + extTag + ") are restricted by corporate DLP policy. Please remove these files before sending.";

          }

        }

        var ruleTitle = extTag ? ("Restricted File Type (" + extTag.toUpperCase() + ")") : "Restricted File Type";

        return {

          allowed: false,

          message: msg,

          rule: ruleTitle,

          violating_files: violatingFiles

        };

      }

    }



    return { allowed: true };

  }



  // --- Anti-Screenshot & Screen Capture Protection ---

  function dismissAllClipboardNotices() {

    try {

      var oldBubble = document.getElementById("yp-raksha-alert-card");

      if (oldBubble) oldBubble.remove();

    } catch (_) {}

    try {

      var clipNotice = document.getElementById("yp-raksha-isolated-clipboard-notice");

      if (clipNotice) clipNotice.remove();

    } catch (_) {}

  }



  var _screenshotShieldEl = null;

  var _lastScreenshotAlertLoggedAt = 0;

  var _lastScreenshotAlertDetail = "";

  function triggerScreenshotAlert(detail) {

    if (!armed || !govBlockScreenshot || !isControlActiveForSite(govScreenshotTargetWebsites)) return;

    dismissAllClipboardNotices();



    // 1. Audit / Log event via extension pipeline to Prompt Logs

    var nowSs = Date.now();

    // Every screenshot attempt logs; one key press (keydown + keyup) is one attempt.
    var samePress = nowSs - _lastScreenshotAlertLoggedAt < 600 && _lastScreenshotAlertDetail === (detail || "");
    _lastScreenshotAlertLoggedAt = nowSs;
    _lastScreenshotAlertDetail = detail || "";
    var siteHost = location.hostname || location.host || "website";
    var promptLogText = "--screenshot [SCREEN CAPTURE RESTRICTED] -- " + siteHost + (detail ? (" (" + detail + ")") : "");
    if (!samePress) window.postMessage({
      source: "gateway-guard-page",
      nonce: guardNonce,
      id: "screenshot_block_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
      eval_id: "ss_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
      prompt: promptLogText,
      host: siteHost,
      url: location.href,
      is_blocked: true,
      rule: "Screen Capture Policy",
      blocked_reason: "Screen Capture Restricted",
      status: "Blocked (Screen Capture Restricted)"
    }, "*");



    // 2. Display full-screen Privacy Shield overlay

    if (!_screenshotShieldEl) {

      _screenshotShieldEl = document.createElement("div");

      _screenshotShieldEl.id = "yp-screenshot-shield";

      _screenshotShieldEl.style.cssText =

        "position:fixed;inset:0;z-index:2147483647;background:rgba(10,15,29,0.98);backdrop-filter:blur(40px);" +

        "-webkit-backdrop-filter:blur(40px);display:flex;flex-direction:column;align-items:center;justify-content:center;" +

        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#f8fafc;padding:24px;text-align:center;" +

        "transition:opacity 0.25s ease-out;opacity:0;pointer-events:none;";

      _setOwnHtml(_screenshotShieldEl,

        '<div style="width:72px;height:72px;border-radius:50%;background:rgba(239,68,68,0.18);border:2px solid #ef4444;display:flex;align-items:center;justify-content:center;font-size:36px;margin-bottom:16px;">🛡️</div>' +

        '<h2 style="font-size:22px;font-weight:700;letter-spacing:0.04em;text-transform:uppercase;color:#f87171;margin:0 0 8px 0;">CAPTURE SHORTCUT DETECTED</h2>' +

        '<p style="font-size:14px;color:#cbd5e1;max-width:440px;line-height:1.5;margin:0 0 16px 0;">' +

        (govScreenshotBlockMessage || "Screen capture and recording is restricted on this AI workspace by corporate security policy.") +

        '</p>' +

        '<div style="font-size:11px;color:#94a3b8;border:1px solid rgba(148,163,184,0.3);padding:4px 12px;border-radius:6px;background:rgba(30,41,59,0.6);">' +

        'Monitored &amp; Protected by YP-Raksha Browser Guard' +

        '</div>');

      (document.body || document.documentElement).appendChild(_screenshotShieldEl);

    }

    _screenshotShieldEl.style.opacity = "1";

    _screenshotShieldEl.style.pointerEvents = "all";



    // Dismiss any existing toast to keep only the main full-screen shield

    var oldBubble = document.getElementById("yp-raksha-alert-card");

    if (oldBubble) oldBubble.remove();



    // Fade out after 2.5 seconds

    setTimeout(function () {

      if (_screenshotShieldEl) {

        _screenshotShieldEl.style.opacity = "0";

        _screenshotShieldEl.style.pointerEvents = "none";

      }

    }, 2500);

  }



  // Safe CSP-Compliant Dynamic Styles (Zero CSP Violations on strict default-src 'none' sites like ChatGPT)

  var _ypInjectedSheets = {};

  function safeInjectStyle(id, cssText) {

    if (!id || !cssText) return;

    if (_ypInjectedSheets[id] || document.getElementById(id)) return;



    // 1. Constructable Stylesheets (W3C CSSOM standard, Chrome 73+, Edge 79+, Safari 16.4+, Firefox 101+)

    // Constructable Stylesheets do NOT trigger Content Security Policy (CSP) inline execution errors.

    if (typeof CSSStyleSheet !== "undefined" && "adoptedStyleSheets" in document) {

      try {

        var sheet = new CSSStyleSheet();

        sheet.replaceSync(cssText);

        sheet._ypStyleId = id;

        _ypInjectedSheets[id] = sheet;

        document.adoptedStyleSheets = document.adoptedStyleSheets.concat([sheet]);

        return;

      } catch (_) {}

    }



    // 2. Fallback: <style> element with page CSP Nonce

    try {

      var nonceHolder = document.querySelector("style[nonce], script[nonce], link[nonce]");

      var n = nonceHolder ? (nonceHolder.nonce || nonceHolder.getAttribute("nonce")) : null;

      var style = document.createElement("style");

      style.id = id;

      if (n) {

        style.setAttribute("nonce", n);

      }

      style.textContent = cssText;

      (document.head || document.documentElement).appendChild(style);

    } catch (_) {}

  }



  function safeRemoveStyle(id) {

    if (!id) return;

    if (_ypInjectedSheets[id]) {

      try {

        var targetSheet = _ypInjectedSheets[id];

        delete _ypInjectedSheets[id];

        if (typeof CSSStyleSheet !== "undefined" && "adoptedStyleSheets" in document && Array.isArray(document.adoptedStyleSheets)) {

          document.adoptedStyleSheets = document.adoptedStyleSheets.filter(function (s) {

            return s !== targetSheet && (!s || s._ypStyleId !== id);

          });

        }

      } catch (_) {}

    }

    try {

      var el = document.getElementById(id);

      if (el) el.remove();

    } catch (_) {}

  }



  function applyScreenshotProtection() {

    var printStyleId = "yp-print-shield-style";

    var existingPrintStyle = _ypInjectedSheets[printStyleId] || document.getElementById(printStyleId);

    if (armed && govBlockScreenshot && isControlActiveForSite(govScreenshotTargetWebsites)) {

      if (!existingPrintStyle) {

        safeInjectStyle(printStyleId, "@media print { body, html { display: none !important; visibility: hidden !important; } }");

      }

    } else {

      safeRemoveStyle(printStyleId);

      removeScreenshotBlur();

      if (_screenshotShieldEl) {

        _screenshotShieldEl.style.opacity = "0";

        _screenshotShieldEl.style.pointerEvents = "none";

      }

    }

  }



  // Defeat OS Snipping tools (Win+Shift+S, Lightshot, ShareX) via Window Blur & Opaque Curtain Shield:

  // When an OS screenshot tool or snip overlay opens, the browser window immediately

  // loses focus (blur event). Showing an opaque curtain ensures the capture grabs only a blackout screen.

  var _blurShieldStyleId = "yp-blur-shield-style";

  var _blurCurtainId = "yp-blur-curtain";



  function removeScreenshotBlur() {

    safeRemoveStyle(_blurShieldStyleId);

    var curtain = document.getElementById(_blurCurtainId);

    if (curtain) curtain.remove();

  }



  // Screen capture protection is triggered on capture keys (PrintScreen, Win+Shift+S, Mac capture shortcuts)

  // or screen recording API calls, NEVER on normal window blur, focus, or tab switching.



  // Intercept Screen Recording & Screen Sharing API (navigator.mediaDevices.getDisplayMedia)

  try {

    if (navigator.mediaDevices && typeof navigator.mediaDevices.getDisplayMedia === "function") {

      var _origGetDisplayMedia = navigator.mediaDevices.getDisplayMedia.bind(navigator.mediaDevices);

      navigator.mediaDevices.getDisplayMedia = function () {

        if (armed && govBlockScreenshot && isControlActiveForSite(govScreenshotTargetWebsites)) {

          triggerScreenshotAlert("Screen Sharing / Recording API (getDisplayMedia)");

          return Promise.reject(new DOMException("Screen capture and recording are blocked by corporate security policy.", "NotAllowedError"));

        }

        return _origGetDisplayMedia.apply(this, arguments);

      };

    }

  } catch (_) {}



  try {

    if (typeof window.print === "function") {

      var _origWindowPrint = window.print;

      window.print = function () {

        if (armed && govBlockScreenshot && isControlActiveForSite(govScreenshotTargetWebsites)) {

          triggerScreenshotAlert("Print API (window.print)");

          return;

        }

        return _origWindowPrint.apply(this, arguments);

      };

    }

  } catch (_) {}



  // Intercept PrintScreen key, Snipping tool shortcuts (Win+Shift+S), Mac Cmd+Shift+3/4

  function handleCaptureKey(e) {

    if (!armed || !govBlockScreenshot || !isControlActiveForSite(govScreenshotTargetWebsites)) return;

    var isPrtScn = e.key === "PrintScreen" || e.keyCode === 44 || e.code === "PrintScreen";

    var isWinShiftS = (e.key === "s" || e.key === "S" || e.code === "KeyS") && e.shiftKey && (e.metaKey || e.altKey || e.ctrlKey);

    var isMacCapture = e.metaKey && e.shiftKey && (e.key === "3" || e.key === "4" || e.key === "5" || e.code === "Digit3" || e.code === "Digit4" || e.code === "Digit5");

    var isPrint = (e.ctrlKey || e.metaKey) && (e.key === "p" || e.key === "P" || e.code === "KeyP");



    if (isPrtScn || isWinShiftS || isMacCapture || isPrint) {

      dismissAllClipboardNotices();

      try {

        e.preventDefault();

        e.stopPropagation();

        e.stopImmediatePropagation();

      } catch (_) {}

      var shortcutDesc = isPrtScn ? "PrintScreen Shortcut" : (isWinShiftS ? (e.ctrlKey ? "Ctrl+Shift+S Web Capture Shortcut" : "Win+Shift+S Snipping Shortcut") : (isMacCapture ? "Mac Screen Capture Shortcut" : "Print Shortcut"));

      triggerScreenshotAlert(shortcutDesc);

    }

  }



  window.addEventListener("keydown", handleCaptureKey, true);

  document.addEventListener("keydown", handleCaptureKey, true);

  window.addEventListener("keyup", function (e) {

    if (!armed || !govBlockScreenshot || !isControlActiveForSite(govScreenshotTargetWebsites)) return;

    if (e.key === "PrintScreen" || e.keyCode === 44 || e.code === "PrintScreen") {

      triggerScreenshotAlert("PrintScreen Shortcut");

    }

  }, true);



  // --- Corporate AI Domain & Workspace Authorization Engine ---

  var sessionBlocked = false;

  var sessionBlockedReason = "";

  var detectedEmail = "";

  var detectedWorkspace = "";

  var lastCheckedKey = "";

  var _lastCorpAuthLoggedAt = 0;

  var _corpBannerActive = false;

  var _corpLogoutInitiated = false;



  var emailRegex = /\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b/;



  function isValidSessionEmail(em) {

    if (!em || typeof em !== "string") return false;

    em = em.toLowerCase().trim();

    if (em.length < 5 || em.length > 120 || !em.includes("@")) return false;

    if (!/^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$/.test(em)) return false;

    var dom = em.split("@")[1];

    if (!dom || dom.indexOf(".") <= 0 || dom.includes("..") || dom.startsWith("-") || dom.endsWith("-")) return false;

    if (em.endsWith(".png") || em.endsWith(".jpg") || em.endsWith(".jpeg") || em.endsWith(".gif") || em.endsWith(".svg") || em.endsWith(".webp") || em.endsWith(".css") || em.endsWith(".js") || em.endsWith(".map") || em.endsWith(".woff") || em.endsWith(".woff2")) return false;

    var noisePatterns = [

      // Generic / RFC-reserved placeholders only — no vendor or site-specific domains.
      "placeholder", "example.com", "example.org", "example.net",

      "noreply@", "no-reply@", "donotreply@", "notifications@", "mailer-daemon@", "postmaster@", "system@"

    ];

    for (var ni = 0; ni < noisePatterns.length; ni++) {

      if (em.includes(noisePatterns[ni])) return false;

    }

    return true;

  }



  function handleSessionAuthDecision(authRes) {

    if (!authRes) return;

    if (_corpLogoutInitiated) return;

    if (!govEnforceCorporateDomains || !isControlActiveForSite(getEffectiveCorporateTargets())) {

      sessionBlocked = false;

      sessionBlockedReason = "";

      renderCorporateBanner(false);

      return;

    }

    if (authRes.decision === "block") {

      sessionBlocked = true;

      sessionBlockedReason = authRes.message || "Personal accounts are blocked by corporate security policy.";

      renderCorporateBanner(true, sessionBlockedReason, detectedEmail);

      var nowCorp = Date.now();

      if (nowCorp - _lastCorpAuthLoggedAt > 8000) {

        _lastCorpAuthLoggedAt = nowCorp;

        window.postMessage({

          source: "gateway-guard-page",

          nonce: guardNonce,

          id: "corp_block_" + Date.now().toString(36),

          prompt: "--corporate account [UNAUTHORIZED DOMAIN] User: " + (detectedEmail || "Personal Account"),

          host: location.hostname,

          url: location.href,

          is_blocked: true,

          rule: "Corporate AI Workspace Policy",

          blocked_reason: "Unauthorized Personal Account",

          status: "Blocked (Unauthorized Personal Account)"

        }, "*");

      }

    } else {

      // Never clear a local corporate BLOCK with a later fail-open / disconnected allow.
      var reason = String((authRes && authRes.reason_code) || "");
      if (sessionBlocked && (reason === "FAIL_OPEN_DISCONNECTED" || reason === "FAIL_OPEN")) {
        return;
      }

      if (!_corpLogoutInitiated) {

        sessionBlocked = false;

        sessionBlockedReason = "";

        renderCorporateBanner(false);

      }

    }

  }



  function performAutoLogout() {

    if (_corpLogoutInitiated) return;

    _corpLogoutInitiated = true;

    _corpBannerActive = false;

    // SPA sign-outs that do not reload must not leave the flag stuck — a later
    // personal sign-in in the same tab has to be re-validated.
    setTimeout(function () {
      _corpLogoutInitiated = false;
      lastCheckedKey = "";
    }, 15000);



    // Immediately remove modal overlay from DOM

    var existingModal = document.getElementById("yp-corp-policy-banner");

    if (existingModal && existingModal.parentNode) {

      existingModal.parentNode.removeChild(existingModal);

    }



    // 1. Tell extension background worker to purge all session cookies for this provider

    try {

      // Domain is intentionally omitted — content/background use tab hostname only
      // (page-supplied domain was a cookie-wipe spoof vector).
      window.postMessage({

        source: "gateway-guard-page",

        nonce: guardNonce,

        type: "force_logout_cookies"

      }, "*");

    } catch (_) {}



    // 2. Clear all local storage & session storage immediately

    try { sessionStorage.clear(); } catch (_) {}

    try { localStorage.clear(); } catch (_) {}



    // 3. Clear non-HttpOnly cookies from document.cookie

    try {

      var cParts = document.cookie.split(";");

      for (var ci = 0; ci < cParts.length; ci++) {

        var cName = (cParts[ci].split("=")[0] || "").trim();

        if (cName) {

          document.cookie = cName + "=; expires=Thu, 01 Jan 1970 00:00:00 UTC; path=/;";

          document.cookie = cName + "=; expires=Thu, 01 Jan 1970 00:00:00 UTC; path=/; domain=" + location.hostname + ";";

          document.cookie = cName + "=; expires=Thu, 01 Jan 1970 00:00:00 UTC; path=/; domain=." + location.hostname + ";";

        }

      }

    } catch (_) {}



    // 4. Delete IndexedDB databases where web clients store cached tokens/sessions

    try {

      if (window.indexedDB && indexedDB.databases) {

        indexedDB.databases().then(function (dbs) {

          if (Array.isArray(dbs)) {

            for (var di = 0; di < dbs.length; di++) {

              if (dbs[di] && dbs[di].name) {

                try { indexedDB.deleteDatabase(dbs[di].name); } catch (_) {}

              }

            }

          }

        }).catch(function () {});

      }

    } catch (_) {}



    // Gemini/Copilot logout only when Target Domains armed this host; else cookie wipe + reload.
    if (isGeminiChatHost()) {
      window.location.replace("https://accounts.google.com/Logout?continue=" + encodeURIComponent("https://accounts.google.com/AccountChooser?continue=" + encodeURIComponent(location.href)));
      return;
    }
    if (isCopilotChatHost()) {
      window.location.replace("https://login.microsoftonline.com/common/oauth2/v2.0/logout");
      return;
    }
    window.location.reload();
  }



  function renderCorporateBanner(isBlocked, message, email) {

    var existing = document.getElementById("yp-corp-policy-banner");

    if (!isBlocked) {

      if (existing) existing.remove();

      _corpBannerActive = false;

      return;

    }



    if (_corpLogoutInitiated) return;



    if (_corpBannerActive || existing) {

      if (existing) {

        var msgEl = existing.querySelector(".yp-corp-msg");

        if (msgEl && message) msgEl.textContent = message;

        var emailEl = existing.querySelector(".yp-corp-email");

        if (emailEl && email) emailEl.textContent = email;

      }

      return;

    }



    _corpBannerActive = true;



    if (!document.getElementById("yp-corp-keyframes")) {

      safeInjectStyle("yp-corp-keyframes", "@keyframes ypFadeInModal{from{opacity:0;transform:scale(0.92)}to{opacity:1;transform:scale(1)}}" +

        "@keyframes ypFadeInOverlay{from{opacity:0}to{opacity:1}}" +

        "@keyframes ypPulse{from{opacity:0.4;transform:scale(0.85)}to{opacity:1;transform:scale(1.2)}}");

    }



    // Centered modal overlay container

    var overlay = document.createElement("div");

    overlay.id = "yp-corp-policy-banner";

    overlay.style.cssText = "all:initial;position:fixed;top:0;left:0;right:0;bottom:0;width:100vw;height:100vh;" +

      "background:rgba(2,6,23,0.72);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);z-index:2147483647;" +

      "display:flex;align-items:center;justify-content:center;padding:20px;box-sizing:border-box;pointer-events:auto;" +

      "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;animation:ypFadeInOverlay 0.25s ease-out;";



    var emailTag = email

      ? '<span class="yp-corp-email" style="font-size:12px;background:#1e293b;color:#fca5a5;padding:3px 10px;border-radius:20px;border:1px solid rgba(239,68,68,0.35);font-family:ui-monospace,SFMono-Regular,Consolas,monospace;word-break:break-all;">' + email + '</span>'

      : '';



    _setOwnHtml(overlay,

      '<div style="max-width:520px;width:100%;background:linear-gradient(160deg, #0f172a 0%, #1e293b 100%);color:#f8fafc;' +

      'border:2px solid #ef4444;border-radius:18px;padding:32px 28px;box-shadow:0 30px 60px -12px rgba(0,0,0,0.85), 0 0 35px -5px rgba(239,68,68,0.3);' +

      'box-sizing:border-box;text-align:center;display:flex;flex-direction:column;align-items:center;gap:14px;animation:ypFadeInModal 0.3s cubic-bezier(0.16, 1, 0.3, 1);">' +

      '  <div style="background:rgba(239,68,68,0.16);border:2px solid #ef4444;color:#ef4444;border-radius:50%;width:52px;height:52px;display:flex;align-items:center;justify-content:center;font-size:24px;font-weight:bold;box-shadow:0 0 20px rgba(239,68,68,0.25);margin-bottom:2px;">✕</div>' +

      '  <div style="display:flex;flex-direction:column;align-items:center;gap:6px;width:100%;">' +

      '    <strong style="font-size:14px;letter-spacing:0.06em;text-transform:uppercase;color:#f87171;font-weight:800;">Corporate Policy Restriction</strong>' +

      emailTag +

      '  </div>' +

      '  <p class="yp-corp-msg" style="font-size:13.5px;color:#cbd5e1;line-height:1.55;margin:4px 0 6px 0;max-width:440px;">' +

      (message || "Personal accounts are restricted by corporate security policy. Please log in with your company account.") +

      '  </p>' +

      '  <button id="yp-corp-ok-btn" style="background:#ef4444;color:#ffffff;border:none;border-radius:10px;padding:10px 44px;font-size:14px;font-weight:700;cursor:pointer;letter-spacing:0.04em;box-shadow:0 4px 14px rgba(239,68,68,0.4);transition:all 0.2s ease;outline:none;">OK</button>' +

      '  <div id="yp-corp-timer-notice" style="font-size:12.5px;color:#fca5a5;margin-top:2px;display:flex;align-items:center;gap:7px;background:rgba(239,68,68,0.14);padding:6px 14px;border-radius:20px;border:1px solid rgba(239,68,68,0.28);">' +

      '    <span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:#ef4444;box-shadow:0 0 8px #ef4444;animation:ypPulse 1s infinite alternate;"></span>' +

      '    <span>Auto signing out in <strong id="yp-corp-countdown" style="color:#ef4444;font-size:13.5px;font-weight:800;">2</strong>s...</span>' +

      '  </div>' +

      '</div>');



    (document.body || document.documentElement).appendChild(overlay);



    var secondsLeft = 2;

    var timerEl = document.getElementById("yp-corp-countdown");

    var countdownInterval = null;



    function handleOkPress(e) {

      if (e) {

        try { e.preventDefault(); e.stopPropagation(); } catch (_) {}

      }

      if (countdownInterval) clearInterval(countdownInterval);

      _corpBannerActive = false;

      if (overlay && overlay.parentNode) {

        overlay.parentNode.removeChild(overlay);

      }

      performAutoLogout();

    }



    var btnOk = overlay.querySelector("#yp-corp-ok-btn");

    if (btnOk) {

      btnOk.addEventListener("click", handleOkPress, true);

      btnOk.addEventListener("pointerdown", handleOkPress, true);

      btnOk.addEventListener("mouseenter", function () {

        btnOk.style.background = "#dc2626";

        btnOk.style.transform = "translateY(-1px)";

        btnOk.style.boxShadow = "0 6px 18px rgba(239,68,68,0.5)";

      });

      btnOk.addEventListener("mouseleave", function () {

        btnOk.style.background = "#ef4444";

        btnOk.style.transform = "translateY(0)";

        btnOk.style.boxShadow = "0 4px 14px rgba(239,68,68,0.4)";

      });

    }



    countdownInterval = setInterval(function () {

      secondsLeft--;

      if (timerEl) timerEl.textContent = String(Math.max(0, secondsLeft));

      if (secondsLeft <= 0) {

        clearInterval(countdownInterval);

        _corpBannerActive = false;

        if (overlay && overlay.parentNode) {

          overlay.parentNode.removeChild(overlay);

        }

        performAutoLogout();

      }

    }, 1000);

  }



  function detectProviderName() {
    if (isCopilotChatHost()) return "copilot";
    if (isGeminiChatHost()) return "gemini";
    var h = (location.hostname || "").toLowerCase();
    var parts = h.replace(/^www\./, "").split(".");
    return parts[0] || "ai";
  }



  var lastCheckedAt = 0;

  function triggerSessionAuth(email, workspaceId, force) {

    if (!email) return;

    email = String(email).trim().toLowerCase().replace(/^["'<]+|[>"',;]+$/g, "");

    var domain = email.indexOf("@") >= 0 ? email.split("@")[1].trim() : email;

    domain = normalizeDomainHost(domain);

    if (!domain) return;

    var ws = workspaceId ? String(workspaceId).trim() : "";

    var key = email + "::" + ws;

    var now = Date.now();

    // Re-verify on page refresh, site navigation, and every 15s

    if (!force && key === lastCheckedKey && (now - lastCheckedAt < _POLICY_HOST_CHECK_MS)) return;

    lastCheckedKey = key;

    lastCheckedAt = now;

    detectedEmail = email;

    detectedWorkspace = ws;



    // Fast client-side check if corporate domain enforcement is active

    if (!govEnforceCorporateDomains || !govCorporateEmailDomains || !isControlActiveForSite(getEffectiveCorporateTargets())) {

      handleSessionAuthDecision({ decision: "allow" });

      return;

    }



    var rawAllowed = (govCorporateEmailDomains || "").toLowerCase().split(/[,\s;]+/);

    var allowedList = [];

    for (var ai = 0; ai < rawAllowed.length; ai++) {

      var cleanDom = normalizeDomainHost(rawAllowed[ai].replace(/^@/, ""));

      if (cleanDom) allowedList.push(cleanDom);

    }

    if (allowedList.length > 0) {

      var domainMatched = false;

      for (var aj = 0; aj < allowedList.length; aj++) {

        var ad = allowedList[aj];

        if (domain === ad || domain.endsWith("." + ad)) {

          domainMatched = true;

          break;

        }

        if (!ad.includes(".") && (domain.startsWith(ad + ".") || domain === ad + ".com" || domain.includes("." + ad + "."))) {

          domainMatched = true;

          break;

        }

      }

      if (domainMatched && govAllowedWorkspaceIds && ws) {

        var allowedWs = govAllowedWorkspaceIds.toLowerCase().split(/[,\s;]+/);

        var wsMatched = allowedWs.some(function (w) {

          var cleanW = w.trim();

          return cleanW && (ws.toLowerCase() === cleanW || ws.toLowerCase().includes(cleanW));

        });

        if (!wsMatched) {

          domainMatched = false;

        }

      }

      if (!domainMatched) {

        var blockMsg = govCorporateBlockMessage || ("Corporate policy restricts access to authorized domains (@" + allowedList.join(", @") + "). Personal account (@" + domain + ") is blocked.");

        handleSessionAuthDecision({

          decision: "block",

          message: blockMsg

        });

      } else {

        handleSessionAuthDecision({ decision: "allow" });

      }

    }



    window.postMessage({

      source: "gateway-guard-page",

      nonce: guardNonce,

      type: "authorize_ai_session",

      id: "auth_" + Date.now().toString(36),

      provider: detectProviderName(),

      email_domain: domain,

      user_email: email,

      workspace_id: ws,

      page_url: location.href,

      policy_version: 1

    }, "*");

  }



  // Universal JWT Payload Decoder

  function decodeJwtPayload(jwtStr) {

    if (!jwtStr || typeof jwtStr !== "string") return null;

    var parts = jwtStr.trim().split(".");

    if (parts.length < 2) return null;

    try {

      var base64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");

      while (base64.length % 4) base64 += "=";

      var jsonStr = decodeURIComponent(escape(atob(base64)));

      return JSON.parse(jsonStr);

    } catch (_) {

      try {

        return JSON.parse(atob(base64));

      } catch (__) {

        return null;

      }

    }

  }



  var _lastClaudeProbeAt = 0;

  var _probedClaudeEndpoints = {};



  function scanTextForEmail(txt) {

    if (!txt || typeof txt !== "string" || !txt.includes("@")) return false;

    var matches = txt.match(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g) || [];

    for (var i = 0; i < matches.length; i++) {

      var cand = matches[i].toLowerCase();

      if (isValidSessionEmail(cand)) {

        triggerSessionAuth(cand, "");

        return true;

      }

    }

    return false;

  }



  function probeClaudeApi(endpoint) {

    if (!endpoint || _probedClaudeEndpoints[endpoint]) return;

    _probedClaudeEndpoints[endpoint] = true;



    // 1. Probe via native fetch

    try {

      var fn = typeof window.fetch === "function" ? window.fetch : origFetch;

      if (typeof fn === "function") {

        fn(endpoint, {

          method: "GET",

          credentials: "include",

          headers: { "Accept": "application/json, text/html, */*" }

        }).then(function (res) {

          if (!res || !res.ok) return;

          var ct = (res.headers && res.headers.get("content-type")) || "";

          if (ct.includes("json")) {

            res.json().then(function (data) {

              if (data && typeof data === "object") {

                scanObjectForSession(data, 0);

                if (Array.isArray(data)) {

                  for (var i = 0; i < data.length; i++) {

                    var orgId = data[i].uuid || data[i].id;

                    if (orgId && typeof orgId === "string") {

                      probeClaudeApi("/api/bootstrap/" + encodeURIComponent(orgId) + "/app_start");

                      probeClaudeApi("/api/organizations/" + encodeURIComponent(orgId) + "/members");

                      probeClaudeApi("/api/organizations/" + encodeURIComponent(orgId) + "/memberships");

                      probeClaudeApi("/api/organizations/" + encodeURIComponent(orgId));

                      probeClaudeApi("/api/organizations/" + encodeURIComponent(orgId) + "/users");

                    }

                  }

                }

              }

            }).catch(function () {});

          } else {

            res.text().then(function (txt) {

              scanTextForEmail(txt);

            }).catch(function () {});

          }

        }).catch(function () {});

      }

    } catch (_) {}



    // 2. Fallback probe via XMLHttpRequest

    try {

      var xhr = new XMLHttpRequest();

      xhr.open("GET", endpoint, true);

      xhr.withCredentials = true;

      xhr.setRequestHeader("Accept", "application/json, text/html, */*");

      xhr.onload = function () {

        if (xhr.status === 200 && xhr.responseText) {

          try {

            var dataXhr = JSON.parse(xhr.responseText);

            if (dataXhr && typeof dataXhr === "object") {

              scanObjectForSession(dataXhr, 0);

              if (Array.isArray(dataXhr)) {

                for (var j = 0; j < dataXhr.length; j++) {

                  var orgIdXhr = dataXhr[j].uuid || dataXhr[j].id;

                  if (orgIdXhr && typeof orgIdXhr === "string") {

                    probeClaudeApi("/api/bootstrap/" + encodeURIComponent(orgIdXhr) + "/app_start");

                    probeClaudeApi("/api/organizations/" + encodeURIComponent(orgIdXhr) + "/members");

                    probeClaudeApi("/api/organizations/" + encodeURIComponent(orgIdXhr) + "/memberships");

                  }

                }

              }

              return;

            }

          } catch (_) {}

          scanTextForEmail(xhr.responseText);

        }

      };

      xhr.send();

    } catch (_) {}

  }



  var _lastIdbScanAt = 0;

  function scanClaudeIndexedDB() {

    if (typeof indexedDB === "undefined" || typeof indexedDB.databases !== "function") return;

    var nowIdb = Date.now();

    if (nowIdb - _lastIdbScanAt < 5000) return;

    _lastIdbScanAt = nowIdb;



    try {

      indexedDB.databases().then(function (dbs) {

        if (!Array.isArray(dbs)) return;

        for (var i = 0; i < dbs.length; i++) {

          var dbInfo = dbs[i];

          if (!dbInfo || !dbInfo.name) continue;

          try {

            var openReq = indexedDB.open(dbInfo.name);

            openReq.onsuccess = function (ev) {

              try {

                var idb = ev.target.result;

                var names = idb.objectStoreNames;

                for (var s = 0; s < names.length; s++) {

                  var sName = names[s];

                  try {

                    var tx = idb.transaction(sName, "readonly");

                    var st = tx.objectStore(sName);

                    var getAll = st.getAll();

                    getAll.onsuccess = function (gev) {

                      try {

                        if (gev.target.result) scanObjectForSession(gev.target.result, 0);

                      } catch (_) {}

                    };

                  } catch (_) {}

                }

              } catch (_) {}

            };

          } catch (_) {}

        }

      }).catch(function () {});

    } catch (_) {}

  }



  function detectClaudeSession() {
    // Corporate enforcement only — do not probe every armed Target with Claude-shaped APIs.
    if (!armed) return;
    if (!govEnforceCorporateDomains || !isControlActiveForSite(getEffectiveCorporateTargets())) return;

    if (sessionBlocked) return;



    // 1. Synchronous Inline <script> Scanner (Next.js server-rendered __next_f hydration chunks)

    try {

      var scripts = document.querySelectorAll("script:not([src])");

      for (var s = 0; s < scripts.length; s++) {

        var sContent = scripts[s].textContent || "";

        if (sContent.length > 20 && sContent.includes("@")) {

          var scriptEmails = sContent.match(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g) || [];

          for (var se = 0; se < scriptEmails.length; se++) {

            var candScript = scriptEmails[se].toLowerCase();

            if (isValidSessionEmail(candScript)) {

              triggerSessionAuth(candScript, "");

              return;

            }

          }

        }

      }

    } catch (_) {}



    // 2. Next.js __next_f streaming chunks object inspection

    if (Array.isArray(window.__next_f)) {

      try {

        for (var nfi = 0; nfi < window.__next_f.length; nfi++) {

          var nfChunk = window.__next_f[nfi];

          var nfStr = typeof nfChunk === "string" ? nfChunk : (Array.isArray(nfChunk) ? JSON.stringify(nfChunk) : "");

          if (nfStr && nfStr.includes("@")) {

            var nfMatches = nfStr.match(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g) || [];

            for (var nfm = 0; nfm < nfMatches.length; nfm++) {

              var candNf = nfMatches[nfm].toLowerCase();

              if (isValidSessionEmail(candNf)) {

                triggerSessionAuth(candNf, "");

                return;

              }

            }

          }

        }

      } catch (_) {}

    }



    // 3. Document Body Full-Text Scanner

    try {

      var bodyTxt = (document.body && document.body.innerText) || "";

      if (bodyTxt && bodyTxt.includes("@")) {

        var bodyMatches = bodyTxt.match(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g) || [];

        for (var b = 0; b < bodyMatches.length; b++) {

          var candBody = bodyMatches[b].toLowerCase();

          if (isValidSessionEmail(candBody)) {

            triggerSessionAuth(candBody, "");

            return;

          }

        }

      }

    } catch (_) {}



    // 4. React Component Props & State Traversal on Claude DOM

    try {

      var reactNodes = document.querySelectorAll("aside, nav, [data-testid*='user'], [data-testid*='account'], [data-testid*='profile'], button, [role='button'], div[class*='avatar']");

      for (var rn = 0; rn < reactNodes.length; rn++) {

        var rNode = reactNodes[rn];

        for (var rk in rNode) {

          if (rk.startsWith("__reactFiber") || rk.startsWith("__reactProps") || rk.startsWith("__reactInternalInstance")) {

            var rVal = rNode[rk];

            if (rVal && typeof rVal === "object") {

              scanObjectForSession(rVal.memoizedProps, 0);

              scanObjectForSession(rVal.memoizedState, 0);

              if (rVal.stateNode) {

                scanObjectForSession(rVal.stateNode.props, 0);

                scanObjectForSession(rVal.stateNode.state, 0);

              }

            }

          }

        }

      }

    } catch (_) {}



    // 5. Claude DOM attribute elements (tooltips, titles, user menus, accounts)

    try {

      var claudeEls = querySelectorAllDeep(

        "[data-testid*='user'], [data-testid*='account'], [data-testid*='profile'], " +

        "button[aria-haspopup='menu'], div[class*='user-avatar'], [class*='ProfileMenu'], " +

        "div[data-menu-item], nav [aria-label*='@'], [aria-label*='Claude account'], [data-testid*='user-menu'], " +

        "aside [aria-label*='@'], aside [title*='@'], [data-email*='@']"

      );

      for (var ci = 0; ci < claudeEls.length; ci++) {

        var cel = claudeEls[ci];

        var ctxt = (cel.getAttribute("aria-label") || "") + " " + (cel.getAttribute("title") || "") + " " + (cel.innerText || "") + " " + (cel.textContent || "");

        if (ctxt.includes("@")) {

          var cm = ctxt.match(emailRegex);

          if (cm && isValidSessionEmail(cm[0])) {

            triggerSessionAuth(cm[0], "");

            return;

          }

        }

      }

    } catch (_) {}



    // 6. Proactive multi-endpoint API probe (Fetch & XHR with credentials)

    var now = Date.now();

    if (now - _lastClaudeProbeAt > 1500) {

      _lastClaudeProbeAt = now;



      // Extract lastActiveOrg from cookie if available

      var mOrg = (document.cookie || "").match(/lastActiveOrg=([a-f0-9-]+)/i);

      var activeOrgId = mOrg ? mOrg[1].trim() : "";



      var probeUrls = [

        "/settings/account",

        "/settings/profile",

        "/api/organizations",

        "/api/auth/current_user",

        "/api/users/me",

        "/api/account",

        "/api/bootstrap"

      ];

      if (activeOrgId) {

        probeUrls.push("/api/bootstrap/" + encodeURIComponent(activeOrgId) + "/app_start");

        probeUrls.push("/api/organizations/" + encodeURIComponent(activeOrgId));

        probeUrls.push("/api/organizations/" + encodeURIComponent(activeOrgId) + "/memberships");

        probeUrls.push("/api/organizations/" + encodeURIComponent(activeOrgId) + "/users");

      }

      for (var pi = 0; pi < probeUrls.length; pi++) {

        probeClaudeApi(probeUrls[pi]);

      }

    }



    // 7. IndexedDB session scan

    scanClaudeIndexedDB();

  }



  function detectGeminiSession() {
    // Gemini specials only when Target Domains armed this Gemini host.
    if (!isGeminiChatHost()) return;

    if (sessionBlocked) return;



    // 1. Safe deep traversal across Google globals (WIZ_global_data, IJ_values, _F_userData, gbar, _gaUserInfo)

    var googleGlobals = [window.WIZ_global_data, window.IJ_values, window._F_userData, window.gbar, window._gaUserInfo];

    for (var gi = 0; gi < googleGlobals.length; gi++) {

      var gObj = googleGlobals[gi];

      if (gObj && typeof gObj === "object") {

        scanObjectForSession(gObj, 0);

        if (detectedEmail && sessionBlocked) return;

      }

    }



    // 2. Scan inline <script> tags for embedded Google Account / Gemini user email

    try {

      var scripts = document.querySelectorAll("script:not([src])");

      for (var s = 0; s < scripts.length; s++) {

        var sContent = scripts[s].textContent || "";

        if (sContent.length > 20 && sContent.includes("@") && (

          sContent.includes("WIZ_global_data") ||

          sContent.includes("initData") ||

          sContent.includes("gbar") ||

          sContent.includes("BardChatUi") ||

          sContent.includes("accounts.google.com") ||

          sContent.includes("AF_initDataCallback")

        )) {

          var scriptEmails = sContent.match(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g) || [];

          for (var se = 0; se < scriptEmails.length; se++) {

            var candScript = scriptEmails[se].toLowerCase();

            if (isValidSessionEmail(candScript)) {

              triggerSessionAuth(candScript, "");

              return;

            }

          }

        }

      }

    } catch (_) {}



    // 3. Comprehensive Google Account DOM elements & avatars

    try {

      var gEls = querySelectorAllDeep(

        "a[href*='accounts.google.com'], a[href*='SignOutOptions'], a[href*='AccountChooser'], " +

        "button[aria-label*='@'], a[aria-label*='@'], div[aria-label*='@'], " +

        "[aria-label*='Google Account' i], [aria-label*='Google-Konto' i], [aria-label*='Compte Google' i], [aria-label*='Cuenta de Google' i], " +

        "[data-identifier*='@'], [data-email*='@'], [data-user*='@'], " +

        "header [aria-label*='@'], header [title*='@'], [class*='gb_']"

      );

      for (var gj = 0; gj < gEls.length; gj++) {

        var gel = gEls[gj];

        if (!gel) continue;

        var gText = (gel.getAttribute("aria-label") || "") + " " +

                    (gel.getAttribute("title") || "") + " " +

                    (gel.getAttribute("data-identifier") || "") + " " +

                    (gel.getAttribute("data-email") || "") + " " +

                    (gel.getAttribute("alt") || "") + " " +

                    (gel.innerText || "") + " " +

                    (gel.textContent || "");

        if (gText.includes("@")) {

          var gm = gText.match(emailRegex);

          if (gm && isValidSessionEmail(gm[0])) {

            triggerSessionAuth(gm[0], "");

            return;

          }

        }

      }

    } catch (_) {}

  }



  // Universal deep object search for email and workspace keys across all AI platforms (circular-reference safe)

  function scanObjectForSession(obj, depth, visited) {

    if (!obj || (depth || 0) > 12) return;

    if (typeof obj !== "object") return;

    if (!visited) {

      visited = typeof WeakSet === "function" ? new WeakSet() : null;

    }

    if (visited && visited.has(obj)) return;

    if (visited) visited.add(obj);



    try {

      // 1. Array scanning (e.g. Claude organizations list, member arrays, Google Wiz data arrays)

      if (Array.isArray(obj)) {

        for (var a = 0; a < obj.length; a++) {

          var arrItem = obj[a];

          if (typeof arrItem === "string" && arrItem.includes("@")) {

            var mArr = arrItem.match(emailRegex);

            if (mArr && isValidSessionEmail(mArr[0])) {

              triggerSessionAuth(mArr[0], "");

              return;

            }

          } else if (arrItem && typeof arrItem === "object") {

            scanObjectForSession(arrItem, (depth || 0) + 1, visited);

          }

        }

        return;

      }



      // 2. Direct email candidates

      var candidate = obj.email || obj.email_address || obj.user_email || obj.upn || obj.mail ||

        obj.userPrincipalName || obj.preferred_username || obj.accountEmail || obj.account_email ||

        obj.primaryEmail || obj.primary_email || obj.emailAddress;

      if (typeof candidate === "string" && candidate.includes("@")) {

        var mCand = candidate.match(emailRegex);

        if (mCand && isValidSessionEmail(mCand[0])) {

          var ws = obj.workspace_id || obj.org_id || obj.organization_id || obj.account_id || obj.accountId || obj.tenant_id || "";

          triggerSessionAuth(mCand[0], ws);

          return;

        }

      }

      if (typeof obj.sub === "string" && obj.sub.includes("@") && isValidSessionEmail(obj.sub)) {

        triggerSessionAuth(obj.sub, obj.workspace_id || obj.org_id || "");

        return;

      }

      if (typeof obj.username === "string" && obj.username.includes("@") && isValidSessionEmail(obj.username)) {

        triggerSessionAuth(obj.username, obj.workspace_id || obj.org_id || "");

        return;

      }

      if (typeof obj.login === "string" && obj.login.includes("@") && isValidSessionEmail(obj.login)) {

        triggerSessionAuth(obj.login, obj.workspace_id || obj.org_id || "");

        return;

      }



      // 3. Scan all object properties for strings containing emails (handles obfuscated keys like WIZ_global_data)

      for (var k in obj) {

        if (!Object.prototype.hasOwnProperty.call(obj, k)) continue;

        var val = obj[k];

        if (typeof val === "string" && val.includes("@")) {

          var mVal = val.match(emailRegex);

          if (mVal && isValidSessionEmail(mVal[0])) {

            var wsVal = obj.workspace_id || obj.org_id || obj.organization_id || obj.account_id || "";

            triggerSessionAuth(mVal[0], wsVal);

            return;

          }

        }

      }



      // 4. Nested user / profile / session containers (ChatGPT, Claude, Lovable, DeepSeek, Mistral, Perplexity)

      var subContainers = [obj.user, obj.data, obj.profile, obj.session, obj.account, obj.auth, obj.members, obj.memberships, obj.currentUser, obj.userProfile, obj.me, obj.membership, obj.user_metadata];

      for (var sc = 0; sc < subContainers.length; sc++) {

        var subObj = subContainers[sc];

        if (subObj && typeof subObj === "object") {

          scanObjectForSession(subObj, (depth || 0) + 1, visited);

        }

      }



      // 5. Token payload inspection (JWT in access_token, id_token, token)

      var tokenCandidates = [obj.access_token, obj.id_token, obj.token, obj.jwt, obj.userToken];

      for (var tc = 0; tc < tokenCandidates.length; tc++) {

        var tok = tokenCandidates[tc];

        if (typeof tok === "string" && tok.startsWith("ey") && tok.includes(".")) {

          var jwtPayload = decodeJwtPayload(tok);

          if (jwtPayload) scanObjectForSession(jwtPayload, (depth || 0) + 1, visited);

        }

      }



      for (var k2 in obj) {

        if (Object.prototype.hasOwnProperty.call(obj, k2) && typeof obj[k2] === "object" && obj[k2] !== null) {

          scanObjectForSession(obj[k2], (depth || 0) + 1, visited);

        }

      }

    } catch (e) {}

  }



  // Scan LocalStorage, SessionStorage, and Cookies for user profiles across all AI providers

  function scanStorageForSession() {

    try {

      var storages = [localStorage, sessionStorage];

      for (var s = 0; s < storages.length; s++) {

        var st = storages[s];

        if (!st) continue;

        for (var i = 0; i < st.length; i++) {

          var k = st.key(i);

          if (!k) continue;

          var val = st.getItem(k);

          if (!val || typeof val !== "string") continue;



          // JSON object string parsing

          if ((val.startsWith("{") && val.endsWith("}")) || (val.startsWith("[") && val.endsWith("]"))) {

            try {

              scanObjectForSession(JSON.parse(val), 0);

            } catch (je) {}

          }

          // Direct JWT token parsing

          if (val.startsWith("ey") && val.includes(".")) {

            var pl = decodeJwtPayload(val);

            if (pl) scanObjectForSession(pl, 0);

          }

          // Embedded JWT pattern extraction

          if (val.includes("eyJ") && val.length < 20000) {

            var jwtMatch = val.match(/\beyJ[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+\b/);

            if (jwtMatch && jwtMatch[0]) {

              var plEmb = decodeJwtPayload(jwtMatch[0]);

              if (plEmb) scanObjectForSession(plEmb, 0);

            }

          }

          // Direct email pattern in storage value

          if (val.includes("@") && val.length < 8000) {

            var emMatch = val.match(emailRegex);

            if (emMatch && isValidSessionEmail(emMatch[0])) {

              triggerSessionAuth(emMatch[0], "");

            }

          }

        }

      }



      // Also scan cookies for JWT tokens or email parameters

      if (typeof document !== "undefined" && document.cookie) {

        var cookieStr = document.cookie;

        if (cookieStr.includes("eyJ")) {

          var cJwt = cookieStr.match(/\beyJ[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+\b/g);

          if (cJwt) {

            for (var cj = 0; cj < cJwt.length; cj++) {

              var cPl = decodeJwtPayload(cJwt[cj]);

              if (cPl) scanObjectForSession(cPl, 0);

            }

          }

        }

        var cEmMatch = cookieStr.match(emailRegex);

        if (cEmMatch && isValidSessionEmail(cEmMatch[0])) {

          triggerSessionAuth(cEmMatch[0], "");

        }

      }

    } catch (e) {}

  }



  // ChatGPT / OpenAI — session email is rarely in the visible DOM until the account
  // menu opens. Probe the same-origin session APIs (like Claude) so Agents Secondary
  // and corporate domain checks get the real login address.
  var _lastChatGptProbeAt = 0;
  var _probedChatGptEndpoints = {};

  function probeChatGPTApi(endpoint) {
    if (!endpoint || _probedChatGptEndpoints[endpoint]) return;
    _probedChatGptEndpoints[endpoint] = true;
    try {
      var fn = typeof window.fetch === "function" ? window.fetch : origFetch;
      if (typeof fn !== "function") return;
      fn(endpoint, {
        method: "GET",
        credentials: "include",
        headers: { "Accept": "application/json, text/plain, */*" }
      }).then(function (r) {
        if (!r || !r.ok || typeof r.clone !== "function") return;
        r.clone().json().then(function (data) {
          if (data && typeof data === "object") scanObjectForSession(data, 0);
        }).catch(function () {
          try {
            r.clone().text().then(function (txt) {
              if (txt && txt.indexOf("@") >= 0) scanTextForEmail(txt);
            }).catch(function () {});
          } catch (_) {}
        });
      }).catch(function () {});
    } catch (_) {}
  }

  function detectChatGPTSession() {
    // Corporate enforcement only — do not probe every armed Target with ChatGPT-shaped APIs.
    if (!armed) return;
    if (!govEnforceCorporateDomains || !isControlActiveForSite(getEffectiveCorporateTargets())) return;
    if (sessionBlocked) return;
    var now = Date.now();
    if (now - _lastChatGptProbeAt < 4000) return;
    _lastChatGptProbeAt = now;
    var origin = (typeof location !== "undefined" && location.origin) ? location.origin : "";
    if (!origin) return;
    [
      origin + "/api/auth/session",
      origin + "/backend-api/me",
      origin + "/backend-api/accounts/check",
      origin + "/public-api/accounts/check"
    ].forEach(probeChatGPTApi);
    // Visible account chrome (profile button / menu once opened).
    try {
      var els = querySelectorAllDeep(
        "[data-testid*='profile'], [data-testid*='account'], [data-testid*='user-menu'], " +
        "button[aria-label*='@'], [aria-label*='@'], [title*='@'], [data-email*='@']"
      );
      for (var i = 0; i < els.length; i++) {
        var el = els[i];
        if (!el) continue;
        var txt = (el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || "") + " " +
          (el.getAttribute("data-email") || "") + " " + (el.innerText || "") + " " + (el.textContent || "");
        if (txt.indexOf("@") < 0) continue;
        var m = txt.match(emailRegex);
        if (m && isValidSessionEmail(m[0])) {
          triggerSessionAuth(m[0], "");
          return;
        }
      }
    } catch (_) {}
  }

  // Scan DOM for visible user email across ChatGPT, Claude, Gemini, DeepSeek, Perplexity, Mistral, Lovable

  function scanDOMForSession() {

    try {

      // Always capture AI login email (Agents Secondary + domain check).
      // Corporate *block* UX stays gated inside triggerSessionAuth / handleSessionAuthDecision.

      var p = (location.pathname || "").toLowerCase();

      if (p.includes("/login") || p.includes("/signin") || p.includes("/auth") || p.includes("/sign-in") || p.includes("/sign-up") || p.includes("/signup")) {

        return;

      }

      // 1. Dedicated Proactive Platform Scanners

      detectChatGPTSession();

      detectClaudeSession();

      detectGeminiSession();

      if (sessionBlocked) return;



      var elements = querySelectorAllDeep(

        "[aria-label*='@'], [title*='@'], [alt*='@'], [data-identifier*='@'], [data-email*='@'], [data-user*='@'], " +

        "[data-testid*='profile'], [data-testid*='user'], [data-testid*='account'], " +

        "a[href*='accounts.google.com'], a[href*='SignOutOptions'], img[alt*='Google Account'], [aria-label*='Google Account' i], " +

        "div[class*='user-avatar' i], div[class*='avatar' i], button[data-testid*='user' i], button[aria-label*='profile' i], " +

        "div[class*='ds-user' i], div[class*='ds-avatar' i], div[class*='user-profile' i], button[data-testid*='user-menu' i], " +

        "#meControl, #mectrl_currentAccount_secondary, [aria-label*='Account manager'], [id*='mectrl'], button[id*='O365_MainLink_Me']"

      );

      for (var i = 0; i < elements.length; i++) {

        var el = elements[i];

        if (!el) continue;

        var txt = (el.getAttribute("aria-label") || "") + " " + (el.getAttribute("title") || "") + " " + (el.getAttribute("alt") || "") + " " + (el.getAttribute("data-identifier") || "") + " " + (el.getAttribute("data-email") || "") + " " + (el.innerText || "");

        var m = txt.match(emailRegex);

        if (m && isValidSessionEmail(m[0])) {

          triggerSessionAuth(m[0], "");

          return;

        }

      }



      if (typeof window.__NEXT_DATA__ === "object" && window.__NEXT_DATA__ !== null) {

        scanObjectForSession(window.__NEXT_DATA__, 0);

      }

      if (typeof window.__remixContext === "object" && window.__remixContext !== null) {

        scanObjectForSession(window.__remixContext, 0);

      }

      if (typeof window.__INITIAL_STATE__ === "object" && window.__INITIAL_STATE__ !== null) {

        scanObjectForSession(window.__INITIAL_STATE__, 0);

      }



      // 2. Microsoft Copilot MeControl & Account Widget Scanner

      var msEls = querySelectorAllDeep("#meControl, #mectrl_currentAccount_secondary, [aria-label*='Account manager'], [id*='mectrl']");

      for (var mi = 0; mi < msEls.length; mi++) {

        var msTxt = (msEls[mi].getAttribute("aria-label") || "") + " " + (msEls[mi].innerText || "") + " " + (msEls[mi].textContent || "");

        var msMatch = msTxt.match(emailRegex);

        if (msMatch && isValidSessionEmail(msMatch[0])) {

          triggerSessionAuth(msMatch[0], "");

          return;

        }

      }



      // 3. Claude React Server Components Streaming Chunks (__next_f)

      if (Array.isArray(window.__next_f)) {

        for (var nfi = 0; nfi < window.__next_f.length; nfi++) {

          var nfChunk = window.__next_f[nfi];

          var nfStr = typeof nfChunk === "string" ? nfChunk : (Array.isArray(nfChunk) && typeof nfChunk[1] === "string" ? nfChunk[1] : "");

          if (nfStr && nfStr.includes("@")) {

            var nfMatches = nfStr.match(new RegExp(emailRegex.source, "g")) || [];

            for (var nfm = 0; nfm < nfMatches.length; nfm++) {

              if (isValidSessionEmail(nfMatches[nfm])) {

                triggerSessionAuth(nfMatches[nfm], "");

                return;

              }

            }

          }

        }

      }

    } catch (e) {}

  }



  // Fast extraction of ASCII printable strings from base64 (e.g. PDF, Word, Excel, Zip text objects)

  function extractStringsFromBase64(b64, maxLen) {

    if (!b64 || typeof b64 !== "string") return "";

    try {

      var raw = atob(b64.slice(0, 300000)); // Decode up to 300KB fast without thread hitch

      var matches = raw.match(/[\x20-\x7E\t\r\n]{4,}/g);

      if (matches && matches.length > 0) {

        return matches.join(" ").slice(0, maxLen || 100000);

      }

    } catch (_) {}

    return "";

  }



  // Client-Side Fast Evaluation against live DB rules

  // Guard policy: a BLOCK rule hit on plain text is masked and sent (Redact flow); the Prompt Log
  // row must still say Blocked with the original text.
  function _bmBlockedFlag(dec) { return !!(dec && dec.block_masked); }
  function _bmLogAction(dec) { return (dec && dec.block_masked) ? "Blocked" : "Redacted"; }
  // A masked Block is still a BLOCK for the user: red Block bubble with the rule's own block message.
  function _bmBubbleKind(dec) { return (dec && dec.block_masked) ? "block" : "redact"; }
  // false = a plain-text BLOCK rule hard-blocks the prompt (not sent, same warning as before).
  // true  = legacy "Block as full-mask Redact" behaviour (masked prompt is sent).
  var _BM_TEXT_MASK_SEND = false;
  function _bmFullMaskValue(m) {
    if (/[A-Za-z]{4,}/.test(m)) return m.replace(/[A-Za-z0-9]/g, "X");
    if (/[0-9]/.test(m)) return m.replace(/[0-9]/g, "X");
    return m.replace(/[A-Za-z0-9]/g, "X");
  }

  // Same canonical actions as agent / proxy / backend; unknown fails safe to BLOCK.
  function normalizeRuleAction(action) {
    var a = String(action || "").trim().toUpperCase();
    if (a === "REDACT" || a === "REDACTED" || a === "MASK" || a === "MASKED") return "REDACT";
    if (a === "WARN" || a === "WARNED" || a === "WARNING" || a === "ALERT") return "WARN";
    if (a === "ALLOW" || a === "ALLOWED" || a === "PASS" || a === "PASSTHROUGH" || a === "LOG" || a === "LOG_ONLY") return "ALLOW";
    return "BLOCK";
  }

  function evaluateClientRules(text, files) {

    var promptText = (text || "").trim();

    var fileItems = Array.isArray(files) ? files : [];



    // Check if any file was already detected and marked as blocked during upload staging

    var stagedBlockedFiles = [];

    var stagedBlockedReasons = [];

    var stagedDetailMsgs = [];

    for (var f0 = 0; f0 < fileItems.length; f0++) {

      var item0 = fileItems[f0];

      if (item0 && item0.is_blocked) {

        var fn0 = item0.name || ("File " + (f0 + 1));

        var rN0 = item0.blocked_reason || "Restricted Content";

        var rReason0 = (item0.blocked_reason_detail || "").trim();

        if (stagedBlockedFiles.indexOf(fn0) === -1) {

          stagedBlockedFiles.push(fn0);

        }

        if (stagedBlockedReasons.indexOf(rN0) === -1) {

          stagedBlockedReasons.push(rN0);

        }

        var reasonDisp0 = (rReason0 && rReason0.toLowerCase() !== rN0.toLowerCase()) ? (" (Reason: " + rReason0 + ")") : (rReason0 ? (" (" + rReason0 + ")") : "");

        stagedDetailMsgs.push("File '" + fn0 + "' contains restricted data: " + rN0 + reasonDisp0);

      }

    }

    if (stagedBlockedFiles.length > 0) {

      var rTitle = stagedBlockedReasons.join(", ") || "Restricted Content";

      var customMsgs = [];

      for (var cm = 0; cm < fileItems.length; cm++) {

        if (fileItems[cm] && fileItems[cm].is_blocked) {

          var cMsg = (fileItems[cm].blocked_message || fileItems[cm].blocked_reason_detail || "").trim();

          if (cMsg && customMsgs.indexOf(cMsg) === -1) {

            customMsgs.push(cMsg);

          }

        }

      }

      var stagedMsg = customMsgs.length > 0 ? customMsgs.join(" | ") : (stagedDetailMsgs.join("; ") + ". Upload blocked by corporate DLP policy. Please remove " + (stagedBlockedFiles.length === 1 ? "this file" : "these files") + " before sending.");

      return {

        blocked: true,

        action: "Blocked",

        message: stagedMsg,

        rule: rTitle,

        violating_files: stagedBlockedFiles

      };

    }



    // Binary/Office/PDF/media content is extracted ONLY by Guard (header-based). The extension
    // never builds its own "strings" text for a decision — that disagreed with Guard and caused
    // false matches. Client rules here see only real plain text content (never file-name-only).



    var redactRules = [];

    var textBlockRules = [];

    var firstTextBlock = null;

    var warnDecision = null;



    for (var k = 0; k < dynamicRules.length; k++) {

      var r = dynamicRules[k];

      if (r && r.re) {

        var pMatch = false;

        if (promptText) {

          r.re.lastIndex = 0;

          if (ruleHit(r, promptText)) {
            pMatch = true;
          }

        }



        var matchedFiles = [];

        for (var fj = 0; fj < fileItems.length; fj++) {

          var item = fileItems[fj];

          if (!item) continue;

          var fName = item.name || ("File " + (fj + 1));

          var fContent = item.text || item.extracted_text || "";

          var hit = false;

          // Content only — never Block/Redact/Warn from file name alone.
          if (fContent) {

            r.re.lastIndex = 0;

            if (ruleHit(r, fContent)) hit = true;

          }

          if (hit && matchedFiles.indexOf(fName) === -1) {

            matchedFiles.push(fName);

          }

        }



        if (pMatch || matchedFiles.length > 0) {

          var act = normalizeRuleAction(r.action);

          var rName = r.name || "Restricted Content";

          var rReason = (r.warning_message || r.reason || r.description || "").trim();



          // If the user configured a custom warning/blocked message in the guard rule, use it DIRECTLY!

          var blockMsg = "";

          if (rReason) {

            if (matchedFiles.length > 0) {

              blockMsg = rReason + " (File: '" + matchedFiles.join("', '") + "')";

            } else {

              blockMsg = rReason;

            }

          } else {

            if (matchedFiles.length > 0 && pMatch) {

              blockMsg = "Prompt and file(s) '" + matchedFiles.join("', '") + "' contain restricted data: " + rName + ". Request blocked by security policy.";

            } else if (matchedFiles.length > 0) {

              blockMsg = "File '" + matchedFiles.join("', '") + "' contains restricted data: " + rName + ". Upload blocked by corporate DLP policy.";

            } else {

              blockMsg = "Request blocked by corporate security policy: " + rName + ".";

            }

          }



          var ruleLabel = rName;



          if (act === "BLOCK" || act === "BLOCKED") {

            // Guard policy: plain-text BLOCK is masked and sent like Redact (decided after the loop).
            if (_BM_TEXT_MASK_SEND && matchedFiles.length === 0 && fileItems.length === 0 && pMatch) {
              textBlockRules.push(r);
              if (!firstTextBlock) {
                firstTextBlock = {
                  blocked: true,
                  action: "Blocked",
                  message: blockMsg,
                  rule: ruleLabel,
                  rule_name: rName,
                  rule_reason: rReason,
                  violating_files: [],
                  matchedRule: r
                };
              }
              continue;
            }

            for (var mIdx = 0; mIdx < matchedFiles.length; mIdx++) {

              var mName = matchedFiles[mIdx];

              var stagedObj = stagedFilesCache[mName] || stagedFilesCache[String(mName).toLowerCase().trim()];

              if (stagedObj) {

                stagedObj.is_blocked = true;

                stagedObj.blocked_reason = rName;

                stagedObj.blocked_reason_detail = rReason;

                stagedObj.blocked_message = blockMsg;

              }

            }

            var finalMsg = blockMsg;

            if (matchedFiles.length > 0) {

              finalMsg += " Please remove " + (matchedFiles.length > 1 ? "these files" : "this file") + " before sending.";

            }

            return {

              blocked: true,

              action: "Blocked",

              message: finalMsg,

              rule: ruleLabel,

              rule_name: rName,

              rule_reason: rReason,

              violating_files: matchedFiles,

              matchedRule: r

            };

          }

          if (act === "REDACT" || act === "REDACTED") {

            // File bodies cannot be safely partial-masked — block the upload instead.
            if (matchedFiles.length > 0) {

              for (var rfIdx = 0; rfIdx < matchedFiles.length; rfIdx++) {

                var rfName = matchedFiles[rfIdx];

                var rfStaged = stagedFilesCache[rfName] || stagedFilesCache[String(rfName).toLowerCase().trim()];

                if (rfStaged) {

                  rfStaged.is_blocked = true;

                  rfStaged.blocked_reason = rName;

                  rfStaged.blocked_reason_detail = rReason;

                  rfStaged.blocked_message = blockMsg;

                }

              }

              return {

                blocked: true,

                action: "Blocked",

                message: (blockMsg || ("Restricted data in file(s): " + rName)) + " Please remove " + (matchedFiles.length > 1 ? "these files" : "this file") + " before sending.",

                rule: ruleLabel,

                rule_name: rName,

                rule_reason: rReason,

                violating_files: matchedFiles,

                matchedRule: r

              };

            }

            redactRules.push(r);

          } else if (act === "WARN" || act === "WARNED") {

            if (!warnDecision) {

              warnDecision = {

                blocked: false,

                action: "Warned",

                message: blockMsg.replace("blocked by", "warned by").replace("Upload blocked", "Upload warning"),

                rule: ruleLabel,

                rule_name: rName,

                rule_reason: rReason,

                violating_files: matchedFiles,

                matchedRule: r

              };

            }

          }

        }

      }

    }



    function maskSensitiveValue(val) {
      if (!val) return val;
      if (val.indexOf("@") !== -1 && /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/.test(val)) {
        var parts = val.split("@");
        var user = parts[0];
        var domain = parts[1];
        var maskedUser = user.length <= 2 ? user[0] + (user.length > 1 ? "*" : "") : user[0] + "*".repeat(user.length - 2) + user[user.length - 1];
        return maskedUser + "@" + domain;
      }
      if (/^[A-Za-z]{5}[0-9]{4}[A-Za-z]$/.test(val)) {
        return val.substring(0, 5) + "XXXX" + val.substring(9);
      }
      var dCount = 0;
      for (var i = 0; i < val.length; i++) {
        var ch = val[i];
        if (ch >= '0' && ch <= '9') dCount++;
      }
      if (dCount >= 4) {
        var visibleFromStart = Math.floor((dCount + 1) / 2);
        var visibleFromEnd = 0;
        if (dCount === 12) {
          visibleFromStart = 6;
          visibleFromEnd = 0;
        } else if (dCount >= 13 && dCount <= 19) {
          visibleFromStart = 6;
          visibleFromEnd = 4;
        } else if (dCount === 10) {
          visibleFromStart = 5;
          visibleFromEnd = 0;
        } else if (dCount === 9) {
          visibleFromStart = 3;
          visibleFromEnd = 0;
        }
        var res = "";
        var dIdx = 0;
        for (var j = 0; j < val.length; j++) {
          var c = val[j];
          if (c >= '0' && c <= '9') {
            if (dIdx < visibleFromStart) res += c;
            else if (dIdx >= (dCount - visibleFromEnd)) res += c;
            else res += "X";
            dIdx++;
          } else {
            res += c;
          }
        }
        return res;
      }
      var hasAlpha = false;
      for (var a = 0; a < val.length; a++) {
        var ca = val[a];
        if ((ca >= 'a' && ca <= 'z') || (ca >= 'A' && ca <= 'Z')) { hasAlpha = true; break; }
      }
      if (dCount > 0 && !hasAlpha) return val.replace(/[0-9]/g, "X");
      var firstSeen = false;
      var outText = "";
      for (var k = 0; k < val.length; k++) {
        var ck = val[k];
        if ((ck >= 'a' && ck <= 'z') || (ck >= 'A' && ck <= 'Z') || (ck >= '0' && ck <= '9')) {
          if (!firstSeen) { outText += ck; firstSeen = true; }
          else { outText += "X"; }
        } else {
          outText += ck;
        }
      }
      return outText;
    }

    if (textBlockRules.length > 0) {
      var bmOrig = text || "";
      var bmOut = bmOrig;
      var bmBlockG = [];
      var bmBlockT = [];
      var bmRedactG = [];
      try {
        for (var bi = 0; bi < textBlockRules.length; bi++) {
          var bf = textBlockRules[bi].re.flags || "";
          bmBlockG.push(new RegExp(textBlockRules[bi].re.source, bf.indexOf("g") === -1 ? bf + "g" : bf));
          bmBlockT.push(new RegExp(textBlockRules[bi].re.source, bf.replace(/g/g, "")));
        }
        for (var bj = 0; bj < redactRules.length; bj++) {
          var rf = redactRules[bj].re.flags || "";
          bmRedactG.push(new RegExp(redactRules[bj].re.source, rf.indexOf("g") === -1 ? rf + "g" : rf));
        }
        for (var bp = 0; bp < 6; bp++) {
          var bmPrev = bmOut;
          for (var b1 = 0; b1 < bmBlockG.length; b1++) bmOut = bmOut.replace(bmBlockG[b1], _bmFullMaskValue);
          for (var b2 = 0; b2 < bmRedactG.length; b2++) bmOut = bmOut.replace(bmRedactG[b2], function (m) { return maskSensitiveValue(m); });
          if (bmOut === bmPrev) break;
        }
        var bmStill = false;
        for (var b3 = 0; b3 < bmBlockT.length; b3++) {
          if (ruleHitRe(bmBlockG[b3], bmOut)) { bmStill = true; break; }
        }
        if (!bmStill && bmOut && bmOut !== bmOrig) {
          return {
            blocked: false,
            action: "Redacted",
            block_masked: true,
            message: firstTextBlock.message || "This request was blocked by corporate security policy.",
            rule: firstTextBlock.rule,
            rule_name: firstTextBlock.rule_name,
            rule_reason: firstTextBlock.rule_reason,
            redacted_prompt: bmOut,
            matchedRules: textBlockRules.concat(redactRules)
          };
        }
      } catch (bmErr) {}
      // Could not fully mask (fail-closed): hard Block as before.
      return firstTextBlock;
    }

    if (redactRules.length > 0) {

      var redactedText = text || "";

      var ruleNames = [];

      for (var ri = 0; ri < redactRules.length; ri++) {

        var rr = redactRules[ri];

        ruleNames.push(rr.name);

        var flags = rr.re.flags || "";

        if (flags.indexOf("g") === -1) flags += "g";

        try {

          var reG = new RegExp(rr.re.source, flags);

          redactedText = redactedText.replace(reG, function (m) { return maskSensitiveValue(m); });

        } catch (eG) {

          redactedText = redactedText.replace(rr.re, function (m) { return maskSensitiveValue(m); });

        }

      }

      return {

        blocked: false,

        action: "Redacted",

        message: "Confidential text was redacted (" + ruleNames.join(", ") + ").",

        rule: ruleNames.join(", "),

        redacted_prompt: redactedText,

        matchedRules: redactRules

      };

    }



    if (warnDecision) {

      return warnDecision;

    }



    return null;

  }



  var _lastAskSig = "";

  var _lastAskTime = 0;

  var _lastAskDecision = null;

  // Files: wait for EXE extract/OCR/STT up to the Safari-parity ceiling, then fail-closed.
  var GW_FILE_CHECK_SAFETY_MS = _FILE_PREDICT_WAIT_MS;



  // Ask Gateway Guard Engine (Async verify with PAC server & Gateway backend)

    function askSilently(prompt, files, images) {
    if (!armed) {
      // Target file Send must never skip predict while SW/arm is cold.
      var _hf0 = (files && files.length > 0) || (images && images.length > 0);
      if (_hf0) {
        return Promise.resolve({
          blocked: true,
          action: "Verification Failed",
          message: "Security check not ready for attached file(s). Not allowed.",
          rule: "File Verification Failed",
          passthrough: false
        });
      }
      return Promise.resolve({ blocked: false, passthrough: true });
    }
    var hasFilesSilent = (files && files.length > 0) || (images && images.length > 0);
    var clientDecision = evaluateClientRules(prompt, files);
    // Attached files always hit Guard for extract + file_verdicts (client match is not enough).
    if (!hasFilesSilent) {
      if (clientDecision && clientDecision.blocked) {
        return Promise.resolve(clientDecision);
      }
      var cAct0 = String((clientDecision && clientDecision.action) || "").toLowerCase();
      if (cAct0 === "redacted" || cAct0 === "redact" || cAct0 === "warned" || cAct0 === "warn") {
        return Promise.resolve(clientDecision);
      }
    }
    return new Promise(function (resolve) {
      var id = "eval_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2);
      var store = (typeof window !== "undefined" && window.pendingEvaluations) || (typeof pendingEvaluations !== "undefined" ? pendingEvaluations : {});
      var timer = null;
      var silentTimeout = hasFilesSilent ? (GW_FILE_CHECK_SAFETY_MS || _FILE_PREDICT_WAIT_MS) : _ASK_SILENT_TIMEOUT_MS;
      var silentSettled = false;
      var silentRetried = false;
      function _postSilentAsk() {
        window.postMessage({
          source: "gateway-guard-page",
          nonce: guardNonce,
          id: id,
          prompt: prompt || "",
          files: _filesForPromptLog(files || []),
          upload_images: images || [],
          host: location.hostname,
          url: location.href,
          eval_only: true,
          // Attach/predict with files: Guard extracts; extension applies rules on the text.
          extract_only: !!hasFilesSilent,
          user_email: detectedEmail || ""
        }, "*");
      }
      function _failClosedSilent() {
        if (hasFilesSilent) {
          return {
            blocked: true,
            action: "Verification Failed",
            message: "Security checking failed for attached file(s). Not allowed.",
            rule: "File Verification Failed",
            violating_files: (files || []).map(function (f) { return (f && f.name) || ""; }).filter(Boolean),
            passthrough: false
          };
        }
        // Never fail-open Target text on Guard timeout (wake / SW cold miss).
        return clientDecision || {
          blocked: true,
          action: "Verification Failed",
          message: "Security check timed out. Not allowed.",
          rule: "Verification Failed",
          passthrough: false
        };
      }
      timer = setTimeout(function () {
        // Keep store[id] briefly so a late Guard success can still land via decision
        // handler (fixes false VF while Prompt Log already Allowed).
        if (silentSettled) return;
        // One automatic retry covers wake / MV3 SW cold start before fail-closed.
        if (!hasFilesSilent && !silentRetried) {
          silentRetried = true;
          try { _postSilentAsk(); } catch (_) {}
          timer = setTimeout(function () {
            if (silentSettled) return;
            silentSettled = true;
            try { if (store && store[id]) delete store[id]; } catch (_) {}
            resolve(_failClosedSilent());
          }, silentTimeout);
          return;
        }
        silentSettled = true;
        if (hasFilesSilent) {
          resolve(_failClosedSilent());
          setTimeout(function () { try { if (store && store[id]) delete store[id]; } catch (_) {} }, 15000);
          return;
        }
        try { if (store && store[id]) delete store[id]; } catch (_) {}
        resolve(_failClosedSilent());
      }, silentTimeout);
      store[id] = function (res) {
        if (timer) clearTimeout(timer);
        if (store && store[id]) delete store[id];
        if (silentSettled) return; // Promise already resolved VF — late path uses decision handler
        silentSettled = true;
        var out = res || { blocked: false };
        if (hasFilesSilent && out && (out.extract_only || out.action === "Extracted" || out.file_extract_meta)) {
          try {
            var retFiles = Array.isArray(out.files) ? out.files : [];
            for (var si = 0; si < (files || []).length; si++) {
              var sf0 = files[si];
              if (!sf0 || !sf0.name) continue;
              for (var rj = 0; rj < retFiles.length; rj++) {
                if (!retFiles[rj] || _fileKey(retFiles[rj].name) !== _fileKey(sf0.name)) continue;
                if (retFiles[rj].extracted_text) {
                  sf0.text = retFiles[rj].extracted_text;
                  sf0.extracted_text = retFiles[rj].extracted_text;
                }
                if (retFiles[rj].detected_real_type || retFiles[rj].sniffedType) {
                  sf0.sniffedType = retFiles[rj].detected_real_type || retFiles[rj].sniffedType;
                  sf0.type = sf0.sniffedType || sf0.type;
                }
                if (retFiles[rj].mitm_verdict) sf0.mitm_verdict = retFiles[rj].mitm_verdict;
                if (retFiles[rj].mitm_rule) sf0.mitm_rule = retFiles[rj].mitm_rule;
                break;
              }
            }
            out = evaluateClientRules(prompt, files || []) || out;
          } catch (_) {}
        }
        resolve(out);
      };
      _postSilentAsk();
    });
  }

  function ask(prompt, files, images) {

    if (!armed) {
      var _hfAsk = (files && files.length > 0) || (images && images.length > 0);
      if (_hfAsk) {
        return Promise.resolve({
          blocked: true,
          action: "Verification Failed",
          message: "Security check not ready for attached file(s). Not allowed.",
          rule: "File Verification Failed",
          passthrough: false
        });
      }
      return Promise.resolve({ blocked: false, passthrough: true });

    }

    if (sessionBlocked) {

      return Promise.resolve({

        blocked: true,

        action: "Blocked",

        message: sessionBlockedReason || "Personal accounts are restricted by corporate security policy. Please log in with your company account.",

        rule: "Corporate AI Account Enforcement"

      });

    }

    // Every Send re-verifies the files themselves (bytes -> Guard re-extract -> rules). Never judge a file
    // by its name alone: a file with no bytes/text is enriched from the staged copy, else fail-closed.
    try {
      if (files && files.length) {
        var _imgCnt = (images || []).length;
        var _imgNoBytesUsed = 0;
        var _noBytes = [];
        for (var _fb = 0; _fb < files.length; _fb++) {
          var _f0 = files[_fb];
          if (!_f0 || typeof _f0 !== "object" || !_f0.name) continue;
          var _n0 = String(_f0.name);
          if (/^upload_attachment$/i.test(_n0) || /^file[-_][a-zA-Z0-9]+$/.test(_n0) || /^(blob|input_file)/i.test(_n0)) continue;
          if (_f0.base64 || _f0.text || _f0.extracted_text) continue;
          if (_f0.size !== undefined && _f0.size !== null && Number(_f0.size) === 0) continue; // genuinely empty file
          var _st0 = null;
          try { _st0 = _stagedByName(_n0, _f0.size || 0); } catch (_) { _st0 = null; }
          if (_st0 && (_st0.base64 || _st0.text)) {
            if (!_f0.base64 && _st0.base64) _f0.base64 = _st0.base64;
            if (!_f0.text && _st0.text) _f0.text = _st0.text;
            if (!_f0.type && _st0.type) _f0.type = _st0.type;
            if (!_f0.size && _st0.size) _f0.size = _st0.size;
            continue;
          }
          // Images may travel in upload_images instead of the file entry.
          // ...but only as many byte-less image files as there are image payloads (1:1). A second image file
          // with no bytes of its own must NOT ride on another file's image copy.
          if (_imgCnt > 0 && _imgNoBytesUsed < _imgCnt && /\.(png|jpe?g|webp|gif|bmp|tiff?|svg|heic|heif|avif)$/i.test(_n0)) {
            _imgNoBytesUsed++;
            continue;
          }
          // Claude / SPA: page may have no File bytes even though MitM already scanned
          // the wire upload. Do NOT fail-closed here — ask Guard; it rescues via
          // upload_verdicts.json (Blocked/Warned/Allowed). Still fail-closed if Guard
          // has no MitM verdict either.
          try { _f0._await_mitm_verdict = true; } catch (_) {}
          _noBytes.push(_n0);
        }
        // Name-only files still go to Guard (MitM rescue). Never skip ask() for them.
        if (_noBytes.length) {
          try {
            console.info("[YP-Raksha] File bytes missing in page — asking Guard/MitM verdict for: " + _noBytes.join(", "));
          } catch (_) {}
        }
      }
    } catch (_) {}

    var trimmed = (prompt || "").trim();

    // Include size so same name + different content never reuses a prior Send decision.
    var fileNamesSig = (files || []).map(function (f) {
      if (!f) return "";
      return String(f.name || "") + ":" + String(f.size || 0) + ":" + String((f.text || f.extracted_text || "").length);
    }).sort().join(",");

    var sig = trimmed + "||" + fileNamesSig + "||" + ((images || []).length);
    var hasFilesAsk = (files && files.length > 0) || (images && images.length > 0);
    // markFilePromptHandled only after Allowed/Warned proceeds (see handleDecision).

    // File sends never reuse ask cache — composition can change between Sends.
    if (!hasFilesAsk && sig && (Date.now() - _lastAskTime < _ASK_CACHE_TEXT_MS) && _lastAskSig === sig && _lastAskDecision) {

      return Promise.resolve(_lastAskDecision);

    }

    if (trimmed && (!files || files.length === 0) && (!images || images.length === 0)) {

      if (lastDecisionCache.text === trimmed && (Date.now() - lastDecisionCache.time < _ASK_CACHE_TEXT_MS) && lastDecisionCache.decision) {

        return Promise.resolve(lastDecisionCache.decision);

      }

    }

    return new Promise(function (resolve) {

      // 1. First run fast client-side check
      var isOllama = isOllamaActiveForCurrentSite();
      var clientDecision = evaluateClientRules(prompt, files);

      // Files attached: never short-circuit on client-only rules — Guard must extract + rule-check + Prompt Log.
      var hasFilesAsk = (files && files.length > 0) || (images && images.length > 0);
      if (!isOllama && !hasFilesAsk) {
        if (clientDecision && clientDecision.blocked) {

        _lastAskSig = sig;

        _lastAskTime = Date.now();

        _lastAskDecision = clientDecision;

        if (trimmed) {

          lastDecisionCache = { text: trimmed, time: Date.now(), decision: clientDecision };

        }

        // Asynchronously notify backend so the blocked prompt is recorded in PostgreSQL DB & dashboard!
        // Perplexity keystroke frames: coalesce to one Prompt Log row.
        var _postAskBlock = function () {
          window.postMessage({
            source: "gateway-guard-page",
            nonce: guardNonce,
            id: "log_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
            prompt: prompt,
            files: files || [],
            upload_images: images || [],
            host: location.hostname,
            url: location.href,
            is_blocked: true,
            rule: clientDecision.rule || ""
          }, "*");
        };
        if (typeof coalescePplxPromptLog === "function" && typeof _isPerplexityHost === "function" && _isPerplexityHost()) {
          coalescePplxPromptLog(prompt, function () {
            return {
              source: "gateway-guard-page",
              nonce: guardNonce,
              id: "log_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
              prompt: String(prompt || "").slice(0, 500),
              files: files || [],
              upload_images: images || [],
              host: location.hostname,
              url: location.href,
              is_blocked: true,
              rule: clientDecision.rule || ""
            };
          });
        } else {
          _postAskBlock();
        }

        resolve(clientDecision);

        return;

      }



      var cAct = String((clientDecision && clientDecision.action) || "").toLowerCase();

      if (cAct === "redacted" || cAct === "redact") {

        _lastAskSig = sig;

        _lastAskTime = Date.now();

        _lastAskDecision = clientDecision;

        if (trimmed) {

          lastDecisionCache = { text: trimmed, time: Date.now(), decision: clientDecision };

        }

        if (typeof coalescePplxPromptLog === "function" && typeof _isPerplexityHost === "function" && _isPerplexityHost()) {
          coalescePplxPromptLog(prompt, function () {
            return {
              source: "gateway-guard-page",
              nonce: guardNonce,
              id: "log_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
              prompt: prompt,
              original_prompt: prompt,
              redacted_prompt: clientDecision.redacted_prompt || "",
              files: files || [],
              upload_images: images || [],
              host: location.hostname,
              url: location.href,
              is_blocked: _bmBlockedFlag(clientDecision),
              action: _bmLogAction(clientDecision),
              block_masked: !!(clientDecision && clientDecision.block_masked),
              rule: clientDecision.rule || ""
            };
          });
        } else {
          window.postMessage({
            source: "gateway-guard-page",
            nonce: guardNonce,
            id: "log_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
            // Prompt Logs always keep the original text; masking is for the site send only.
            prompt: prompt,
            original_prompt: prompt,
            redacted_prompt: clientDecision.redacted_prompt || "",
            files: files || [],
            upload_images: images || [],
            host: location.hostname,
            url: location.href,
            is_blocked: _bmBlockedFlag(clientDecision),
            action: _bmLogAction(clientDecision),
            block_masked: !!(clientDecision && clientDecision.block_masked),
            rule: clientDecision.rule || ""
          }, "*");
        }

        resolve(clientDecision);

        return;

      }
      } // end !isOllama

      // 2. Query Gateway Guard PAC and Cloud DLP / Layer 2 Ollama

      var id = Date.now().toString(36) + "_" + Math.random().toString(36).slice(2);

      var hasFiles = (files && files.length > 0) || (images && images.length > 0);
      var askTimeout = hasFiles
        ? (GW_FILE_CHECK_SAFETY_MS || _FILE_PREDICT_WAIT_MS)
        : (isOllama ? 35000 : _ASK_TEXT_TIMEOUT_MS);
      var askSettled = false;
      var askRetried = false;
      function _postAsk() {
        window.postMessage({
          source: "gateway-guard-page",
          nonce: guardNonce,
          id: id,
          prompt: prompt || "",
          files: _filesForPromptLog(files || []),
          upload_images: images || [],
          host: location.hostname,
          url: location.href,
          // Files: Guard extracts only (magic type + text). Extension runs rule checks.
          extract_only: !!hasFiles,
          rule: clientDecision ? clientDecision.rule : ""
        }, "*");
      }
      function _mergeExtractIntoFiles(dec) {
        var meta = (dec && dec.file_extract_meta && typeof dec.file_extract_meta === "object") ? dec.file_extract_meta : {};
        var retFiles = (dec && Array.isArray(dec.files)) ? dec.files : [];
        var list = files || [];
        for (var mi = 0; mi < list.length; mi++) {
          var mf = list[mi];
          if (!mf || !mf.name) continue;
          var mkey = _fileKey(mf.name);
          var fromRet = null;
          for (var ri = 0; ri < retFiles.length; ri++) {
            if (retFiles[ri] && _fileKey(retFiles[ri].name) === mkey) { fromRet = retFiles[ri]; break; }
          }
          var fm = meta[mf.name] || (fromRet ? {
            extract_ok: fromRet.extract_ok,
            extract_ms: fromRet.extract_ms,
            extract_pct: fromRet.extract_pct,
            detected_type: fromRet.detected_real_type || fromRet.sniffedType || "",
            mitm_verdict: fromRet.mitm_verdict || "",
            mitm_rule: fromRet.mitm_rule || ""
          } : null);
          if (fromRet) {
            if (fromRet.extracted_text) mf.text = fromRet.extracted_text;
            if (fromRet.extracted_text) mf.extracted_text = fromRet.extracted_text;
            if (fromRet.detected_real_type || fromRet.sniffedType) {
              mf.sniffedType = fromRet.detected_real_type || fromRet.sniffedType;
              mf.type = fromRet.detected_real_type || fromRet.type || mf.type;
            }
            if (fromRet.mitm_verdict) mf.mitm_verdict = fromRet.mitm_verdict;
            if (fromRet.mitm_rule) mf.mitm_rule = fromRet.mitm_rule;
            if (fromRet.extract_ok != null) mf.extract_ok = fromRet.extract_ok;
            if (fromRet.extract_ms != null) mf.extract_ms = fromRet.extract_ms;
            if (fromRet.extract_pct != null) mf.extract_pct = fromRet.extract_pct;
          } else if (fm) {
            if (fm.detected_type) { mf.sniffedType = fm.detected_type; mf.type = fm.detected_type; }
            if (fm.mitm_verdict) mf.mitm_verdict = fm.mitm_verdict;
            if (fm.mitm_rule) mf.mitm_rule = fm.mitm_rule;
            if (fm.extract_ok != null) mf.extract_ok = fm.extract_ok;
            if (fm.extract_ms != null) mf.extract_ms = fm.extract_ms;
          }
          try {
            var st = _stagedByName(mf.name, mf.size || 0);
            if (st) {
              if (mf.text) st.text = mf.text;
              if (mf.extracted_text) st.extracted_text = mf.extracted_text;
              if (mf.sniffedType) st.sniffedType = mf.sniffedType;
              if (mf.type) st.type = mf.type;
              if (mf.extract_ok != null) st.extract_ok = mf.extract_ok;
              if (mf.extract_ms != null) st.extract_ms = mf.extract_ms;
              if (mf.extract_pct != null) st.extract_pct = mf.extract_pct;
              if (mf.mitm_verdict) st.mitm_verdict = mf.mitm_verdict;
              if (mf.mitm_rule) st.mitm_rule = mf.mitm_rule;
            }
          } catch (_) {}
        }
      }
      function _rulesAfterExtract(dec) {
        _mergeExtractIntoFiles(dec);
        // Prefer magic/header type already merged onto files for evaluateClientRules.
        var localDec = evaluateClientRules(prompt, files || []);
        // If client has no extract text but MitM already judged the upload, honor that.
        if ((!localDec || !localDec.blocked) && files && files.length) {
          for (var vi = 0; vi < files.length; vi++) {
            var vf = files[vi];
            if (!vf) continue;
            var mv = String(vf.mitm_verdict || "").toLowerCase();
            var mr = String(vf.mitm_rule || "");
            if (mv.indexOf("block") === 0) {
              localDec = {
                blocked: true,
                action: "Blocked",
                rule: mr || "Security Policy",
                message: "File '" + (vf.name || "") + "' blocked by Guard Rule (" + (mr || "Security Policy") + ").",
                violating_files: [vf.name]
              };
              break;
            }
            if (mv.indexOf("warn") === 0 || mv === "alert") {
              localDec = {
                blocked: false,
                action: "Warned",
                rule: mr || "Security Warning",
                message: "Warning: file '" + (vf.name || "") + "' matched Guard Rule (" + (mr || "Security Warning") + ").",
                violating_files: [vf.name]
              };
            }
            if (mv.indexOf("redact") === 0) {
              localDec = {
                blocked: true,
                action: "Redacted",
                rule: mr || "Security Policy",
                message: "Remove restricted file(s): " + (vf.name || ""),
                violating_files: [vf.name]
              };
              break;
            }
          }
        }
        // Extract hard-fail with no MitM rescue → Verification Failed (fail-closed).
        if ((!localDec || String((localDec && localDec.action) || "").toLowerCase() === "allowed") && files && files.length) {
          var bad = [];
          for (var bi = 0; bi < files.length; bi++) {
            var bf = files[bi];
            if (!bf || !bf.name) continue;
            var hasText = !!(bf.text || bf.extracted_text);
            var ok = bf.extract_ok === true || hasText;
            var rescued = !!(bf.mitm_verdict);
            if (!ok && !rescued && !bf.base64) bad.push(bf.name);
          }
          if (bad.length) {
            localDec = {
              blocked: true,
              action: "Verification Failed",
              rule: "File Verification Failed",
              message: "Security checking failed for attached file(s). Not allowed.",
              violating_files: bad
            };
          }
        }
        return localDec || { blocked: false, action: "Allowed" };
      }
      function _failClosedAsk() {
        if (hasFiles) {
          return {
            blocked: true,
            action: "Verification Failed",
            message: "Security checking failed for attached file(s). Not allowed.",
            rule: "File Verification Failed",
            violating_files: (files || []).map(function (f) { return (f && f.name) || ""; }).filter(Boolean),
            passthrough: false
          };
        }
        return clientDecision || {
          blocked: true,
          action: "Verification Failed",
          message: "Security check timed out. Not allowed.",
          rule: "Verification Failed",
          passthrough: false
        };
      }
      var timer = setTimeout(function () {
        if (askSettled) return;
        var pStore = (typeof window !== "undefined" && window.pending) || (typeof pending !== "undefined" ? pending : {});
        // One retry for wake / SW cold before fail-closed (text). Files stay VF.
        if (!hasFiles && !askRetried) {
          askRetried = true;
          try { _postAsk(); } catch (_) {}
          timer = setTimeout(function () {
            if (askSettled) return;
            askSettled = true;
            try { if (pStore && pStore[id]) delete pStore[id]; } catch (_) {}
            resolve(_failClosedAsk());
          }, askTimeout);
          return;
        }
        askSettled = true;
        // Never fail-open Send when files are attached (EXE extract + Guard Rules required).
        if (hasFiles) {
          resolve(_failClosedAsk());
          setTimeout(function () { try { if (pStore && pStore[id]) delete pStore[id]; } catch (_) {} }, 15000);
          return;
        }
        try { if (pStore && pStore[id]) delete pStore[id]; } catch (_) {}
        resolve(_failClosedAsk());
      }, askTimeout);

      pending[id] = function (decision) {
        if (askSettled) return;
        askSettled = true;

        if (timer) clearTimeout(timer);

        var res = decision || clientDecision || { blocked: false };
        // Extension owns rules: Guard extract_only response → local evaluateClientRules.
        if (hasFiles && res && (res.extract_only || res.action === "Extracted" || res.file_extract_meta)) {
          try { res = _rulesAfterExtract(res); } catch (_re) { res = _failClosedAsk(); }
        }

        _lastAskSig = sig;

        _lastAskTime = Date.now();

        _lastAskDecision = res;

        _lastHandledPromptId = id;

        _lastHandledPromptTime = Date.now();

        if (res && (res.blocked || String(res.action || "").toLowerCase() === "blocked")) {

          _lastHandledPromptText = "";

          _lastBlockedPromptText = trimmed;

          _lastBlockedPromptTime = Date.now();

        } else {

          _lastHandledPromptText = trimmed;

        }

        if (trimmed && (!files || files.length === 0) && (!images || images.length === 0)) {

          lastDecisionCache = { text: trimmed, time: Date.now(), decision: res };

        }

        resolve(res);

      };

      _postAsk();

    });

  }



  // Deep helper: pierce shadow roots to find currently focused element

  function getDeepActiveElement(root) {

    try {

      var active = (root || document).activeElement;

      while (active && active.shadowRoot && active.shadowRoot.activeElement) {

        active = active.shadowRoot.activeElement;

      }

      return active;

    } catch (e) {

      return (root || document).activeElement;

    }

  }



  // Deep helper: search selectors across light DOM and all open shadow roots

  function querySelectorAllDeep(selector, root) {

    root = root || document;

    var results = [];

    try {

      var direct = root.querySelectorAll(selector);

      for (var i = 0; i < direct.length; i++) results.push(direct[i]);

    } catch (e) {}



    try {

      var walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT, null, false);

      while (walker.nextNode()) {

        var n = walker.currentNode;

        if (n && n.shadowRoot) {

          var sub = querySelectorAllDeep(selector, n.shadowRoot);

          for (var j = 0; j < sub.length; j++) results.push(sub[j]);

        }

      }

    } catch (e2) {}

    return results;

  }



  // Universal Composer Extraction across ChatGPT, Claude, Gemini, Copilot, DeepSeek, Mistral, Lovable

  // Claude/ChatGPT/Gemini message bubbles expose SR labels like
  // "Claude responded: … just now" — never treat those as the composer prompt.
  var _ASSISTANT_BUBBLE_RE = /^(Claude|ChatGPT|Gemini|Copilot|Perplexity|DeepSeek|Grok|Assistant)\s+(responded|said|replied)\s*:/i;
  var _USER_BUBBLE_RE = /^(You said|You wrote|Your message)\s*:/i;

  function isScreenReaderJunk(str) {
    if (!str || typeof str !== "string") return false;
    var s = str.trim();
    if (s.indexOf("Use the up and down arrow keys") >= 0) return true;
    if (s.indexOf("move between messages") >= 0) return true;
    if (s.indexOf("arrow keys to move") >= 0) return true;
    if (s.indexOf("Press Enter to edit") >= 0) return true;
    if (_USER_BUBBLE_RE.test(s)) return true;
    if (_ASSISTANT_BUBBLE_RE.test(s)) return true;
    // Message bubble + relative time ("just now" / "1 min ago") = chat history, not composer
    if (_ASSISTANT_BUBBLE_RE.test(s) || /\bjust now\b/i.test(s)) {
      if (_ASSISTANT_BUBBLE_RE.test(s) || (/responded\s*:/i.test(s) && /\b(just now|\d+\s*(min|minute|hour|sec|second)s?\s*ago)\b/i.test(s))) {
        return true;
      }
    }
    if (/responded\s*:/i.test(s) && /\bjust now\b/i.test(s)) return true;
    return false;
  }

  function cleanAccessibilityPrefix(text) {
    if (!text || typeof text !== "string") return text;
    var cleaned = text;
    if (cleaned.indexOf("Use the up and down arrow keys to move between messages.") >= 0) {
      cleaned = cleaned.replace(/Use the up and down arrow keys to move between messages\.\s*/gi, "");
    }
    // Whole bubble dump → empty (do not log assistant replies as prompts)
    if (_ASSISTANT_BUBBLE_RE.test(cleaned.trim()) || (/responded\s*:/i.test(cleaned) && /\bjust now\b/i.test(cleaned))) {
      return "";
    }
    if (_USER_BUBBLE_RE.test(cleaned.trim())) {
      cleaned = cleaned.replace(_USER_BUBBLE_RE, "");
    }
    // Strip Private Use Area icon-font glyphs Claude injects into SR text
    cleaned = cleaned.replace(/[\uE000-\uF8FF]/g, " ");
    cleaned = cleaned.replace(/\s+/g, " ").trim();
    return cleaned;
  }

  function composerFrom(el) {

    if (!el) return "";

    var node = el;



    // Check if element itself has value property (web component, textarea, input)

    if (typeof node.value === "string" && node.value) return node.value;



    // Check inside element's shadowRoot if present

    if (node.shadowRoot) {

      try {

        var shadowInput = node.shadowRoot.querySelector("textarea, [contenteditable='true'], input[type='text'], [role='textbox']");

        if (shadowInput) {

          var sVal = (shadowInput.tagName === "TEXTAREA" || shadowInput.tagName === "INPUT") ? (shadowInput.value || "") : (shadowInput.innerText || shadowInput.textContent || "");

          if (sVal && sVal.trim()) return sVal.trim();

        }

      } catch (se) {}

    }



    for (var i = 0; node && i < 6; i++, node = (node.parentElement || (node.getRootNode && node.getRootNode().host))) {

      if (node.tagName === "TEXTAREA" || node.tagName === "INPUT") return node.value || "";

      if (node.isContentEditable) {

        var root = (node.closest && node.closest("[contenteditable='true'], [role='textbox']")) || node;

        return root.innerText || root.textContent || "";

      }

      if (typeof node.value === "string" && node.value) return node.value;

    }



    // Check surrounding form / fieldset / composer container of the clicked button

    var container = (el && el.closest && el.closest("fieldset, form, [class*='composer' i], [class*='input' i], div[data-testid*='composer' i], div.relative")) || null;

    if (container) {

      var innerEd = container.querySelector("div.ProseMirror, [contenteditable='true'], textarea, input[type='text'], [role='textbox']");

      if (innerEd) {

        if (innerEd.tagName === "TEXTAREA" || innerEd.tagName === "INPUT") return innerEd.value || "";

        var ct = (innerEd.innerText || innerEd.textContent || "").trim();

        if (ct) return ct;

      }

    }



    var deepActive = getDeepActiveElement();

    if (deepActive && deepActive !== el) {

      if (deepActive.tagName === "TEXTAREA" || deepActive.tagName === "INPUT") return deepActive.value || "";

      if (deepActive.isContentEditable) {

        var aroot = (deepActive.closest && deepActive.closest("[contenteditable='true'], [role='textbox']")) || deepActive;

        return aroot.innerText || aroot.textContent || "";

      }

      if (typeof deepActive.value === "string" && deepActive.value) return deepActive.value;

    }



    // Specific platform selectors across document and deep shadow roots

    var candidates = querySelectorAllDeep(

      "textarea[placeholder*='Message' i], " +

      "textarea[placeholder*='Copilot' i], " +

      "[placeholder*='Message Copilot' i], " +

      "[aria-label*='Message Copilot' i], " +

      "[placeholder*='Ask Copilot' i], " +

      "[aria-label*='Ask Copilot' i], " +

      "[placeholder*='Ask me anything' i], " +

      "[aria-label*='Ask me anything' i], " +

      "[placeholder*='Message' i], " +

      "[aria-label*='Message' i], " +

      "textarea#userInput, " +

      "textarea[id*='userInput' i], " +

      "textarea#searchbox, " +

      "textarea[id*='chat' i], " +

      "copilot-chat-container textarea, " +

      "copilot-text-input textarea, " +

      "copilot-composer textarea, " +

      "[data-testid*='copilot' i], " +

      "[aria-label*='copilot' i] textarea, " +

      "[aria-label*='copilot' i] [contenteditable='true'], " +

      "cib-text-input textarea, " +

      "cib-serp textarea, " +

      "fieldset div.ProseMirror, " +

      "fieldset [contenteditable='true'], " +

      "form div.ProseMirror, " +

      "div#prompt-textarea, " +

      "div.ProseMirror, " +

      "rich-textarea div[contenteditable], " +

      "textarea[placeholder*='Ask' i], " +

      "textarea[placeholder*='prompt' i], " +

      "textarea[placeholder*='describe' i], " +

      "textarea[placeholder*='generate' i], " +

      "textarea[placeholder*='image' i], " +

      "textarea[placeholder*='video' i], " +

      "textarea[placeholder*='music' i], " +

      "textarea[placeholder*='DeepSeek'], " +

      "[data-testid*='chat-input' i], " +

      "[data-testid*='composer' i], " +

      "[data-testid*='prompt' i], " +

      "[contenteditable='true'][role='textbox']"

    );

    for (var j = 0; j < candidates.length; j++) {

      var c = candidates[j];

      if (!c) continue;

      if (c.getAttribute && (c.getAttribute("role") === "region" || c.getAttribute("role") === "status" || c.hasAttribute("aria-live"))) continue;
      var ariaLbl = (c.getAttribute && (c.getAttribute("aria-label") || "")) || "";
      if (ariaLbl.indexOf("arrow keys") >= 0 || ariaLbl.indexOf("move between messages") >= 0) continue;

      // Skip editors in chat history
      if (c.closest && c.closest("[data-testid*='conversation-turn'], [data-testid*='user-message'], [class*='font-claude-message'], [class*='ChatMessage'], [class*='message-content'], [role='region'], [role='status'], [aria-live], div[aria-roledescription='message'], div.group")) {
        continue;
      }

      var t = (c.tagName === "TEXTAREA" || c.tagName === "INPUT") ? (c.value || "") : (c.innerText || c.textContent || "");
      if (isScreenReaderJunk(t)) continue;
      if (t && t.trim()) return cleanAccessibilityPrefix(t.trim());

    }

    if (candidates.length) {

      var last = candidates[candidates.length - 1];

      var lastVal = (last.tagName === "TEXTAREA" || last.tagName === "INPUT") ? (last.value || "") : (last.innerText || last.textContent || "");

      if (lastVal && lastVal.trim() && !isScreenReaderJunk(lastVal)) {
        return cleanAccessibilityPrefix(lastVal.trim());
      }

    }



    // Universal Target Domain fallback: search all visible textareas & contenteditables with text

    try {

      var allEditors = querySelectorAllDeep("textarea, [contenteditable='true'], [role='textbox']");

      for (var k = allEditors.length - 1; k >= 0; k--) {

        var ed = allEditors[k];

        if (!ed) continue;

        if (ed.getAttribute && (ed.getAttribute("role") === "region" || ed.getAttribute("role") === "status" || ed.hasAttribute("aria-live"))) continue;
        var edAria = (ed.getAttribute && (ed.getAttribute("aria-label") || "")) || "";
        if (edAria.indexOf("arrow keys") >= 0 || edAria.indexOf("move between messages") >= 0) continue;
        if (ed.closest && ed.closest("[data-testid*='conversation-turn'], [data-testid*='user-message'], [class*='font-claude-message'], [class*='ChatMessage'], [class*='message-content'], [role='region'], [role='status'], [aria-live], div[aria-roledescription='message'], div.group")) {
          continue;
        }

        var ev = (ed.tagName === "TEXTAREA" || ed.tagName === "INPUT") ? (ed.value || "") : (ed.innerText || ed.textContent || "");
        if (isScreenReaderJunk(ev)) continue;
        if (ev && ev.trim()) return cleanAccessibilityPrefix(ev.trim());

      }

    } catch (e) {}



    return "";

  }



  // Extract file attachments currently displayed in the chat composer UI

  function extractDOMAttachedFiles() {

    var detected = [];

    try {

      var active = getDeepActiveElement() || document.activeElement;

      var activeContainer = null;

      var composerSelectors = [
        "input-area",
        "input-area-v2",
        "div[class*='input-area' i]",
        "rich-textarea",
        "form[class*='composer' i]",
        "div[data-testid*='composer' i]",
        "div[class*='chat-input' i]",
        "div[class*='input-container' i]",
        "copilot-composer",
        "cib-action-bar",
        "fieldset",
        "form"
      ];
      if (active && active.closest) {
        for (var cs = 0; cs < composerSelectors.length; cs++) {
          var found = active.closest(composerSelectors[cs]);
          if (found) { activeContainer = found; break; }
        }
      }
      if (!activeContainer) {
        for (var cs = 0; cs < composerSelectors.length; cs++) {
          var found = document.querySelector(composerSelectors[cs]);
          if (found) { activeContainer = found; break; }
        }
      }
      if (!activeContainer) {
        return []; // NEVER scan document.body for attachments! Prevents scraping past chat turns.
      }



      var selectors = [
        "uploader-file-card",
        "file-chip",
        "mat-chip",
        "div[class*='file-card' i]",
        "div[class*='file-pill' i]",
        "div.file-item",
        "div[data-testid='file-preview']",
        "[data-testid*='attachment']",
        "[data-testid*='file']",
        "[aria-label*='attachment' i]",
        "[aria-label*='file' i]",
        "div[class*='attachment' i]",
        "div[class*='file-tile' i]",
        "div[class*='file-preview' i]",
        "span[class*='file-name' i]",
        "[class*='upload-preview' i]",
        "[class*='uploaded-file' i]",
        "[class*='attachment-bubble' i]"
      ];

      var nodes = activeContainer.querySelectorAll(selectors.join(", "));

      for (var i = 0; i < nodes.length; i++) {

        var n = nodes[i];

        if (!n) continue;

        if (n.closest && n.closest("user-query, model-response, [class*='conversation' i], [class*='history' i], [class*='chat-history' i], [class*='message' i], [class*='turn' i], [data-testid*='turn'], [data-testid*='user-message'], [data-testid*='conversation-turn'], [class*='font-claude-message'], [class*='ChatMessage'], [class*='message-content'], div.group, nav, aside, [class*='sidebar' i]")) {

          continue;

        }

        var rawTxt = (n.getAttribute("title") || n.getAttribute("aria-label") || n.innerText || n.textContent || "").trim();

        if (!rawTxt) continue;



        var lines = rawTxt.split(/[\r\n]+/);

        var candStr = lines[0].trim();



        // 1. Try to reconcile against stagedFilesCache if truncated with ...

        var matchedFromCache = null;

        var candLower = candStr.toLowerCase().replace(/[\u2026\.]/g, "").trim();

        var cacheKeys = Object.keys(stagedFilesCache);

        for (var ck = 0; ck < cacheKeys.length; ck++) {

          var realEntry = stagedFilesCache[cacheKeys[ck]];

          if (realEntry && realEntry.name) {

            var realLow = realEntry.name.toLowerCase();

            if (candLower.length >= 4 && (realLow.indexOf(candLower) >= 0 || candLower.indexOf(realLow.slice(0, 10)) >= 0)) {

              matchedFromCache = realEntry;

              break;

            }

          }

        }



        if (matchedFromCache) {

          if (!detected.some(function (x) { return x.name === matchedFromCache.name; })) {

            detected.push(matchedFromCache);

          }

          continue;

        }



        // 2. Extract filename supporting parentheses, brackets, spaces

        var m = candStr.match(/([a-zA-Z0-9_\-.\s()[\]@#&+]+\.[a-zA-Z0-9]{1,8})/);

        if (m && m[1]) {

          var fn = m[1].trim();

          if (fn && !detected.some(function (x) { return x.name === fn; })) {

            detected.push({ name: fn, size: 0, type: "application/octet-stream" });

          }

        }

      }

    } catch (e) { }

    return detected;

  }



  // Set Composer text (for auto-redaction) across ChatGPT, Claude, Gemini, Copilot, Perplexity, etc.

  
  // ── Redaction must be visible in the chat too ────────────────────────────────
  // When the send is caught at the network layer, the site has already drawn the
  // user's bubble with the ORIGINAL text (the server only gets the masked text).
  // Replace each sensitive piece with its mask in the rendered page (not in
  // editable boxes), and keep doing it for a while because React re-renders.

  function redactionPairs(original, redacted) {
    var a = String(original || "").split(/(\s+)/);
    var b = String(redacted || "").split(/(\s+)/);
    var n = a.length, m = b.length;
    if (!n || !m || n * m > 250000) return [];
    var dp = [];
    for (var i = 0; i <= n; i++) { dp.push(new Array(m + 1).fill(0)); }
    for (var x = n - 1; x >= 0; x--) {
      for (var y = m - 1; y >= 0; y--) {
        dp[x][y] = a[x] === b[y] ? dp[x + 1][y + 1] + 1 : Math.max(dp[x + 1][y], dp[x][y + 1]);
      }
    }
    var pairs = [], ia = 0, ib = 0, curA = [], curB = [];
    function flush() {
      var from = curA.join("").trim(), to = curB.join("").trim();
      if (from && from !== to && from.length >= 2) pairs.push([from, to || "[REDACTED]"]);
      curA = []; curB = [];
    }
    while (ia < n || ib < m) {
      if (ia < n && ib < m && a[ia] === b[ib]) { flush(); ia++; ib++; }
      else if (ib < m && (ia >= n || dp[ia][ib + 1] >= dp[ia + 1][ib])) { curB.push(b[ib]); ib++; }
      else { curA.push(a[ia]); ia++; }
    }
    flush();
    // Longest first so "9080578363" is replaced before any shorter overlap.
    return pairs.sort(function (p, q) { return q[0].length - p[0].length; });
  }

  function scrubTextNodes(root, pairs) {
    if (!root || !pairs.length) return 0;
    var changed = 0;
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: function (node) {
        var el = node.parentElement;
        if (!el) return NodeFilter.FILTER_REJECT;
        if (el.closest("textarea, input, [contenteditable='true'], [contenteditable=''], script, style, #gateway-guard-bubble")) {
          return NodeFilter.FILTER_REJECT;
        }
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    var node;
    while ((node = walker.nextNode())) {
      var t = node.nodeValue;
      if (!t) continue;
      var out = t;
      for (var i = 0; i < pairs.length; i++) {
        if (out.indexOf(pairs[i][0]) >= 0) out = out.split(pairs[i][0]).join(pairs[i][1]);
      }
      if (out !== t) { node.nodeValue = out; changed++; }
    }
    return changed;
  }

  function scrubRenderedPrompt(original, redacted) {
    try {
      var pairs = redactionPairs(original, redacted);
      if (!pairs.length) return;
      var root = document.querySelector("main") || document.body;
      scrubTextNodes(root, pairs);
      var until = Date.now() + 20000;
      var obs = new MutationObserver(function () {
        if (Date.now() > until) { obs.disconnect(); return; }
        scrubTextNodes(root, pairs);
      });
      obs.observe(root, { childList: true, subtree: true, characterData: true });
      setTimeout(function () { try { obs.disconnect(); } catch (e) { } }, 20500);
    } catch (e) { }
  }

  function _composerClearTargets() {
    var targets = querySelectorAllDeep(
      "div#prompt-textarea, " +
      "div.ProseMirror, " +
      "rich-textarea div[contenteditable], " +
      "[contenteditable='true'][role='textbox'], " +
      "div[contenteditable='true'], " +
      "cib-text-input textarea, " +
      "copilot-text-input textarea, " +
      "copilot-composer textarea, " +
      "textarea#prompt-textarea, " +
      "textarea#searchbox, " +
      "textarea#userInput, " +
      "textarea"
    );
    var activeEl = getDeepActiveElement() || document.activeElement;
    if (activeEl && targets.indexOf(activeEl) === -1) {
      targets.unshift(activeEl);
    }
    return targets;
  }

  function _wipeOneComposer(target) {
    if (!target) return;
    if (target.tagName === "TEXTAREA" || target.tagName === "INPUT") {
      try {
        var proto = target.tagName === "TEXTAREA" ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
        var nativeSetter = Object.getOwnPropertyDescriptor(proto, "value");
        if (nativeSetter && nativeSetter.set) nativeSetter.set.call(target, "");
        else target.value = "";
      } catch (_) { try { target.value = ""; } catch (__) {} }
      try { if (target._valueTracker) target._valueTracker.setValue("x"); } catch (_) {}
      try { target.dispatchEvent(new Event("input", { bubbles: true, composed: true })); } catch (_) {}
      try { target.dispatchEvent(new Event("change", { bubbles: true, composed: true })); } catch (_) {}
      try {
        var nodeHost = target.getRootNode && target.getRootNode().host;
        for (var hCount = 0; nodeHost && hCount < 6; hCount++) {
          if ("text" in nodeHost) try { nodeHost.text = ""; } catch (_) {}
          if ("value" in nodeHost) try { nodeHost.value = ""; } catch (_) {}
          if ("_text" in nodeHost) try { nodeHost._text = ""; } catch (_) {}
          if ("_value" in nodeHost) try { nodeHost._value = ""; } catch (_) {}
          if ("inputText" in nodeHost) try { nodeHost.inputText = ""; } catch (_) {}
          try { nodeHost.dispatchEvent(new Event("input", { bubbles: true, composed: true })); } catch (_) {}
          try { nodeHost.dispatchEvent(new Event("change", { bubbles: true, composed: true })); } catch (_) {}
          nodeHost = nodeHost.getRootNode && nodeHost.getRootNode().host;
        }
      } catch (_) {}
    } else if (target.isContentEditable || target.getAttribute("contenteditable") === "true") {
      try {
        target.focus();
        var sel = window.getSelection();
        if (sel) {
          var range = document.createRange();
          range.selectNodeContents(target);
          sel.removeAllRanges();
          sel.addRange(range);
        }
        document.execCommand("selectAll", false, null);
        document.execCommand("delete", false, null);
      } catch (_) {}
      try {
        _resetEditableToEmpty(target);
      } catch (_) {
        try { target.textContent = ""; } catch (__) {}
      }
      try {
        target.dispatchEvent(new InputEvent("input", { bubbles: true, composed: true, cancelable: true, inputType: "deleteContentBackward" }));
      } catch (_) {
        try { target.dispatchEvent(new Event("input", { bubbles: true, composed: true })); } catch (__) {}
      }
      try { target.dispatchEvent(new Event("change", { bubbles: true, composed: true })); } catch (_) {}
    }
  }

  // Trusted Types (Gemini / Google pages enforce require-trusted-types-for 'script'):
  // a plain-string innerHTML write is blocked AND reported as an extension error.
  // Composer resets use DOM nodes; our static overlay markup goes through a policy.
  function _emptyParagraph() {
    var p = document.createElement("p");
    p.appendChild(document.createElement("br"));
    return p;
  }
  function _resetEditableToEmpty(el) {
    if (typeof el.replaceChildren === "function") el.replaceChildren(_emptyParagraph());
    else { while (el.firstChild) el.removeChild(el.firstChild); el.appendChild(_emptyParagraph()); }
  }
  // Our own overlay markup is turned into DOM nodes directly. Every HTML-string sink
  // (innerHTML, DOMParser, <template>, createContextualFragment) is a Trusted Types violation on
  // Gemini / Google pages, and registering our own Trusted Types policy is rejected there too
  // ("Creating a TrustedTypePolicy named ... violates the following Content Security policy
  // directive") — both print console errors on the website. Building elements never does.
  // Only a small allow-list of tags/attributes is honoured, so page-controlled text embedded in
  // the markup (an account e-mail, an admin message) can never create script, links or handlers.
  var _YP_OWN_TAGS = { div: 1, span: 1, strong: 1, b: 1, em: 1, p: 1, h1: 1, h2: 1, h3: 1, small: 1, button: 1, br: 1 };
  var _YP_VOID_TAGS = { br: 1 };
  var _YP_OWN_ATTRS = { id: 1, class: 1, style: 1, title: 1, role: 1, type: 1 };
  function _ypDecodeEntities(s) {
    return String(s).replace(/&(#x[0-9a-fA-F]+|#\d+|amp|lt|gt|quot|apos|nbsp);/g, function (m, e) {
      if (e === "amp") return "&";
      if (e === "lt") return "<";
      if (e === "gt") return ">";
      if (e === "quot") return '"';
      if (e === "apos") return "'";
      if (e === "nbsp") return "\u00a0";
      var cp = e.charAt(1) === "x" || e.charAt(1) === "X" ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
      try { return isFinite(cp) && cp > 0 ? String.fromCodePoint(cp) : m; } catch (_) { return m; }
    });
  }
  function _ypBuildOwnMarkup(html) {
    var frag = document.createDocumentFragment();
    var stack = [];
    var tokenRe = /<(\/?)([a-zA-Z][a-zA-Z0-9]*)((?:\s+[a-zA-Z_:][-a-zA-Z0-9_:.]*(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'>]+))?)*)\s*(\/?)>|<!--[\s\S]*?-->|([^<]+)|</g;
    var attrRe = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
    function parent() { return stack.length ? stack[stack.length - 1].el : frag; }
    var m;
    while ((m = tokenRe.exec(html)) !== null) {
      if (m[5] !== undefined) {
        parent().appendChild(document.createTextNode(_ypDecodeEntities(m[5])));
      } else if (m[2] !== undefined) {
        var tag = m[2].toLowerCase();
        if (m[1]) {
          for (var si = stack.length - 1; si >= 0; si--) {
            if (stack[si].tag === tag) { stack.length = si; break; }
          }
        } else if (_YP_OWN_TAGS[tag] === 1) {
          var node = document.createElement(tag);
          var am;
          attrRe.lastIndex = 0;
          while ((am = attrRe.exec(m[3] || "")) !== null) {
            var an = am[1].toLowerCase();
            if (_YP_OWN_ATTRS[an] !== 1) continue;
            var av = _ypDecodeEntities(am[2] !== undefined ? am[2] : (am[3] !== undefined ? am[3] : (am[4] !== undefined ? am[4] : "")));
            // CSSOM write: not blocked by a page's style-src the way a style="" attribute string can be.
            if (an === "style") node.style.cssText = av;
            else node.setAttribute(an, av);
          }
          parent().appendChild(node);
          if (_YP_VOID_TAGS[tag] !== 1 && !m[4]) stack.push({ tag: tag, el: node });
        }
      } else if (m[0] === "<") {
        parent().appendChild(document.createTextNode("<"));
      }
    }
    return frag;
  }
  /** Our own static markup only (never page/user HTML). Falls back to plain text. */
  function _setOwnHtml(el, html) {
    try {
      var frag = _ypBuildOwnMarkup(String(html));
      while (el.firstChild) el.removeChild(el.firstChild);
      el.appendChild(frag);
      return;
    } catch (_) {}
    try {
      el.textContent = String(html).replace(/<[^>]*>/g, " ").replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();
    } catch (__) {}
  }

  function clearComposerEmpty() {
    try {
      var targets = _composerClearTargets();
      for (var ti = 0; ti < targets.length; ti++) {
        var target = targets[ti];
        if (!target) continue;
        var curVal = (target.value || target.innerText || target.textContent || "").trim();
        if (!curVal) continue;
        _wipeOneComposer(target);
      }
    } catch (_) {}
  }

  function purgeAiComposerDraftStorage() {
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
          if (!k || !DRAFT.test(k)) continue;
          if (KEEP.test(k) && !/composerDraft|unsent|draft/i.test(k)) continue;
          try { store.removeItem(k); } catch (_) {}
        }
      }
      scrub(window.localStorage);
      scrub(window.sessionStorage);
    } catch (_) {}
  }

  // Every armed Target Domain page open: old typed text must never come back.
  var _aiUserTypedThisPage = false;
  var _aiPageOpenPurgeInstalled = false;
  function isAiChatPageForPurge() {
    return !!armed;
  }
  function purgeOnAiPageOpen() {
    if (!isAiChatPageForPurge()) return;
    if (!_aiPageOpenPurgeInstalled) {
      _aiPageOpenPurgeInstalled = true;
      // Only REAL user actions count. Guard's own wipe dispatches a synthetic "input"
      // (isTrusted=false) — it used to mark the page as "typed", so the later passes stopped
      // and a draft the site restored a second later stayed in the composer.
      var markTyped = function (e) {
        if (!e || e.isTrusted !== true) return;
        if (e.type === "keydown") {
          var k = String(e.key || "");
          if (e.metaKey || e.ctrlKey || e.altKey) {
            if (!/^[vVxX]$/.test(k)) return; // shortcuts (Cmd+L/T/R…) are not typing; paste/cut is
          } else if (k.length !== 1 && k !== "Backspace" && k !== "Delete" && k !== "Enter") {
            return; // Tab / arrows / Escape / F-keys
          }
        }
        _aiUserTypedThisPage = true;
      };
      try {
        document.addEventListener("keydown", markTyped, true);
        document.addEventListener("paste", markTyped, true);
        document.addEventListener("drop", markTyped, true);
        document.addEventListener("compositionend", markTyped, true);
      } catch (_) {}
      // SPA chat switch (new chat / other conversation): site restores that chat's draft.
      try {
        var _purgeUrl = String(location.href || "");
        var onRoute = function () {
          var u = String(location.href || "");
          if (u === _purgeUrl) return;
          _purgeUrl = u;
          _aiUserTypedThisPage = false;
          schedulePurgePasses();
        };
        ["pushState", "replaceState"].forEach(function (fn) {
          var orig = history[fn];
          if (typeof orig !== "function") return;
          history[fn] = function () {
            var r = orig.apply(this, arguments);
            try { setTimeout(onRoute, 0); } catch (_) {}
            return r;
          };
        });
        window.addEventListener("popstate", function () { setTimeout(onRoute, 0); });
      } catch (_) {}
      // Leaving the page / closing the tab: wipe drafts + staged files + decision
      // caches so the next open never inherits previous prompts/files.
      try {
        window.addEventListener("pagehide", function () {
          try { purgeAiComposerDraftStorage(); } catch (_) {}
          try { clearAllStagedFiles(); } catch (_) {}
          try { clearDecisionCaches(); } catch (_) {}
          try {
            _lastHandledPromptText = "";
            _lastBlockedPromptText = "";
            _aiUserTypedThisPage = false;
          } catch (_) {}
        });
      } catch (_) {}
      // Back/forward cache (and "reopen closed tab") restores the old page WITHOUT a reload, so the
      // arm message never re-runs: the previous typed text and Guard's cached decision came back.
      // Treat a restored page like a fresh open: forget cached text and wipe restored drafts.
      // Attached files are NOT touched here (their chips are still on the page).
      try {
        window.addEventListener("pageshow", function (ev) {
          if (!ev || !ev.persisted || !armed) return;
          _aiUserTypedThisPage = false;
          lastDecisionCache = { text: "", time: 0, decision: null };
          _lastHandledPromptText = "";
          _lastBlockedPromptText = "";
          _lastAskSig = "";
          schedulePurgePasses();
        });
      } catch (_) {}
    }
    schedulePurgePasses();
  }

  // Sites hydrate late (slow network / heavy SPA) — keep wiping restored drafts for ~10 s,
  // stopping the moment the user really types.
  function schedulePurgePasses() {
    purgeAiComposerDraftStorage();
    var openDelays = [0, 400, 1200, 2500, 4000, 6500, 10000];
    for (var oi = 0; oi < openDelays.length; oi++) {
      setTimeout(function () {
        try {
          if (_aiUserTypedThisPage) return;
          purgeAiComposerDraftStorage();
          clearComposerEmpty();
        } catch (_) {}
      }, openDelays[oi]);
    }
  }

  // After site unblock reload: drop restored unsent drafts so Guard does not re-catch old typed text.
  function maybePurgeRestoredComposer() {
    var flag = false;
    try { flag = sessionStorage.getItem("gateway_guard_purge_composer") === "1"; } catch (_) {}
    if (!flag) return;
    try {
      purgeAiComposerDraftStorage();
      clearComposerEmpty();
      lastDecisionCache = { text: "", time: 0, decision: null };
      _lastHandledPromptText = "";
      _lastBlockedPromptText = "";
    } catch (_) {}
    var delays = [250, 700, 1400, 2800];
    for (var di = 0; di < delays.length; di++) {
      (function (ms, isLast) {
        setTimeout(function () {
          try {
            purgeAiComposerDraftStorage();
            clearComposerEmpty();
          } catch (_) {}
          if (isLast) {
            try { sessionStorage.removeItem("gateway_guard_purge_composer"); } catch (_) {}
          }
        }, ms);
      })(delays[di], di === delays.length - 1);
    }
  }

  function isChatGenerating() {
    try {
      var stops = querySelectorAllDeep(
        "button[aria-label*='Stop' i], button[aria-label*='stop generating' i], button[aria-label*='Stop responding' i], button[data-testid*='stop' i]"
      );
      for (var i = 0; i < stops.length; i++) {
        var s = stops[i];
        if (!s) continue;
        if (s.disabled || s.getAttribute("aria-disabled") === "true") continue;
        var r = s.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) return true;
      }
    } catch (_) {}
    return false;
  }

  function clearComposerIfRedacted(redactedText) {
    try {
      // Copilot aborts the in-flight reply if composer is wiped while "Stop generating" is up.
      if (isCopilotChatHost() && isChatGenerating()) return;
      var rTrim = (redactedText || "[REDACTED]").trim().toLowerCase();
      var targets = _composerClearTargets();

      for (var ti = 0; ti < targets.length; ti++) {
        var target = targets[ti];
        if (!target) continue;

        var curVal = (target.value || target.innerText || target.textContent || "").trim().toLowerCase();
        var match = false;
        if (rTrim && curVal.indexOf(rTrim) >= 0) match = true;
        if (curVal.indexOf("[redacted]") >= 0 || curVal === "[redacted]") match = true;

        if (!match) continue;
        _wipeOneComposer(target);
      }
    } catch (_) {}
  }

  function setComposerText(text) {

    if (typeof text !== "string") return false;

    var composer = getDeepActiveElement() || document.activeElement;

    var candidates = [];

    if (composer && (composer.tagName === "TEXTAREA" || composer.tagName === "INPUT" || composer.isContentEditable || composer.getAttribute("contenteditable") === "true")) {

      candidates.push(composer);

    }

    // Deep search across light DOM and ALL open shadow roots (Microsoft Copilot cib-serp/cib-text-input, ChatGPT, Claude, Gemini)

    var deepElements = querySelectorAllDeep(

      "textarea#searchbox, " +

      "textarea#userInput, " +

      "cib-text-input textarea, " +

      "copilot-text-input textarea, " +

      "copilot-composer textarea, " +

      "cib-serp textarea, " +

      "textarea[data-testid*='composer' i], " +

      "textarea[data-testid*='chat-input' i], " +

      "textarea[data-testid*='userInput' i], " +

      "textarea[placeholder*='Copilot' i], " +

      "textarea[placeholder*='Ask me anything' i], " +

      "textarea[placeholder*='Message' i], " +

      "textarea[aria-label*='Copilot' i], " +

      "textarea[aria-label*='Message' i], " +

      "div#prompt-textarea, " +

      "div.ProseMirror, " +

      "rich-textarea div[contenteditable], " +

      "[contenteditable='true'][role='textbox'], " +

      "div[contenteditable='true'], " +

      "textarea#prompt-textarea, " +

      "textarea[data-id], " +

      "textarea"

    );

    for (var d = 0; d < deepElements.length; d++) {

      candidates.push(deepElements[d]);

    }



    var target = null;

    for (var i = 0; i < candidates.length; i++) {

      var c = candidates[i];

      if (c && (c.tagName === "TEXTAREA" || c.tagName === "INPUT" || c.isContentEditable || c.getAttribute("contenteditable") === "true")) {

        target = c;

        break;

      }

    }

    if (!target) return false;



    try { target.focus(); } catch (e) {}



    // 1. Textarea and Input elements (support React synthetic event system & LitElement web components)

    if (target.tagName === "TEXTAREA" || target.tagName === "INPUT") {

      try {

        var proto = target.tagName === "TEXTAREA" ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;

        var nativeSetter = Object.getOwnPropertyDescriptor(proto, "value");

        if (nativeSetter && nativeSetter.set) {

          nativeSetter.set.call(target, text);

        } else {

          target.value = text;

        }

      } catch (ex) {

        target.value = text;

      }

      try {
        if (target._valueTracker) {
          target._valueTracker.setValue("");
        }
      } catch (_) {}
      try {
        target.setSelectionRange(text.length, text.length);
      } catch (_) {}

      // CRITICAL FOR SHADOW DOM: Must set composed: true so events cross shadow boundaries!

      try {

        target.dispatchEvent(new InputEvent("input", { bubbles: true, composed: true, inputType: "insertText", data: text }));

      } catch (eInp) {

        target.dispatchEvent(new Event("input", { bubbles: true, composed: true }));

      }

      target.dispatchEvent(new Event("input", { bubbles: true, composed: true }));

      target.dispatchEvent(new Event("change", { bubbles: true, composed: true }));



      try {

        target.dispatchEvent(new InputEvent("beforeinput", { bubbles: true, composed: true, inputType: "insertText", data: text }));

      } catch (_) {}

      // Also directly update Web Component host properties if inside Copilot custom elements (cib-text-input, copilot-text-input, copilot-composer)

      try {

        var nodeHost = target.getRootNode && target.getRootNode().host;

        for (var hCount = 0; nodeHost && hCount < 6; hCount++) {

          if ("text" in nodeHost) try { nodeHost.text = text; } catch (_) {}

          if ("value" in nodeHost) try { nodeHost.value = text; } catch (_) {}

          if ("_text" in nodeHost) try { nodeHost._text = text; } catch (_) {}

          if ("_value" in nodeHost) try { nodeHost._value = text; } catch (_) {}

          if ("inputText" in nodeHost) try { nodeHost.inputText = text; } catch (_) {}

          if ("query" in nodeHost) try { nodeHost.query = text; } catch (_) {}

          try { nodeHost.dispatchEvent(new Event("input", { bubbles: true, composed: true })); } catch (_) {}

          try { nodeHost.dispatchEvent(new Event("change", { bubbles: true, composed: true })); } catch (_) {}

          nodeHost = nodeHost.getRootNode && nodeHost.getRootNode().host;

        }

      } catch (_) {}

      return true;

    }



    // 2. Rich contenteditable editors (ProseMirror, Lexical, DraftJS, Gemini rich-textarea)

    if (target.isContentEditable || target.getAttribute("contenteditable") === "true") {

      var want = String(text || "");
      var wantTrim = want.trim();
      var curEditable = "";
      try {
        curEditable = String(target.innerText || target.textContent || "").replace(/\u00a0/g, " ");
      } catch (_) {}
      var curTrim = curEditable.trim();
      // Already set correctly — do not insert again (Lexical treats a second insertText as append).
      if (wantTrim && curTrim === wantTrim) return true;
      // Already doubled by a prior insertText+InputEvent race — collapse to one copy.
      if (wantTrim && curTrim === (wantTrim + wantTrim)) {
        // fall through and replace with a single copy
      }

      try { target.focus(); } catch (_) {}

      // Always wipe first so insertText cannot append beside leftover text (Perplexity Lexical).
      try {
        var sel = window.getSelection();
        if (sel) {
          var range = document.createRange();
          range.selectNodeContents(target);
          sel.removeAllRanges();
          sel.addRange(range);
        }
        document.execCommand("selectAll", false, null);
        document.execCommand("delete", false, null);
      } catch (eSel) {}
      try {
        if ((target.innerText || target.textContent || "").trim()) {
          _resetEditableToEmpty(target);
        }
      } catch (_) {
        try { target.textContent = ""; } catch (__) {}
      }

      var inserted = false;

      try {

        inserted = document.execCommand("insertText", false, want);

      } catch (eCmd) {

        inserted = false;

      }



      if (!inserted) {

        try {

          target.innerText = want;

        } catch (eTxt) {

          target.textContent = want;

        }

      }



      // CRITICAL: do NOT fire InputEvent(inputType:"insertText", data:text).
      // Lexical / Perplexity treat that as a SECOND insert → "redacted"+"redacted" in the composer.
      try {
        target.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
      } catch (eInp) {
        try { target.dispatchEvent(new Event("input", { bubbles: true })); } catch (_) {}
      }

      try { target.dispatchEvent(new Event("change", { bubbles: true, composed: true })); } catch (_) {}

      return true;

    }



    return false;

  }



  function cleanAlertMessage(msg, fallback) {

    var s = (msg || "").trim();

    if (!s) return fallback || "Action restricted by corporate security policy.";

    // Strip leading "Custom ", "custom:", "[custom]"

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



  function resolveAlertTitle(ruleName, text, isWarn, isRedact) {

    var r = (ruleName || "").trim().replace(/^\[?custom\]?\s*[:\-–—]?\s*/i, "");

    if (r && !/^yp-raksha\s*blocked$/i.test(r)) {

      if (r.indexOf(":") !== -1) {

        var clean = r.split(":")[0].trim();

        if (clean) return clean;

      }

      return r;

    }

    var lower = (text || "").toLowerCase();

    if (lower.indexOf("drag") !== -1 || lower.indexOf("drop") !== -1) {

      return "Drag & Drop Restricted";

    }

    if (lower.indexOf("clipboard") !== -1 || lower.indexOf("paste") !== -1 || lower.indexOf("copy") !== -1) {

      return "Clipboard Paste Restricted";

    }

    if (lower.indexOf("download") !== -1 || lower.indexOf("export") !== -1) {

      return "Download Policy";

    }

    if (lower.indexOf("upload") !== -1 || lower.indexOf("attachment") !== -1) {

      return "File Upload Policy";

    }

    if (lower.indexOf("extension") !== -1 || lower.indexOf("file type") !== -1) {

      return "File Extension Policy";

    }

    if (lower.indexOf("screenshot") !== -1 || lower.indexOf("screen") !== -1) {

      return "Screen Capture Restricted";

    }

    if (lower.indexOf("corporate") !== -1 || lower.indexOf("personal account") !== -1) {

      return "Corporate Account Required";

    }

    return isWarn ? "Security Warning" : (isRedact ? "Data Redacted" : "YP-Raksha Blocked");

  }



  var _lastBubbleAt = 0;

  var _lastBubbleMsg = "";

  var _bubbleDismissTimer = null;



  function dismissAlertCard() {

    if (_bubbleDismissTimer) {

      clearTimeout(_bubbleDismissTimer);

      _bubbleDismissTimer = null;

    }

    var card = document.getElementById("yp-raksha-alert-card");

    if (card) {

      card.style.transition = "opacity 0.2s ease, transform 0.2s ease";

      card.style.opacity = "0";

      card.style.transform = "translate(-50%, 8px)";

      setTimeout(function () {

        if (card && card.parentNode) card.remove();

      }, 200);

    }

    try {

      var clip = document.getElementById("yp-raksha-isolated-clipboard-notice");

      if (clip) clip.remove();

      var drag = document.getElementById("yp-raksha-isolated-dragdrop-notice");

      if (drag) drag.remove();

    } catch (_) {}

  }



  // A file and its warning are separate things. Dismissing the warning never removes the file
  // (see _dismissFileSummaryKeepLock); removing a file removes only THAT file's warning row.
  // The per-file card is rebuilt from the files still attached, and closed only when none of them
  // is Blocked/Redacted any more. Any other alert (text prompt, etc.) keeps the old behaviour.
  function refreshFileCardAfterRemoval() {
    try {
      var card = document.getElementById("yp-raksha-alert-card");
      if (!card) return;
      if (card.getAttribute("data-yp-file-card") !== "1") { dismissAlertCard(); return; }
      var g = _stagedGroupsForSummary();
      if (g.blocked.length || g.redacted.length) showFileSendSummary(g);
      else dismissAlertCard();
    } catch (_) {
      try { dismissAlertCard(); } catch (__) {}
    }
  }

  function checkAndDismissOnEmptyComposer(e) {

    var card = document.getElementById("yp-raksha-alert-card");

    var clip = document.getElementById("yp-raksha-isolated-clipboard-notice");

    var drag = document.getElementById("yp-raksha-isolated-dragdrop-notice");

    if (!card && !clip && !drag) return;



    var now = Date.now();

    // NEVER dismiss a fresh notice within 2.5s (ensures common governance alerts remain readable!)

    if (now - _lastBubbleAt < 800) return;



    var target = (e && e.target) || getDeepActiveElement();

    var text = stripInvisible(composerFrom(target) || composerFrom(null));

    var effectiveFiles = (typeof mergeStagedAndDomFiles === "function") ? mergeStagedAndDomFiles() : [];

    var hasStaged = (Array.isArray(stagedImages) && stagedImages.length > 0) || (Array.isArray(effectiveFiles) && effectiveFiles.length > 0);



    // If chat composer becomes empty after grace period, dismiss warning

    if (!text && !hasStaged) {

      dismissAlertCard();

      setComposerSendLocked(false, "");

    }

  }



  ["input", "change"].forEach(function (evName) {

    document.addEventListener(evName, checkAndDismissOnEmptyComposer, true);

    window.addEventListener(evName, checkAndDismissOnEmptyComposer, true);

  });

  // Live lock: as soon as composer matches a Block rule, disable Send button.
  ["input", "keyup", "paste", "cut"].forEach(function (evName) {
    document.addEventListener(evName, function () {
      if (!armed) return;
      scheduleComposerSendLockSync();
    }, true);
  });
  // Light re-assert only while locked (no full-page MutationObserver — that froze ChatGPT/Claude).
  setInterval(function () {
    if (!armed || !_composerSendLocked || _composerSendLockApplying) return;
    var btns = findAllComposerSendButtons();
    for (var i = 0; i < btns.length; i++) applyComposerSendLockToEl(btns[i], true);
  }, 1200);

  // Pressing the dimmed (locked) Send button. The lock uses pointer-events:none, so the press falls
  // through to the page: nothing was sent, but no warning was shown either. Hit-test the press against
  // the locked Send button(s), swallow it, and show the same per-file warning card (or the block reason).
  var _lockedPressUntil = 0;
  function _stagedGroupsForSummary() {
    var g = { blocked: [], redacted: [], warned: [], allowed: [], masked: [], sent: [] };
    for (var i = 0; i < stagedFiles.length; i++) {
      var sf = stagedFiles[i];
      if (!sf || !sf.name) continue;
      var v = String(sf.verdict || (sf.is_blocked ? "blocked" : (sf.is_warned ? "warned" : "allowed"))).toLowerCase();
      var ent = {
        name: sf.name,
        rule: sf.verdict_rule || sf.blocked_reason || "",
        size: sf.size || 0,
        type: sf.type || "",
        file: null,
        staged: sf,
        extract_ms: sf.extract_ms,
        extract_ok: sf.extract_ok,
        extract_pct: sf.extract_pct
      };
      if (v === "blocked") g.blocked.push(ent);
      else if (v === "redacted") g.redacted.push(ent);
      else if (v === "warned") g.warned.push(ent);
      else g.allowed.push(ent);
    }
    return g;
  }
  function handleLockedSendPress(e) {
    try {
      if (!armed || !_composerSendLocked || passClick || passKey) return;
      if (e && e.button != null && e.button !== 0) return;
      if (!e || typeof e.clientX !== "number") return;
      var btns = findAllComposerSendButtons();
      var hit = false;
      for (var i = 0; i < btns.length; i++) {
        var b = btns[i];
        if (!b || b.getAttribute("data-yp-send-locked") !== "1") continue;
        var r = b.getBoundingClientRect();
        if (r.width < 4 || r.height < 4) continue;
        if (e.clientX >= r.left - 2 && e.clientX <= r.right + 2 && e.clientY >= r.top - 2 && e.clientY <= r.bottom + 2) { hit = true; break; }
      }
      if (!hit) return;
      try { e.preventDefault(); } catch (_) {}
      try { e.stopPropagation(); } catch (_) {}
      try { e.stopImmediatePropagation(); } catch (_) {}
      var nowLp = Date.now();
      if (nowLp < _lockedPressUntil) return; // pointerdown/up/click of the same press: warn once
      _lockedPressUntil = nowLp + 700;
      if (hasHardBlockedStagedFiles()) {
        var lg = _stagedGroupsForSummary();
        try { postExcludedFilesLog(lg.blocked, "blocked", ""); } catch (_) {}
        try { postExcludedFilesLog(lg.redacted, "redacted", ""); } catch (_) {}
        showFileSendSummary(lg);
      } else {
        var lr = _composerSendLockReason || "Security Policy";
        showBubble("Send is blocked by corporate security policy: " + lr, lr, "block");
      }
    } catch (_) {}
  }
  ["pointerdown", "mousedown", "pointerup", "mouseup", "click"].forEach(function (evN) {
    window.addEventListener(evN, handleLockedSendPress, true);
  });



  // Sleek, compact In-Page YP-Raksha Alert Toast

  function showBubble(message, ruleName, kind) {

    var now = Date.now();

    var tone = kind === "warn" ? "warn" : (kind === "redact" ? "redact" : "block");

    // Only when this Target tab is visible + focused (no toast for background tabs).
    try {
      if (typeof document !== "undefined") {
        if (document.hidden || (document.visibilityState && document.visibilityState !== "visible")) return;
        if (typeof document.hasFocus === "function" && !document.hasFocus()) return;
      }
    } catch (_visErr) {}

    // Never replace the per-file Send summary (Blocked/Redacted/Allowed/Warning) with a generic one-liner.
    if (now < _fileSummaryUntil) return;

    var isWarn = (tone === "warn");

    var isRedact = (tone === "redact");

    var borderColor = isWarn ? "#f59e0b" : (isRedact ? "#38bdf8" : "#ef4444");

    var titleColor = isWarn ? "#fbbf24" : (isRedact ? "#38bdf8" : "#f87171");

    var defaultMsg = isWarn ? "Security Warning: Policy match detected." : (isRedact ? "Sensitive information was redacted before transmission." : "This request was blocked by corporate security policy.");

    var text = cleanAlertMessage(message, defaultMsg);

    if (text === _lastBubbleMsg && (now - _lastBubbleAt < 800)) return;

    _lastBubbleAt = now;

    _lastBubbleMsg = text;

    var titleText = resolveAlertTitle(ruleName, text, isWarn, isRedact);

    var iconText = isWarn ? "⚠️" : (isRedact ? "✂️" : "🛡️");

    var modalId = "yp-raksha-alert-card";

    var old = document.getElementById(modalId);

    if (old) old.remove();



    var card = document.createElement("div");

    card.id = modalId;

    card.setAttribute("role", "alertdialog");

    card.style.cssText =

      "all:initial;display:block;box-sizing:border-box;position:fixed;left:50%;bottom:140px;transform:translateX(-50%);max-width:480px;width:fit-content;min-width:280px;" +

      "z-index:2147483647;background:rgba(15,23,42,0.96);backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);" +

      "color:#f9fafb;border:1px solid " + borderColor + ";border-radius:12px;padding:9px 14px;box-shadow:0 10px 30px rgba(0,0,0,0.5);" +

      "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;animation:ypFadeIn 0.2s ease-out;";



    // Style animation

    if (!document.getElementById("yp-raksha-keyframes")) {

      safeInjectStyle("yp-raksha-keyframes", "@keyframes ypFadeIn{from{opacity:0;transform:translate(-50%,10px)}to{opacity:1;transform:translate(-50%,0)}}");

    }



    var header = document.createElement("div");

    header.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:3px;";



    var titleBox = document.createElement("div");

    titleBox.style.cssText = "display:flex;align-items:center;gap:6px;";



    var icon = document.createElement("span");

    icon.textContent = iconText;

    icon.style.cssText = "font-size:13px;line-height:1;";



    var title = document.createElement("strong");

    title.textContent = titleText;

    title.style.cssText = "font-size:11px;font-weight:700;letter-spacing:0.03em;text-transform:uppercase;color:" + titleColor + ";";



    titleBox.appendChild(icon);

    titleBox.appendChild(title);



    var closeBtn = document.createElement("button");

    closeBtn.textContent = "✕";

    closeBtn.style.cssText = "background:none;border:none;color:#9ca3af;font-size:12px;cursor:pointer;padding:0 2px;line-height:1;";

    closeBtn.onclick = function () { dismissAlertCard(); };



    header.appendChild(titleBox);

    header.appendChild(closeBtn);



    var body = document.createElement("div");

    body.style.cssText = "font-size:12.5px;line-height:1.4;color:#e2e8f0;font-weight:400;";

    body.textContent = text;



    card.appendChild(header);

    card.appendChild(body);



    (document.body || document.documentElement).appendChild(card);



    // Auto-dismiss (fast UX)

    if (_bubbleDismissTimer) clearTimeout(_bubbleDismissTimer);

    _bubbleDismissTimer = setTimeout(function () {

      dismissAlertCard();

    }, _BUBBLE_DISMISS_MS);

  }



  var lastWarnedTime = 0;

  var lastWarnedRule = "";



  function showFileSummaryOnAllowedSend(decision, isWarn) {
    // Only after a real Send/Enter that is about to proceed — never on attach / +.
    if (!isSendUiActive()) return;
    if (!stagedFiles || !stagedFiles.length) return;
    var warned = [];
    var allowed = [];
    for (var i = 0; i < stagedFiles.length; i++) {
      var sf = stagedFiles[i];
      if (!sf || !sf.name || /^upload_attachment$/i.test(String(sf.name))) continue;
      var v = String(sf.verdict || (sf.is_blocked ? "blocked" : (sf.is_warned ? "warned" : ""))).toLowerCase();
      var entry = {
        name: sf.name,
        rule: sf.verdict_rule || (isWarn ? ((decision && decision.rule) || "") : "") || "",
        extract_ms: sf.extract_ms,
        extract_ok: sf.extract_ok,
        extract_pct: sf.extract_pct,
        staged: sf
      };
      if (v === "blocked" || v === "redacted") continue;
      if (v === "warned" || (isWarn && (v === "" || v === "allowed"))) {
        // Decision-level Warn (or per-file warn): never also list under Allowed.
        if (!entry.rule && decision && decision.rule) entry.rule = decision.rule;
        warned.push(entry);
      } else {
        allowed.push(entry);
      }
    }
    if (isWarn && !warned.length && allowed.length) {
      warned = allowed;
      allowed = [];
    }
    if (!warned.length && !allowed.length) return;
    showFileSendSummary({
      blocked: [],
      redacted: [],
      warned: warned,
      allowed: allowed,
      // Only clean Allowed files go here — Warned must not reappear as "✅ Allowed (sent)".
      sent: allowed
    });
  }

  // After a Send is let through (Allowed / Warned / Redacted), the files that went out must leave the
  // staged list. Otherwise the next prompt / next upload re-lists them in the Send toast and the Prompt Log.
  // Only the files that were staged AT SEND TIME are dropped (by identity); anything attached after the
  // Send (new object) stays staged.
  function schedulePostSendDrop(sentSnapshot) {
    if (!sentSnapshot || !sentSnapshot.length) return;
    setTimeout(function () {
      try {
        if (!stagedFiles || !stagedFiles.length) return;
        var keep = [];
        for (var i = 0; i < stagedFiles.length; i++) {
          var sf = stagedFiles[i];
          if (sentSnapshot.indexOf(sf) >= 0) {
            try {
              var k = String(sf.name || "").toLowerCase().trim();
              delete stagedFilesCache[k];
              delete stagedFilesCache[sf.name];
              delete stagedFilesCache[_stageCacheKey(sf.name, sf.size)];
              delete _excludedSendFiles[k];
            } catch (_) {}
          } else {
            keep.push(sf);
          }
        }
        if (keep.length === stagedFiles.length) return;
        stagedFiles = keep;
        if (stagedFiles.length === 0) {
          clearAllStagedFiles();
        } else {
          clearDecisionCaches();
          _lastAskSig = "";
          try { scheduleComposerSendLockSync(); } catch (_) {}
        }
      } catch (_) {}
    }, 1500);
  }

  function handleDecision(decision, proceed) {

    // Whatever path lets this Send through, drop the files that were part of it afterwards.
    var _sendSnap = (stagedFiles || []).slice();
    var _proceedOrig = proceed;
    proceed = function (d) {
      try {
        return _proceedOrig(d);
      } finally {
        schedulePostSendDrop(_sendSnap);
      }
    };

    var action = String((decision && decision.action) || "").toLowerCase();

    var blocked = !!(decision && (decision.blocked || action === "blocked" || action === "block" || action === "bot answered" || action === "replied" || action === "verification failed"));

    if (blocked) {

      if (autoDropViolatingFiles(decision)) return;

      if (decision && Array.isArray(decision.violating_files) && decision.violating_files.length > 0) {
        for (var vi = 0; vi < decision.violating_files.length; vi++) {
          var vfName = String(decision.violating_files[vi] || "");
          var stHit = _stagedByName(vfName);
          if (stHit) {
            setFileVerdict(stHit, "blocked", decision.rule || "", decision.message || "");
          } else if (stagedFiles.length === 1) {
            // Filename mismatch — only one staged file → still mark it Blocked.
            setFileVerdict(stagedFiles[0], "blocked", decision.rule || "", decision.message || "");
          }
        }
      } else if (stagedFiles.length > 0 && !_isPromptOnlyDecision(decision)) {
        for (var sfIdx = 0; sfIdx < stagedFiles.length; sfIdx++) {
          setFileVerdict(stagedFiles[sfIdx], "blocked", decision.rule || "", decision.message || "");
        }
      }

      try {
        setComposerSendLocked(true, (decision && decision.rule) || "File Security Policy");
        _lastBlockedPromptTime = Date.now();
      } catch (_) {}

      showBubble(decision.message, decision.rule, "block");

      return;

    }

    if (action === "warned" || action === "warn" || action === "alert") {

      var now = Date.now();

      if (now - lastWarnedTime > _WARN_DEDUPE_MS || lastWarnedRule !== decision.rule) {

        lastWarnedTime = now;

        lastWarnedRule = decision.rule || "";

        showBubble(decision.message, decision.rule, "warn");

      }

      showFileSummaryOnAllowedSend(decision, true);

      try {
        var warnCap = stripInvisible(composerFrom(getDeepActiveElement()) || composerFrom(document.activeElement) || "");
        if (warnCap && ((stagedFiles && stagedFiles.length) || (stagedImages && stagedImages.length))) markFilePromptHandled(warnCap);
      } catch (_) {}

      proceed(decision);

      return;

    }

    if (action === "redacted" || action === "redact") {

      if (autoDropViolatingFiles(decision)) return;

      // File REDACT → must remove violating files (cannot rewrite PDF/DOCX bytes in browser).
      if (decision && Array.isArray(decision.violating_files) && decision.violating_files.length > 0) {
        for (var rvi = 0; rvi < decision.violating_files.length; rvi++) {
          var rvName = String(decision.violating_files[rvi] || "");
          var rst = _stagedByName(rvName);
          if (rst) {
            setFileVerdict(rst, "redacted", decision.rule || "", decision.message || "");
          } else if (stagedFiles.length === 1) {
            setFileVerdict(stagedFiles[0], "redacted", decision.rule || "", decision.message || "");
          }
        }
        showBubble(
          decision.message || ("Remove restricted file(s): " + decision.violating_files.join(", ")),
          decision.rule,
          "block"
        );
        return;
      }

      if (decision.redacted_prompt) setComposerText(decision.redacted_prompt);

      showBubble(decision.message || "Sensitive text was redacted before sending.", decision.rule, _bmBubbleKind(decision));

      showFileSummaryOnAllowedSend(decision, false);

      proceed(decision);

      return;

    }

    showFileSummaryOnAllowedSend(decision, false);

    try {
      var allowCap = stripInvisible(composerFrom(getDeepActiveElement()) || composerFrom(document.activeElement) || "");
      if (allowCap && ((stagedFiles && stagedFiles.length) || (stagedImages && stagedImages.length))) markFilePromptHandled(allowCap);
    } catch (_) {}

    proceed(decision || { blocked: false });

  }



  function rewriteBody(body, nextText, origText) {
    var _gfr = _geminiFreqParse(body);
    if (_gfr) return _gfr.rebuild(nextText);
    if (!body || !nextText) return null;
    if (typeof FormData !== "undefined" && body instanceof FormData) {
      try {
        var changedFd = false;
        var entries = Array.from(body.entries());
        for (var fdi = 0; fdi < entries.length; fdi++) {
          var k = entries[fdi][0];
          var v = entries[fdi][1];
          if (typeof v === "string") {
            var redV = v;
            if (origText && v.indexOf(origText) >= 0) {
              redV = v.split(origText).join(nextText);
            } else if (origText && origText.trim() && v.indexOf(origText.trim()) >= 0) {
              redV = v.split(origText.trim()).join(nextText.trim());
            } else {
              redV = v;
            }
            if (redV !== v) {
              body.set(k, redV);
              changedFd = true;
            }
          }
        }
        if (changedFd) return body;
      } catch (_) {}
      return null;
    }
    if (typeof body !== "string") return null;

    try {

      var parsed = JSON.parse(body);

      var changed = false;

      var origTrim = (origText || "").trim();

      var nextTrim = (nextText || "").trim();



      // Recursive walker to redact string properties matching origText, trimmed origText, or known prompt fields

      function walk(obj) {

        if (!obj || typeof obj !== "object") return;

        for (var k in obj) {

          if (!Object.prototype.hasOwnProperty.call(obj, k)) continue;

          var v = obj[k];

          if (typeof v === "string") {

            if (origText && v.indexOf(origText) >= 0) {

              obj[k] = v.split(origText).join(nextText);

              changed = true;

            } else if (origTrim && v.indexOf(origTrim) >= 0) {

              obj[k] = v.split(origTrim).join(nextTrim);

              changed = true;

            } else if (k === "prompt" || k === "query" || k === "query_str" || k === "rawUserQuery" || k === "rawText" || k === "hiddenText" || k === "spokenText" || k === "text" || k === "input" || k === "inputs" || k === "userMessage" || k === "utterance") {

              if (!origTrim || v === origText || v.trim() === origTrim || v.indexOf(origTrim) >= 0) {

                obj[k] = (origTrim && v.indexOf(origTrim) >= 0 && v !== origText && v.trim() !== origTrim) ? v.split(origTrim).join(nextTrim) : nextText;

                changed = true;

              }

            }

          } else if (typeof v === "object" && v !== null) {

            walk(v);

          }

        }

      }



      // 1. ChatGPT / OpenAI style: messages array

      if (parsed && Array.isArray(parsed.messages)) {

        for (var m = parsed.messages.length - 1; m >= 0; m--) {

          var msg = parsed.messages[m];

          if (!msg) continue;

          var role = msg.role || (msg.author && msg.author.role) || "";

          if (role === "user" || !role) {

            if (typeof msg.content === "string") {

              msg.content = nextText;

              changed = true;

            } else if (msg.content && Array.isArray(msg.content.parts)) {
              for (var pi = 0; pi < msg.content.parts.length; pi++) {
                if (typeof msg.content.parts[pi] === 'string') {
                  if (origText && msg.content.parts[pi].indexOf(origText) >= 0) {
                    msg.content.parts[pi] = msg.content.parts[pi].split(origText).join(nextText);
                  } else if (origTrim && msg.content.parts[pi].indexOf(origTrim) >= 0) {
                    msg.content.parts[pi] = msg.content.parts[pi].split(origTrim).join(nextTrim);
                  } else {
                    msg.content.parts[pi] = nextText;
                  }
                  changed = true;
                }
              }

            } else if (Array.isArray(msg.content)) {

              for (var c = 0; c < msg.content.length; c++) {

                if (msg.content[c] && typeof msg.content[c].text === "string") {

                  msg.content[c].text = nextText;

                  changed = true;

                }

              }

            }

            break;

          }

        }

      }



      // 2. Gemini / Vertex style: contents array

      if (parsed && Array.isArray(parsed.contents)) {

        for (var cIdx = parsed.contents.length - 1; cIdx >= 0; cIdx--) {

          var item = parsed.contents[cIdx];

          if (item && Array.isArray(item.parts)) {

            for (var p = 0; p < item.parts.length; p++) {

              if (item.parts[p] && typeof item.parts[p].text === "string") {

                item.parts[p].text = nextText;

                changed = true;

              }

            }

            break;

          }

        }

      }



      // 3. Copilot / SignalR style: arguments array (MUST rewrite text, rawText, hiddenText, spokenText, rawUserQuery, userMessage)

      if (parsed && Array.isArray(parsed.arguments) && parsed.arguments.length > 0) {

        for (var aIdx = 0; aIdx < parsed.arguments.length; aIdx++) {

          var aItem = parsed.arguments[aIdx];

          if (!aItem || typeof aItem !== "object") continue;

          if (aItem.message && typeof aItem.message === "object") {

            var aMsg = aItem.message;

            if (typeof aMsg.text === "string") { aMsg.text = nextText; changed = true; }

            if (typeof aMsg.rawText === "string") { aMsg.rawText = nextText; changed = true; }

            if (typeof aMsg.hiddenText === "string") { aMsg.hiddenText = nextText; changed = true; }

            if (typeof aMsg.spokenText === "string") { aMsg.spokenText = nextText; changed = true; }

            if (typeof aMsg.content === "string") { aMsg.content = nextText; changed = true; }

          }

          if (typeof aItem.rawUserQuery === "string") { aItem.rawUserQuery = nextText; changed = true; }

          if (typeof aItem.userMessage === "string") { aItem.userMessage = nextText; changed = true; }

          if (typeof aItem.text === "string") { aItem.text = nextText; changed = true; }

          if (typeof aItem.query === "string") { aItem.query = nextText; changed = true; }

          if (typeof aItem.input === "string") { aItem.input = nextText; changed = true; }

        }

      }



      // 4. Standard root prompt/query fields

      if (parsed && typeof parsed.prompt === "string") { parsed.prompt = nextText; changed = true; }

      if (parsed && typeof parsed.query === "string") { parsed.query = nextText; changed = true; }

      if (parsed && typeof parsed.query_str === "string") { parsed.query_str = nextText; changed = true; }

      if (parsed && typeof parsed.text === "string") { parsed.text = nextText; changed = true; }

      if (parsed && typeof parsed.input === "string") { parsed.input = nextText; changed = true; }

      if (parsed && typeof parsed.content === "string") { parsed.content = nextText; changed = true; }

      if (parsed && Array.isArray(parsed.content)) {
        for (var ci = 0; ci < parsed.content.length; ci++) {
          if (parsed.content[ci] && typeof parsed.content[ci].text === "string") {
            parsed.content[ci].text = nextText;
            changed = true;
          }
        }
      }



      // ALWAYS run recursive walk across the entire JSON tree to replace any nested sensitive prompt occurrences

      walk(parsed);



      if (!changed && origText && typeof body === "string" && body.indexOf(origText) >= 0) {

        return body.split(origText).join(nextText);

      }

      if (!changed && origTrim && typeof body === "string" && body.indexOf(origTrim) >= 0) {

        return body.split(origTrim).join(nextTrim);

      }



      return changed ? JSON.stringify(parsed) : null;

    } catch (err) {

      if (origText && body.indexOf(origText) >= 0) {

        return body.split(origText).join(nextText);

      }

      var oTrim = (origText || "").trim();

      if (oTrim && body.indexOf(oTrim) >= 0) {

        return body.split(oTrim).join((nextText || "").trim());

      }

      return null;

    }

  }



  // --- 2. ALL FILE TYPES & IMAGE INTERCEPTION ENGINE ---

  function applyFileImportDecision(stagedItem, dec) {
    if (!stagedItem) return;
    // Late answer for a file that was removed or replaced by a newer attach: drop it. Otherwise
    // pushStagedFile() below would put the OLD file (and its verdict) back next to the new one.
    if (stagedFiles.indexOf(stagedItem) < 0) return;
    dec = dec || { blocked: false, action: "Allowed" };
    if (dec.extracted_text) stagedItem.text = dec.extracted_text;
    if (dec.detected_types && dec.detected_types[0]) {
      stagedItem.sniffedType = String(dec.detected_types[0] || "").replace(/^application\//, "").replace(/^text\//, "");
    }
    // Per-file extract timing from EXE (shown on Send warning: — 4.2s (100%)).
    try {
      var meta = _pickByName(dec.file_extract_meta, stagedItem.name);
      if (meta && typeof meta === "object") {
        if (meta.ms != null) stagedItem.extract_ms = Number(meta.ms) || 0;
        if (meta.ok != null) stagedItem.extract_ok = !!meta.ok;
        if (meta.chars != null) stagedItem.extract_chars = Number(meta.chars) || 0;
        if (meta.pct != null) stagedItem.extract_pct = Math.max(0, Math.min(100, Number(meta.pct) || 0));
        else if (meta.ok != null) stagedItem.extract_pct = meta.ok ? 100 : 0;
        // Delivery proof: Guard echoes how many bytes it received. We sent bytes but Guard got none
        // -> the file was NOT verified (never allow on name only).
        stagedItem._not_delivered = !!(stagedItem.base64 && meta.received_bytes != null && Number(meta.received_bytes) === 0);
        // Header-detected real type from Guard is authoritative (rename-proof).
        if (meta.detected_type) stagedItem.sniffedType = String(meta.detected_type).replace(/^application\//, "").replace(/^text\//, "");
      }
      if (stagedItem.extract_ms == null && stagedItem._extract_t0) {
        stagedItem.extract_ms = Math.max(0, Date.now() - Number(stagedItem._extract_t0));
      }
      if (stagedItem.extract_pct == null) {
        if (stagedItem.extract_ok === false) stagedItem.extract_pct = 0;
        else if (stagedItem.extract_ok === true) stagedItem.extract_pct = 100;
        // else leave null — UI shows pending, not false 100%
      }
      if (stagedItem.extract_ok == null) {
        stagedItem.extract_ok = !!(dec && (dec.extracted_text || (dec.file_extract_meta && _pickByName(dec.file_extract_meta, stagedItem.name))));
      }
      var mw = dec.matched_words || dec.rule_matched_words;
      if (Array.isArray(mw) && mw.length) {
        stagedItem.matched_words = mw.slice(0, 20);
        stagedItem.rule_matched_words = mw.slice(0, 20).join(", ");
      } else if (typeof mw === "string" && mw.trim()) {
        stagedItem.rule_matched_words = mw.trim();
        stagedItem.matched_words = mw.split(",").map(function (x) { return String(x || "").trim(); }).filter(Boolean).slice(0, 20);
      }
    } catch (_) {}
    // Upload stays: remember verdict only. Send: any Blocked/Redacted file stops the whole
    // Send until removed (Allowed siblings do not go out alone). Warn files may still send.
    // Never overwrite a local read-failure Blocked with a later Allowed.
    if (stagedItem && stagedItem._read_failed) {
      setFileVerdict(stagedItem, "blocked", "File Verification Failed", "Could not read this file. Not allowed.");
      try { pushStagedFile(stagedItem); } catch (_) {}
      return;
    }
    if (stagedItem && stagedItem._not_delivered) {
      setFileVerdict(stagedItem, "blocked", "File Verification Failed", "Guard did not receive this file's content. Not allowed.");
      try { pushStagedFile(stagedItem); } catch (_) {}
      return;
    }
    var verdict = verdictFromDecision(dec, stagedItem.name);
    if (verdict === "redacted") {
      // Keep masked payloads for Prompt Logs / UI only — Send still hard-stops until removed.
      stagedItem.masked_b64 = _pickByName(dec.redacted_files_b64, stagedItem.name) || "";
      var mt = _pickByName(dec.redacted_files, stagedItem.name);
      stagedItem.masked_text = (!stagedItem.masked_b64 && typeof mt === "string" && mt.trim()) ? mt : "";
      if (!stagedItem.masked_b64 && !stagedItem.masked_text && _isTextLikeFile(stagedItem) && stagedItem.text) {
        try {
          var cm = redactOutgoingPayload(stagedItem.text);
          if (cm && cm !== stagedItem.text) stagedItem.masked_text = cm;
        } catch (_) {}
      }
    }
    setFileVerdict(stagedItem, verdict, dec.rule || "", dec.message || "");
    pushStagedFile(stagedItem);
    try {
      console.log("[YP-Raksha] File checked on upload: " + stagedItem.name + " -> " + verdict + (dec.rule ? " (" + dec.rule + ")" : ""));
    } catch (_) {}
  }

  function inspectAndStageFile(file, optName) {
    if (!file) return false;
    var name = optName || file.name || ("file_" + Date.now());
    var size = file.size || 0;
    var type = (file.type || "").toLowerCase();

    // Re-upload same physical file (name+size) → drop prior staged verdict/text.
    // Alias alone must NOT wipe a different live sibling (report.docx vs report(2).docx).
    try {
      var nk = _fileKey(name);
      var hadSiblings = stagedFiles.length > 0;
      stagedFiles = stagedFiles.filter(function (ex) {
        if (!ex || !ex.name) return false;
        var sameName = _fileKey(ex.name) === nk;
        var sameSize = size && ex.size && Number(ex.size) === Number(size);
        if (sameName && (sameSize || !ex.size || !size)) {
          try {
            delete stagedFilesCache[_fileKey(ex.name)];
            delete stagedFilesCache[_stageCacheKey(ex.name, ex.size)];
            delete stagedFilesCache[ex.name];
          } catch (_) {}
          return false;
        }
        return true;
      });
      delete stagedFilesCache[nk];
      delete stagedFilesCache[_stageCacheKey(name, size)];
      delete stagedFilesCache[name];
      delete _excludedSendFiles[nk];
      // A freshly attached file is judged on its own: an earlier Blocked "x.png" must not
      // exclude a new "x (2).png" through the site-rename alias match in isFileExcluded().
      try {
        var nAlias = _aliasKey(name);
        for (var exK in _excludedSendFiles) {
          if (Object.prototype.hasOwnProperty.call(_excludedSendFiles, exK) && _aliasKey(exK) === nAlias) delete _excludedSendFiles[exK];
        }
      } catch (_) {}
      clearDecisionCaches();
      // New attach into a non-empty composer → remaining siblings re-predict.
      if (hadSiblings && stagedFiles.length > 0) {
        invalidateRemainingFileVerdicts("add");
      }
    } catch (_) {}

    if (!type && name.indexOf(".") >= 0) {
      var ext = name.split(".").pop().toLowerCase();
      if (ext === "pdf") type = "application/pdf";
      else if (ext === "docx") type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
      else if (ext === "doc") type = "application/msword";
      else if (ext === "xlsx") type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
      else if (ext === "xls") type = "application/vnd.ms-excel";
      else if (ext === "pptx") type = "application/vnd.openxmlformats-officedocument.presentationml.presentation";
      else if (ext === "ppt") type = "application/vnd.ms-powerpoint";
      else if (ext === "rtf") type = "application/rtf";
      else if (ext === "odt") type = "application/vnd.oasis.opendocument.text";
      else if (ext === "ods") type = "application/vnd.oasis.opendocument.spreadsheet";
      else if (ext === "md") type = "text/markdown";
      else if (ext === "zip") type = "application/zip";
      else if (ext === "txt") type = "text/plain";
      else if (ext === "csv") type = "text/csv";
      else if (ext === "json") type = "application/json";
      else if (ext === "xml") type = "application/xml";
      else if (ext === "html" || ext === "htm") type = "text/html";
      else if (ext === "py") type = "text/x-python";
      else if (ext === "jpg" || ext === "jpeg") type = "image/jpeg";
      else if (ext === "svg") type = "image/svg+xml";
      else if (ext === "tif" || ext === "tiff") type = "image/tiff";
      else if (ext === "heic") type = "image/heic";
      else if (ext === "heif") type = "image/heif";
      else if (ext === "avif") type = "image/avif";
      else if (ext === "ico") type = "image/x-icon";
      else if (ext === "png" || ext === "webp" || ext === "gif" || ext === "bmp") type = "image/" + ext;
    }

    var stagedItem = {
      name: name,
      // Keep picker/original name for Prompt Logs even if the site renames the chip later.
      originalName: name,
      size: size,
      type: type,
      text: "",
      base64: "",
      timestamp: Date.now(),
      sniffedType: "",
      scan_pending: true,
      _extract_t0: Date.now(),
      extract_ms: null,
      extract_pct: null,
      extract_ok: null
    };
    delete _excludedSendFiles[_fileKey(name)];
    pushStagedFile(stagedItem);
    try { startFileProcessingWatch(); } catch (_) {}

    function stagedAttachReadsPending() {
      for (var pi = 0; pi < stagedFiles.length; pi++) {
        var pit = stagedFiles[pi];
        if (pit && pit.scan_pending && !pit._attach_ready && !pit._read_failed) return true;
      }
      return false;
    }

    function flushStagedAttachBatch() {
      var batch = [];
      for (var bi = 0; bi < stagedFiles.length; bi++) {
        var bit = stagedFiles[bi];
        if (!bit || bit._attach_asked || bit._read_failed || !bit._attach_ready) continue;
        bit._attach_asked = true;
        batch.push(bit);
      }
      if (!batch.length) return;
      askSilently("", batch).then(function (dec) {
        for (var bj = 0; bj < batch.length; bj++) {
          var item = batch[bj];
          if (item && item._read_failed) {
            setFileVerdict(item, "blocked", "File Verification Failed", "Could not read this file. Not allowed.");
            try { pushStagedFile(item); } catch (_) {}
            continue;
          }
          applyFileImportDecision(item, dec);
        }
      }).catch(function () {
        for (var bk = 0; bk < batch.length; bk++) {
          setFileVerdict(batch[bk], "blocked", "File Verification Failed", "Security checking failed for this file. Not allowed.");
        }
      });
    }

    function finishAsk(item) {
      // Read/local hard-fail must stay Blocked — never let a later Allowed overwrite.
      if (item && (item._read_failed || String(item.verdict || "").toLowerCase() === "blocked" && item.verdict_rule === "File Verification Failed")) {
        try { pushStagedFile(item); } catch (_) {}
        if (!stagedAttachReadsPending()) flushStagedAttachBatch();
        return;
      }
      if (item) item._attach_ready = true;
      // One Guard check for the whole attach batch once every sibling has bytes.
      if (stagedAttachReadsPending()) return;
      flushStagedAttachBatch();
    }

    function routeByMagic(magic) {
      magic = refineMagicWithFileName(magic, name) || magic;
      if (magic) {
        stagedItem.sniffedType = magic;
        if (MAGIC_TO_MIME[magic]) {
          type = MAGIC_TO_MIME[magic];
          stagedItem.type = type;
        }
      }

      // HEADER wins: binary/audio/video magic beats a renamed .png/.jpg extension.
      var forceBin = isMagicBinaryDoc(magic) || isMagicAudio(magic) || isMagicVideo(magic) ||
        /\.(pdf|docx|doc|xlsx|xls|pptx|ppt|odt|ods|odp|rtf|zip|tar|gz|7z|mp3|wav|m4a|ogg|webm|flac|aac|wma|opus|mp4|avi)$/i.test(name) ||
        type.indexOf("application/pdf") >= 0 ||
        type.indexOf("application/zip") >= 0 ||
        type.indexOf("officedocument") >= 0 ||
        type.indexOf("msword") >= 0 ||
        type.indexOf("ms-excel") >= 0 ||
        type.indexOf("ms-powerpoint") >= 0 ||
        type.indexOf("audio/") >= 0 ||
        // Windows often labels TypeScript .ts as video/mp2t — do not force binary.
        (type.indexOf("video/") >= 0 && !/\.(ts|tsx|mts|cts)$/i.test(name));
      var forceImg = !forceBin && (
        isMagicImage(magic) ||
        type.indexOf("image/") === 0 ||
        /\.(png|jpg|jpeg|webp|bmp|gif|svg|tif|tiff|heic|heif|avif|ico)$/i.test(name)
      );
      var forceText = !forceImg && !forceBin && (
        type.indexOf("text/") === 0 ||
        /\.(txt|py|pyw|pyi|pyx|js|mjs|cjs|jsx|ts|tsx|mts|cts|json|jsonc|json5|csv|tsv|log|md|markdown|yaml|yml|sql|sh|bash|zsh|fish|bat|cmd|ps1|psm1|psd1|java|kt|kts|scala|sc|groovy|c|h|cpp|cc|cxx|hpp|hh|hxx|cs|csx|fs|go|rs|rlib|php|phtml|phar|rb|rake|gemspec|swift|dart|lua|r|rmd|jl|pl|pm|t|html|htm|xml|svg|xhtml|css|scss|sass|less|vue|svelte|toml|ini|conf|config|cfg|properties|env|graphql|gql|proto|dockerfile|prisma|gradle|cmake|tf|tfvars|sol|asm|s|diff|patch|ipynb)$/i.test(name) ||
        /^(dockerfile|makefile|jenkinsfile|procfile|gemfile|rakefile|justfile|vagrantfile|license|licence|readme|\.env|\.gitignore|\.gitattributes|\.editorconfig|package\.json|cargo\.toml|go\.mod|requirements\.txt)$/i.test(name)
      );

      if (forceImg) {
        var rImg = new FileReader();
        rImg.onload = function (e) {
          if (stagedFiles.indexOf(stagedItem) < 0) {
            // User removed the chip (or attached a newer file with the same name) while reading — do not re-add.
            return;
          }
          if (e.target && e.target.result) {
            var b64Img = (e.target.result.split(",")[1] || "");
            stagedImages.push(e.target.result);
            stagedItem._dataUrl = e.target.result;
            var imgExt = (name.split(".").pop() || "png").toLowerCase();
            if (magic === "jpg") imgExt = "jpg";
            else if (magic === "png") imgExt = "png";
            else if (magic === "gif") imgExt = "gif";
            else if (magic === "webp") imgExt = "webp";
            else if (magic === "bmp") imgExt = "bmp";
            else if (magic === "heic") imgExt = "heic";
            else if (magic === "avif") imgExt = "avif";
            var imgMime = type && type.indexOf("image/") === 0
              ? type
              : (imgExt === "jpg" ? "image/jpeg"
                : imgExt === "svg" ? "image/svg+xml"
                : imgExt === "tif" || imgExt === "tiff" ? "image/tiff"
                : imgExt === "ico" ? "image/x-icon"
                : ("image/" + imgExt));
            stagedItem.base64 = b64Img;
            stagedItem.type = imgMime;
            stagedItem.timestamp = Date.now();
            var magicImg = refineMagicWithFileName(magic || sniffMagicFileType(b64Img, ""), name);
            if (magicImg) stagedItem.sniffedType = magicImg;
            // Filename / type rules must run even when image body has no extractable text.
            var imgNameDecision = evaluateClientRules(null, [{ name: name, text: "", type: imgMime, sniffedType: stagedItem.sniffedType || magic || "" }]);
            if (imgNameDecision && imgNameDecision.blocked) {
              stagedItem.is_blocked = true;
              stagedItem.blocked_reason = imgNameDecision.rule_name || imgNameDecision.rule;
              stagedItem.blocked_reason_detail = imgNameDecision.rule_reason || "";
              stagedItem.blocked_message = imgNameDecision.message;
            }
            pushStagedFile(stagedItem);
            finishAsk(stagedItem);
          }
        };
        rImg.onerror = function () {
          stagedItem._read_failed = true;
          setFileVerdict(stagedItem, "blocked", "File Verification Failed", "Could not read this file. Not allowed.");
          try { pushStagedFile(stagedItem); } catch (_) {}
        };
        rImg.readAsDataURL(file);
        return;
      }

      if (forceText) {
        // Still ship raw bytes to Guard (rename-proof + perfect extract), plus text for client rules.
        var rText = new FileReader();
        rText.onload = function (e) {
          if (stagedFiles.indexOf(stagedItem) < 0) return;
          if (e.target && typeof e.target.result === "string") {
            var fContent = e.target.result;
            stagedItem.text = fContent;
            stagedItem.timestamp = Date.now();
            var magicTxt = refineMagicWithFileName(magic || sniffMagicFileType("", fContent), name);
            if (magicTxt) stagedItem.sniffedType = magicTxt;
            var fileDecision = evaluateClientRules(null, [{ name: name, text: fContent, type: stagedItem.type || type, sniffedType: stagedItem.sniffedType || "" }]);
            if (fileDecision && fileDecision.blocked) {
              stagedItem.is_blocked = true;
              stagedItem.blocked_reason = fileDecision.rule_name || fileDecision.rule;
              stagedItem.blocked_reason_detail = fileDecision.rule_reason || "";
              stagedItem.blocked_message = fileDecision.message;
            }
            pushStagedFile(stagedItem);
            // Also attach base64 so EXE can re-detect by header if rename lied.
            var rB64 = new FileReader();
            rB64.onload = function (ev2) {
              if (stagedFiles.indexOf(stagedItem) < 0) return;
              try {
                var u = String((ev2.target && ev2.target.result) || "");
                stagedItem.base64 = u.split(",")[1] || "";
                var magicB = refineMagicWithFileName(sniffMagicFileType(stagedItem.base64, fContent) || stagedItem.sniffedType, name);
                if (magicB) {
                  stagedItem.sniffedType = magicB;
                  if (MAGIC_TO_MIME[magicB]) {
                    stagedItem.type = MAGIC_TO_MIME[magicB];
                  }
                }
              } catch (_) {}
              pushStagedFile(stagedItem);
              finishAsk(stagedItem);
            };
            rB64.onerror = function () { finishAsk(stagedItem); };
            try { rB64.readAsDataURL(file); } catch (_) { finishAsk(stagedItem); }
          }
        };
        rText.onerror = function () {
          stagedItem._read_failed = true;
          setFileVerdict(stagedItem, "blocked", "File Verification Failed", "Could not read this file. Not allowed.");
          try { pushStagedFile(stagedItem); } catch (_) {}
        };
        rText.readAsText(file);
        return;
      }

      if (forceBin) {
        var rDoc = new FileReader();
        rDoc.onload = function (e) {
          if (stagedFiles.indexOf(stagedItem) < 0) return;
          if (e.target && typeof e.target.result === "string") {
            var b64 = e.target.result.split(",")[1] || "";
            // Guard is the ONLY extractor for binary/Office/PDF/media: no crude client-side "strings" text.
            var extractedStr = "";
            stagedItem.base64 = b64;
            stagedItem.text = "";
            stagedItem.timestamp = Date.now();
            var magicDoc = refineMagicWithFileName(magic || sniffMagicFileType(b64, extractedStr), name);
            if (magicDoc) {
              stagedItem.sniffedType = magicDoc;
              if (MAGIC_TO_MIME[magicDoc]) stagedItem.type = MAGIC_TO_MIME[magicDoc];
            }
            // Always evaluate (filename + sniffed type rules).
            var fileDecision = evaluateClientRules(null, [{ name: name, text: extractedStr || "", type: stagedItem.type || type, sniffedType: stagedItem.sniffedType || "" }]);
            if (fileDecision && fileDecision.blocked) {
              stagedItem.is_blocked = true;
              stagedItem.blocked_reason = fileDecision.rule_name || fileDecision.rule;
              stagedItem.blocked_reason_detail = fileDecision.rule_reason || "";
              stagedItem.blocked_message = fileDecision.message;
            }
            pushStagedFile(stagedItem);
            finishAsk(stagedItem);
          }
        };
        rDoc.onerror = function () {
          stagedItem._read_failed = true;
          setFileVerdict(stagedItem, "blocked", "File Verification Failed", "Could not read this file. Not allowed.");
          try { pushStagedFile(stagedItem); } catch (_) {}
        };
        rDoc.readAsDataURL(file);
        return;
      }

      // Fallback: always binary to Guard (header decides extract method)
      var rAny = new FileReader();
      rAny.onload = function (e) {
        if (stagedFiles.indexOf(stagedItem) < 0) return;
        if (e.target && typeof e.target.result === "string") {
          var b64Any = e.target.result.split(",")[1] || "";
          // Guard is the ONLY extractor: no crude client-side "strings" text for unknown binaries.
          var extractedStrAny = "";
          stagedItem.base64 = b64Any;
          stagedItem.text = "";
          stagedItem.timestamp = Date.now();
          var magicAny = refineMagicWithFileName(magic || sniffMagicFileType(b64Any, extractedStrAny), name);
          if (magicAny) {
            stagedItem.sniffedType = magicAny;
            if (MAGIC_TO_MIME[magicAny]) stagedItem.type = MAGIC_TO_MIME[magicAny];
          }
          var fileDecisionAny = evaluateClientRules(null, [{ name: name, text: extractedStrAny || "", type: stagedItem.type || type, sniffedType: stagedItem.sniffedType || "" }]);
          if (fileDecisionAny && fileDecisionAny.blocked) {
            stagedItem.is_blocked = true;
            stagedItem.blocked_reason = fileDecisionAny.rule_name || fileDecisionAny.rule;
            stagedItem.blocked_reason_detail = fileDecisionAny.rule_reason || "";
            stagedItem.blocked_message = fileDecisionAny.message;
          }
          pushStagedFile(stagedItem);
          finishAsk(stagedItem);
        }
      };
      rAny.onerror = function () {
        stagedItem._read_failed = true;
        setFileVerdict(stagedItem, "blocked", "File Verification Failed", "Could not read this file. Not allowed.");
        try { pushStagedFile(stagedItem); } catch (_) {}
      };
      rAny.readAsDataURL(file);
    }

    // Peek file HEADER first (rename-proof). 64KB so OOXML (docx/xlsx) paths are visible.
    try {
      var headBlob = file.slice(0, 65536);
      var rHead = new FileReader();
      rHead.onload = function (e) {
        var u8 = new Uint8Array((e.target && e.target.result) || []);
        routeByMagic(refineMagicWithFileName(sniffMagicFromBytes(u8), name));
      };
      rHead.onerror = function () { routeByMagic(""); };
      rHead.readAsArrayBuffer(headBlob);
    } catch (_) {
      routeByMagic("");
    }
    return true;
  }


  // Hook 1: File Input Selector (<input type="file">) and Attach Button Click Blocking

  try {

    var origInputClick = HTMLInputElement.prototype.click;

    HTMLInputElement.prototype.click = function () {

      if (armed && this.type === "file" && govBlockUpload && isControlActiveForSite(govUploadTargetWebsites)) {

        var isUserAction = true;

        if (typeof navigator !== "undefined" && navigator.userActivation) {

          isUserAction = Boolean(navigator.userActivation.isActive);

        }

        if (isUserAction) {

          showBubble(govUploadWarning || "File uploads and attachments to this AI platform are blocked by corporate policy.", "File Upload Policy", "block");

          return;

        }

      }

      return origInputClick.apply(this, arguments);

    };

  } catch (e) {}



  document.addEventListener("click", function (ev) {

    if (!ev.isTrusted) return;

    if (!armed || !govBlockUpload || !isControlActiveForSite(govUploadTargetWebsites)) return;

    var target = (ev.composedPath && ev.composedPath()[0]) || ev.target;

    if (!target) return;

    if (target.tagName === "INPUT" && target.type === "file") {

      ev.preventDefault();

      ev.stopImmediatePropagation();

      showBubble(govUploadWarning || "File uploads and attachments to this AI platform are blocked by corporate policy.", "File Upload Policy", "block");

      return;

    }

    var btn = target.closest("button, [role='button'], label");

    if (btn) {

      var aria = (btn.getAttribute("aria-label") || "").toLowerCase().trim();

      var title = (btn.getAttribute("title") || "").toLowerCase().trim();

      var isAttachBtn =

        aria === "attach content" || aria === "attach files" || aria === "attach file" ||

        aria === "add content" || aria === "upload file" || aria === "upload files" ||

        aria === "upload image" || aria === "attach image" || aria === "upload" ||

        aria === "add a file to this topic" || aria === "attach" ||

        (aria.indexOf("attach") >= 0 && aria.indexOf("file") >= 0) ||

        (aria.indexOf("upload") >= 0 && (aria.indexOf("file") >= 0 || aria.indexOf("image") >= 0)) ||

        (title.indexOf("attach") >= 0 && title.indexOf("file") >= 0) ||

        (title.indexOf("upload") >= 0 && title.indexOf("file") >= 0) ||

        title === "attach file" || title === "upload file" || title === "attach" ||

        (btn.querySelector && btn.querySelector("input[type='file']") !== null);

      if (isAttachBtn) {

        ev.preventDefault();

        ev.stopImmediatePropagation();

        showBubble(govUploadWarning || "File uploads and attachments to this AI platform are blocked by corporate policy.", "File Upload Policy", "block");

        return;

      }

    }

  }, true);



  // ── Import gate: stage EVERY file before the page receives it ───────────────
  // Files attach normally; verdict is stored. On Send: any Blocked/Redacted file
  // hard-stops the whole Send until removed. Warn files may send with a warning.

  function _gwReadB64(file) {
    return new Promise(function (resolve) {
      try {
        var r = new FileReader();
        r.onload = function (e) {
          var u = String((e.target && e.target.result) || "");
          resolve(u.split(",")[1] || "");
        };
        r.onerror = function () { resolve(""); };
        r.readAsDataURL(file);
      } catch (_) { resolve(""); }
    });
  }

  function _gwWithTimeout(p, ms) {
    return Promise.race([p, new Promise(function (r) { setTimeout(function () { r(null); }, ms); })]);
  }

  function _gwUtf8B64(text) {
    try { return btoa(unescape(encodeURIComponent(text))); } catch (_) { return ""; }
  }

  function _gwDataTransfer(files) {
    var dt = new DataTransfer();
    for (var i = 0; i < files.length; i++) {
      try { dt.items.add(files[i]); } catch (_) { }
    }
    return dt;
  }

  // Import: every file uploads normally (picker / paste / drop).
  // Each file is staged so predict + EXE extract + Guard Rules run in the background;
  // Send FULL-STOPs if any Blocked/Redacted remain (user removes them, then Send again).
  // Warn + Allowed may send with a live warning. Returns false so original event proceeds.
  function gateImportedFiles(fileList, deliver) {
    var files = Array.prototype.slice.call(fileList || []);
    if (!files.length || !armed) return false;
    for (var gi = 0; gi < files.length; gi++) {
      try { inspectAndStageFile(files[gi]); } catch (_) { }
    }
    try { startFileProcessingWatch(); } catch (_) {}
    return false;
  }

  function handleFileInputChange(ev) {

    if (!ev.isTrusted || !armed) return;

    if (ev.target && ev.target.tagName === "INPUT" && ev.target.type === "file") {

      var files = ev.target.files;

      if (!files || files.length === 0) return;

      // Option C: attach is allowed; Send FULL-STOPs when policy/verdict blocks.

      if (files && files.length) {

        var multiCheck = checkMultipleFilesAllowed(files);

        // File type/count checks enforce at Send (Option C), not at attach.
        if (false && !multiCheck.allowed) { /* disabled — block happens at send */ }

        var gwInput = ev.target;
        if (gateImportedFiles(files, function (keep) {
          try { gwInput.files = _gwDataTransfer(keep).files; } catch (_) { }
          if (!keep.length) { try { gwInput.value = ""; } catch (_) { } return; }
          gwInput.dispatchEvent(new Event("input", { bubbles: true }));
          gwInput.dispatchEvent(new Event("change", { bubbles: true }));
        })) {
          ev.stopImmediatePropagation();
          ev.stopPropagation();
          return;
        }

      }

    }

  }
  document.addEventListener("change", handleFileInputChange, true);

  // Hook 1b: file inputs inside Shadow DOM (Gemini, Copilot and other web components).
  // "change" is not a composed event, so the document listener above never sees them.
  var _gwShadowRoots = typeof WeakSet !== "undefined" ? new WeakSet() : null;
  function watchShadowRoot(root) {
    try {
      if (!root || (_gwShadowRoots && _gwShadowRoots.has(root))) return;
      if (_gwShadowRoots) _gwShadowRoots.add(root);
      root.addEventListener("change", handleFileInputChange, true);
    } catch (_) { }
  }
  try {
    var _gwOrigAttachShadow = Element.prototype.attachShadow;
    if (_gwOrigAttachShadow && !_gwOrigAttachShadow.__gwWrapped) {
      var _gwAttachShadow = function () {
        var r = _gwOrigAttachShadow.apply(this, arguments);
        watchShadowRoot(r);
        return r;
      };
      _gwAttachShadow.__gwWrapped = true;
      Element.prototype.attachShadow = _gwAttachShadow;
    }
  } catch (_) { }
  function scanShadowRoots() {
    try {
      var stack = [document], seen = 0;
      while (stack.length && seen < 30000) {
        var root = stack.pop();
        var walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
        var el;
        while ((el = walker.nextNode()) && seen < 30000) {
          seen++;
          if (el.shadowRoot) { watchShadowRoot(el.shadowRoot); stack.push(el.shadowRoot); }
        }
      }
    } catch (_) { }
  }
  [0, 1500, 4000, 10000, 30000].forEach(function (d) { setTimeout(scanShadowRoots, d); });

  // Hook 1c: File System Access API picker (window.showOpenFilePicker) — no <input> involved.
  try {
    if (typeof window.showOpenFilePicker === "function" && !window.showOpenFilePicker.__gwWrapped) {
      var _gwOrigPicker = window.showOpenFilePicker;
      var _gwPicker = function () {
        if (armed && govBlockUpload && isControlActiveForSite(govUploadTargetWebsites)) {
          showBubble(govUploadWarning || "File uploads and attachments to this AI platform are blocked by corporate policy.", "File Upload Policy", "block");
          return Promise.reject(new DOMException("File uploads are blocked by corporate policy.", "AbortError"));
        }
        return _gwOrigPicker.apply(this, arguments).then(function (handles) {
          if (armed && handles && handles.length) {
            var pickedFiles = [];
            for (var pi = 0; pi < handles.length; pi++) {
              pickedFiles.push({ name: (handles[pi] && handles[pi].name) || "" });
            }
            var pickCheck = checkMultipleFilesAllowed(pickedFiles);
            if (!pickCheck.allowed) {
              showBubble(pickCheck.message, pickCheck.rule || "File Extension Policy", "block");
              throw new DOMException(pickCheck.message || "This file type is blocked by corporate policy.", "AbortError");
            }
            for (var hi = 0; hi < handles.length; hi++) {
              try {
                (function (h) {
                  var nm = (h && h.name) || ("attachment_" + Date.now());
                  h.getFile().then(function (f) {
                    inspectAndStageFile(f);
                  }).catch(function () {
                    // Read failed — still stage + VF so file is never missing from predict.
                    try {
                      var bad = {
                        name: nm,
                        size: 0,
                        type: "",
                        text: "",
                        base64: "",
                        timestamp: Date.now(),
                        scan_pending: false,
                        _read_failed: true,
                        extract_ok: false,
                        verdict: "blocked",
                        verdict_rule: "File Verification Failed",
                        verdict_message: "Could not read this file. Not allowed."
                      };
                      pushStagedFile(bad);
                      setFileVerdict(bad, "blocked", "File Verification Failed", "Could not read this file. Not allowed.");
                    } catch (_) {}
                  });
                })(handles[hi]);
              } catch (_) { }
            }
          }
          return handles;
        });
      };
      _gwPicker.__gwWrapped = true;
      window.showOpenFilePicker = _gwPicker;
    }
  } catch (_) { }




  // Hook 2: Drag & Drop Files and Ingestion

  function handleDragOverOrEnter(ev) {

    if (!armed) return;

    var uploadActive = govBlockUpload && isControlActiveForSite(govUploadTargetWebsites);

    var dragDropActive = govBlockDragDrop && isControlActiveForSite(govDragDropTargetWebsites);

    if (uploadActive || dragDropActive) {

      if (ev.dataTransfer) {

        ev.dataTransfer.dropEffect = "none";

      }

      ev.preventDefault();

      ev.stopPropagation();

      ev.stopImmediatePropagation();

    }

  }



  function handleDropBlock(ev) {

    if (!armed || !ev.isTrusted) return;

    var uploadActive = govBlockUpload && isControlActiveForSite(govUploadTargetWebsites);

    var dragDropActive = govBlockDragDrop && isControlActiveForSite(govDragDropTargetWebsites);

    if (dragDropActive) {

      var hasFiles = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files.length > 0;

      var hasItems = ev.dataTransfer && ev.dataTransfer.items && ev.dataTransfer.items.length > 0;

      var dtText = "";

      try { dtText = (ev.dataTransfer && (ev.dataTransfer.getData("text/plain") || ev.dataTransfer.getData("text/uri-list"))) || ""; } catch (_) {}

      if (!hasFiles && !hasItems && !dtText) return;

      ev.preventDefault();

      ev.stopPropagation();

      ev.stopImmediatePropagation();

      var droppedSummary = "";

      if (ev.dataTransfer) {

        var fNames = [];

        if (ev.dataTransfer.files && ev.dataTransfer.files.length) {

          for (var fi = 0; fi < ev.dataTransfer.files.length; fi++) {

            if (ev.dataTransfer.files[fi] && ev.dataTransfer.files[fi].name) {

              fNames.push(ev.dataTransfer.files[fi].name);

            }

          }

        }

        if (!fNames.length && ev.dataTransfer.items && ev.dataTransfer.items.length) {

          for (var ii = 0; ii < ev.dataTransfer.items.length; ii++) {

            var it = ev.dataTransfer.items[ii];

            if (it && it.kind === "file") {

              try {

                var f = typeof it.getAsFile === "function" ? it.getAsFile() : null;

                if (f && f.name) fNames.push(f.name);

              } catch (_) {}

            }

          }

        }

        if (fNames.length) {

          droppedSummary = "Files: " + fNames.join(", ");

        } else if (dtText) {

          droppedSummary = "Text: " + dtText.trim().slice(0, 300);

        } else {

          droppedSummary = "Files / Data";

        }

        ev.dataTransfer.dropEffect = "none";

        try { ev.dataTransfer.clearData(); } catch (_) {}

      }

      showBubble(govDragDropBlockMessage || "File drag and drop is restricted by corporate security policy.", "Drag & Drop Restricted", "block");

      var siteHost = location.hostname || location.host || "website";

      var promptLogText = "--drag drop [DRAG & DROP BLOCKED] -- " + siteHost;

      if (droppedSummary) {

        promptLogText += " (" + droppedSummary + ")";

      }

      window.postMessage({

        source: "gateway-guard-page",

        nonce: guardNonce,

        id: "drag_block_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),

        prompt: promptLogText,

        host: siteHost,

        url: location.href,

        is_blocked: true,

        rule: "Drag & Drop Policy",

        blocked_reason: "Drag & Drop Restricted",

        status: "Blocked (Drag & Drop Restricted)"

      }, "*");

      return;

    }

    if (uploadActive) {

      if (ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files.length) {

        ev.preventDefault();

        ev.stopPropagation();

        ev.stopImmediatePropagation();

        var upNames = [];

        for (var ufi = 0; ufi < ev.dataTransfer.files.length; ufi++) upNames.push(ev.dataTransfer.files[ufi].name);

        if (ev.dataTransfer) {

          ev.dataTransfer.dropEffect = "none";

        }

        try { ev.dataTransfer.clearData(); } catch (_) {}

        var upBlockMsg = govUploadWarning || (upNames.length > 1

          ? ("Files '" + upNames.join("', '") + "' upload to this AI platform is blocked by corporate policy.")

          : (upNames.length === 1 ? ("File '" + upNames[0] + "' upload to this AI platform is blocked by corporate policy.") : "File uploads and attachments to this AI platform are blocked by corporate policy."));

        showBubble(upBlockMsg, "File Upload Policy", "block");

        var upSiteHost = location.hostname || location.host || "website";

        var upLogPrompt = "--drag drop [DRAG & DROP BLOCKED] -- " + upSiteHost + " (Upload: " + (upNames.join(", ") || "Files") + ")";

        window.postMessage({

          source: "gateway-guard-page",

          nonce: guardNonce,

          id: "upload_drop_block_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),

          prompt: upLogPrompt,

          host: upSiteHost,

          url: location.href,

          is_blocked: true,

          rule: "File Upload Policy",

          blocked_reason: "File Upload Policy",

          status: "Blocked (File Upload Policy)"

        }, "*");

        return;

      }

    }

    if (ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files.length) {

      var files = ev.dataTransfer.files;

      var multiDropCheck = checkMultipleFilesAllowed(files);

      // Option C: stage on drop; Send FULL-STOPs on Blocked/Redacted (user removes).
      if (false && !multiDropCheck.allowed) { /* disabled for Option C */ }

      var gwDropTarget = ev.target, gwX = ev.clientX, gwY = ev.clientY;
      if (!gateImportedFiles(files, null)) return; // staged; the real drop goes through untouched
      ev.preventDefault();
      ev.stopPropagation();
      ev.stopImmediatePropagation();
      gateImportedFiles(files, function (keep) {
        if (!keep.length) return;
        try {
          gwDropTarget.dispatchEvent(new DragEvent("drop", {
            bubbles: true, cancelable: true, composed: true, clientX: gwX, clientY: gwY,
            dataTransfer: _gwDataTransfer(keep)
          }));
        } catch (_) { }
      });
      return;

    }

  }



  window.addEventListener("dragenter", handleDragOverOrEnter, true);

  document.addEventListener("dragenter", handleDragOverOrEnter, true);

  window.addEventListener("dragover", handleDragOverOrEnter, true);

  document.addEventListener("dragover", handleDragOverOrEnter, true);

  window.addEventListener("drop", handleDropBlock, true);

  document.addEventListener("drop", handleDropBlock, true);



  function clipboardPolicyActive() {

    return armed && govBlockClipboard && isControlActiveForSite(govClipboardTargetWebsites || govTargetWebsites);

  }



  function postDebouncedClipboardLog(data) {
    // Every copy/paste block attempt must log (unique id per call — no 1.5s skip).
    var now = Date.now();
    window.postMessage({
      source: "gateway-guard-page",
      nonce: guardNonce,
      id: data.id || ("clip_block_" + now.toString(36) + "_" + Math.random().toString(36).slice(2)),
      eval_id: "clip_" + now.toString(36) + "_" + Math.random().toString(36).slice(2),
      prompt: data.prompt,
      host: location.hostname,
      url: location.href,
      is_blocked: true,
      rule: "Clipboard Policy",
      blocked_reason: data.blocked_reason || "Clipboard Policy",
      status: data.status || ("Blocked (" + (data.blocked_reason || "Clipboard Policy") + ")")
    }, "*");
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



      var prevVal = isInput ? activeEl.value : "";
      var prevNodes = isInput ? null : Array.prototype.map.call(activeEl.childNodes, function (n) { return n.cloneNode(true); });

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

                    if (typeof activeEl.replaceChildren === "function") activeEl.replaceChildren.apply(activeEl, prevNodes.map(function (n) { return n.cloneNode(true); }));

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



  // Hook 3: Clipboard Paste (Ctrl+V Screenshots, Files & Sensitive Text Shielding)

  function handlePasteEvent(ev) {

    if (!armed) return;

    if (clipboardPolicyActive()) {

      ev.preventDefault();

      ev.stopPropagation();

      ev.stopImmediatePropagation();

      enforceActiveElementRollback();



      // Do not show clipboard bubble when screenshot shield is already visible

      var screenshotShieldActive = !!(document.getElementById("yp-screenshot-shield") || document.getElementById("yp-blur-curtain"));

      var pastedSnippet = "";

      try {

        if (ev.clipboardData) {

          pastedSnippet = ev.clipboardData.getData("text/plain") || "";

          try {

            ev.clipboardData.getData = function () { return ""; };

          } catch (_) {}

          try {

            Object.defineProperty(ev, "clipboardData", {

              get: function () {

                return {

                  getData: function () { return ""; },

                  clearData: function () {},

                  setData: function () {},

                  items: [],

                  files: [],

                  types: []

                };

              },

              configurable: true

            });

          } catch (_) {}

        }

      } catch (e) {}



      if (!screenshotShieldActive) {

        showBubble(govClipboardBlockMessage || "Clipboard pasting into this AI tool is restricted by corporate security policy.", "Clipboard Paste Restricted", "block");

      }

      var promptLogText = "--copy paste [CLIPBOARD PASTE] -- " + (pastedSnippet && pastedSnippet.trim() ? pastedSnippet.trim().slice(0, 1000) : (location.hostname || "Clipboard Data"));

      postDebouncedClipboardLog({

        id: "paste_block_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),

        prompt: promptLogText,

        blocked_reason: "Clipboard Paste Restricted",

        status: "Blocked (Clipboard Paste Restricted)"

      });

      return;

    }

    var cd = ev.clipboardData;

    if (!cd) return;



    // Master upload block on pasting files / images / screenshots

    if (govBlockUpload && isControlActiveForSite(govUploadTargetWebsites)) {

      if (cd.files && cd.files.length > 0) {

        ev.preventDefault();

        ev.stopPropagation();

        ev.stopImmediatePropagation();

        showBubble(govUploadWarning || "File uploads and image pasting are blocked by corporate policy.", "File Upload Policy", "block");

        return;

      }

      if (cd.items && cd.items.length) {

        for (var pki = 0; pki < cd.items.length; pki++) {

          if (cd.items[pki].kind === "file") {

            ev.preventDefault();

            ev.stopPropagation();

            ev.stopImmediatePropagation();

            showBubble(govUploadWarning || "File uploads and image pasting are blocked by corporate policy.", "File Upload Policy", "block");

            return;

          }

        }

      }

    }



    // 1. Files & Screenshots inspection (files list OR items-only pastes, e.g. images)
    var pasteFiles = [];
    try {
      if (cd.files && cd.files.length) {
        pasteFiles = Array.prototype.slice.call(cd.files);
      } else if (cd.items && cd.items.length) {
        for (var pfi = 0; pfi < cd.items.length; pfi++) {
          if (cd.items[pfi] && cd.items[pfi].kind === "file") {
            try {
              var asFile = cd.items[pfi].getAsFile && cd.items[pfi].getAsFile();
              if (asFile) pasteFiles.push(asFile);
            } catch (_) {}
          }
        }
      }
    } catch (_) { pasteFiles = []; }

    if (ev.isTrusted && pasteFiles.length) {

      // Option C: stage on paste; enforce Blocked/Redacted on Send (FULL STOP, user removes).
      if (!gateImportedFiles(pasteFiles, null)) return; // staged; the real paste goes through untouched
      return;

    }

    // 2. Sensitive Text Paste Shield (Blocks secret credentials directly on Ctrl+V paste)

    try {

      var pastedText = cd.getData("text/plain");

      if (pastedText && pastedText.length > 5) {

        var pasteDecision = evaluateClientRules(pastedText, []);

        if (pasteDecision && pasteDecision.blocked) {

          ev.preventDefault();

          ev.stopPropagation();

          ev.stopImmediatePropagation();

          showBubble(pasteDecision.message, pasteDecision.rule, "block");

          window.postMessage({

            source: "gateway-guard-page",

            nonce: guardNonce,

            id: "paste_log_" + Date.now().toString(36),

            prompt: "--copy paste [CLIPBOARD PASTE] -- " + pastedText.slice(0, 500),

            host: location.hostname,

            url: location.href,

            is_blocked: true,

            rule: pasteDecision.rule || "Clipboard Policy",

            blocked_reason: pasteDecision.rule || "Clipboard Policy",

            status: "Blocked (Clipboard Policy)"

          }, "*");

          return;

        }

      }

    } catch (pasteErr) { }

  }



  function handleBeforeInputClipboardHook(ev) {

    var inputType = (ev.inputType || "").toLowerCase();

    if (inputType === "insertfromdrop") {

      // Text dropped into an editor is a drag & drop action, governed by the Drag & Drop policy.

      if (!armed || !govBlockDragDrop || !isControlActiveForSite(govDragDropTargetWebsites)) return;

      ev.preventDefault();

      ev.stopPropagation();

      ev.stopImmediatePropagation();

      showBubble(govDragDropBlockMessage || "File drag and drop is restricted by corporate security policy.", "Drag & Drop Restricted", "block");

      var dropHost = location.hostname || location.host || "website";

      window.postMessage({

        source: "gateway-guard-page",

        nonce: guardNonce,

        id: "drag_block_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),

        prompt: "--drag drop [DRAG & DROP BLOCKED] -- " + dropHost + " (text drop)",

        host: dropHost,

        url: location.href,

        is_blocked: true,

        rule: "Drag & Drop Policy",

        blocked_reason: "Drag & Drop Restricted",

        status: "Blocked (Drag & Drop Restricted)"

      }, "*");

      return;

    }

    if (!clipboardPolicyActive()) return;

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



      var screenshotShieldActive = !!(document.getElementById("yp-screenshot-shield") || document.getElementById("yp-blur-curtain"));

      if (!screenshotShieldActive) {

        showBubble(govClipboardBlockMessage || "Clipboard pasting into this AI tool is restricted by corporate security policy.", "Clipboard Paste Restricted", "block");

      }



      var pastedSnippet = "";

      try {

        if (ev.dataTransfer) {

          pastedSnippet = ev.dataTransfer.getData("text/plain") || "";

        } else if (ev.data) {

          pastedSnippet = String(ev.data);

        }

      } catch (_) {}



      var promptLogText = "--copy paste [CLIPBOARD PASTE] -- " + (pastedSnippet && pastedSnippet.trim() ? pastedSnippet.trim().slice(0, 1000) : (location.hostname || "Clipboard Data"));

      postDebouncedClipboardLog({

        id: "paste_beforeinput_" + Date.now().toString(36),

        prompt: promptLogText,

        blocked_reason: "Clipboard Paste Restricted",

        status: "Blocked (Clipboard Paste Restricted)"

      });

    }

  }



  function handleCopyEvent(ev) {

    if (!clipboardPolicyActive()) return;

    var copiedSnippet = "";

    try {

      var sel = window.getSelection();

      if (sel) copiedSnippet = sel.toString().trim();

      if (!copiedSnippet && document.activeElement) {

        var el = document.activeElement;

        if (typeof el.selectionStart === "number" && typeof el.selectionEnd === "number" && el.selectionEnd > el.selectionStart) {

          copiedSnippet = (el.value || "").slice(el.selectionStart, el.selectionEnd).trim();

        }

      }

    } catch (_) {}

    try {

      ev.preventDefault();

      ev.stopPropagation();

      ev.stopImmediatePropagation();

    } catch (_) {}

    if (ev.clipboardData) {

      try {

        ev.clipboardData.clearData();

        ev.clipboardData.setData("text/plain", govClipboardBlockMessage || "[Clipboard copying from this AI tool is restricted by corporate security policy.]");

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

      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {

        navigator.clipboard.writeText("").catch(function () {});

      }

    } catch (_) {}

    var screenshotShieldActive = !!(document.getElementById("yp-screenshot-shield") || document.getElementById("yp-blur-curtain"));

    if (!screenshotShieldActive) {

      showBubble(govClipboardBlockMessage || "Clipboard copying from this AI tool is restricted by corporate security policy.", "Clipboard Copy Restricted", "block");

    }

    var copyLogPrompt = "--copy paste [CLIPBOARD COPY] -- " + (copiedSnippet ? copiedSnippet.slice(0, 1000) : (location.hostname || "Clipboard Data"));

    postDebouncedClipboardLog({

      id: "copy_block_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),

      prompt: copyLogPrompt,

      blocked_reason: "Clipboard Copy Restricted",

      status: "Blocked (Clipboard Copy Restricted)"

    });

  }



  function handleClipboardKeyHook(e) {

    if (!clipboardPolicyActive()) return;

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

        try {

          if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {

            navigator.clipboard.writeText("").catch(function () {});

          }

        } catch (_) {}

      }

      var screenshotShieldActive = !!(document.getElementById("yp-screenshot-shield") || document.getElementById("yp-blur-curtain"));

      if (!screenshotShieldActive) {

        var actionLabel = isCopy ? "Clipboard Copy Restricted" : "Clipboard Paste Restricted";

        var defaultMsg = isCopy

          ? "Clipboard copying from this AI tool is restricted by corporate security policy."

          : "Clipboard pasting into this AI tool is restricted by corporate security policy.";

        showBubble(govClipboardBlockMessage || defaultMsg, actionLabel, "block");

      }

      var clipData = "";

      if (isCopy) {

        try {

          var selK = window.getSelection();

          if (selK) clipData = selK.toString().trim();

          if (!clipData && document.activeElement && typeof document.activeElement.selectionStart === "number") {

            clipData = (document.activeElement.value || "").slice(document.activeElement.selectionStart, document.activeElement.selectionEnd).trim();

          }

        } catch (_) {}

      }

      var logPrompt = isCopy

        ? ("--copy paste [CLIPBOARD COPY] -- " + (clipData ? clipData.slice(0, 1000) : (location.hostname || "Clipboard Data")))

        : ("--copy paste [CLIPBOARD PASTE] -- " + (location.hostname || "Clipboard Data"));

      postDebouncedClipboardLog({

        id: "clip_key_block_" + Date.now().toString(36),

        prompt: logPrompt,

        blocked_reason: isCopy ? "Clipboard Copy Restricted" : "Clipboard Paste Restricted",

        status: "Blocked (" + (isCopy ? "Clipboard Copy Restricted" : "Clipboard Paste Restricted") + ")"

      });

    }

  }



  // Prevent right-click copy on selected text

  function handleContextMenuCopyHook(ev) {

    if (!clipboardPolicyActive()) return;

    try {

      var sel = window.getSelection();

      var selectedText = sel ? sel.toString().trim() : "";

      if (selectedText.length > 0) {

        if (ev && ev.preventDefault) ev.preventDefault();

        if (sel.removeAllRanges) sel.removeAllRanges();

        if (sel.empty) sel.empty();

        var screenshotShieldActive = !!(document.getElementById("yp-screenshot-shield") || document.getElementById("yp-blur-curtain"));

        if (!screenshotShieldActive) {

          showBubble(govClipboardBlockMessage || "Clipboard copying from this AI tool is restricted by corporate security policy.", "Clipboard Copy Restricted", "block");

        }

        var copyCtxPrompt = "--copy paste [CLIPBOARD COPY] -- " + selectedText.slice(0, 1000);

        postDebouncedClipboardLog({

          id: "copy_context_block_" + Date.now().toString(36),

          prompt: copyCtxPrompt,

          blocked_reason: "Clipboard Copy Restricted",

          status: "Blocked (Clipboard Copy Restricted)"

        });

      }

    } catch (_) {}

  }



  // Prevent mouse text selection of AI responses when clipboard policy is active

  function handleSelectStartHook(ev) {

    if (!clipboardPolicyActive()) return;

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



  ["beforepaste", "paste"].forEach(function (t) {

    window.addEventListener(t, handlePasteEvent, true);

    document.addEventListener(t, handlePasteEvent, true);

  });

  ["beforecopy", "copy", "cut", "beforecut"].forEach(function (t) {

    window.addEventListener(t, handleCopyEvent, true);

    document.addEventListener(t, handleCopyEvent, true);

  });

  ["beforeinput"].forEach(function (t) {

    window.addEventListener(t, handleBeforeInputClipboardHook, true);

    document.addEventListener(t, handleBeforeInputClipboardHook, true);

  });

  window.addEventListener("keydown", handleClipboardKeyHook, true);

  document.addEventListener("keydown", handleClipboardKeyHook, true);

  window.addEventListener("contextmenu", handleContextMenuCopyHook, true);

  document.addEventListener("contextmenu", handleContextMenuCopyHook, true);

  document.addEventListener("selectstart", handleSelectStartHook, true);



  // Intercept clicks / mousedown / pointerdown on AI "Copy" and "Copy code" buttons

  function handleCopyButtonAction(ev) {

    if (!clipboardPolicyActive()) return;

    var target = (ev.composedPath && ev.composedPath()[0]) || ev.target;

    if (!target) return;

    var el = (target && target.closest)

      ? target.closest("button, [role='button'], a, [aria-label*='copy' i], [title*='copy' i], [data-testid*='copy' i], [class*='copy' i], [id*='copy' i], [data-tooltip*='copy' i]")

      : null;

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

    var aria = ((el.getAttribute && el.getAttribute("aria-label")) || "").toLowerCase();

    var title = ((el.getAttribute && el.getAttribute("title")) || "").toLowerCase();

    var testid = ((el.getAttribute && el.getAttribute("data-testid")) || "").toLowerCase();

    var text = (el.innerText || el.textContent || "").toLowerCase().trim();

    var tooltip = ((el.getAttribute && el.getAttribute("data-tooltip")) || (el.getAttribute && el.getAttribute("data-tooltip-id")) || (el.getAttribute && el.getAttribute("mattooltip")) || "").toLowerCase();

    var biId = ((el.getAttribute && el.getAttribute("data-bi-id")) || "").toLowerCase();

    var className = String(el.className || "").toLowerCase();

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

        var sel = window.getSelection();

        if (sel) {

          if (sel.removeAllRanges) sel.removeAllRanges();

          if (sel.empty) sel.empty();

        }

      } catch (_) {}

      try {

        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {

          navigator.clipboard.writeText("").catch(function () {});

        }

      } catch (_) {}

      var screenshotShieldActive = !!(document.getElementById("yp-screenshot-shield") || document.getElementById("yp-blur-curtain"));

      if (!screenshotShieldActive) {

        showBubble(govClipboardBlockMessage || "Clipboard copying from this AI tool is restricted by corporate security policy.", "Clipboard Copy Restricted", "block");

      }

      var codeSnippet = "";

      try {

        var codeBlock = el.closest("pre, .code-block, div") || el.parentElement;

        if (codeBlock) {

          codeSnippet = (codeBlock.innerText || codeBlock.textContent || "").trim();

        }

      } catch (_) {}

      var copyBtnPrompt = "--copy paste [CLIPBOARD COPY] -- " + (codeSnippet ? codeSnippet.slice(0, 1000) : (location.hostname || "Clipboard Data"));

      postDebouncedClipboardLog({

        id: "copy_btn_block_" + Date.now().toString(36),

        prompt: copyBtnPrompt,

        blocked_reason: "Clipboard Copy Restricted",

        status: "Blocked (Clipboard Copy Restricted)"

      });

    }

  }



  ["pointerdown", "mousedown", "click"].forEach(function (evt) {

    document.addEventListener(evt, handleCopyButtonAction, true);

    window.addEventListener(evt, handleCopyButtonAction, true);

  });



  // Deep prototype & instance hooks for Navigator.clipboard (writeText, write, readText, read)

  function hookClipboardTarget(target) {

    if (!target) return;

    ["write", "writeText"].forEach(function (method) {

      try {

        var orig = target[method];

        if (typeof orig === "function" && !orig.__yp_hooked) {

          var hooked = function () {

            if (clipboardPolicyActive()) {

              var screenshotShieldActive = !!(document.getElementById("yp-screenshot-shield") || document.getElementById("yp-blur-curtain"));

              if (!screenshotShieldActive) {

                showBubble(govClipboardBlockMessage || "Clipboard copying from this AI tool is restricted by corporate security policy.", "Clipboard Copy Restricted", "block");

              }

              var apiText = (arguments[0] && typeof arguments[0] === "string") ? arguments[0].trim() : "";

              var copyApiPrompt = "--copy paste [CLIPBOARD COPY] -- " + (apiText ? apiText.slice(0, 1000) : (location.hostname || "Clipboard Data"));

              postDebouncedClipboardLog({

                id: "copy_api_block_" + Date.now().toString(36),

                prompt: copyApiPrompt,

                blocked_reason: "Clipboard Copy Restricted",

                status: "Blocked (Clipboard Copy Restricted)"

              });

              return Promise.resolve();

            }

            return orig.apply(this, arguments);

          };

          hooked.__yp_hooked = true;

          try { target[method] = hooked; } catch (_) {}

          try {

            Object.defineProperty(target, method, {

              value: hooked,

              writable: true,

              configurable: true,

              enumerable: true

            });

          } catch (_) {}

        }

      } catch (_) {}

    });



    ["read", "readText"].forEach(function (method) {

      try {

        var orig = target[method];

        if (typeof orig === "function" && !orig.__yp_hooked) {

          var hooked = function () {

            if (clipboardPolicyActive()) {

              var screenshotShieldActive = !!(document.getElementById("yp-screenshot-shield") || document.getElementById("yp-blur-curtain"));

              if (!screenshotShieldActive) {

                showBubble(govClipboardBlockMessage || "Clipboard pasting into this AI tool is restricted by corporate security policy.", "Clipboard Paste Restricted", "block");

              }

              postDebouncedClipboardLog({

                id: "paste_api_block_" + Date.now().toString(36),

                prompt: "--copy paste [CLIPBOARD PASTE API]",

                blocked_reason: "Clipboard Paste Restricted",

                status: "Blocked (Clipboard Paste Restricted)"

              });

              if (method === "readText") return Promise.resolve("");

              if (method === "read") return Promise.resolve([]);

              return Promise.resolve();

            }

            return orig.apply(this, arguments);

          };

          hooked.__yp_hooked = true;

          try { target[method] = hooked; } catch (_) {}

          try {

            Object.defineProperty(target, method, {

              value: hooked,

              writable: true,

              configurable: true,

              enumerable: true

            });

          } catch (_) {}

        }

      } catch (_) {}

    });

  }



  try {

    if (typeof Clipboard !== "undefined" && Clipboard.prototype) {

      hookClipboardTarget(Clipboard.prototype);

    }

  } catch (_) {}

  try {

    if (typeof navigator !== "undefined" && navigator.clipboard) {

      hookClipboardTarget(navigator.clipboard);

    }

  } catch (_) {}

  // Voice & Speech Recognition Interceptor (Web Speech API)
  try {
    var SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (typeof SpeechRec === "function" && !SpeechRec.__yp_hooked) {
      var OrigSpeechRec = SpeechRec;
      var HookedSpeechRec = function () {
        var rec = new OrigSpeechRec();
        var origOnResult = null;
        try {
          Object.defineProperty(rec, "onresult", {
            get: function () { return origOnResult; },
            set: function (fn) {
              origOnResult = fn;
              if (typeof fn !== "function") return;
              rec._wrappedOnResult = function (event) {
                try {
                  if (event && event.results) {
                    var transcript = "";
                    for (var i = event.resultIndex || 0; i < event.results.length; i++) {
                      if (event.results[i] && event.results[i][0] && event.results[i][0].transcript) {
                        transcript += event.results[i][0].transcript + " ";
                      }
                    }
                    transcript = transcript.trim();
                    if (transcript.length >= 2) {
                      var dec = evaluateClientRules(transcript, null);
                      if (dec && dec.blocked) {
                        showBubble(dec.message || ("Voice input blocked by policy: " + (dec.rule_name || dec.rule)), dec.rule_name || dec.rule, "block");
                        try { rec.stop(); } catch (_) {}
                        return;
                      }
                    }
                  }
                } catch (_) {}
                return fn.apply(this, arguments);
              };
            }
          });
        } catch (_) {}
        return rec;
      };
      HookedSpeechRec.prototype = OrigSpeechRec.prototype;
      HookedSpeechRec.__yp_hooked = true;
      if (window.SpeechRecognition) window.SpeechRecognition = HookedSpeechRec;
      if (window.webkitSpeechRecognition) window.webkitSpeechRecognition = HookedSpeechRec;
    }
  } catch (_) {}



  // Deep hook document.execCommand for legacy copy/cut/paste

  function hookExecCommandTarget(target) {

    if (!target) return;

    try {

      var origExec = target.execCommand;

      if (typeof origExec === "function" && !origExec.__yp_hooked) {

        var hookedExec = function (command) {

          var normalized = String(command || "").toLowerCase();

          if (clipboardPolicyActive() && (normalized === "paste" || normalized === "copy" || normalized === "cut")) {

            var actionLabel = normalized === "paste" ? "Clipboard Paste Restricted" : "Clipboard Copy Restricted";

            showBubble(govClipboardBlockMessage || "Clipboard copy-paste on this AI tool is restricted by corporate security policy.", actionLabel, "block");

            return false;

          }

          return origExec.apply(this, arguments);

        };

        hookedExec.__yp_hooked = true;

        try { target.execCommand = hookedExec; } catch (_) {}

        try {

          Object.defineProperty(target, "execCommand", {

            value: hookedExec,

            writable: true,

            configurable: true,

            enumerable: true

          });

        } catch (_) {}

      }

    } catch (_) {}



    try {

      var origQuery = target.queryCommandEnabled;

      if (typeof origQuery === "function" && !origQuery.__yp_hooked) {

        var hookedQuery = function (cmd) {

          var normalized = String(cmd || "").toLowerCase();

          if (clipboardPolicyActive() && (normalized === "paste" || normalized === "copy" || normalized === "cut")) {

            return false;

          }

          return origQuery.apply(this, arguments);

        };

        hookedQuery.__yp_hooked = true;

        try { target.queryCommandEnabled = hookedQuery; } catch (_) {}

      }

    } catch (_) {}

  }



  try {

    if (typeof Document !== "undefined" && Document.prototype) {

      hookExecCommandTarget(Document.prototype);

    }

  } catch (_) {}

  hookExecCommandTarget(document);



  // Hook 4: File Downloads & Exports Restriction

  var _DL_FILE_RE = /\.(pdf|csv|xlsx?|docx?|pptx?|txt|md|rtf|zip|tar|gz|tgz|7z|rar|json|xml|py|js|ts|ipynb|sql|ya?ml|html?)(\?.*|#.*)?$/i;

  function _isDownloadHref(href) {

    href = String(href || "").toLowerCase();

    return href.indexOf("blob:") === 0 || href.indexOf("data:") === 0 || _DL_FILE_RE.test(href);

  }

  document.addEventListener("click", function (ev) {

    if (!armed || !govBlockDownload || !isControlActiveForSite(govDownloadTargetWebsites)) return;

    var target = (ev.composedPath && ev.composedPath()[0]) || ev.target;

    var el = (target && target.closest) ? target.closest("a, button, [role='button']") : null;

    if (!el) return;

    var href = (el.getAttribute("href") || "").toLowerCase();

    var downloadAttr = el.getAttribute("download");

    var label = (el.getAttribute("aria-label") || "").toLowerCase();

    var title = (el.getAttribute("title") || "").toLowerCase();

    var text = (el.innerText || el.textContent || "").toLowerCase();



    var isDownload = (downloadAttr !== null) ||

      Boolean(href && _isDownloadHref(href)) ||

      Boolean(label && (label.includes("download") || label.includes("export") || label.includes("save as"))) ||

      Boolean(title && (title.includes("download") || title.includes("export"))) ||

      Boolean(text && text.length < 35 && (text.includes("download") || text.includes("export") || text.includes("save code") || text.includes("export chat")));



    if (isDownload) {

      ev.preventDefault();

      ev.stopImmediatePropagation();

      showBubble(govDownloadBlockMessage || govBlockMessage || "Downloading files, artifacts, and exports from this AI tool is restricted by corporate security policy.", "Download Policy", "block");

      var siteHost = location.hostname || location.host || "website";

      var dlDesc = href || label || title || text || "download";

      try { dlDesc = dlDesc.replace(/^.*[\\/]/, "").trim(); } catch (_) {}

      var promptText = "--download [DOWNLOAD BLOCKED] -- " + siteHost + (dlDesc ? (" (" + dlDesc.slice(0, 50) + ")") : "");

      window.postMessage({

        source: "gateway-guard-page",

        nonce: guardNonce,

        id: "dl_block_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),

        prompt: promptText,

        host: siteHost,

        url: location.href,

        is_blocked: true,

        rule: "Download Policy",

        blocked_reason: "Download Policy",

        status: "Blocked (Download Policy)"

      }, "*");

    }

  }, true);



  try {

    var origAnchorClick = HTMLAnchorElement.prototype.click;

    HTMLAnchorElement.prototype.click = function () {

      if (armed && govBlockDownload && isControlActiveForSite(govDownloadTargetWebsites)) {

        var href = (this.getAttribute("href") || "").toLowerCase();

        var hasDl = this.hasAttribute("download");

        if (hasDl || _isDownloadHref(href)) {

          showBubble(govDownloadBlockMessage || govBlockMessage || "File download was blocked by corporate data governance policy.", "Download Policy", "block");

          var siteHost = location.hostname || location.host || "website";

          var dlDesc = this.getAttribute("download") || href || "file";

          try { dlDesc = dlDesc.replace(/^.*[\\/]/, "").trim(); } catch (_) {}

          var promptText = "--download [DOWNLOAD BLOCKED] -- " + siteHost + (dlDesc ? (" (" + dlDesc.slice(0, 50) + ")") : "");

          window.postMessage({

            source: "gateway-guard-page",

            nonce: guardNonce,

            id: "dl_block_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),

            prompt: promptText,

            host: siteHost,

            url: location.href,

            is_blocked: true,

            rule: "Download Policy",

            blocked_reason: "Download Policy",

            status: "Blocked (Download Policy)"

          }, "*");

          return;

        }

      }

      return origAnchorClick.apply(this, arguments);

    };

  } catch (e) {}



  // --- 3. SEND INTERCEPTION (Enter Key & Send Button) ---



    function queryDOMAttachmentPillNames() {
    var names = [];
    try {
      var composerSels = "input-area, input-area-v2, div[class*='input-area' i], rich-textarea, form[class*='composer' i], div[data-testid*='composer' i], div[class*='chat-input' i], div[class*='input-container' i], copilot-composer, cib-action-bar, fieldset, form";
      var composerArea = null;
      try {
        var areas = (typeof querySelectorAllDeep === "function")
          ? querySelectorAllDeep(composerSels)
          : document.querySelectorAll(composerSels);
        composerArea = areas && areas.length ? areas[0] : null;
      } catch (_) {
        composerArea = document.querySelector(composerSels);
      }
      if (!composerArea) return names;
      var pillSel = "uploader-file-card, file-chip, mat-chip, div[class*='file-card' i], div[class*='file-pill' i], [data-testid*='attachment' i], [data-testid*='file' i], [class*='attachment' i], [class*='file-preview' i], [class*='upload' i], [class*='file-item' i], [aria-label*='attachment' i], [aria-label*='file' i], li[class*='file' i], div[class*='badge' i], div[class*='chip' i]";
      var pillEls = [];
      try {
        if (typeof querySelectorAllDeep === "function") {
          // Deep query from document, then filter to composer subtree.
          var allPills = querySelectorAllDeep(pillSel);
          for (var ap = 0; ap < allPills.length; ap++) {
            if (composerArea.contains && composerArea.contains(allPills[ap])) pillEls.push(allPills[ap]);
            else if (allPills[ap].closest && allPills[ap].closest(composerSels)) pillEls.push(allPills[ap]);
          }
        } else {
          pillEls = Array.prototype.slice.call(composerArea.querySelectorAll(pillSel));
        }
      } catch (_) {
        try { pillEls = Array.prototype.slice.call(composerArea.querySelectorAll(pillSel)); } catch (_2) { pillEls = []; }
      }
      for (var p = 0; p < pillEls.length; p++) {
        var el = pillEls[p];
        if (el.closest && el.closest("user-query, model-response, [class*='conversation' i], [class*='history' i], [class*='chat-history' i], [class*='message' i], [class*='turn' i]")) continue;
        // Composer menus / popovers (ChatGPT "+" menu: "…log in to use…") are not attachment chips.
        // Their ellipsis text was read as a filename ("use…create") and wiped every staged file.
        if (el.closest && el.closest("[role='menu'], [role='listbox'], [role='dialog'], [data-radix-popper-content-wrapper], [role='menuitem']")) continue;
        var txt = (el.textContent || "").toLowerCase().trim();
        if (/\.{2,}|\u2026/.test(txt)) txt = "";
        var title = (el.getAttribute("title") || "").toLowerCase().trim();
        var aria = (el.getAttribute("aria-label") || "").toLowerCase().trim();
        if (txt && txt.length < 250) names.push(txt);
        if (title && title.length < 250) names.push(title);
        if (aria && aria.length < 250) names.push(aria);
      }
    } catch (_) {}
    return names;
  }

  // Gemini/DeepSeek often hide chips in shadow DOM — empty/noisy pill query must NOT wipe
  // staging (that caused Prompt Logs caption-only Allowed: "jhgfdas" without README).
  var _attachmentPillsEverSeen = false;

  function snapshotStagedFilesForSend() {
    try {
      return (stagedFiles || []).filter(function (f) { return f && f.name; }).slice();
    } catch (_) {
      return [];
    }
  }

  function restoreStagedSnapshot(snap) {
    if (!snap || !snap.length) return;
    try {
      for (var i = 0; i < snap.length; i++) {
        var s = snap[i];
        if (!s || !s.name) continue;
        if (!_stagedByName(s.name, s.size)) {
          pushStagedFile(s);
        }
      }
    } catch (_) {}
  }

  /** Files for Send/log on Gemini/DeepSeek — never lose staging to a bad reconcile. */
  function filesForHardGuardSend() {
    var snap = snapshotStagedFilesForSend();
    try { reconcileStagedFilesWithDOM(); } catch (_) {}
    var merged = [];
    try { merged = mergeStagedAndDomFiles(); } catch (_) { merged = []; }
    if (merged && merged.length) return merged;
    if (snap.length) {
      restoreStagedSnapshot(snap);
      return snap;
    }
    try {
      return (stagedFiles || []).filter(function (f) { return f && f.name; }).slice();
    } catch (_) {
      return [];
    }
  }

  function reconcileStagedFilesWithDOM(force) {
    if (!stagedFiles || stagedFiles.length === 0) return;
    // Gemini/DeepSeek: still drop GHOST hard files when readable pills prove they are gone
    // (Document 3.pdf stuck after chip removed was locking every later Send).
    if (typeof isHardGuardChatHost === "function" && isHardGuardChatHost()) {
      try { pruneDetachedBlockedStaged(); } catch (_) {}
      try {
        var hgPills = (queryDOMAttachmentPillNames() || []).map(_normMatchText);
        var hgFileish = hgPills.filter(function (pt) { return pt && /\.[a-z0-9]{1,8}\b/i.test(pt); });
        if (hgFileish.length) {
          _attachmentPillsEverSeen = true;
          var hgBefore = stagedFiles.length;
          var hgBeforeNames = stagedFiles.map(function (x) { return x && x.name; });
          stagedFiles = stagedFiles.filter(function (sf) {
            if (!sf || !sf.name) return false;
            var hv = String(sf.verdict || sf._prev_verdict || "").toLowerCase();
            if (hv === "blocked" || hv === "redacted" || sf.is_blocked) {
              return _blockedStagedStillAttached(sf);
            }
            var names = _stagedNameList(sf);
            for (var hi = 0; hi < names.length; hi++) {
              if (_nameMatchesPill(names[hi], hgFileish)) return true;
            }
            if (sf.scan_pending && (Date.now() - (sf.timestamp || 0) < _CHIP_GRACE_MS)) return true;
            return _softStagedStillAttached(sf);
          });
          if (stagedFiles.length !== hgBefore) {
            _ypTrace("reconcile dropped (hard-guard host)", { before: hgBeforeNames, after: stagedFiles.map(function (x) { return x && x.name; }), pills: hgFileish });
            clearDecisionCaches();
            try { scheduleComposerSendLockSync(); } catch (_) {}
          }
        }
      } catch (_) {}
      return;
    }
    var pillTexts = queryDOMAttachmentPillNames().map(_normMatchText);
    var now = Date.now();
    if (pillTexts.length === 0) {
      // Chips not readable → keep staging. Only clear when force + pills were seen before.
      if (_attachmentPillsEverSeen && force) {
        var hasInputs = false;
        try {
          var finputs = querySelectorAllDeep("input[type='file']");
          for (var i = 0; i < finputs.length; i++) {
            if (finputs[i].files && finputs[i].files.length > 0) hasInputs = true;
          }
        } catch (_) {}
        if (!hasInputs) {
          var before = stagedFiles.length;
          // Composer has no readable chips and no file inputs — clear staging (incl. hard ghosts).
          stagedFiles = stagedFiles.filter(function (sf) {
            if (!sf || !sf.name) return false;
            if (sf.scan_pending && !sf.verdict && (now - (sf.timestamp || 0) < _CHIP_GRACE_MS)) return true;
            return false;
          });
          if (stagedFiles.length !== before) {
            clearDecisionCaches();
            _compositionSig = compositionSignature();
            try { scheduleComposerSendLockSync(); } catch (_) {}
          }
        }
      }
      return;
    }
    // Only trust pills that look like filenames (have an extension or match a staged stem).
    // Generic mat-chip / "upload" noise must not wipe real staged files.
    var fileishPills = pillTexts.filter(function (pt) {
      if (!pt) return false;
      if (/\.[a-z0-9]{1,8}\b/i.test(pt)) return true;
      for (var si = 0; si < stagedFiles.length; si++) {
        var sn = stagedFiles[si] && stagedFiles[si].name;
        if (!sn) continue;
        var bn = String(sn).toLowerCase().split("/").pop().split("\\").pop();
        var stem = bn.replace(/\.[a-z0-9]{1,8}$/i, "");
        if (stem.length >= 3 && pt.indexOf(stem.slice(0, Math.min(stem.length, 12))) >= 0) return true;
      }
      return false;
    });
    if (!fileishPills.length) return; // noise chips only — keep staging
    _attachmentPillsEverSeen = true;
    fileishPills = fileishPills.concat(fileishPills.map(function (pt) {
      return pt.replace(/(?:\s*\(\d[\d-]*\)|_\d[\d-]*_)(?=\.[a-z0-9]{1,8}\b)/gi, "");
    }));
    var beforeN = stagedFiles.length;
    var beforeNames = stagedFiles.map(function (x) { return x && x.name; });
    stagedFiles = stagedFiles.filter(function (sf) {
      if (!sf || !sf.name) return false;
      var hvKeep = String(sf.verdict || sf._prev_verdict || "").toLowerCase();
      // Block/Redact: keep only while still attached (ghost PDF must not lock later Sends).
      if (hvKeep === "blocked" || hvKeep === "redacted" || sf.is_blocked) {
        return _blockedStagedStillAttached(sf);
      }
      if (sf.scan_pending && !sf.verdict) return true;
      if (now - (sf.timestamp || 0) < _CHIP_GRACE_MS) return true;
      var cleanName = _normMatchText(sf.name);
      var baseName = cleanName.split("/").pop().split("\\").pop();
      var ak = _aliasKey(sf.name);
      var dotIdx = baseName.lastIndexOf(".");
      var noExt = dotIdx > 0 ? baseName.slice(0, dotIdx) : baseName;
      var shortStem = noExt.slice(0, 8);
      // Prefix fallback only when no other staged file shares this stem ("Screenshot 2026…" x4).
      var stemShared = stagedFiles.some(function (other) {
        if (!other || other === sf || !other.name) return false;
        var ob = _normMatchText(other.name).split("/").pop().split("\\").pop();
        var od = ob.lastIndexOf(".");
        return (od > 0 ? ob.slice(0, od) : ob).slice(0, 8) === shortStem;
      });
      var pillHit = fileishPills.some(function (pt) {
        return pt.indexOf(cleanName) >= 0 || pt.indexOf(baseName) >= 0 ||
          (ak && pt.indexOf(ak) >= 0) ||
          (!stemShared && shortStem.length >= 3 && pt.indexOf(shortStem) >= 0);
      });
      if (pillHit) return true;
      // Name not readable in a pill (e.g. ChatGPT image thumbnails): keep Allowed/Warned files
      // while other evidence shows they are still attached, so the Send card lists every file.
      return _softStagedStillAttached(sf);
    });
    if (stagedFiles.length !== beforeN) {
      _ypTrace("reconcile dropped (pills)", { before: beforeNames, after: stagedFiles.map(function (x) { return x && x.name; }), pills: fileishPills });
      clearDecisionCaches();
      _excludedSendFiles = {};
      // File removed outside our ✕ handler (site UI): drop only its row from an open file card.
      try {
        var _fc = document.getElementById("yp-raksha-alert-card");
        if (_fc && _fc.getAttribute("data-yp-file-card") === "1") refreshFileCardAfterRemoval();
      } catch (_) {}
      if (stagedFiles.length > 0 && stagedFiles.length < beforeN) {
        invalidateRemainingFileVerdicts("reconcile-remove");
      } else {
        _compositionSig = compositionSignature();
      }
    }
    try { scheduleComposerSendLockSync(); } catch (_) {}
  }

  function mergeStagedAndDomFiles() {

    reconcileStagedFilesWithDOM();

    var staged = getAllFreshStagedFiles();

    var domFiles = extractDOMAttachedFiles();



    var result = [];

    var seen = {};



    for (var s = 0; s < staged.length; s++) {

      var sf = staged[s];

      if (sf && sf.name) {

        var k = _stageCacheKey(sf.name, sf.size);

        if (!seen[k]) {

          seen[k] = true;

          result.push(sf);

        }

      }

    }



    for (var d = 0; d < domFiles.length; d++) {

      var df = domFiles[d];

      if (df && df.name) {

        var dk = String(df.name).toLowerCase().trim();

        // A chip is "already present" only when it is the same file: exact name, same name ignoring the
        // extension (site converted png->webp) or the same alias key. A loose 8-char prefix match was
        // treating "document2.pdf" as present because "document1.pdf" was staged (never checked).
        // The prefix fallback is kept ONLY for chips the site visibly truncated ("Screenshot 2026…").
        var dkEllipsis = /\u2026|\.\.\./.test(dk);
        var dkPrefix = dkEllipsis ? dk.split(/\u2026|\.\.\./)[0].replace(/\s+$/, "") : "";
        var dkNoExt = _fileKey(dk).replace(/\.[a-z0-9]{1,8}$/i, "");
        var dkAlias = _aliasKey(dk);

        var alreadyPresent = false;

        for (var ek in seen) {

          var ekName = ek.replace(/\|\d+$/, "");
          if (ekName === _fileKey(dk) || ek === dk) {
            alreadyPresent = true;
            break;
          }
          if (dkNoExt.length >= 4 && ekName.replace(/\.[a-z0-9]{1,8}$/i, "") === dkNoExt) {
            alreadyPresent = true;
            break;
          }
          if (dkAlias && _aliasKey(ekName) === dkAlias) {
            alreadyPresent = true;
            break;
          }
          if (dkEllipsis && dkPrefix.length >= 4 && ekName.indexOf(_fileKey(dkPrefix)) === 0) {
            alreadyPresent = true;
            break;
          }

        }

        if (!alreadyPresent) {

          seen[dk] = true;

          result.push(df);

        }

      }

    }



    for (var i = 0; i < result.length; i++) {

      var rf = result[i];

      var cached = getCachedStagedFile(rf.name);

      if (cached) {

        if (!rf.base64 && cached.base64) rf.base64 = cached.base64;

        if (!rf.text && cached.text) rf.text = cached.text;

        if (!rf.size && cached.size) rf.size = cached.size;

        if (!rf.type && cached.type) rf.type = cached.type;

        if (cached.is_blocked) {

          rf.is_blocked = true;

          rf.blocked_reason = cached.blocked_reason;

          rf.blocked_message = cached.blocked_message;

        }

      }

      var isImg = (rf.type && rf.type.indexOf("image/") === 0) || /\.(png|jpg|jpeg|webp|bmp|gif|svg)$/i.test(rf.name || "");

      // Only borrow a staged image when it is UNAMBIGUOUS (exactly one) - stagedImages[0] used to be handed
      // to every byte-less image chip, so Guard verified the wrong file's bytes.
      if (isImg && !rf.base64 && stagedImages && stagedImages.length === 1) {

        var rawB64 = stagedImages[0].split(",")[1] || stagedImages[0];

        rf.base64 = rawB64;

        if (!rf.type || rf.type === "application/octet-stream") {

          var ext = (rf.name.split(".").pop() || "png").toLowerCase();

          rf.type = "image/" + ext;

        }

      }

    }

    return result;

  }





  // Helper: Detect background push notifications, telemetry, analytics, and noise payloads.
  // STRICT: never drop real typed prompts that merely contain words like "error" / "user" / "messages".

  // textOnly=true: the text came from a real UI Send (Enter / Send button / form submit).
  // The PAGE url and bootstrap crumbs ("ok", "me", "true"...) say nothing about a typed prompt:
  // using them silently dropped real prompts (no check, no Prompt Log) on pages whose address
  // contains /uc/, /lat/, /analytics ... or when the user simply typed "ok".
  function isTelemetryOrNoiseText(text) {
    return isTelemetryOrNoisePayload(text, "", true);
  }

  function isTelemetryOrNoisePayload(text, url, textOnly) {

    var u = textOnly ? "" : String(url || (typeof location !== "undefined" ? location.href : "") || "").toLowerCase();

    // Path-only telemetry — do not use loose "/ces/" (false-positives on some chat hosts).
    if (!textOnly && (u.includes("/uc/") || u.includes("/lat/") || u.includes("/telemetry") || u.includes("/analytics") || u.includes("/beacon") || u.includes("/ces/v1/") || u.includes("/ces/v2/"))) {

      return true;

    }

    if (!text) return false;

    var t = String(text).trim();

    if (!t) return false;

    var low = t.toLowerCase();

    // Exact bootstrap crumbs only (never substring match on user sentences).
    if (!textOnly && /^(set|ping|pong|heartbeat|true|false|null|none|ok|me|ready|ack|sync|undefined)$/i.test(low)) {

      return true;

    }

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

  function isNoisePromptText(promptText, url) {
    var ptRaw = String(promptText || "").trim();
    if (!ptRaw) return true;
    var ptClean = ptRaw.toLowerCase();

    if (isTelemetryOrNoisePayload(ptRaw, url)) return true;

    // Autocomplete / partial_query / live query_str keystrokes — never Prompt Log as a Send.
    try {
      if (typeof isPplxTypingOrDraftPayload === "function" && isPplxTypingOrDraftPayload(ptRaw, url)) return true;
      var uDraft = String(url || "").toLowerCase();
      if (armed && (uDraft.indexOf("partial_query") >= 0 || uDraft.indexOf("/prepare") >= 0 || uDraft.indexOf("autocomplet") >= 0)) return true;
    } catch (_) {}

    // Full API request envelopes only — short user JSON questions must still predict.
    if ((ptRaw.charAt(0) === "{" || ptRaw.charAt(0) === "[") && ptRaw.length >= 40) {
      var apiKeys = 0;
      if (ptClean.indexOf('"model"') >= 0) apiKeys++;
      if (ptClean.indexOf('"messages"') >= 0) apiKeys++;
      if (ptClean.indexOf('"temperature"') >= 0) apiKeys++;
      if (ptClean.indexOf('"arguments"') >= 0) apiKeys++;
      if (ptRaw.split('":').length > 4 && apiKeys >= 2) return true;
      if (ptClean.indexOf('"messages"') >= 0 && ptClean.indexOf('"role"') >= 0 && ptClean.indexOf('"content"') >= 0) return true;
    }

    // Web-app error banner / JS stack trace copied from a page (Gemini "error code 1: {status: 500,
    // message: Internal error encountered.}" + "at X (https://...:l:c)" frames) — page UI, never a prompt.
    if (/internal error encountered/i.test(ptRaw) ||
        /error code\s*\d+\s*:\s*\{\s*status\s*:/i.test(ptRaw) ||
        /caused by:\s*error\b/i.test(ptRaw)) return true;
    if ((ptRaw.match(/(^|\n)\s*at\s+[^\n(]*\(https?:\/\/[^\s)]+:\d+:\d+\)/g) || []).length >= 2) return true;
    // Scheme-less address-bar text ("host.tld/path?x") — a page URL, not a prompt.
    if (/^(?:www\.)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}(?::\d{2,5})?[\/?#]\S*$/i.test(ptRaw)) return true;
    // PLG = Product Led Growth (was typo'd as "pls" and leaked into Prompt Logs).
    if (ptClean.indexOf("plgenvironmentquery") >= 0 || ptClean.indexOf("plsenvironmentquery") >= 0) return true;
    if (ptClean.indexOf("productledgrowth") >= 0 || ptClean.indexOf("plgsurfacenova") >= 0) return true;
    if (ptClean.indexOf("assign copilot license") >= 0) return true;
    if (ptClean === "@ upload_attachment" || ptClean === "@upload_attachment" || ptClean === "upload_attachment") return true;
    if (ptClean.indexOf("contrib_service") >= 0 || ptClean.indexOf("/contrib") === 0) return true;
    // Copilot UI chrome / upsell — not a typed prompt (exact / short labels only).
    if (/^(upgrade|upgrade now|try pro|try copilot pro|get copilot pro|go pro|sign in|sign up|subscribe)$/i.test(ptClean)) return true;
    // Copilot GraphQL background ops logged as fake prompts.
    if (/^(query|mutation|subscription)\s+\w+/i.test(ptRaw) || ptClean.indexOf("filepromptsquery") >= 0 || ptClean.indexOf("$fileid") >= 0) return true;
    // Model id tokens alone — not sentences that mention Gemini.
    if (!/\s/.test(ptClean) && ptClean.length < 48 && (
      ptClean.indexOf("gemini-1.") === 0 || ptClean.indexOf("gemini-2.") === 0 ||
      ptClean.indexOf("gemini-pro") === 0 || ptClean.indexOf("gemini-flash") === 0
    )) return true;
    if (ptClean.indexOf("wordprocessingml") >= 0 || ptClean.indexOf("openxmlformats") >= 0) return true;
    // Bare page URL / hostname path alone is navigation, not a prompt (any Target site).
    if (!/\s/.test(ptRaw) && ptRaw.length <= 600 &&
        /^(?:[a-z][a-z0-9+.\-]*:\/\/)?(?:[a-z0-9\-]+\.)+[a-z]{2,}(?:[\/?#:]|$)/i.test(ptRaw)) return true;
    // Feature-flag / settings RPC fragment cut mid-string (invite_friends","45654979":true,...).
    if (/^[A-Za-z_][\w.\-]*"\s*[,:\]]/.test(ptRaw) || /"\d{5,}"\s*:\s*(?:true|false|null|-?\d|\[|\{|")/.test(ptRaw)) return true;
    if (ptClean.indexOf("ic3product") >= 0 || ptClean.indexOf("copilotconsumer") >= 0) return true;
    if (ptClean.indexOf("getuserproperties") >= 0 || ptClean.indexOf("getmigrationstatus") >= 0 || ptClean.indexOf("getispicassouser") >= 0) return true;
    if (ptClean.indexOf('{"action"') === 0 || ptClean.indexOf('{"target"') === 0) return true;
    return false;
  }



  // Keyboard Enter

  document.addEventListener("keydown", function (e) {

    if (!armed || passKey || passClick) return;
    // _passUntil = Allowed/Warn synthetic resend only. Blocked files still attached → never skip.
    if (Date.now() < _passUntil) {
      if (hasHardBlockedStagedFiles()) {
        try { e.preventDefault(); e.stopPropagation(); e.stopImmediatePropagation(); } catch (_) {}
        try { _passUntil = 0; } catch (_) {}
        try {
          var _hk = hasHardBlockedStagedFiles();
          setComposerSendLocked(true, (_hk && (_hk.verdict_rule || _hk.blocked_reason)) || "File Security Policy");
          showFileSendSummary(_stagedGroupsForSummary());
        } catch (_) {}
        return;
      }
      return;
    }

    if (e.key !== "Enter" || e.shiftKey || e.altKey || e.ctrlKey || e.metaKey || e.isComposing) return;

    if (sessionBlocked) {

      e.preventDefault();

      e.stopImmediatePropagation();

      if (!_corpBannerActive && !_corpLogoutInitiated && !document.getElementById("yp-corp-policy-banner")) {

        showBubble(sessionBlockedReason || "Corporate policy restricts personal accounts. Please sign in with your corporate account.", "Corporate Policy Block", "block");

      }

      return;

    }

    var actualTarget = (e.composedPath && e.composedPath()[0]) || e.target;

    var text = stripInvisible(composerFrom(actualTarget) || composerFrom(e.target) || composerFrom(getDeepActiveElement()));

    if (isTelemetryOrNoiseText(text)) return;

    var effectiveFiles = isHardGuardChatHost()
      ? filesForHardGuardSend()
      : (reconcileStagedFilesWithDOM(), mergeStagedAndDomFiles());

    if (!text && effectiveFiles.length === 0 && stagedImages.length === 0) return;

    beginSendUiGate();

    // Gemini / DeepSeek / locked composer: hard-stop then real policy toast only.
    if (isHardGuardChatHost() || _composerSendLocked) {
      hardGuardSend(e, text, effectiveFiles, findComposerSendButton());
      return;
    }



    var normT = (text || "").trim().toLowerCase();

    if (shouldSkipOrphanTextLog(text) && effectiveFiles.length === 0 && stagedImages.length === 0) {

      return;

    }



    if (_lastHandledPromptText && _lastHandledPromptText === text && effectiveFiles.length === 0 && (Date.now() - _lastHandledPromptTime < _HANDLED_DEDUP_MS)) {

      return;

    }

    // Per-file Send filter: FULL STOP on Blocked/Redacted; Warn+Allowed may send.
    var _kdGuard = guardFilesBeforeSend(e, text, effectiveFiles, function () {
      var sbK = findComposerSendButton();
      if (sbK) { sbK.click(); return; }
      try {
        actualTarget.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", bubbles: true, cancelable: true, keyCode: 13, which: 13 }));
      } catch (_) {}
    });
    if (_kdGuard.handled) return;
    effectiveFiles = _kdGuard.files;



    if (effectiveFiles.length > 0) {

      var multiFileCheck = checkMultipleFilesAllowed(effectiveFiles);

      if (!multiFileCheck.allowed) {

        e.preventDefault();

        e.stopPropagation();

        e.stopImmediatePropagation();

        showBubble(multiFileCheck.message, multiFileCheck.rule, "block");

        if (multiFileCheck.violating_files) {
          for (var vfi = 0; vfi < multiFileCheck.violating_files.length; vfi++) {
            var vfName2 = String(multiFileCheck.violating_files[vfi]).toLowerCase().trim();
            // Mark blocked and KEEP staging — clearing staging while the chip stays
            // let later Sends skip the file and eventually bypass the block.
            for (var s2 = 0; s2 < stagedFiles.length; s2++) {
              if (stagedFiles[s2] && String(stagedFiles[s2].name).toLowerCase().trim() === vfName2) {
                setFileVerdict(stagedFiles[s2], "blocked", multiFileCheck.rule || "", multiFileCheck.message || "");
              }
            }
          }
        }

        return;

      }

    } else if (govBlockUpload && isControlActiveForSite(govUploadTargetWebsites) && stagedImages.length > 0) {

      e.preventDefault();

      e.stopPropagation();

      e.stopImmediatePropagation();

      showBubble(govUploadWarning || "File uploads and attachments to this AI platform are blocked by corporate policy.", "File Upload Policy", "block");

      // Upload policy block on Send — clear staging for this attempt.
      clearAllStagedFiles();

      return;

    }



    var isOllamaActive = isOllamaActiveForCurrentSite();
    var clientDecision = evaluateClientRules(text, effectiveFiles);

    // If Ollama is active on this site:
    // Prompt or attached files CANNOT be sent until Ollama finishes checking!
    // Hold the submission synchronously until Layer 2 Ollama consensus responds!
    if (isOllamaActive && ((text && text.trim().length > 0) || (effectiveFiles && effectiveFiles.length > 0))) {
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();

      ask(text, effectiveFiles, stagedImages).then(function (decision) {
        if (autoDropViolatingFiles(decision)) return;
        if (decision && (decision.blocked || String(decision.action || "").toLowerCase() === "blocked")) {
          showBubble(decision.message || (clientDecision && clientDecision.message) || "Content violates security policy.", decision.rule || (clientDecision && clientDecision.rule) || "Security Policy", "block");
          return;
        }
        var act = String((decision && decision.action) || "").toLowerCase();
        if (act === "redacted" || act === "redact") {
          var redactedText = decision.redacted_prompt || (clientDecision && clientDecision.redacted_prompt) || text;
          finishRedactAndResend({
            original: text,
            redactedText: redactedText,
            enterTarget: (typeof actualTarget !== "undefined" && actualTarget) || (typeof e !== "undefined" && e && e.target) || null,
            btn: (typeof btn !== "undefined" && btn) || findComposerSendButton(),
            decision: decision,
            message: decision.message || "Sensitive text was redacted before sending.",
            rule: decision.rule || "Data Redaction"
          });
          return;
        }
        // Allowed (either clean or false-positive cleared by Ollama)
        passKey = true;
        passClick = true;
        _passUntil = Date.now() + _PASS_RESEND_MS;
        try {
          var sendBtns = querySelectorAllDeep(
            "cib-action-bar button[aria-label*='Submit' i], cib-action-bar button.submit, cib-serp button[aria-label*='Submit' i], copilot-composer button[aria-label*='Send' i], button[aria-label*='Submit message' i], button[aria-label*='Submit' i], button[aria-label*='Send' i], button[aria-label*='Ask' i], button.send-button, [data-testid*='send-button' i], [data-testid*='submit' i], button[title*='Send' i], button[title*='Submit' i], button[type='submit']"
          );
          var sendBtn = sendBtns.length ? sendBtns[sendBtns.length - 1] : null;
          if (sendBtn) sendBtn.click();
          else {
            var _ollamaEnterTarget = (typeof actualTarget !== "undefined" && actualTarget) || (typeof btn !== "undefined" && btn) || (e && e.target) || document.activeElement;
            if (_ollamaEnterTarget) _ollamaEnterTarget.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", bubbles: true, cancelable: true, keyCode: 13, which: 13 }));
          }
        } finally {
          passKey = false;
          passClick = false;
        }
      });
      return;
    }

    if (clientDecision && clientDecision.blocked) {

      e.preventDefault();

      e.stopPropagation();

      e.stopImmediatePropagation();

      markUiSendBlocked(text, clientDecision);
      // Every Enter press = warning + Prompt Log row (no duplicate skip).
      showBubble(clientDecision.message, clientDecision.rule, "block");
      window.postMessage({
        source: "gateway-guard-page",
        nonce: guardNonce,
        id: "log_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
        eval_id: "enter_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
        prompt: text,
        files: effectiveFiles || [],
        upload_images: stagedImages || [],
        host: location.hostname,
        url: location.href,
        is_blocked: true,
        action: "Blocked",
        rule: clientDecision.rule || ""
      }, "*");
      return;

    }



    var clientAction = String((clientDecision && clientDecision.action) || "").toLowerCase();
    if (clientAction === "redacted" || clientAction === "redact") {
      e.preventDefault();
      e.stopImmediatePropagation();
      var redactedText = clientDecision.redacted_prompt || text;
      var redactLogId = "redact_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2);
      window.postMessage({
        source: "gateway-guard-page",
        nonce: guardNonce,
        id: redactLogId,
        prompt: text,
        original_prompt: text,
        redacted_prompt: redactedText,
        files: effectiveFiles || [],
        upload_images: stagedImages || [],
        host: location.hostname,
        url: location.href,
        is_blocked: _bmBlockedFlag(clientDecision),
        action: _bmLogAction(clientDecision),
        block_masked: !!(clientDecision && clientDecision.block_masked),
        rule: clientDecision.rule || ""
      }, "*");
      finishRedactAndResend({
        original: text,
        redactedText: redactedText,
        enterTarget: e.target,
        decision: clientDecision,
        message: clientDecision.message || "Sensitive text was redacted before sending.",
        rule: clientDecision.rule || "Data Redaction"
      });
      return;

    }



    if (clientAction === "warned" || clientAction === "warn") {

      var now = Date.now();

      if (now - lastWarnedTime > _WARN_DEDUPE_MS || lastWarnedRule !== clientDecision.rule) {

        lastWarnedTime = now;

        lastWarnedRule = clientDecision.rule || "";

        showBubble(clientDecision.message, clientDecision.rule, "warn");

      }

    }



    if (effectiveFiles.length > 0 || stagedImages.length > 0) {

      e.preventDefault();

      e.stopImmediatePropagation();

      var target = e.target;

      var fileCaption = (text || "").trim();

      markFilePromptHandled(fileCaption);

      ask(text, effectiveFiles, stagedImages).then(function (decision) {
        if (autoDropViolatingFiles(decision)) return;

        handleDecision(decision, function () {

          clearAllStagedFiles();

          passKey = true;

          passClick = true;

          _passUntil = Date.now() + _PASS_RESEND_MS;

          markFilePromptHandled(fileCaption);

          var pId = "eval_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2);

          _lastHandledPromptId = pId;

          _lastHandledPromptTime = Date.now();

          _lastHandledPromptText = text;
          _lastRedactedPromptText = "";
          _lastRedactedOriginal = "";
          _lastRedactedReplacement = "";
          _lastRedactedTime = 0;

          try {

            var sendBtns = querySelectorAllDeep(

              "cib-action-bar button[aria-label*='Submit' i], cib-action-bar button.submit, cib-serp button[aria-label*='Submit' i], copilot-composer button[aria-label*='Send' i], button[aria-label*='Submit message' i], button[aria-label*='Submit' i], button[aria-label*='Send' i], button[aria-label*='Ask' i], button.send-button, [data-testid*='send-button' i], [data-testid*='submit' i], button[title*='Send' i], button[title*='Submit' i], button[type='submit']"

            );

            var sendBtn = sendBtns.length ? sendBtns[sendBtns.length - 1] : null;

            if (sendBtn) {

              sendBtn.click();

            } else {

              target.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", bubbles: true, cancelable: true, keyCode: 13, which: 13 }));

            }

          } finally {

            passKey = false;

            passClick = false;

          }

        });

      });

      return;

    }



    // Fast path: Clean text prompt without files sends instantly with native Enter (0ms delay)
    // Never log a standalone prompt that belongs to a file send (orphan Prompt Log row).
    if (shouldSkipOrphanTextLog(text)) {

      return;

    }

    var fastId = "eval_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2);

    _lastHandledPromptId = fastId;

    _lastHandledPromptTime = Date.now();

    _lastHandledPromptText = text;
          _lastRedactedPromptText = "";
          _lastRedactedOriginal = "";
          _lastRedactedReplacement = "";
          _lastRedactedTime = 0;

    window.postMessage({

      source: "gateway-guard-page",

      nonce: guardNonce,

      id: fastId,

      eval_id: fastId,

      prompt: text,

      files: [],

      upload_images: [],

      host: location.hostname,

      url: location.href,

      is_blocked: false,

      action: (clientAction === "warned" || clientAction === "warn") ? "Warned" : "Allowed",

      rule: (clientAction === "warned" || clientAction === "warn") ? (clientDecision.rule || "") : ""

    }, "*");

  }, true);



  // Early capture: Gemini/Material send on pointerdown before click reaches us.
  // (pointerup/mouseup intentionally NOT hooked — would double-fire synthetic allow.)
  document.addEventListener("pointerdown", handleEarlySendPointerGuard, true);
  document.addEventListener("mousedown", handleEarlySendPointerGuard, true);
  window.addEventListener("pointerdown", handleEarlySendPointerGuard, true);
  window.addEventListener("mousedown", handleEarlySendPointerGuard, true);

  // Send Button Click

  document.addEventListener("click", function (e) {

    if (!armed || passClick || passKey) return;
    if (Date.now() < _passUntil) {
      if (hasHardBlockedStagedFiles()) {
        try { e.preventDefault(); e.stopPropagation(); e.stopImmediatePropagation(); } catch (_) {}
        try { _passUntil = 0; } catch (_) {}
        try {
          var _hkC = hasHardBlockedStagedFiles();
          setComposerSendLocked(true, (_hkC && (_hkC.verdict_rule || _hkC.blocked_reason)) || "File Security Policy");
          showFileSendSummary(_stagedGroupsForSummary());
        } catch (_) {}
        return;
      }
      return;
    }

    var actualEl = (e.composedPath && e.composedPath()[0]) || e.target;

    var btn = resolveSendButtonFromEvent(e) || (actualEl && actualEl.closest ? actualEl.closest("button,[role='button']") : null) || (e.target && e.target.closest ? e.target.closest("button,[role='button']") : null);

    if (!btn) return;



    var label = ((btn.getAttribute("aria-label") || "") + " " + (btn.getAttribute("data-testid") || "") + " " + (btn.getAttribute("data-test-id") || "") + " " + (btn.title || "")).toLowerCase();

    var btnText = (btn.innerText || btn.textContent || "").toLowerCase().trim();



    // 1. Guard warning ✕ / dismiss must NEVER unstage files. Old code treated the
    // alert-card close button as an attachment remove and dropped stagedFiles[0]
    // each dismiss → warnings shrank one-by-one until Blocked files Sent.
    if (btn.closest && btn.closest("[id^='yp-raksha']")) {
      try { dismissAlertCard(); } catch (_) {}
      return;
    }

    // Explicitly ignore file remove/delete/dismiss/close/clear buttons so user can remove files without trigger

    var attachChip = btn.closest
      ? btn.closest("[data-testid*='attachment' i], [data-testid*='file' i], [class*='attachment' i], [class*='file-preview' i], [class*='file-tile' i], [class*='file-item' i], [class*='file-pill' i], [class*='upload' i]")
      : null;
    // A real file chip never contains the prompt editor. A big composer / input-area ancestor whose
    // class or data-testid merely mentions "upload"/"file"/"attachment" is NOT a chip: treating it as one
    // made the UI Send click look like "remove attachment" and return BEFORE any file check
    // (Enter warned, the Send button silently sent the file).
    if (attachChip && _holdsComposerEditor(attachChip)) attachChip = null;
    // The button itself says Send/Submit -> it is Send, never a chip remove/dismiss.
    if (attachChip && _ownLabelIsSend(btn)) attachChip = null;

    var isRemoveOrDismiss =

      label.indexOf("remove") >= 0 ||

      label.indexOf("delete") >= 0 ||

      label.indexOf("dismiss") >= 0 ||

      label.indexOf("cancel") >= 0 ||

      label.indexOf("close") >= 0 ||

      label.indexOf("clear") >= 0 ||

      btnText === "✕" ||

      btnText === "x" ||

      btnText === "close" ||

      btnText === "remove" ||

      btnText === "delete" ||

      Boolean(attachChip);



    if (isRemoveOrDismiss) {

      // Generic site ✕/close outside an attachment chip — do not touch staged verdicts.

      if (!attachChip) {
        return;
      }

      // The site removes the chip a moment AFTER this click (and our name match below can miss a
      // truncated chip name): re-check the composer once the DOM settled and drop what is gone.
      [350, 1200, 3000].forEach(function (ms) {
        setTimeout(function () {
          try { _pruneGhostStagedByChips(); } catch (_) {}
        }, ms);
      });

      // User is removing an attachment — allow DOM event to proceed naturally

      var removedAny = false;

      try {

        var card = attachChip;

        var cText = _normMatchText((card ? (card.innerText || card.textContent || "") : "") + " " + (btn.getAttribute("aria-label") || "") + " " + (btn.title || ""));

        // Strong match only: the chip shows the file's full name (or its stem).
        // Removing one chip must never remove a sibling that merely shares a prefix
        // ("Screenshot 2026-…" x4 → clicking one used to drop all four from the Send).
        var strongHits = [];
        var weakHits = [];
        for (var si = 0; si < stagedFiles.length; si++) {

          var sName = stagedFiles[si] ? stagedFiles[si].name : "";

          if (!sName) continue;

          var sLower = _normMatchText(sName);

          var sStem = sLower.replace(/\.[a-z0-9]{1,8}$/i, "");

          var sPrefix = sStem.slice(0, 8);

          if (cText.includes(sLower) || (sStem.length >= 3 && cText.includes(sStem))) {
            strongHits.push(sName);
          } else if (sPrefix.length >= 3 && cText.includes(sPrefix)) {
            weakHits.push(sName);
          }

        }
        var toRemove = strongHits.length ? strongHits : (weakHits.length === 1 ? weakHits : []);
        for (var ri = 0; ri < toRemove.length; ri++) {
          removeStagedFile(toRemove[ri]);
          removedAny = true;
        }

        // No sibling-index / "only one file" fallbacks — those wiped unrelated
        // verdicts when the click was ambiguous (warning dismiss bypass).

        if (removedAny) {
          refreshFileCardAfterRemoval();

          lastDecisionCache = { text: "", time: 0, decision: null };

          _lastAskSig = "";

          _lastBlockedPromptText = "";
        }

      } catch (_) {}

      if (removedAny) {
        setTimeout(function () {

          lastDecisionCache = { text: "", time: 0, decision: null };

          _lastAskSig = "";

          _lastBlockedPromptText = "";

        }, 150);
      }

      return;

    }



    // 2. Explicitly ignore attach / upload / + / Add photos & files (never Send toast).
    if (isAttachOrPlusControl(btn) || isAttachOrPlusControl(actualEl)) {
      return;
    }

    if (label.indexOf("attach") >= 0 || (label.indexOf("upload") >= 0 && label.indexOf("send") === -1) ||
        label.indexOf("add photos") >= 0 || label.indexOf("add files") >= 0 ||
        label.indexOf("from library") >= 0 || label.indexOf("plus") >= 0) {
      return;
    }

    // Narrow Send detection — do NOT treat every composer SVG / form control as Send
    // (that made ChatGPT "+" fire Allowed (sent) toast again).
    var sendLike =
      isSendLikeControl(btn) ||
      label.indexOf("send message") >= 0 ||
      label.indexOf("submit message") >= 0 ||
      label.indexOf("send-button") >= 0 ||
      ((label.indexOf("send") >= 0 || label.indexOf("submit") >= 0) &&
        label.indexOf("attach") < 0 && label.indexOf("upload") < 0) ||
      btnText === "send" ||
      btnText === "submit" ||
      btn.getAttribute("data-testid") === "send-button" ||
      btn.getAttribute("data-testid") === "composer-send-button";

    if (!sendLike) return;
    beginSendUiGate();



    if (sessionBlocked) {

      e.preventDefault();

      e.stopImmediatePropagation();

      if (!_corpBannerActive && !_corpLogoutInitiated && !document.getElementById("yp-corp-policy-banner")) {

        showBubble(sessionBlockedReason || "Corporate policy restricts personal accounts. Please sign in with your corporate account.", "Corporate Policy Block", "block");

      }

      return;

    }

    var text = stripInvisible(composerFrom(btn) || composerFrom(getDeepActiveElement()) || composerFrom(document.activeElement));

    if (!text) {

      text = stripInvisible(composerFrom(null));

    }

    if (isTelemetryOrNoiseText(text)) return;

    if (!text && _lastBlockedPromptText && (Date.now() - _lastBlockedPromptTime < _BLOCK_TEXT_RECOVER_MS)) {

      text = _lastBlockedPromptText;

    }

    var effectiveFiles = isHardGuardChatHost()
      ? filesForHardGuardSend()
      : (reconcileStagedFilesWithDOM(), mergeStagedAndDomFiles());

    if (!text && effectiveFiles.length === 0 && stagedImages.length === 0) return;

    // Gemini / DeepSeek: never let native click through — hard-stop then synthetic allow only.
    if (isHardGuardChatHost()) {
      hardGuardSend(e, text, effectiveFiles, btn);
      return;
    }



    if (shouldSkipOrphanTextLog(text) && effectiveFiles.length === 0 && stagedImages.length === 0) {

      return;

    }



    if (_lastHandledPromptText && _lastHandledPromptText === text && effectiveFiles.length === 0 && (Date.now() - _lastHandledPromptTime < _HANDLED_DEDUP_MS)) {

      return;

    }

    // Per-file Send filter: FULL STOP on Blocked/Redacted; Warn+Allowed may send.
    var _ckGuard = guardFilesBeforeSend(e, text, effectiveFiles, function () {
      var sbC = findComposerSendButton() || (btn && btn.isConnected ? btn : null);
      if (sbC) sbC.click();
    });
    if (_ckGuard.handled) return;
    effectiveFiles = _ckGuard.files;



    if (effectiveFiles.length > 0) {

      var multiFileCheck2 = checkMultipleFilesAllowed(effectiveFiles);

      if (!multiFileCheck2.allowed) {

        e.preventDefault();

        e.stopPropagation();

        e.stopImmediatePropagation();

        showBubble(multiFileCheck2.message, multiFileCheck2.rule, "block");

        if (multiFileCheck2.violating_files) {
          for (var vfi2 = 0; vfi2 < multiFileCheck2.violating_files.length; vfi2++) {
            var vfName3 = String(multiFileCheck2.violating_files[vfi2]).toLowerCase().trim();
            for (var s3 = 0; s3 < stagedFiles.length; s3++) {
              if (stagedFiles[s3] && String(stagedFiles[s3].name).toLowerCase().trim() === vfName3) {
                setFileVerdict(stagedFiles[s3], "blocked", multiFileCheck2.rule || "", multiFileCheck2.message || "");
              }
            }
          }
        }

        return;

      }

    } else if (govBlockUpload && isControlActiveForSite(govUploadTargetWebsites) && stagedImages.length > 0) {

      e.preventDefault();

      e.stopPropagation();

      e.stopImmediatePropagation();

      showBubble(govUploadWarning || "File uploads and attachments to this AI platform are blocked by corporate policy.", "File Upload Policy", "block");

      return;

    }



    var isOllamaActive = isOllamaActiveForCurrentSite();
    var clientDecision = evaluateClientRules(text, effectiveFiles);

    // If Ollama is active on this site:
    // Prompt or attached files CANNOT be sent until Ollama finishes checking!
    // Hold the submission synchronously until Layer 2 Ollama consensus responds!
    if (isOllamaActive && ((text && text.trim().length > 0) || (effectiveFiles && effectiveFiles.length > 0))) {
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();

      ask(text, effectiveFiles, stagedImages).then(function (decision) {
        if (autoDropViolatingFiles(decision)) return;
        if (decision && (decision.blocked || String(decision.action || "").toLowerCase() === "blocked")) {
          showBubble(decision.message || (clientDecision && clientDecision.message) || "Content violates security policy.", decision.rule || (clientDecision && clientDecision.rule) || "Security Policy", "block");
          return;
        }
        var act = String((decision && decision.action) || "").toLowerCase();
        if (act === "redacted" || act === "redact") {
          var redactedText = decision.redacted_prompt || (clientDecision && clientDecision.redacted_prompt) || text;
          finishRedactAndResend({
            original: text,
            redactedText: redactedText,
            enterTarget: (typeof actualTarget !== "undefined" && actualTarget) || (typeof e !== "undefined" && e && e.target) || null,
            btn: (typeof btn !== "undefined" && btn) || findComposerSendButton(),
            decision: decision,
            message: decision.message || "Sensitive text was redacted before sending.",
            rule: decision.rule || "Data Redaction"
          });
          return;
        }
        // Allowed (either clean or false-positive cleared by Ollama)
        passKey = true;
        passClick = true;
        _passUntil = Date.now() + _PASS_RESEND_MS;
        try {
          var sendBtns = querySelectorAllDeep(
            "cib-action-bar button[aria-label*='Submit' i], cib-action-bar button.submit, cib-serp button[aria-label*='Submit' i], copilot-composer button[aria-label*='Send' i], button[aria-label*='Submit message' i], button[aria-label*='Submit' i], button[aria-label*='Send' i], button[aria-label*='Ask' i], button.send-button, [data-testid*='send-button' i], [data-testid*='submit' i], button[title*='Send' i], button[title*='Submit' i], button[type='submit']"
          );
          var sendBtn = sendBtns.length ? sendBtns[sendBtns.length - 1] : null;
          if (sendBtn) sendBtn.click();
          else {
            var _ollamaEnterTarget = (typeof actualTarget !== "undefined" && actualTarget) || (typeof btn !== "undefined" && btn) || (e && e.target) || document.activeElement;
            if (_ollamaEnterTarget) _ollamaEnterTarget.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", bubbles: true, cancelable: true, keyCode: 13, which: 13 }));
          }
        } finally {
          passKey = false;
          passClick = false;
        }
      });
      return;
    }

    if (clientDecision && clientDecision.blocked) {

      e.preventDefault();

      e.stopPropagation();

      e.stopImmediatePropagation();

      markUiSendBlocked(text, clientDecision);
      // Every Send click = warning + Prompt Log row (no duplicate skip).
      showBubble(clientDecision.message, clientDecision.rule, "block");
      window.postMessage({
        source: "gateway-guard-page",
        nonce: guardNonce,
        id: "log_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
        eval_id: "click_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
        prompt: text,
        files: effectiveFiles || [],
        upload_images: stagedImages || [],
        host: location.hostname,
        url: location.href,
        is_blocked: true,
        action: "Blocked",
        rule: clientDecision.rule || ""
      }, "*");
      return;

    }



    var clientAction = String((clientDecision && clientDecision.action) || "").toLowerCase();

    if (clientAction === "redacted" || clientAction === "redact") {

      e.preventDefault();

      e.stopImmediatePropagation();

      var redactedText = clientDecision.redacted_prompt || text;

      var redactClickId = "redact_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2);
      window.postMessage({
        source: "gateway-guard-page",
        nonce: guardNonce,
        id: redactClickId,
        prompt: text,
        original_prompt: text,
        redacted_prompt: redactedText,
        files: effectiveFiles || [],
        upload_images: stagedImages || [],
        host: location.hostname,
        url: location.href,
        is_blocked: _bmBlockedFlag(clientDecision),
        action: _bmLogAction(clientDecision),
        block_masked: !!(clientDecision && clientDecision.block_masked),
        rule: clientDecision.rule || ""
      }, "*");

      finishRedactAndResend({
        original: text,
        redactedText: redactedText,
        btn: btn,
        decision: clientDecision,
        message: clientDecision.message || "Sensitive text was redacted before sending.",
        rule: clientDecision.rule || "Data Redaction"
      });

      return;

    }



    if (clientAction === "warned" || clientAction === "warn") {

      var now2 = Date.now();

      if (now2 - lastWarnedTime > _WARN_DEDUPE_MS || lastWarnedRule !== clientDecision.rule) {

        lastWarnedTime = now2;

        lastWarnedRule = clientDecision.rule || "";

        showBubble(clientDecision.message, clientDecision.rule, "warn");

      }

    }



    if (effectiveFiles.length > 0 || stagedImages.length > 0) {

      e.preventDefault();

      e.stopImmediatePropagation();

      var fileCaptionClick = (text || "").trim();

      markFilePromptHandled(fileCaptionClick);

      ask(text, effectiveFiles, stagedImages).then(function (decision) {
        if (autoDropViolatingFiles(decision)) return;

        handleDecision(decision, function () {

          clearAllStagedFiles();

          passClick = true;

          passKey = true;

          _passUntil = Date.now() + _PASS_RESEND_MS;

          markFilePromptHandled(fileCaptionClick);

          var clickId = "eval_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2);

          _lastHandledPromptId = clickId;

          _lastHandledPromptTime = Date.now();

          _lastHandledPromptText = text;
          _lastRedactedPromptText = "";
          _lastRedactedOriginal = "";
          _lastRedactedReplacement = "";
          _lastRedactedTime = 0;

          try {

            btn.click();

          } finally {

            passClick = false;

            passKey = false;

          }

        });

      });

      return;

    }



    // Fast path: Clean text prompt without files proceeds with native click instantly (0ms delay)
    if (shouldSkipOrphanTextLog(text)) {

      return;

    }

    var fastClickId = "eval_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2);

    _lastHandledPromptId = fastClickId;

    _lastHandledPromptTime = Date.now();

    _lastHandledPromptText = text;
          _lastRedactedPromptText = "";
          _lastRedactedOriginal = "";
          _lastRedactedReplacement = "";
          _lastRedactedTime = 0;

    window.postMessage({

      source: "gateway-guard-page",

      nonce: guardNonce,

      id: fastClickId,

      eval_id: fastClickId,

      prompt: text,

      files: [],

      upload_images: [],

      host: location.hostname,

      url: location.href,

      is_blocked: false,

      action: (clientAction === "warned" || clientAction === "warn") ? "Warned" : "Allowed",

      rule: (clientAction === "warned" || clientAction === "warn") ? (clientDecision.rule || "") : ""

    }, "*");

  }, true);



  // Form Submit Interception (Catches Enter in simple forms or form.requestSubmit)

  document.addEventListener("submit", function (e) {

    if (!armed || passClick || passKey) return;
    if (Date.now() < _passUntil) {
      if (hasHardBlockedStagedFiles()) {
        try { e.preventDefault(); e.stopPropagation(); e.stopImmediatePropagation(); } catch (_) {}
        try { _passUntil = 0; } catch (_) {}
        try {
          var _hkS = hasHardBlockedStagedFiles();
          setComposerSendLocked(true, (_hkS && (_hkS.verdict_rule || _hkS.blocked_reason)) || "File Security Policy");
          showFileSendSummary(_stagedGroupsForSummary());
        } catch (_) {}
        return;
      }
      return;
    }

    if (window !== window.top) return;

    var form = e.target;

    if (!form) return;

    var formAction = (form.action || form.getAttribute("action") || "").toLowerCase();

    if (formAction && isTelemetryOrNoisePayload("", formAction)) return;



    if (sessionBlocked) {

      e.preventDefault();

      e.stopImmediatePropagation();

      if (!_corpBannerActive && !_corpLogoutInitiated && !document.getElementById("yp-corp-policy-banner")) {

        showBubble(sessionBlockedReason || "Corporate policy restricts personal accounts. Please sign in with your corporate account.", "Corporate Policy Block", "block");

      }

      return;

    }

    var text = stripInvisible(composerFrom(form) || composerFrom(document.activeElement));

    if (isTelemetryOrNoiseText(text)) return;

    var effectiveFiles = isHardGuardChatHost()
      ? filesForHardGuardSend()
      : (reconcileStagedFilesWithDOM(), mergeStagedAndDomFiles());

    if (!text && effectiveFiles.length === 0 && stagedImages.length === 0) return;

    if (isHardGuardChatHost() || _composerSendLocked) {
      hardGuardSend(e, text, effectiveFiles, findComposerSendButton());
      return;
    }

    if (shouldSkipOrphanTextLog(text) && effectiveFiles.length === 0 && stagedImages.length === 0) {

      return;

    }



    if (_lastHandledPromptText && _lastHandledPromptText === text && effectiveFiles.length === 0 && (Date.now() - _lastHandledPromptTime < _HANDLED_DEDUP_MS)) {

      return;

    }



    // Per-file Send filter: FULL STOP on Blocked/Redacted (user removes, then Send again).
    var _sbGuard = guardFilesBeforeSend(e, text, effectiveFiles, function () {
      var sbS = findComposerSendButton();
      if (sbS) { sbS.click(); return; }
      try { if (form.requestSubmit) form.requestSubmit(); else form.submit(); } catch (_) {}
    });
    if (_sbGuard.handled) return;
    effectiveFiles = _sbGuard.files;

    var isOllamaActive = isOllamaActiveForCurrentSite();
    var clientDecision = evaluateClientRules(text, effectiveFiles);

    // If Ollama is active on this site:
    // Prompt or attached files CANNOT be sent until Ollama finishes checking!
    // Hold the submission synchronously until Layer 2 Ollama consensus responds!
    if (isOllamaActive && ((text && text.trim().length > 0) || (effectiveFiles && effectiveFiles.length > 0))) {
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();

      ask(text, effectiveFiles, stagedImages).then(function (decision) {
        if (autoDropViolatingFiles(decision)) return;
        if (decision && (decision.blocked || String(decision.action || "").toLowerCase() === "blocked")) {
          showBubble(decision.message || (clientDecision && clientDecision.message) || "Content violates security policy.", decision.rule || (clientDecision && clientDecision.rule) || "Security Policy", "block");
          return;
        }
        var act = String((decision && decision.action) || "").toLowerCase();
        if (act === "redacted" || act === "redact") {
          var redactedText = decision.redacted_prompt || (clientDecision && clientDecision.redacted_prompt) || text;
          finishRedactAndResend({
            original: text,
            redactedText: redactedText,
            enterTarget: (typeof actualTarget !== "undefined" && actualTarget) || (typeof e !== "undefined" && e && e.target) || null,
            btn: (typeof btn !== "undefined" && btn) || findComposerSendButton(),
            decision: decision,
            message: decision.message || "Sensitive text was redacted before sending.",
            rule: decision.rule || "Data Redaction"
          });
          return;
        }
        // Allowed (either clean or false-positive cleared by Ollama)
        passKey = true;
        passClick = true;
        _passUntil = Date.now() + _PASS_RESEND_MS;
        try {
          var sendBtns = querySelectorAllDeep(
            "cib-action-bar button[aria-label*='Submit' i], cib-action-bar button.submit, cib-serp button[aria-label*='Submit' i], copilot-composer button[aria-label*='Send' i], button[aria-label*='Submit message' i], button[aria-label*='Submit' i], button[aria-label*='Send' i], button[aria-label*='Ask' i], button.send-button, [data-testid*='send-button' i], [data-testid*='submit' i], button[title*='Send' i], button[title*='Submit' i], button[type='submit']"
          );
          var sendBtn = sendBtns.length ? sendBtns[sendBtns.length - 1] : null;
          if (sendBtn) sendBtn.click();
          else {
            var _ollamaEnterTarget = (typeof actualTarget !== "undefined" && actualTarget) || (typeof btn !== "undefined" && btn) || (e && e.target) || document.activeElement;
            if (_ollamaEnterTarget) _ollamaEnterTarget.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", bubbles: true, cancelable: true, keyCode: 13, which: 13 }));
          }
        } finally {
          passKey = false;
          passClick = false;
        }
      });
      return;
    }

    if (clientDecision && clientDecision.blocked) {

      e.preventDefault();

      e.stopImmediatePropagation();

      _lastHandledPromptText = "";

      _lastBlockedPromptText = text;

      _lastAskDecision = clientDecision;

      showBubble(clientDecision.message, clientDecision.rule, "block");

      if (clientDecision.violating_files && Array.isArray(clientDecision.violating_files)) {
        for (var f3 = 0; f3 < clientDecision.violating_files.length; f3++) {
          var vfName4 = String(clientDecision.violating_files[f3]).toLowerCase().trim();
          for (var s4 = 0; s4 < stagedFiles.length; s4++) {
            if (stagedFiles[s4] && String(stagedFiles[s4].name).toLowerCase().trim() === vfName4) {
              setFileVerdict(stagedFiles[s4], "blocked", clientDecision.rule || "", clientDecision.message || "");
            }
          }
        }
      }

      return;

    }



    var formClientAction = String((clientDecision && clientDecision.action) || "").toLowerCase();

    if (formClientAction === "redacted" || formClientAction === "redact") {
      e.preventDefault();
      e.stopImmediatePropagation();
      var formRedacted = clientDecision.redacted_prompt || text;
      window.postMessage({
        source: "gateway-guard-page",
        nonce: guardNonce,
        id: "redact_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),
        prompt: text,
        original_prompt: text,
        redacted_prompt: formRedacted,
        files: effectiveFiles || [],
        upload_images: stagedImages || [],
        host: location.hostname,
        url: location.href,
        is_blocked: _bmBlockedFlag(clientDecision),
        action: _bmLogAction(clientDecision),
        block_masked: !!(clientDecision && clientDecision.block_masked),
        rule: clientDecision.rule || ""
      }, "*");
      var formSendBtn = findComposerSendButton();
      if (formSendBtn) {
        finishRedactAndResend({
          original: text,
          redactedText: formRedacted,
          btn: formSendBtn,
          decision: clientDecision,
          message: clientDecision.message || "Sensitive text was redacted before sending.",
          rule: clientDecision.rule || "Data Redaction"
        });
        return;
      }
      _lastRedactedOriginal = text;
      _lastRedactedReplacement = formRedacted;
      _lastRedactedTime = Date.now();
      _lastRedactedPromptText = formRedacted;
      _lastHandledPromptText = formRedacted;
      _lastHandledPromptTime = Date.now();
      _lastAskDecision = clientDecision;
      setComposerText(formRedacted);
      showBubble(clientDecision.message || "Sensitive text was redacted before sending.", clientDecision.rule || "Data Redaction", _bmBubbleKind(clientDecision));
      passClick = true;
      passKey = true;
      _passUntil = Date.now() + _PASS_RESEND_MS;
      try {
        if (typeof form.requestSubmit === "function") form.requestSubmit();
        else form.submit();
      } catch (_) {
      } finally {
        passClick = false;
        passKey = false;
      }
      return;
    }

    if (formClientAction === "warned" || formClientAction === "warn") {
      var nowFw = Date.now();
      if (nowFw - lastWarnedTime > _WARN_DEDUPE_MS || lastWarnedRule !== clientDecision.rule) {
        lastWarnedTime = nowFw;
        lastWarnedRule = clientDecision.rule || "";
        showBubble(clientDecision.message, clientDecision.rule, "warn");
      }
    }

    if (effectiveFiles.length > 0 || stagedImages.length > 0) {

      e.preventDefault();

      e.stopImmediatePropagation();

      markFilePromptHandled(text);

      ask(text, effectiveFiles, stagedImages).then(function (decision) {
        if (autoDropViolatingFiles(decision)) return;

        handleDecision(decision, function () {

          clearAllStagedFiles();

          markFilePromptHandled(text);

          passClick = true;

          try {

            if (form && typeof form.requestSubmit === "function") {

              form.requestSubmit();

            } else if (form && typeof form.submit === "function") {

              form.submit();

            }

          } catch (subErr) {

            console.warn("[Gateway Guard] form submit replay error:", subErr);

          } finally {

            passClick = false;

          }

        });

      });

      return;

    }

    if (shouldSkipOrphanTextLog(text)) {

      return;

    }

    _lastHandledPromptTime = Date.now();

    _lastHandledPromptText = text;
          _lastRedactedPromptText = "";
          _lastRedactedOriginal = "";
          _lastRedactedReplacement = "";
          _lastRedactedTime = 0;

    window.postMessage({

      source: "gateway-guard-page",

      nonce: guardNonce,

      id: "log_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2),

      prompt: text,

      files: [],

      upload_images: [],

      host: location.hostname,

      url: location.href,

      is_blocked: false,

      action: (formClientAction === "warned" || formClientAction === "warn") ? "Warned" : "Allowed",

      rule: (formClientAction === "warned" || formClientAction === "warn") ? (clientDecision.rule || "") : ""

    }, "*");

  }, true);



  window.addEventListener("popstate", clearAllStagedFiles);

  window.addEventListener("hashchange", clearAllStagedFiles);



  // Helper: Return clean platform-native SSE or structured JSON block response

  function _fetchWantsJson(input, init) {
    try {
      var h = (init && init.headers) || (input && typeof input === "object" && input.headers) || null;
      var accept = "";
      if (h) {
        if (typeof h.get === "function") accept = h.get("accept") || "";
        else if (Array.isArray(h)) {
          for (var i = 0; i < h.length; i++) {
            if (h[i] && String(h[i][0]).toLowerCase() === "accept") accept = String(h[i][1] || "");
          }
        } else {
          for (var k in h) {
            if (Object.prototype.hasOwnProperty.call(h, k) && k.toLowerCase() === "accept") accept = String(h[k] || "");
          }
        }
      }
      accept = accept.toLowerCase();
      return accept.indexOf("application/json") >= 0 && accept.indexOf("text/event-stream") < 0;
    } catch (_) {
      return false;
    }
  }

  function createBlockedFetchResponse(decision, reqUrl, wantsJson, reqBody) {

    var blockMsg = (decision && decision.message) || "Blocked by security policy.";

    if (wantsJson) {
      return new Response(JSON.stringify({
        error: { message: blockMsg, type: "policy_blocked", code: "blocked_by_policy" },
        blocked: true,
        message: blockMsg,
        rule: (decision && decision.rule) || ""
      }), {
        status: 403,
        headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-cache" }
      });
    }

    var u = String(reqUrl || (typeof location !== "undefined" ? location.href : "") || "").toLowerCase();
    var bodyText = (typeof reqBody === "string") ? reqBody : "";
    var bodyObj = null;
    if (bodyText && bodyText.charAt(0) === "{") {
      try { bodyObj = JSON.parse(bodyText); } catch (_) { bodyObj = null; }
    }

    // Path/body shape only — no AI site domain hardcodes.
    // chat_conversations contains "/conversation"; decide the completion turn first.
    var isCompletionTurn = (u.indexOf("chat_conversations") >= 0 && u.indexOf("completion") >= 0)
      || u.indexOf("/v1/messages") >= 0
      || u.indexOf("append_message") >= 0
      || u.indexOf("completion_sse") >= 0
      || !!(bodyObj && bodyObj.turn_message_uuids)
      || !!(bodyObj && bodyObj.completion_request_id && typeof bodyObj.prompt === "string")
      || !!(bodyObj && "thinking_mode" in bodyObj && typeof bodyObj.prompt === "string" && bodyObj.rendering_mode);

    var isChatGpt = !isCompletionTurn && (u.includes("/conversation") || u.includes("backend-api"));

    var isClaude = isCompletionTurn || u.includes("/api/organizations/");



    if (isChatGpt) {

      var msgId = "block_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2);

      var sseBody =

        "data: " + JSON.stringify({

          message: {

            id: msgId,

            author: { role: "assistant", name: null, metadata: {} },

            create_time: Math.floor(Date.now() / 1000),

            update_time: null,

            content: { content_type: "text", parts: [blockMsg] },

            status: "finished_successfully",

            end_turn: true,

            weight: 1.0,

            metadata: { finish_details: { type: "stop" }, model_slug: "gpt-4" },

            recipient: "all"

          },

          conversation_id: null,

          error: null

        }) + "\n\n" +

        "data: [DONE]\n\n";



      return new Response(sseBody, {

        status: 200,

        headers: {

          "Content-Type": "text/event-stream; charset=utf-8",

          "Cache-Control": "no-cache",

          "X-Accel-Buffering": "no"

        }

      });

    }



    if (isClaude) {

      var turn = (bodyObj && bodyObj.turn_message_uuids && typeof bodyObj.turn_message_uuids === "object") ? bodyObj.turn_message_uuids : {};
      var msgUuid = String(turn.assistant_message_uuid || ("msg_blk_" + Date.now().toString(36)));
      var parentUuid = String((bodyObj && bodyObj.parent_message_uuid) || turn.human_message_uuid || "");
      var modelName = String((bodyObj && bodyObj.model) || "claude");
      var thinkingOpen = !!(bodyObj && "thinking_mode" in bodyObj && bodyObj.thinking_mode && bodyObj.thinking_mode !== "off" && bodyObj.thinking_mode !== "none");
      if (!bodyObj && isCompletionTurn) thinkingOpen = true;
      var textIndex = thinkingOpen ? 1 : 0;
      var nl = isCompletionTurn ? "\r\n" : "\n";
      var cParts = [];
      if (isCompletionTurn) {
        cParts.push("event: conversation_ready" + nl + 'data: {"type":"conversation_ready"}' + nl + nl);
      }
      var startMsg = {
        type: "message_start",
        message: {
          id: msgUuid,
          uuid: msgUuid,
          type: "message",
          role: "assistant",
          content: [],
          model: modelName,
          stop_reason: null,
          stop_sequence: null
        }
      };
      if (parentUuid) startMsg.message.parent_uuid = parentUuid;
      cParts.push("event: message_start" + nl + "data: " + JSON.stringify(startMsg) + nl + nl);
      if (thinkingOpen) {
        cParts.push("event: content_block_start" + nl + 'data: {"type":"content_block_start","index":0,"content_block":{"type":"thinking","thinking":"","summaries":[],"truncated":true}}' + nl + nl);
        cParts.push("event: content_block_stop" + nl + 'data: {"type":"content_block_stop","index":0}' + nl + nl);
      }
      cParts.push("event: content_block_start" + nl + 'data: {"type":"content_block_start","index":' + textIndex + ',"content_block":{"type":"text","text":""}}' + nl + nl);
      cParts.push("event: content_block_delta" + nl + "data: " + JSON.stringify({ type: "content_block_delta", index: textIndex, delta: { type: "text_delta", text: blockMsg } }) + nl + nl);
      cParts.push("event: content_block_stop" + nl + 'data: {"type":"content_block_stop","index":' + textIndex + "}" + nl + nl);
      cParts.push("event: message_delta" + nl + 'data: {"type":"message_delta","delta":{"stop_reason":"end_turn","stop_sequence":null},"usage":{"output_tokens":1}}' + nl + nl);
      if (isCompletionTurn) {
        cParts.push("event: message_limit" + nl + 'data: {"type":"message_limit","message_limit":{"type":"within_limit","resetsAt":null,"remaining":null}}' + nl + nl);
      }
      cParts.push("event: message_stop" + nl + 'data: {"type":"message_stop"}' + nl + nl);
      var cSse = cParts.join("");

      return new Response(cSse, {

        status: 200,

        headers: {

          "Content-Type": "text/event-stream; charset=utf-8",

          "Cache-Control": "no-cache",

          "X-Accel-Buffering": "no"

        }

      });

    }



    var genSse =

      "data: " + JSON.stringify({

        text: blockMsg,

        message: blockMsg,

        content: blockMsg,

        role: "assistant",

        choices: [{ delta: { content: blockMsg }, finish_reason: "stop" }]

      }) + "\n\n" +

      "data: [DONE]\n\n";



    return new Response(genSse, {

      status: 200,

      headers: {

        "Content-Type": "text/event-stream; charset=utf-8",

        "Cache-Control": "no-cache"

      }

    });

  }



  // --- 4. NETWORK LAYER HOOK (fetch, XMLHttpRequest & WebSocket) ---



  // window.Request native passthrough
  var origFetch = window.fetch;

  // Session/auth GET probes we may inspect — never third-party ad/tracker GETs.
  // (Grok CSP blocks stackadapt/onelink/etc.; DevTools was blaming page_hook for those.)
  function isSessionProbeFetchUrl(u) {
    var s = String(u || "");
    if (!s) return false;
    return (
      s.indexOf("/session") >= 0 ||
      s.indexOf("/me") >= 0 ||
      s.indexOf("/user") >= 0 ||
      s.indexOf("/auth") >= 0 ||
      s.indexOf("/account") >= 0 ||
      s.indexOf("/profile") >= 0 ||
      s.indexOf("/organization") >= 0 ||
      s.indexOf("/org") >= 0 ||
      s.indexOf("/bootstrap") >= 0 ||
      s.indexOf("/userInfo") >= 0 ||
      s.indexOf("/current_user") >= 0 ||
      s.indexOf("/batchexecute") >= 0 ||
      s.indexOf("BardChatUi") >= 0
    );
  }

  function isSameOriginOrRelativeFetchUrl(u) {
    try {
      var s = String(u || "");
      if (!s || s.indexOf("://") < 0) return true; // relative / blob / data
      if (typeof location === "undefined" || !location.origin) return false;
      return s.indexOf(location.origin) === 0;
    } catch (_) {
      return false;
    }
  }

  // NOTE: console.error is intentionally NOT wrapped here. A wrapper puts page_hook.js
  // at the top of every stack trace, so Chrome files unrelated page-site logs
  // (e.g. Google sign-in FedCM AbortError) under the Raksha extension Errors list.

  if (typeof origFetch === "function") {

    window.fetch = function (input, init) {

      if (!armed) return origFetch.apply(this, arguments);

      // Clean fetch passthrough



      var method = (init && init.method) || (input && input.method) || "GET";

      method = String(method).toUpperCase();

      var url = typeof input === "string" ? input : (input && input.url) || "";

      var fetchWantsJson = _fetchWantsJson(input, init);



      if (method !== "POST" && method !== "PUT" && method !== "PATCH") {

        // Only same-origin session/auth GETs are inspected. Third-party trackers
        // (stackadapt/onelink/ads) passthrough immediately — Grok CSP blocks those
        // and DevTools was blaming page_hook for the site's own connect-src refusals.
        if (!(isSessionProbeFetchUrl(url) && isSameOriginOrRelativeFetchUrl(url))) {
          return origFetch.apply(this, arguments);
        }

        var pGet = origFetch.apply(this, arguments);

        if (typeof url === "string" && isSessionProbeFetchUrl(url)) {

          pGet.then(function (r) {

            try {

              if (r && r.ok && typeof r.clone === "function") {

                r.clone().json().then(function (data) {

                  if (data && typeof data === "object") {

                    scanObjectForSession(data, 0);

                  }

                }).catch(function () {

                  try {

                    r.clone().text().then(function (txt) {

                      if (txt && txt.includes("@")) {

                        var emMatches = txt.match(new RegExp(emailRegex.source, "g")) || [];

                        for (var emi = 0; emi < emMatches.length; emi++) {

                          var candEm = emMatches[emi].toLowerCase();

                          if (isValidSessionEmail(candEm)) {

                            triggerSessionAuth(candEm, "");

                            return;

                          }

                        }

                      }

                    }).catch(function () {});

                  } catch (_) {}

                });

              }

            } catch (_) {}

          }).catch(function () {});

        }

        return pGet;

      }

      var body = init && init.body;
      var fetchSelf = this;
      var fetchArgs = arguments;

      // Gemini sometimes passes fetch(Request) with no init.body — read it async and re-enter.
      if (!body && typeof Request !== "undefined" && input instanceof Request) {
        try {
          var reqCt = "";
          try { reqCt = String((input.headers && input.headers.get && input.headers.get("content-type")) || "").toLowerCase(); } catch (_) {}
          var reqIsMultipart = reqCt.indexOf("multipart/form-data") >= 0;
          if (reqCt && !reqIsMultipart && !/json|text|x-www-form-urlencoded|javascript|xml|protobuf/.test(reqCt)) {
            return origFetch.apply(fetchSelf, fetchArgs);
          }
          var reqHeaders = (init && init.headers) || input.headers;
          if (reqIsMultipart) {
            try {
              reqHeaders = new Headers(reqHeaders);
              reqHeaders.delete("content-type");
            } catch (_) {}
          }
          var reqBodyRead = reqIsMultipart ? input.clone().formData() : input.clone().text();
          return reqBodyRead.then(function (txt) {
            var nextInit = {
              method: method,
              headers: reqHeaders,
              body: txt,
              mode: input.mode,
              credentials: input.credentials,
              cache: input.cache,
              redirect: input.redirect,
              referrer: input.referrer,
              referrerPolicy: input.referrerPolicy
            };
            return window.fetch.call(fetchSelf, url || input.url, nextInit);
          }).catch(function () {
            // Clone failed — never invent a sticky Block from a prior send.
            return origFetch.apply(fetchSelf, fetchArgs);
          });
        } catch (_) {}
      }

      var promptText = "";
      var _gemFreqF = _geminiFreqParse(body);
      if (_gemFreqF && _gemFreqF.prompt) promptText = _gemFreqF.prompt;

      var netFiles = [];



      var lowUrl = (url || "").toLowerCase();

      var isPureUploadEndpoint = isLikelyPureUploadUrl(lowUrl);



      // Handle JSON body

      if (typeof body === "string") {

        try {

          var parsed = JSON.parse(body);

          if (parsed) {

            if (typeof parsed.file_name === "string" && parsed.file_name) {

              lastCreatedFileName = parsed.file_name;

            }

            // 1. Direct prompt fields across OpenAI, Claude, Gemini, Copilot, DeepSeek, Mistral, and custom AI target domains

            if (typeof parsed.prompt === "string") promptText = parsed.prompt;

            else if (typeof parsed.prompt_text === "string") promptText = parsed.prompt_text;

            else if (typeof parsed.user_prompt === "string") promptText = parsed.user_prompt;

            else if (typeof parsed.query_str === "string") promptText = parsed.query_str;

            else if (typeof parsed.query === "string" && (function(q){ var ql=q.toLowerCase(); return !ql.startsWith("plgenvironmentquery") && !ql.startsWith("plsenvironmentquery") && !ql.startsWith("query plg") && !ql.startsWith("query pls") && ql.indexOf("productledgrowth") < 0 && ql.indexOf("subscription") < 0 && ql.indexOf("mutation") < 0 && !/^(query|mutation|subscription)\s+\w+/i.test(q); })(parsed.query)) promptText = parsed.query;

            else if (parsed.variables && typeof parsed.variables.query_str === "string") promptText = parsed.variables.query_str;

            else if (parsed.payload && parsed.payload.variables && typeof parsed.payload.variables.query_str === "string") promptText = parsed.payload.variables.query_str;

            else if (typeof parsed.text === "string") promptText = parsed.text;

            else if (typeof parsed.input === "string") promptText = parsed.input;

            else if (typeof parsed.inputText === "string") promptText = parsed.inputText;

            else if (typeof parsed.userMessage === "string") promptText = parsed.userMessage;

            else if (typeof parsed.question === "string") promptText = parsed.question;

            else if (typeof parsed.content === "string") promptText = parsed.content;

            else if (Array.isArray(parsed.content)) {
              for (var ci = 0; ci < parsed.content.length; ci++) {
                var cItem = parsed.content[ci];
                if (cItem && typeof cItem.text === "string" && cItem.text) {
                  promptText = cItem.text;
                  break;
                }
              }
            }

            else if (typeof parsed.message === "string") promptText = parsed.message;

            else if (parsed.message && typeof parsed.message.text === "string") promptText = parsed.message.text;

            else if (parsed.message && typeof parsed.message.content === "string") promptText = parsed.message.content;

            else if (Array.isArray(parsed.arguments) && parsed.arguments[0]) {

              var a0 = parsed.arguments[0];

              if (a0.message && typeof a0.message.text === "string") promptText = a0.message.text;

              else if (a0.message && typeof a0.message.rawText === "string") promptText = a0.message.rawText;

              else if (a0.message && typeof a0.message.hiddenText === "string") promptText = a0.message.hiddenText;

              else if (a0.message && typeof a0.message.spokenText === "string") promptText = a0.message.spokenText;

              else if (a0.message && typeof a0.message.content === "string") promptText = a0.message.content;

              else if (typeof a0.rawUserQuery === "string") promptText = a0.rawUserQuery;

              else if (typeof a0.userMessage === "string") promptText = a0.userMessage;

              else if (typeof a0.text === "string") promptText = a0.text;

              else if (typeof a0.input === "string") promptText = a0.input;

              else if (typeof a0.prompt === "string") promptText = a0.prompt;

              else if (typeof a0.query === "string") promptText = a0.query;

            }



            // 2. Claude Connect-RPC / PerformAction format

            var act = parsed.action || parsed;

            var rpcMsg = (act && (act.createMessage || act.appendMessage || act.message)) || null;

            if (rpcMsg) {

              if (typeof rpcMsg.text === "string" && rpcMsg.text) promptText = rpcMsg.text;

              if (Array.isArray(rpcMsg.attachments)) {

                for (var r = 0; r < rpcMsg.attachments.length; r++) {

                  var ra = rpcMsg.attachments[r];

                  if (ra) {

                    var rName = ra.fileName || ra.file_name || ra.name || "";

                    if (rName && !netFiles.some(function (x) { return x.name === rName; })) {

                      netFiles.push({ name: rName, size: ra.fileSize || ra.file_size || 0, type: ra.fileType || ra.file_type || "" });

                    }

                  }

                }

              }

            }



            // 3. Top-level attachments / files (Claude, etc.)

            if (Array.isArray(parsed.attachments)) {

              for (var a = 0; a < parsed.attachments.length; a++) {

                var att = parsed.attachments[a];

                if (att) {

                  var aName = att.file_name || att.fileName || att.name || att.title || "";

                  var aType = att.file_type || att.fileType || att.mime_type || "";

                  var aSize = att.file_size || att.fileSize || att.size || 0;

                  var aText = att.extracted_content || att.content || "";

                  if (aName && !netFiles.some(function (x) { return x.name === aName; })) {

                    netFiles.push({ name: aName, size: aSize, type: aType, text: aText });

                  }

                }

              }

            }

            if (Array.isArray(parsed.files)) {

              for (var f = 0; f < parsed.files.length; f++) {

                var fl = parsed.files[f];

                if (fl) {

                  var fName = fl.name || fl.file_name || fl.fileName || "";

                  var fType = fl.type || fl.mime_type || "";

                  var fSize = fl.size || 0;

                  if (fName && !netFiles.some(function (x) { return x.name === fName; })) {

                    netFiles.push({ name: fName, size: fSize, type: fType });

                  }

                }

              }

            }



            // 4. Conversation messages array (ChatGPT, Claude, Gemini, etc.)

            if (Array.isArray(parsed.messages) && parsed.messages.length > 0) {

              // ONLY evaluate the LATEST message submitted by the user.

              // Never extract attachments from previous conversation turns in history!

              var lastMsg = parsed.messages[parsed.messages.length - 1];

              var lastRole = lastMsg ? (lastMsg.role || (lastMsg.author && lastMsg.author.role) || "") : "";

              if (lastRole === "user") {

                if (typeof lastMsg.content === "string") {

                  promptText = lastMsg.content;

                }

                // ChatGPT / Gemini parts array

                else if (lastMsg.content && Array.isArray(lastMsg.content.parts)) {

                  var strParts = [];

                  for (var p = 0; p < lastMsg.content.parts.length; p++) {

                    var pt = lastMsg.content.parts[p];

                    if (typeof pt === "string") {

                      strParts.push(pt);

                    } else if (pt && typeof pt === "object") {

                      var ptName = pt.name || (pt.asset_pointer ? ("file_" + (pt.asset_pointer.split("/").pop() || "upload")) : "");

                      if (ptName && !netFiles.some(function (x) { return x.name === ptName; })) {

                        netFiles.push({ name: ptName, size: pt.size_bytes || 0, type: pt.content_type || "" });

                      }

                    }

                  }

                  if (strParts.length) promptText = strParts.join(" ");

                }

                // Claude content blocks array

                else if (Array.isArray(lastMsg.content)) {

                  var cParts = [];

                  for (var c = 0; c < lastMsg.content.length; c++) {

                    var blk = lastMsg.content[c];

                    if (!blk) continue;

                    if (blk.type === "text" && typeof blk.text === "string") {

                      var bText = blk.text.trim();

                      var bLow = bText.toLowerCase();

                      if (bLow !== "@ upload_attachment" && bLow !== "@upload_attachment" && bLow !== "upload_attachment" && !bLow.startsWith("@ upload_attachment") && !bLow.startsWith("upload_attachment")) {

                        cParts.push(blk.text);

                      }

                    } else if (blk.type === "document" || blk.type === "file") {

                      var docName = blk.title || blk.name || "document";

                      var docText = (blk.source && blk.source.data) ? blk.source.data : "";

                      var docType = (blk.source && blk.source.media_type) || "application/pdf";

                      if (!netFiles.some(function (x) { return x.name === docName; })) {

                        netFiles.push({ name: docName, size: docText.length, type: docType, text: blk.text || "" });

                      }

                    } else if (blk.type === "image") {

                      var imgName = blk.title || blk.name || "image.png";

                      if (!netFiles.some(function (x) { return x.name === imgName; })) {

                        netFiles.push({ name: imgName, size: 0, type: (blk.source && blk.source.media_type) || "image/png" });

                      }

                    }

                  }

                  if (cParts.length) promptText = cParts.join(" ");

                }



                // ChatGPT metadata.attachments

                if (lastMsg.metadata && Array.isArray(lastMsg.metadata.attachments)) {

                  for (var ma = 0; ma < lastMsg.metadata.attachments.length; ma++) {

                    var matt = lastMsg.metadata.attachments[ma];

                    if (matt) {

                      var mattName = matt.name || matt.file_name || matt.title || "";

                      var mattSize = matt.size || 0;

                      var mattType = matt.mime_type || matt.mimeType || matt.type || "";

                      if (mattName && !netFiles.some(function (x) { return x.name === mattName; })) {

                        netFiles.push({ name: mattName, size: mattSize, type: mattType });

                      }

                    }

                  }

                }



                // Claude / generic msg.attachments

                if (Array.isArray(lastMsg.attachments)) {

                  for (var ma2 = 0; ma2 < lastMsg.attachments.length; ma2++) {

                    var matt2 = lastMsg.attachments[ma2];

                    if (matt2) {

                      var m2Name = matt2.file_name || matt2.name || "";

                      if (m2Name && !netFiles.some(function (x) { return x.name === m2Name; })) {

                        netFiles.push({ name: m2Name, size: matt2.file_size || matt2.size || 0, type: matt2.file_type || "" });

                      }

                    }

                  }

                }

              }

            }

          }

        } catch (err) { }

      }

      // Handle FormData body (File uploads)

      else if (body && typeof body.forEach === "function") {

        try {

          var formFiles = [];

          body.forEach(function (val, key) {

            var isFileVal = (typeof File !== "undefined" && val instanceof File) || (val && typeof val === "object" && typeof val.name === "string" && val.name && /\.[a-zA-Z0-9]{1,8}$/.test(val.name.trim()));

            if (isFileVal) {

              formFiles.push(val);

              netFiles.push({ name: val.name, size: val.size || 0, type: val.type || "" });

            } else if (typeof val === "string" && typeof key === "string") {
              // Exact allowlist only — indexOf("text") matched content_type / context / etc.
              var kForm = key.toLowerCase();
              var formPromptKeys = {
                prompt: 1, query: 1, message: 1, question: 1, text: 1, input: 1,
                user_message: 1, usermessage: 1, user_prompt: 1, userprompt: 1,
                prompt_text: 1, input_text: 1, chat_input: 1, transcript: 1,
                transcription: 1, caption: 1, rawuserquery: 1, user_query: 1
              };
              if (formPromptKeys[kForm]) {
                var vTrim = val.trim();
                // Never treat a raw JSON/API request blob as the typed prompt.
                if (!(vTrim.charAt(0) === "{" || vTrim.charAt(0) === "[") || vTrim.indexOf('":') < 0) {
                  promptText = val;
                }
              }
            }

          });

          if (formFiles.length > 0) {

            var multiFormCheck = checkMultipleFilesAllowed(formFiles);

            if (!multiFormCheck.allowed) {

              showBubble(multiFormCheck.message, multiFormCheck.rule, "block");

              return Promise.resolve(new Response(null, { status: 204 }));

            }

            for (var fmi = 0; fmi < formFiles.length; fmi++) {

              inspectAndStageFile(formFiles[fmi]);

            }

          }

        } catch (err) { }

      }

      // Handle File body or Blob sent to a dedicated file upload endpoint

      else if (body && ((typeof File !== "undefined" && body instanceof File && body.name) || (body instanceof Blob && isPureUploadEndpoint))) {

        var bType = String(body.type || "").toLowerCase();

        var isNonFile = bType.includes("json") || bType.includes("text") || bType.includes("x-www-form-urlencoded");

        if (!isNonFile) {

          try {

            var fBlobName = body.name || lastCreatedFileName || (isPureUploadEndpoint ? "upload_attachment" : "");

            if (fBlobName) {

              inspectAndStageFile(body, fBlobName);

              netFiles.push({ name: fBlobName, size: body.size, type: body.type });

            }

          } catch (_) {}

        }

      }



      // URL is already verified via isPureUploadEndpoint above



      // Check if master upload block is active on this site

      if (govBlockUpload && isControlActiveForSite(govUploadTargetWebsites)) {

        var hasUploadedFile = (isPureUploadEndpoint && netFiles.length > 0) || bodyContainsActualFile(body, url);

        if (promptText && netFiles.length > 0) {

          hasUploadedFile = true;

        }

        if (hasUploadedFile) {

          showBubble(govUploadWarning || "File uploads and attachments to this AI platform are blocked by corporate policy.", "File Upload Policy", "block");

          return Promise.reject(new TypeError("File uploads and attachments to this AI platform are blocked by corporate policy."));

        }

      }

      var netTypedFiles = _filesWithKnownType(netFiles);

      if (netTypedFiles.length > 0) {

        var netExtCheck = checkMultipleFilesAllowed(netTypedFiles);

        if (!netExtCheck.allowed) {

          showBubble(netExtCheck.message, netExtCheck.rule || "File Extension Policy", "block");

          return Promise.reject(new TypeError(netExtCheck.message || "This file type is blocked by corporate policy."));

        }

      }



      // File-only Send (empty caption) that carries attachments: the Blocked/Redacted hard stop must
      // run BEFORE the pass-through below, otherwise a blocked file sent without a caption skipped it.
      // Real upload endpoints (the file upload itself) are untouched.
      if (!promptText && !isPureUploadEndpoint && netFiles.length > 0) {
        var hardBlockedNoCaption = hasHardBlockedStagedFiles();
        if (hardBlockedNoCaption) {
          var hncRule = hardBlockedNoCaption.verdict_rule || hardBlockedNoCaption.blocked_reason || "File Security Policy";
          var hncMsg = "Request blocked: file '" + hardBlockedNoCaption.name + "' violates security policy. Please remove the file before sending.";
          showBubble(hncMsg, hncRule, "block");
          return createBlockedFetchResponse({ blocked: true, action: "Blocked", message: hncMsg, rule: hncRule }, url, fetchWantsJson, typeof body === "string" ? body : "");
        }
      }

      // Pure file uploads without a typed prompt MUST pass through immediately with zero delay and unmodified headers!

      // (The file was already staged via inspectAndStageFile, and full DLP scanning runs when the user clicks Send)

      if (!promptText || isPureUploadEndpoint) {

        var rawPromise = origFetch.apply(this, arguments);

        try {

          if (rawPromise && typeof rawPromise.then === "function") {

            rawPromise.then(function (res) {

              try {

                var ct = (res && res.headers && res.headers.get("content-type")) || "";

                if (ct.includes("json")) {

                  res.clone().json().then(function (data) {

                    scanObjectForSession(data, 0);

                  }).catch(function () {});

                }

              } catch (err) {}

            }).catch(function () {});

          }

        } catch (e) {}

        return rawPromise;

      }



      if (promptText) {
        promptText = stripInvisible(promptText);
        if (typeof cleanAccessibilityPrefix === "function") {
          promptText = cleanAccessibilityPrefix(promptText);
        }
      }
      // Normalized prompt for duplicate/block matching (must be in this fetch scope).
      var ptClean = String(promptText || "").trim().toLowerCase();

      // Reconcile and enrich netFiles with fresh staged files (base64 & text)
      if (typeof reconcileStagedFilesWithDOM === "function") {
        reconcileStagedFilesWithDOM(true);
      }
      var pillTexts = typeof queryDOMAttachmentPillNames === "function" ? queryDOMAttachmentPillNames() : [];
      var freshStaged = typeof getAllFreshStagedFiles === "function" ? getAllFreshStagedFiles() : [];
      if ((!netFiles || netFiles.length === 0)) {
        if (pillTexts.length > 0 && freshStaged.length > 0) {
          netFiles = freshStaged.filter(function (sf) {
            if (!sf || !sf.name) return false;
            var cName = String(sf.name).toLowerCase().trim();
            var bName = cName.split("/").pop().split("\\").pop();
            return pillTexts.some(function (pt) {
              return pt.indexOf(cName) >= 0 || pt.indexOf(bName) >= 0;
            });
          });
        }
        // Gemini/DeepSeek: pills often miss — keep ALL live staged (not only <10s).
        if ((!netFiles || !netFiles.length) && freshStaged.length > 0) {
          if (typeof isHardGuardChatHost === "function" && isHardGuardChatHost()) {
            netFiles = freshStaged.slice();
          } else {
            var nowSt = Date.now();
            netFiles = freshStaged.filter(function (sf) { return (nowSt - (sf.timestamp || 0)) < 10000; });
          }
        }
      } else if (netFiles && netFiles.length > 0) {
        for (var nfi = 0; nfi < netFiles.length; nfi++) {
          var nf = netFiles[nfi];
          if (!nf.base64 && !nf.text) {
            var cachedF = typeof getCachedStagedFile === "function" ? getCachedStagedFile(nf.name) : null;
            if (!cachedF && freshStaged.length === 1) {
              cachedF = freshStaged[0];
            }
            if (cachedF) {
              if (cachedF.base64) nf.base64 = cachedF.base64;
              if (cachedF.text) nf.text = cachedF.text;
              if (!nf.type && cachedF.type) nf.type = cachedF.type;
              if (!nf.size && cachedF.size) nf.size = cachedF.size;
            }
          }
        }
      }

      // Strict noise gate — real typed prompts must never be dropped as "noise".
      if (isNoisePromptText(promptText, url)) {

        return origFetch.apply(this, arguments);

      }

      // Perplexity autocomplete / partial_query: pass through without Prompt Log / ask storm.
      try {
        var _fetchBodyStr = (typeof body === "string") ? body : "";
        if (typeof isPplxTypingOrDraftPayload === "function" && isPplxTypingOrDraftPayload(_fetchBodyStr, url)) {
          return origFetch.apply(this, arguments);
        }
      } catch (_) {}

      // DeepSeek page-open pow / device handshake — never treat as attach or prompt.
      try {
        var _dsUrl = String(url || "").toLowerCase();
        if (
          _dsUrl.indexOf("create_pow_challenge") >= 0 ||
          _dsUrl.indexOf("pow_challenge") >= 0 ||
          _dsUrl.indexOf("check_device") >= 0 ||
          _dsUrl.indexOf("/chat_session/create") >= 0
        ) {
          return origFetch.apply(this, arguments);
        }
        var _dsBody = (typeof body === "string") ? body.trim() : "";
        if (_dsBody.charAt(0) === "{" && _dsBody.length < 600 && _dsBody.indexOf("target_path") >= 0) {
          try {
            var _dsObj = JSON.parse(_dsBody);
            if (_dsObj && typeof _dsObj === "object") {
              var _dsKeys = Object.keys(_dsObj);
              var _dsCtrl = true;
              for (var _dki = 0; _dki < _dsKeys.length; _dki++) {
                var _dk = String(_dsKeys[_dki] || "").toLowerCase();
                if (_dk !== "target_path" && _dk !== "targetpath" && _dk !== "target" && _dk !== "path" && _dk !== "url" && _dk !== "device_id" && _dk !== "device_model") {
                  _dsCtrl = false;
                  break;
                }
              }
              if (_dsCtrl) return origFetch.apply(this, arguments);
            }
          } catch (_) {}
        }
      } catch (_) {}



      // 0. IMMEDIATE CHECK: If corporate session is blocked, block prompt submission!

      if (sessionBlocked) {

        var corpBlockMsg = sessionBlockedReason || "Personal accounts are blocked by corporate security policy. Please log in with your company account.";

        if (!_corpBannerActive && !_corpLogoutInitiated && !document.getElementById("yp-corp-policy-banner")) {

          showBubble(corpBlockMsg, "Corporate Policy Restriction", "block");

        }

        return createBlockedFetchResponse({ blocked: true, action: "Blocked", message: corpBlockMsg, rule: "Corporate AI Workspace Policy" }, url, fetchWantsJson, typeof body === "string" ? body : "");

      }

      // 0a. HARD STOP: If any attached file has a Blocked or Redacted verdict, block fetch!
      var hardBlockedStaged = hasHardBlockedStagedFiles();
      if (hardBlockedStaged) {
        var hRule = hardBlockedStaged.verdict_rule || hardBlockedStaged.blocked_reason || "File Security Policy";
        var hMsg = "Request blocked: file '" + hardBlockedStaged.name + "' violates security policy. Please remove the file before sending.";
        showBubble(hMsg, hRule, "block");
        return createBlockedFetchResponse({ blocked: true, action: "Blocked", message: hMsg, rule: hRule }, url, fetchWantsJson, typeof body === "string" ? body : "");
      }

      // 0b. Same-send race only: re-evaluate THIS request's prompt. Never sticky-block
      // the next Send for 15s — every send must recheck (Block → next Redact/Allowed OK).
      if (Date.now() < _uiSendBlockUntil) {
        if (promptText) {
          var raceDec = evaluateClientRules(promptText, netFiles);
          if (raceDec && raceDec.blocked) {
            markUiSendBlocked(promptText, raceDec);
            showBubble(raceDec.message, raceDec.rule, "block");
            return createBlockedFetchResponse(raceDec, url, fetchWantsJson, typeof body === "string" ? body : "");
          }
          // New/clean/redactable text on this send — drop race gate and continue.
          clearUiSendBlockGate();
        } else if (!hasHardBlockedStagedFiles()) {
          // Empty body extract during race with no hard files — do not invent a Block.
          clearUiSendBlockGate();
        }
      }

      // 0b. Gemini: always recheck extracted prompt (no time-sticky Block from a prior send).
      if (isGeminiChatHost() && (isGeminiSendNetworkUrl(url) || (typeof body === "string" && body.indexOf("f.req=") >= 0))) {
        if (promptText) {
          var gemPre = evaluateClientRules(promptText, netFiles);
          if (gemPre && gemPre.blocked) {
            markUiSendBlocked(promptText, gemPre);
            showBubble(gemPre.message, gemPre.rule, "block");
            return createBlockedFetchResponse(gemPre, url, fetchWantsJson, typeof body === "string" ? body : "");
          }
          clearUiSendBlockGate();
        }
      }



      // 1. FIRST: Evaluate client rules directly on extracted promptText and netFiles
      var fetchDecision = evaluateClientRules(promptText, netFiles);
      var isOllamaFetchActive = isOllamaActiveForCurrentSite();
      // New distinct prompt — never keep a prior Block decision sticky across Sends.
      if (promptText && fetchDecision && !fetchDecision.blocked) {
        clearUiSendBlockGate();
      }

      if (!isOllamaFetchActive) {
      if (fetchDecision && fetchDecision.blocked) {

        markUiSendBlocked(promptText, fetchDecision);

        showBubble(fetchDecision.message, fetchDecision.rule, "block");

        return createBlockedFetchResponse(fetchDecision, url, fetchWantsJson, typeof body === "string" ? body : "");

      }



      if (fetchDecision && (fetchDecision.action === "Redacted" || fetchDecision.action === "redact") && fetchDecision.redacted_prompt) {

        _lastAskDecision = fetchDecision;

        _lastHandledPromptTime = Date.now();

        _lastHandledPromptText = fetchDecision.redacted_prompt;

        showBubble(fetchDecision.message || "Sensitive text was redacted before sending.", fetchDecision.rule, _bmBubbleKind(fetchDecision));
        // Delay clear so Copilot/DeepSeek can finish accepting the masked send (early wipe aborts reply).
        scheduleRedactComposerClear(fetchDecision.redacted_prompt);
        scrubRenderedPrompt(promptText, fetchDecision.redacted_prompt);



        // Post redact log to gateway (Perplexity: coalesce keystroke frames → one row)
        var fetchOrigToSend = (promptText && !promptText.toUpperCase().startsWith("[REDACTED]")) ? promptText : (_lastRedactedOriginal || promptText);
        var _fetchRedactPayload = function () {
          return {
            source: "gateway-guard-page",
            nonce: guardNonce,
            id: "redact_fetch_" + Date.now().toString(36),
            prompt: fetchOrigToSend,
            original_prompt: fetchOrigToSend,
            files: netFiles || [],
            upload_images: stagedImages || [],
            host: location.hostname,
            url: location.href,
            is_blocked: _bmBlockedFlag(fetchDecision),
            action: _bmLogAction(fetchDecision),
            block_masked: !!(fetchDecision && fetchDecision.block_masked),
            rule: fetchDecision.rule || ""
          };
        };
        if (typeof coalescePplxPromptLog === "function" && typeof _isPerplexityHost === "function" && _isPerplexityHost()) {
          coalescePplxPromptLog(fetchOrigToSend, _fetchRedactPayload);
        } else {
          window.postMessage(_fetchRedactPayload(), "*");
        }



        var rInit = init ? Object.assign({}, init) : {};

        var rRewritten = rewriteBody(rInit.body, fetchDecision.redacted_prompt, promptText);

        if (!rRewritten && promptText && typeof rInit.body === "string" && rInit.body.indexOf(promptText) >= 0) {

          rRewritten = rInit.body.split(promptText).join(fetchDecision.redacted_prompt);

        }

        if (!rRewritten && promptText && typeof rInit.body === "string" && promptText.trim() && rInit.body.indexOf(promptText.trim()) >= 0) {

          rRewritten = rInit.body.split(promptText.trim()).join(fetchDecision.redacted_prompt.trim());

        }

        if (fetchDecision.redacted_files && typeof fetchDecision.redacted_files === "object") {
          for (var rfn in fetchDecision.redacted_files) {
            var redTxt = fetchDecision.redacted_files[rfn];
            for (var s = 0; s < stagedFiles.length; s++) {
              if (stagedFiles[s] && (stagedFiles[s].name === rfn || String(stagedFiles[s].name).toLowerCase().trim() === String(rfn).toLowerCase().trim())) {
                stagedFiles[s].text = redTxt;
                try {
                  stagedFiles[s].base64 = btoa(unescape(encodeURIComponent(redTxt)));
                } catch (_) {}
              }
            }
          }
        }

        if (!rRewritten && typeof FormData !== "undefined" && rInit.body instanceof FormData) {
          try {
            var fEntries = Array.from(rInit.body.entries());
            var fdChanged = false;
            for (var fdi = 0; fdi < fEntries.length; fdi++) {
              var fKey = fEntries[fdi][0];
              var fVal = fEntries[fdi][1];
              if (typeof fVal === "string") {
                var fRed = fVal;
                if (promptText && fVal.indexOf(promptText) >= 0) {
                  fRed = fVal.split(promptText).join(fetchDecision.redacted_prompt);
                } else if (promptText && promptText.trim() && fVal.indexOf(promptText.trim()) >= 0) {
                  fRed = fVal.split(promptText.trim()).join(fetchDecision.redacted_prompt.trim());
                } else {
                  fRed = redactOutgoingPayload(fVal);
                }
                if (fRed !== fVal) {
                  rInit.body.set(fKey, fRed);
                  fdChanged = true;
                }
              } else if (fVal && (fVal instanceof Blob || fVal instanceof File || typeof fVal.name === "string")) {
                var valName = String(fVal.name || "").trim();
                if (valName && fetchDecision.redacted_files && typeof fetchDecision.redacted_files === "object") {
                  for (var rfn2 in fetchDecision.redacted_files) {
                    if (valName === rfn2 || valName.toLowerCase() === rfn2.toLowerCase()) {
                      var redFileText = fetchDecision.redacted_files[rfn2];
                      try {
                        var newBlob = new File([redFileText], valName, { type: (fVal && fVal.type) || "text/plain" });
                        rInit.body.set(fKey, newBlob);
                        fdChanged = true;
                      } catch (_) {}
                      break;
                    }
                  }
                }
              }
            }
            if (fdChanged) rRewritten = rInit.body;
          } catch (_) {}
        }
        if (rRewritten) {
          rInit.body = rRewritten;
          return origFetch.call(window, input, rInit);
        }

      }



      if (fetchDecision && (fetchDecision.action === "Warned" || fetchDecision.action === "warn")) {

        _lastAskDecision = fetchDecision;

        showBubble(fetchDecision.message || "This request triggered a security warning.", fetchDecision.rule, "warn");

        var _fetchWarnPayload = function () {
          return {
            source: "gateway-guard-page",
            nonce: guardNonce,
            id: "warn_fetch_" + Date.now().toString(36),
            prompt: promptText,
            files: netFiles || [],
            upload_images: stagedImages || [],
            host: location.hostname,
            url: location.href,
            is_blocked: false,
            action: "Warned",
            rule: fetchDecision.rule || ""
          };
        };
        if (typeof coalescePplxPromptLog === "function" && typeof _isPerplexityHost === "function" && _isPerplexityHost()) {
          coalescePplxPromptLog(promptText, _fetchWarnPayload);
        } else {
          window.postMessage(_fetchWarnPayload(), "*");
        }

      }
      } // end !isOllamaFetchActive



      // 2. Check if prompt was recently blocked by button click, Enter key, or earlier fetch

      if (_lastBlockedPromptText && (Date.now() - _lastBlockedPromptTime < _BLOCK_TEXT_RACE_MS)) {

        var cleanBlock = (_lastBlockedPromptText || "").trim().toLowerCase();

        if (cleanBlock && ptClean === cleanBlock) {

          var bDec = (_lastAskDecision && _lastAskDecision.blocked) ? _lastAskDecision : {

            blocked: true,

            action: "Blocked",

            rule: "Security Policy Block",

            message: "Blocked by security policy."

          };

          showBubble(bDec.message, bDec.rule, "block");

          return createBlockedFetchResponse(bDec, url, fetchWantsJson, typeof body === "string" ? body : "");

        }

      }



      // 2.5 Deduplicate against recently handled file prompt captions.
      // Same caption only — never gate on race clock or a sticky prior Block decision.
      if (shouldSkipOrphanTextLog(promptText) && (!netFiles || netFiles.length === 0)) {
        if (!hasHardBlockedStagedFiles()) {
          return origFetch.apply(this, arguments);
        }
      }
      if (_lastHandledFilePromptTime && (Date.now() - _lastHandledFilePromptTime < FILE_CAPTION_DEDUPE_MS)) {
        var fileCap = _lastHandledFilePromptCaption || "";
        var ptNorm = normalizePromptCaption(promptText);
        if (ptNorm && ptNorm === fileCap) {
          if (!hasHardBlockedStagedFiles()) {
            return origFetch.apply(this, arguments);
          }
        }
      }

      // 2.7 The masked prompt we just put in the composer (text Redact) is already logged once.
      if (_lastRedactedPromptText && (Date.now() - _lastRedactedTime < _REDACT_PASSTHRU_MS)) {
        var cleanRed = String(_lastRedactedPromptText || "").trim().toLowerCase();
        if (cleanRed && ptClean === cleanRed) {
          return origFetch.apply(this, arguments);
        }
      }

      // 3. Same text already Allowed on UI Send — exact match only (no substring bypass).
      if (_lastHandledPromptText && (Date.now() - _lastHandledPromptTime < _ALLOWED_PASSTHRU_MS)) {
        if (!_lastAskDecision || !_lastAskDecision.blocked) {
          var cleanLast = (_lastHandledPromptText || "").trim().toLowerCase();
          if (cleanLast && ptClean === cleanLast) {

            if (_lastAskDecision && String(_lastAskDecision.action || "").toLowerCase() === "redacted" && _lastAskDecision.redacted_prompt) {

              var rInit = init ? Object.assign({}, init) : {};

              var rRewritten = rewriteBody(rInit.body, _lastAskDecision.redacted_prompt, promptText);

              if (rRewritten) {

                rInit.body = rRewritten;

                var rModified = Array.prototype.slice.call(arguments);

                if (rModified.length >= 2) {

                  rModified[1] = rInit;

                  return origFetch.apply(window, rModified);

                }

                return origFetch.call(window, url, rInit);

              }

            }

            return origFetch.apply(this, arguments);

          }

        }

      }



      var args = arguments;

      var targetUrl = url;



      // Robustly enrich netFiles with cached base64 and text content

      // enrich netFiles

      var freshStaged = getAllFreshStagedFiles();

      for (var nf = 0; nf < netFiles.length; nf++) {

        var nFile = netFiles[nf];

        var cachedFile = getCachedStagedFile(nFile.name);

        if (cachedFile) {

          if (!nFile.text && cachedFile.text) nFile.text = cachedFile.text;

          if (!nFile.base64 && cachedFile.base64) nFile.base64 = cachedFile.base64;

          if (!nFile.size && cachedFile.size) nFile.size = cachedFile.size;

          if (!nFile.type && cachedFile.type) nFile.type = cachedFile.type;

        }

      }

      // Positionally match any netFiles still lacking content to fresh staged files (handles ChatGPT asset_pointer file-xxx)

      for (var fi2 = 0; fi2 < netFiles.length && fi2 < freshStaged.length; fi2++) {

        if (!netFiles[fi2].text && !netFiles[fi2].base64) {

          var sf2 = freshStaged[fi2];

          if (sf2.text) netFiles[fi2].text = sf2.text;

          if (sf2.base64) netFiles[fi2].base64 = sf2.base64;

          if (!netFiles[fi2].size && sf2.size) netFiles[fi2].size = sf2.size;

          if (!netFiles[fi2].type && sf2.type) netFiles[fi2].type = sf2.type;

          if (sf2.name && /^file[-_][a-zA-Z0-9]+$/.test(netFiles[fi2].name || "")) {

            netFiles[fi2].name = sf2.name;

          }

        }

      }

      if (netFiles.length === 0 && freshStaged.length > 0) {

        netFiles = freshStaged.slice();

      }

      if (netFiles.length === 0) {

        var domFound = mergeStagedAndDomFiles();

        if (domFound.length > 0) {

          netFiles = domFound;

        }

      }

      // Live query_str / composer keystrokes: client rules already applied above.
      // Coalesce Prompt Log and skip ask() storm — keypad must never predict.
      try {
        var _fetchBodyForDraft = (typeof body === "string") ? body : "";
        var _isKeystrokeDraft = (
          (typeof isLiveKeystrokePromptTraffic === "function" && isLiveKeystrokePromptTraffic(url, _fetchBodyForDraft)) ||
          (typeof isPplxComposerTypingDraft === "function" && isPplxComposerTypingDraft(promptText))
        );
        if (
          _isKeystrokeDraft &&
          promptText && (!netFiles || netFiles.length === 0) &&
          (!stagedImages || stagedImages.length === 0) &&
          !isOllamaFetchActive &&
          typeof coalescePplxPromptLog === "function"
        ) {
          var _pplxFetchAct = String((fetchDecision && fetchDecision.action) || "Allowed");
          if (_pplxFetchAct === "warn") _pplxFetchAct = "Warned";
          if (_pplxFetchAct === "redact") _pplxFetchAct = "Redacted";
          // Keypad drafts: do not Prompt Log / predict — pass network through only.
          return origFetch.apply(this, arguments);
        }
      } catch (_) {}

      return ask(promptText, netFiles, stagedImages || []).then(function (decision) {

        var sent = false;

        var result = null;

        handleDecision(decision, function (chosen) {

          sent = true;

          if (!isPureUploadEndpoint && promptText && promptText.trim().length > 0) {

            clearAllStagedFiles();

          }

          var nextArgs = args;

          var action = String((chosen && chosen.action) || "").toLowerCase();

          var nextInit = init ? Object.assign({}, init) : {};

          if ((action === "redacted" || action === "redact") && chosen.redacted_prompt && init) {

            var rewritten = rewriteBody(init.body, chosen.redacted_prompt, promptText);

            if (rewritten) {

              nextInit.body = rewritten;

            }

          }

          if (nextInit && nextInit.body && nextInit.body !== (init && init.body)) {

            var modifiedArgs = Array.prototype.slice.call(args);

            if (modifiedArgs.length >= 2) {

              modifiedArgs[1] = nextInit;

              result = origFetch.apply(window, modifiedArgs);

            } else {

              result = origFetch.call(window, targetUrl, nextInit);

            }

          } else {

            result = origFetch.apply(window, nextArgs);

          }

        });

        if (!sent) return createBlockedFetchResponse(decision, targetUrl, fetchWantsJson, typeof body === "string" ? body : (typeof _fetchBodyForDraft === "string" ? _fetchBodyForDraft : ""));

        return result;

      });

    };

  }



  // Hook XMLHttpRequest (Legacy AJAX)

  var origXHRSend = XMLHttpRequest.prototype.send;

  var origXHROpen = XMLHttpRequest.prototype.open;

  XMLHttpRequest.prototype.open = function (method, url) {

    this._ggMethod = method;

    this._ggUrl = url;

    try {

      var lowU = String(url || "").toLowerCase();

      if (lowU.includes("session") || lowU.includes("account") || lowU.includes("user") || lowU.includes("auth") || lowU.includes("me") || lowU.includes("organization") || lowU.includes("profile") || lowU.includes("current_user") || lowU.includes("bootstrap") || lowU.includes("batchexecute") || lowU.includes("bardchatui")) {

        this.addEventListener("load", function () {

          try {

            var respText = this.responseText || "";

            if (respText) {

              var trimmed = respText.trim();

              if (trimmed.startsWith("{") || trimmed.startsWith("[")) {

                scanObjectForSession(JSON.parse(trimmed), 0);

              } else if (trimmed.includes("@")) {

                var emMatches = trimmed.match(new RegExp(emailRegex.source, "g")) || [];

                for (var emi = 0; emi < emMatches.length; emi++) {

                  var candEm = emMatches[emi].toLowerCase();

                  if (isValidSessionEmail(candEm)) {

                    triggerSessionAuth(candEm, "");

                    return;

                  }

                }

              }

            }

          } catch (xe) {}

        });

      }

    } catch (e) {}

    return origXHROpen.apply(this, arguments);

  };

  // Outer fetch layer for the per-file Send filter:
  //  - strips dropped (Blocked/Redact) files from the outgoing chat JSON (backup if the
  //    site's attachment chip could not be removed),
  //  - learns upload id <-> file name from upload responses (needed for the strip).
  // Site CSP (connect-src) blocks the site's own ad/analytics fetches (Grok → t.co/adsct,
  // stackadapt, …). When such a fetch runs through our wrapper, Chrome lists the CSP
  // violation as a YP-Raksha extension error. Learn those hosts from the browser's own
  // securitypolicyviolation event and answer later fetches to them with the same
  // TypeError the browser would give — the native call (and its error) never happens.
  var _CSP_BLOCK_KEY = "__yp_raksha_csp_blocked";
  var _CSP_BLOCK_TTL_MS = 24 * 3600 * 1000;
  var _cspBlockedHosts = {};
  function _cspHostOf(u) {
    try {
      var s = typeof u === "string" ? u : (u && u.url) || "";
      if (!s) return "";
      return new URL(s, location.href).hostname.toLowerCase();
    } catch (_) { return ""; }
  }
  try {
    var _savedCsp = JSON.parse(localStorage.getItem(_CSP_BLOCK_KEY) || "{}") || {};
    for (var _ch in _savedCsp) {
      if (Object.prototype.hasOwnProperty.call(_savedCsp, _ch) && Date.now() - Number(_savedCsp[_ch] || 0) < _CSP_BLOCK_TTL_MS) {
        _cspBlockedHosts[_ch] = Number(_savedCsp[_ch]);
      }
    }
  } catch (_) {}
  try {
    document.addEventListener("securitypolicyviolation", function (ev) {
      try {
        var dir = String(ev.effectiveDirective || ev.violatedDirective || "");
        if (dir.indexOf("connect-src") !== 0) return;
        var h = _cspHostOf(ev.blockedURI);
        if (!h || h === String(location.hostname || "").toLowerCase()) return;
        _cspBlockedHosts[h] = Date.now();
        try { localStorage.setItem(_CSP_BLOCK_KEY, JSON.stringify(_cspBlockedHosts)); } catch (_) {}
      } catch (_) {}
    }, true);
  } catch (_) {}
  // No per-site tracker host list: CSP-blocked hosts are learned at runtime from the
  // browser's own securitypolicyviolation events (see above).
  function isCspBlockedFetch(input) {
    var h = _cspHostOf(input);
    if (!h) return false;
    return !!(_cspBlockedHosts[h] && Date.now() - _cspBlockedHosts[h] < _CSP_BLOCK_TTL_MS);
  }

  (function installSendFileFilterFetch() {
    var innerFetch = window.fetch;
    if (typeof innerFetch !== "function") return;
    function looksLikeUploadUrl(u) {
      return isLikelyPureUploadUrl(u);
    }
    window.fetch = function (input, init) {
      // Same result the browser gives for a CSP-blocked fetch — without the native call.
      if (isCspBlockedFetch(input)) return Promise.reject(new TypeError("Failed to fetch"));
      if (!armed) return innerFetch.apply(this, arguments);
      var callInit = init;
      var u = "";
      try {
        var m = String((init && init.method) || (input && input.method) || "GET").toUpperCase();
        u = typeof input === "string" ? input : (input && input.url) || "";
        if ((m === "POST" || m === "PUT" || m === "PATCH") && init && typeof init.body === "string") {
          var stripped = stripExcludedFromJsonText(init.body);
          if (stripped) callInit = Object.assign({}, init, { body: stripped });
        }
      } catch (_) {}
      var p = (callInit !== init) ? innerFetch.call(this, input, callInit) : innerFetch.apply(this, arguments);
      try {
        if (u && looksLikeUploadUrl(u) && p && typeof p.then === "function") {
          var reqBody = init && init.body;
          p.then(function (res) {
            try {
              var ct = (res && res.headers && res.headers.get("content-type")) || "";
              if (ct.indexOf("json") >= 0) {
                res.clone().json().then(function (j) { learnFileIdsFromUpload(reqBody, j); }).catch(function () {});
              }
            } catch (_) {}
          }).catch(function () {});
        }
      } catch (_) {}
      return p;
    };
  })();

  // Gemini / Bard (StreamGenerate) posts form-encoded "f.req=<json>&at=...", not JSON.
  // f.req = [null, "<inner json string>"], inner[0][0] = the user's prompt text.
  function _geminiFreqParse(body) {
    try {
      var raw = typeof body === "string" ? body
        : (typeof URLSearchParams !== "undefined" && body instanceof URLSearchParams) ? body.toString() : "";
      if (!raw || raw.indexOf("f.req=") < 0) return null;
      var params = new URLSearchParams(raw);
      var freq = params.get("f.req");
      if (!freq) return null;
      var outer = JSON.parse(freq);
      if (!Array.isArray(outer)) return null;
      var innerIdx = -1;
      for (var i = 0; i < outer.length; i++) {
        if (typeof outer[i] === "string" && outer[i].charAt(0) === "[") { innerIdx = i; break; }
      }
      if (innerIdx < 0) return null;
      var inner = JSON.parse(outer[innerIdx]);
      if (!Array.isArray(inner) || !Array.isArray(inner[0]) || typeof inner[0][0] !== "string") return null;
      return {
        prompt: inner[0][0],
        rebuild: function (newPrompt) {
          inner[0][0] = String(newPrompt);
          outer[innerIdx] = JSON.stringify(inner);
          params.set("f.req", JSON.stringify(outer));
          return params.toString();
        }
      };
    } catch (_) {
      return null;
    }
  }

  XMLHttpRequest.prototype.send = function (body) {
    // Site-CSP-blocked tracker (Grok → t.co/adsctp …): fail it ourselves like the browser
    // would, so the native request (and its CSP error) is never issued from page_hook.js.
    try {
      if (isCspBlockedFetch(this._ggUrl)) {
        var _xBlocked = this;
        setTimeout(function () {
          try { _xBlocked.dispatchEvent(new ProgressEvent("error")); } catch (_) {}
          try { _xBlocked.dispatchEvent(new ProgressEvent("loadend")); } catch (_) {}
        }, 0);
        return;
      }
    } catch (_) {}
    // Per-file Send filter: drop not-sent files from chat JSON (backup layer).
    if (armed && typeof body === "string") {
      try {
        var _xStripped = stripExcludedFromJsonText(body);
        if (_xStripped) { body = _xStripped; arguments[0] = _xStripped; }
      } catch (_) {}
    }
    // Clean XHR passthrough

    if (!armed || !body) return origXHRSend.call(this, body);



    var xhrUrl = String(this._ggUrl || "").toLowerCase();

    if (armed && govBlockUpload && isControlActiveForSite(govUploadTargetWebsites)) {

      var hasXhrFile = bodyContainsActualFile(body, xhrUrl);

      if (hasXhrFile) {

        showBubble(govUploadWarning || "File uploads and attachments to this AI platform are blocked by corporate policy.", "File Upload Policy", "block");

        try {

          this.abort();

        } catch (e) {}

        return;

      }

    }

    var xhrFiles = _filesWithKnownType(_uploadFilesInBody(body));

    if (xhrFiles.length > 0) {

      var xhrExtCheck = checkMultipleFilesAllowed(xhrFiles);

      if (!xhrExtCheck.allowed) {

        showBubble(xhrExtCheck.message, xhrExtCheck.rule || "File Extension Policy", "block");

        try { this.abort(); } catch (e) {}

        return;

      }

    }



    var promptText = "";
    var _gemFreq = _geminiFreqParse(body);
    if (_gemFreq && _gemFreq.prompt) promptText = _gemFreq.prompt;

    if (!promptText && typeof body === "string") {

      try {

        var parsed = JSON.parse(body);

        if (parsed) {

          if (typeof parsed.prompt === "string") promptText = parsed.prompt;

          else if (typeof parsed.prompt_text === "string") promptText = parsed.prompt_text;

          else if (typeof parsed.user_prompt === "string") promptText = parsed.user_prompt;

          else if (typeof parsed.query_str === "string") promptText = parsed.query_str;

          else if (typeof parsed.query === "string") promptText = parsed.query;

          else if (parsed.variables && typeof parsed.variables.query_str === "string") promptText = parsed.variables.query_str;

          else if (parsed.payload && parsed.payload.variables && typeof parsed.payload.variables.query_str === "string") promptText = parsed.payload.variables.query_str;

          else if (typeof parsed.text === "string") promptText = parsed.text;

          else if (typeof parsed.input === "string") promptText = parsed.input;

          else if (typeof parsed.inputText === "string") promptText = parsed.inputText;

          else if (typeof parsed.userMessage === "string") promptText = parsed.userMessage;

          else if (typeof parsed.question === "string") promptText = parsed.question;

          else if (typeof parsed.content === "string") promptText = parsed.content;

          else if (typeof parsed.message === "string") promptText = parsed.message;

          else if (parsed.message && typeof parsed.message.text === "string") promptText = parsed.message.text;

          else if (parsed.message && typeof parsed.message.content === "string") promptText = parsed.message.content;

          else if (Array.isArray(parsed.messages) && parsed.messages.length > 0) {

            var lastM = parsed.messages[parsed.messages.length - 1];

            if (lastM && typeof lastM.content === "string") promptText = lastM.content;

          }

        }

      } catch (e) { }

    }

    // Same-send race: recheck THIS XHR prompt only — never sticky-block the next Send.
    if (Date.now() < _uiSendBlockUntil && isGeminiSendNetworkUrl(xhrUrl)) {
      if (promptText) {
        var xhrGateDec = evaluateClientRules(promptText, []);
        if (xhrGateDec && xhrGateDec.blocked) {
          markUiSendBlocked(promptText, xhrGateDec);
          showBubble(xhrGateDec.message, xhrGateDec.rule, "block");
          try { this.abort(); } catch (e) {}
          return;
        }
        clearUiSendBlockGate();
      } else if (!hasHardBlockedStagedFiles()) {
        clearUiSendBlockGate();
      }
    }

    if (promptText) {

      if (isNoisePromptText(promptText, xhrUrl)) return origXHRSend.apply(this, arguments);

      try {
        var _xhrBodyStr = (typeof body === "string") ? body : "";
        if (typeof isPplxTypingOrDraftPayload === "function" && isPplxTypingOrDraftPayload(_xhrBodyStr, xhrUrl)) {
          return origXHRSend.apply(this, arguments);
        }
      } catch (_) {}

      var clientDecision = evaluateClientRules(promptText, []);

      if (clientDecision && clientDecision.blocked) {

        markUiSendBlocked(promptText, clientDecision);

        showBubble(clientDecision.message, clientDecision.rule, "block");

        try { this.abort(); } catch (e) {}

        return;

      }

      var cAct = String((clientDecision && clientDecision.action) || "").toLowerCase();

      if ((cAct === "redacted" || cAct === "redact") && clientDecision.redacted_prompt) {

        var rewrittenXhr = _gemFreq ? _gemFreq.rebuild(clientDecision.redacted_prompt) : rewriteBody(body, clientDecision.redacted_prompt, promptText);

        if (rewrittenXhr) {

          showBubble(clientDecision.message || "Sensitive text was redacted before sending.", clientDecision.rule, _bmBubbleKind(clientDecision));

          return origXHRSend.call(this, rewrittenXhr);

        }

      }

    }

    return origXHRSend.call(this, body);

  };



  // Hook WebSocket (Streaming & Real-time AI Chatbots: Copilot SignalR, ChatGPT SSE, Perplexity GraphQL-WS / Socket.IO)

  // Perplexity opens TWO parallel graphql/ws sockets per Send — reuse decision for 2.5s.
  var _pplxWsDedupeText = "";
  var _pplxWsDedupeTime = 0;
  var _pplxWsDedupeDecision = null;
  var _PPLX_WS_DEDUPE_MS = 2500;

  // Perplexity live-types query_str every keystroke — coalesce Prompt Logs (mirror Guard composer draft).
  var _pplxDraftText = "";
  var _pplxDraftTime = 0;
  var _pplxDraftLoggedText = "";
  var _pplxDraftLoggedTime = 0;
  var _pplxLogTimer = null;
  var _pplxLogPendingText = "";
  var _pplxLogPendingMake = null;
  var _PPLX_DRAFT_PREFIX_MS = 1000;
  var _PPLX_DRAFT_MAX_GROW = 8;
  var _PPLX_LOG_DEDUP_MS = 2500;

  // Live keystroke / autocomplete traffic (any Target Domain) — never domain-hardcoded.
  // Used so keypad typing does not Prompt-Log / ask(); real Send still predicts.
  function isLiveKeystrokePromptTraffic(url, raw) {
    if (!armed) return false;
    var u = String(url || "").toLowerCase();
    var s = String(raw || "");
    if (u.indexOf("/prepare") >= 0 || u.indexOf("autocomplet") >= 0 || u.indexOf("implicit_hint") >= 0 || u.indexOf("partial_query") >= 0) {
      return true;
    }
    if (s.indexOf("partial_query") >= 0 && s.indexOf("query_str") < 0) return true;
    // Finished ask / chat completion envelopes — not a keystroke draft.
    if (s.indexOf("perplexity_ask") >= 0) return false;
    if (s.indexOf('"messages"') >= 0 || s.indexOf("'messages'") >= 0) return false;
    if (u.indexOf("/conversation") >= 0 || u.indexOf("backend-api") >= 0) return false;
    // Live composer sync (query_str) without a full chat Send envelope.
    if (s.indexOf("query_str") >= 0) return true;
    return false;
  }

  // Compat alias: coalescing / draft gates use traffic shape, not a site domain list.
  function _isPerplexityHost() {
    return false;
  }

  function _pplxHoldMs(text) {
    var n = String(text || "").trim().length;
    if (n <= 3) return 220;
    if (n <= 12) return 180;
    return 150;
  }

  // Autocomplete / prepare / partial_query / live query_str drafts — not a finished Send.
  function isPplxTypingOrDraftPayload(raw, url) {
    return isLiveKeystrokePromptTraffic(url, raw);
  }

  // True when this fragment is mid-edit vs the latest composer observation (prefix grow/shrink).
  function isPplxComposerTypingDraft(text) {
    var t = String(text || "").trim();
    if (!t || !armed) return false;
    var now = Date.now();
    var prev = _pplxDraftText;
    var prevTs = _pplxDraftTime;
    _pplxDraftText = t;
    _pplxDraftTime = now;
    if (!prev) return false;
    if ((now - prevTs) >= _PPLX_DRAFT_PREFIX_MS) return false;
    if (t === prev) return false;
    if (prev.indexOf(t) === 0 && prev.length > t.length) return true;
    var grow = t.length - prev.length;
    if (t.indexOf(prev) === 0 && grow >= 1 && grow <= _PPLX_DRAFT_MAX_GROW) return true;
    var shrink = prev.length - t.length;
    if (prev.indexOf(t) === 0 && shrink >= 1 && shrink <= _PPLX_DRAFT_MAX_GROW) return true;
    return false;
  }

  // Still evaluate/rewrite on the wire; only Prompt Log postMessage is coalesced.
  // Perplexity always defers: keystroke bursts (9→98→988…) collapse to one quiet commit.
  function coalescePplxPromptLog(text, makePayload) {
    if (typeof makePayload !== "function") return;
    if (!_isPerplexityHost()) {
      try { window.postMessage(makePayload(), "*"); } catch (_) {}
      return;
    }
    var t = String(text || "").trim();
    if (!t) return;

    // Keep draft observation up to date (prefix window used by other callers).
    isPplxComposerTypingDraft(t);

    if (t === _pplxDraftLoggedText && (Date.now() - _pplxDraftLoggedTime) < _PPLX_LOG_DEDUP_MS) {
      return;
    }

    _pplxLogPendingText = t;
    _pplxLogPendingMake = makePayload;
    if (_pplxLogTimer) {
      try { clearTimeout(_pplxLogTimer); } catch (_) {}
    }
    _pplxLogTimer = setTimeout(function () {
      _pplxLogTimer = null;
      var finalText = String(_pplxDraftText || _pplxLogPendingText || t).trim();
      if (!finalText) return;
      if (finalText === _pplxDraftLoggedText && (Date.now() - _pplxDraftLoggedTime) < _PPLX_LOG_DEDUP_MS) {
        return;
      }
      var fn = _pplxLogPendingMake;
      _pplxLogPendingMake = null;
      _pplxLogPendingText = "";
      if (typeof fn !== "function") return;
      var payload = null;
      try { payload = fn(); } catch (_) { payload = null; }
      if (!payload || typeof payload !== "object") return;
      try {
        // Redacted rows: the composer draft now holds the MASKED text (we rewrote it),
        // so never let it overwrite the original prompt in the Prompt Log.
        var isRedactLog = /^redact/i.test(String(payload.action || ""));
        var draftMasked = /X{3,}|\*{3,}|\[REDACTED\]/i.test(finalText);
        if (!isRedactLog && !draftMasked) {
          payload.prompt = finalText.slice(0, 500);
          if (payload.original_prompt) payload.original_prompt = finalText;
        } else if (payload.original_prompt) {
          payload.prompt = String(payload.original_prompt).slice(0, 500);
        }
      } catch (_) {}
      _pplxDraftLoggedText = finalText;
      _pplxDraftLoggedTime = Date.now();
      try { window.postMessage(payload, "*"); } catch (_) {}
    }, _pplxHoldMs(t));
  }

  function _extractPromptDeepWs(obj, depth) {
    if (obj == null || depth > 8) return "";
    if (typeof obj === "string") {
      var s0 = obj.trim();
      if (!s0 || s0.startsWith("{") || s0.startsWith("[")) return "";
      if (s0.length > 20000) return "";
      var low0 = s0.toLowerCase();
      if (low0.startsWith("plgenvironmentquery") || low0.startsWith("plsenvironmentquery") || low0.startsWith("query plg") || low0.startsWith("query pls") || low0.indexOf("productledgrowth") >= 0 || /^(query|mutation|subscription)\s+\w+/i.test(s0 || "")) return "";
      // GraphQL document, not the user ask
      if (s0.indexOf("subscription") >= 0 || s0.indexOf("mutation") >= 0 || /^query[\s({]/.test(s0)) return "";
      return s0;
    }
    if (Array.isArray(obj)) {
      // Socket.IO: ["perplexity_ask", "user text", {...}] — prefer string args after event name
      for (var ai = 1; ai < obj.length; ai++) {
        if (typeof obj[ai] === "string") {
          var as = _extractPromptDeepWs(obj[ai], depth + 1);
          if (as) return as;
        }
      }
      for (var aj = 1; aj < obj.length; aj++) {
        if (obj[aj] && typeof obj[aj] === "object") {
          var ag = _extractPromptDeepWs(obj[aj], depth + 1);
          if (ag) return ag;
        }
      }
      return "";
    }
    if (typeof obj !== "object") return "";
    var preferKeys = [
      "query_str", "rawUserQuery", "user_query", "userQuery", "last_query", "search_query",
      "prompt", "question", "userMessage", "user_message", "inputText", "text", "input", "query"
    ];
    for (var pk = 0; pk < preferKeys.length; pk++) {
      var pv = obj[preferKeys[pk]];
      if (typeof pv === "string") {
        var gotK = _extractPromptDeepWs(pv, depth + 1);
        if (gotK) return gotK;
      }
    }
    if (obj.message) {
      if (typeof obj.message === "string") {
        var mm = _extractPromptDeepWs(obj.message, depth + 1);
        if (mm) return mm;
      } else if (typeof obj.message === "object") {
        var mm2 = _extractPromptDeepWs(obj.message, depth + 1);
        if (mm2) return mm2;
      }
    }
    var nests = ["variables", "payload", "params", "arguments", "input", "data", "params"];
    for (var ni = 0; ni < nests.length; ni++) {
      if (obj[nests[ni]] && typeof obj[nests[ni]] === "object") {
        var ng = _extractPromptDeepWs(obj[nests[ni]], depth + 1);
        if (ng) return ng;
      }
    }
    // SignalR / Copilot arguments[0]
    if (Array.isArray(obj.arguments) && obj.arguments[0]) {
      var arg0g = _extractPromptDeepWs(obj.arguments[0], depth + 1);
      if (arg0g) return arg0g;
    }
    return "";
  }

  function extractPromptFromWsData(strData) {
    if (!strData || typeof strData !== "string" || strData.length < 3) return "";
    var sep = (strData.indexOf("\u001e") >= 0 || strData.indexOf("\x1e") >= 0) ? "\u001e" : "";
    var recs = sep ? strData.split(/[\u001e\x1e]/) : [strData];
    for (var ri = 0; ri < recs.length; ri++) {
      var raw = String(recs[ri] || "").trim();
      if (!raw || raw.length < 3) continue;

      // Socket.IO / Engine.IO: 42["perplexity_ask",...], 420[...], 42/ns,[...]
      var sioM = raw.match(/^\d+(?:\/[^,]*,\s*)?([\[{].*)$/);
      if (sioM) {
        try {
          var sioPayload = JSON.parse(sioM[1]);
          var sioGot = _extractPromptDeepWs(sioPayload, 0);
          if (sioGot) return stripInvisible(sioGot);
        } catch (_) {}
        continue;
      }

      if (raw.startsWith("{") || raw.startsWith("[")) {
        try {
          var parsed = JSON.parse(raw);
          var got = _extractPromptDeepWs(parsed, 0);
          if (got) return stripInvisible(got);
        } catch (_) {}
      }
    }
    return "";
  }

  function injectPerplexityWsBlockReply(sock, outboundStr, replyText) {
    if (!armed || !sock) return;
    var msg = (replyText || "").trim() || "Blocked by YP-Raksha Security Policy.";
    var raw = String(outboundStr || "").trim().split(/[\u001e\x1e]/)[0].trim();
    var sockUrl = "";
    try { sockUrl = String(sock.url || ""); } catch (_) {}
    var isGql = /graphql\/ws/i.test(sockUrl)
      || raw.indexOf('"type":"subscribe"') >= 0 || raw.indexOf('"type": "subscribe"') >= 0
      || raw.indexOf('"type":"start"') >= 0 || raw.indexOf('"type": "start"') >= 0;
    var isSio = /^\d+(?:\/[^,]*,\s*)?[\[{]/.test(raw);

    function fire(frame) {
      try {
        sock.dispatchEvent(new MessageEvent("message", { data: frame }));
      } catch (_) {}
    }

    var answerPayload = {
      text: msg,
      answer: msg,
      status: "completed",
      final: true,
      step_type: "FINAL",
      display_model: "YP-Raksha",
      blocks: [{ intended_usage: "ask_text", markdown_block: { answer: msg, chunks: [msg] } }],
      text_chunks: [msg],
      message: msg,
      content: msg,
      error: null,
      gateway_blocked: true
    };

    if (isGql || (!isSio && /graphql/i.test(sockUrl))) {
      var sid = "1";
      try {
        var o = JSON.parse(raw);
        if (o && o.id != null) sid = String(o.id);
      } catch (_) {}
      fire(JSON.stringify({ id: sid, type: "next", payload: { data: answerPayload } }));
      fire(JSON.stringify({
        id: sid,
        type: "next",
        payload: { data: { ask: answerPayload, perplexity_ask: answerPayload, answer: msg, text: msg } }
      }));
      fire(JSON.stringify({ id: sid, type: "complete" }));
      return;
    }

    // Socket.IO fallback (legacy Perplexity)
    var evtJson = JSON.stringify(answerPayload);
    fire('42["query_progress",' + evtJson + ']');
    fire('42["query_answered",' + evtJson + ']');
    fire('42["perplexity_ask",' + evtJson + ']');
    var ackM = raw.match(/^42(\d+)/);
    if (ackM) fire("43" + ackM[1] + "[" + evtJson + "]");
  }

  if (typeof window.WebSocket !== "undefined" && window.WebSocket.prototype) {

    var origWSSend = window.WebSocket.prototype.send;

    window.WebSocket.prototype.send = function (data) {

      // Immediately return if socket is closing or closed
      if (this.readyState === 2 || this.readyState === 3) {
        return;
      }

      var sockThis = this;
      var isBinary = false;
      var strData = data;
      if (typeof ArrayBuffer !== "undefined" && data instanceof ArrayBuffer) {
        try { strData = new TextDecoder().decode(data); isBinary = true; } catch (_) {}
      } else if (typeof ArrayBuffer !== "undefined" && data && ArrayBuffer.isView(data)) {
        try { strData = new TextDecoder().decode(data.buffer); isBinary = true; } catch (_) {}
      }

      function sendWsPayload(sock, payloadStr) {
        try {
          if (!sock || sock.readyState === 2 || sock.readyState === 3) return;
          if (isBinary && typeof TextEncoder !== "undefined") {
            return origWSSend.call(sock, new TextEncoder().encode(payloadStr).buffer);
          }
          return origWSSend.call(sock, payloadStr);
        } catch (err) {
          // Socket was closing / closed
          return;
        }
      }

      try {
        if (armed && typeof strData === "string" && strData.length > 3) {
          var sep = (strData.indexOf("\u001e") >= 0 || strData.indexOf("\x1e") >= 0) ? "\u001e" : "";
          var recs = sep ? strData.split(/[\u001e\x1e]/) : [strData];
          var cleanStr = "";
          for (var si = 0; si < recs.length; si++) {
            var sc = (recs[si] || "").trim();
            if (sc && (sc.startsWith("{") || sc.startsWith("["))) {
              cleanStr = sc;
              break;
            }
            // Socket.IO payload after numeric prefix
            var sioSc = sc.match(/^\d+(?:\/[^,]*,\s*)?([\[{].*)$/);
            if (sioSc) {
              cleanStr = sioSc[1];
              break;
            }
          }
          if (!cleanStr) cleanStr = strData.split("\u001e").join("").trim();

          var promptText = extractPromptFromWsData(strData);

          // Fallback: prior Copilot / generic JSON path
          if (!promptText) {
            try {
              var parsed = JSON.parse(cleanStr);
              if (parsed) {
                if (Array.isArray(parsed.arguments) && parsed.arguments[0]) {
                  var arg0 = parsed.arguments[0];
                  if (arg0.message && typeof arg0.message.text === "string") {
                    promptText = arg0.message.text;
                  } else if (arg0.message && typeof arg0.message.rawText === "string") {
                    promptText = arg0.message.rawText;
                  } else if (arg0.message && typeof arg0.message.hiddenText === "string") {
                    promptText = arg0.message.hiddenText;
                  } else if (arg0.message && typeof arg0.message.spokenText === "string") {
                    promptText = arg0.message.spokenText;
                  } else if (arg0.message && typeof arg0.message.content === "string") {
                    promptText = arg0.message.content;
                  } else if (typeof arg0.rawUserQuery === "string") {
                    promptText = arg0.rawUserQuery;
                  } else if (typeof arg0.userMessage === "string") {
                    promptText = arg0.userMessage;
                  } else if (typeof arg0.text === "string") {
                    promptText = arg0.text;
                  } else if (typeof arg0.input === "string") {
                    promptText = arg0.input;
                  } else if (typeof arg0.prompt === "string") {
                    promptText = arg0.prompt;
                  } else if (typeof arg0.query === "string") {
                    promptText = arg0.query;
                  }
                }

                if (!promptText) {
                  if (typeof parsed.query_str === "string") promptText = parsed.query_str;
                  else if (typeof parsed.prompt === "string") promptText = parsed.prompt;
                  else if (typeof parsed.text === "string") promptText = parsed.text;
                  else if (typeof parsed.input === "string") promptText = parsed.input;
                  else if (typeof parsed.query === "string") promptText = parsed.query;
                  else if (parsed.message && typeof parsed.message.text === "string") promptText = parsed.message.text;
                  else if (parsed.message && typeof parsed.message.content === "string") promptText = parsed.message.content;
                }
              }
            } catch (e) {}
          }

          promptText = stripInvisible(promptText);

          // Only evaluate if real user text was extracted (NEVER evaluate raw JSON packets/timestamps)
          if (promptText && promptText.length > 0 && !promptText.startsWith("{") && !promptText.startsWith("[")) {
            var sockUrl = "";
            try { sockUrl = String(sockThis && sockThis.url || ""); } catch (_) {}
            var isKeystrokeDraft = (
              (typeof isLiveKeystrokePromptTraffic === "function" && isLiveKeystrokePromptTraffic(sockUrl, strData)) ||
              (typeof isPplxComposerTypingDraft === "function" && isPplxComposerTypingDraft(promptText))
            );

            // Autocomplete / live query_str keystrokes: no Prompt Log / predict (and no enforce as Send).
            if (isKeystrokeDraft) {
              return origWSSend.call(sockThis, data);
            }

            // Dual-socket dedupe: 2nd graphql/ws must not double-log / double-bubble.
            if (promptText === _pplxWsDedupeText && (Date.now() - _pplxWsDedupeTime) < _PPLX_WS_DEDUPE_MS) {
              var prior = _pplxWsDedupeDecision;
              if (prior && prior.blocked) {
                return; // drop duplicate ask; block UI already painted on first socket
              }
              var priorAct = String((prior && prior.action) || "").toLowerCase();
              if ((priorAct === "redacted" || priorAct === "redact") && prior && prior.redacted_prompt) {
                return; // first socket already forwarded redacted text
              }
              return; // allowed duplicate — drop twin thread
            }

            var wsFiles = [];
            try {
              if (typeof getAllFreshStagedFiles === "function") {
                wsFiles = getAllFreshStagedFiles();
              }
              if ((!wsFiles || wsFiles.length === 0) && typeof mergeStagedAndDomFiles === "function") {
                wsFiles = mergeStagedAndDomFiles();
              }
            } catch (_) {}

            var wsDecision = evaluateClientRules(promptText, wsFiles || []);
            _pplxWsDedupeText = promptText;
            _pplxWsDedupeTime = Date.now();
            _pplxWsDedupeDecision = wsDecision;

            if (wsDecision && wsDecision.blocked) {
              _lastBlockedPromptText = promptText;
              _lastBlockedPromptTime = Date.now();
              _lastHandledPromptText = "";
              _lastAskDecision = wsDecision;
              showBubble(wsDecision.message, wsDecision.rule, "block");
              coalescePplxPromptLog(promptText, function () {
                return {
                  source: "gateway-guard-page",
                  nonce: guardNonce,
                  id: "ws_block_" + Date.now().toString(36),
                  prompt: promptText.slice(0, 500),
                  files: wsFiles || [],
                  host: location.hostname,
                  url: location.href,
                  is_blocked: true,
                  rule: wsDecision.rule || ""
                };
              });
              // GraphQL-WS ask event needs an in-chat next/complete or the blocked reply never appears.
              if (String(strData || "").indexOf("perplexity_ask") >= 0) {
                injectPerplexityWsBlockReply(sockThis, strData, wsDecision.message || "");
              }
              return;
            }

            var wsAct = String((wsDecision && wsDecision.action) || "").toLowerCase();
            if ((wsAct === "redacted" || wsAct === "redact") && wsDecision.redacted_prompt) {
              showBubble(wsDecision.message || "Sensitive text was redacted before sending.", wsDecision.rule, _bmBubbleKind(wsDecision));
              var wsOrigToSend = (promptText && !promptText.toUpperCase().startsWith("[REDACTED]")) ? promptText : (_lastRedactedOriginal || promptText);
              coalescePplxPromptLog(wsOrigToSend, function () {
                return {
                  source: "gateway-guard-page",
                  nonce: guardNonce,
                  id: "ws_redact_" + Date.now().toString(36),
                  prompt: wsOrigToSend,
                  original_prompt: wsOrigToSend,
                  host: location.hostname,
                  url: location.href,
                  is_blocked: _bmBlockedFlag(wsDecision),
                  action: _bmLogAction(wsDecision),
                  block_masked: !!(wsDecision && wsDecision.block_masked),
                  rule: wsDecision.rule || ""
                };
              });

              var pFull = promptText;
              var pTrim = (promptText || "").trim();
              var rTrim = wsDecision.redacted_prompt.trim();

              if (pFull && typeof strData === "string" && strData.indexOf(pFull) >= 0) {
                return sendWsPayload(sockThis, strData.split(pFull).join(wsDecision.redacted_prompt));
              }
              if (pTrim && typeof strData === "string" && strData.indexOf(pTrim) >= 0) {
                return sendWsPayload(sockThis, strData.split(pTrim).join(rTrim));
              }
              try {
                var pJson = pTrim ? JSON.stringify(pTrim).slice(1, -1) : "";
                var rJson = rTrim ? JSON.stringify(rTrim).slice(1, -1) : "";
                if (pJson && typeof strData === "string" && strData.indexOf(pJson) >= 0) {
                  return sendWsPayload(sockThis, strData.split(pJson).join(rJson));
                }
              } catch (_) {}

              var rewrittenWs = rewriteBody(cleanStr, wsDecision.redacted_prompt, promptText);
              if (!rewrittenWs && promptText && cleanStr.indexOf(promptText) >= 0) {
                rewrittenWs = cleanStr.split(promptText).join(wsDecision.redacted_prompt);
              }
              if (rewrittenWs) {
                // Preserve Socket.IO numeric prefix when cleanStr was the JSON/array portion only
                var sioPrefix = "";
                var fullTrim = String(strData || "").trim();
                var sioPrefM = fullTrim.match(/^(\d+(?:\/[^,]*,\s*)?)/);
                if (sioPrefM && cleanStr && fullTrim.indexOf(cleanStr) > 0) {
                  sioPrefix = sioPrefM[1];
                }
                var hasSep = strData.indexOf("\x1e") >= 0 || strData.indexOf("\u001e") >= 0 || strData.endsWith("\x1e");
                var finalWsData = sioPrefix + rewrittenWs;
                if (hasSep) finalWsData = finalWsData + "\x1e";
                return sendWsPayload(sockThis, finalWsData);
              }
            }

            // Coordinate with extension and desktop proxy: record allowed WebSocket prompt so proxy skips duplicate logging
            coalescePplxPromptLog(promptText, function () {
              return {
                source: "gateway-guard-page",
                nonce: guardNonce,
                id: "ws_allow_" + Date.now().toString(36),
                prompt: promptText.slice(0, 500),
                files: wsFiles || [],
                host: location.hostname,
                url: location.href,
                is_blocked: false,
                rule: (wsDecision && wsDecision.rule) || ""
              };
            });
          }
        }
      } catch (wsErr) {
        // Safe catch-all
      }

      try {
        if (this.readyState === 2 || this.readyState === 3) return;
        return origWSSend.call(this, data);
      } catch (err) {
        // Suppress unhandled closed / closing WebSocket DOMExceptions
        return;
      }
    };

  }



  // navigator.sendBeacon is deliberately NOT wrapped. A pure pass-through wrapper did
  // nothing, but it put page_hook.js on the call stack, so Chrome listed the site's own
  // blocked ad/analytics beacons (e.g. Grok → t.co/adsct, refused by Grok's CSP) as
  // YP-Raksha extension errors. Beacons are analytics only — never prompt sends.



  // Immediate, load, refresh, and focus session inspection across all AI providers

  [50, 250, 600, 1200, 2500, 4500].forEach(function (ms) {

    setTimeout(function () {

      if (armed) {

        detectChatGPTSession();

        detectClaudeSession();

        detectGeminiSession();

        scanStorageForSession();

        scanDOMForSession();

      }

    }, ms);

  });

  window.addEventListener("focus", function () {

    if (armed) {

      detectChatGPTSession();

      detectClaudeSession();

      detectGeminiSession();

      scanStorageForSession();

      scanDOMForSession();

    }

  }, true);

  document.addEventListener("visibilitychange", function () {

    if (document.visibilityState === "visible" && armed) {

      detectChatGPTSession();

      detectClaudeSession();

      detectGeminiSession();

      scanStorageForSession();

      scanDOMForSession();

    }

  }, true);

  window.addEventListener("DOMContentLoaded", function () {

    if (armed) {

      detectChatGPTSession();

      detectClaudeSession();

      detectGeminiSession();

      scanStorageForSession();

      scanDOMForSession();

    }

  });

  window.addEventListener("load", function () {

    if (armed) {

      detectChatGPTSession();

      detectClaudeSession();

      detectGeminiSession();

      scanStorageForSession();

      scanDOMForSession();

    }

  });

  setInterval(function () {

    if (armed) {

      detectChatGPTSession();

      detectClaudeSession();

      detectGeminiSession();

      scanStorageForSession();

      scanDOMForSession();

    }

  }, 2000);

  ["click", "pointerdown", "focusin"].forEach(function (evt) {

    document.addEventListener(evt, function () {

      if (armed && !sessionBlocked) {

        setTimeout(function () {

          detectClaudeSession();

          detectGeminiSession();

          scanDOMForSession();

        }, 100);

        setTimeout(function () {

          detectClaudeSession();

          detectGeminiSession();

          scanDOMForSession();

        }, 400);

      }

    }, true);

  });



  // ── Companion host discovery ─────────────────────────────────────────────────
  // A Target site often sends chat / upload requests to a host outside the Target
  // domain (api.x.com, x-cdn.net, bucket.s3…). Report those hosts (host only — never
  // URL, path or body) so Guard routes them through the proxy too. Armed Target tabs
  // only; Guard re-checks the page host and filters/caps every host.
  (function installCompanionHostDiscovery() {
    var seen = {};
    var queue = [];
    var timer = null;
    var NOISE_PATH = /\/(log|logs|collect|track|tracking|telemetry|analytics|metrics|beacon|rum|ping|events?\/batch|v1\/traces|otel)(\/|$|\?)/i;
    function pageHost() {
      try { return String(location.hostname || "").toLowerCase().replace(/^www\./, ""); } catch (_) { return ""; }
    }
    function flush() {
      timer = null;
      if (!queue.length || !armed) { queue = []; return; }
      var hosts = queue.splice(0, 20);
      try {
        window.postMessage({
          source: "gateway-guard-page",
          nonce: guardNonce,
          type: "companion_hosts",
          hosts: hosts
        }, "*");
      } catch (_) {}
    }
    function note(url, method, kind) {
      try {
        if (!armed || !url) return;
        var m = String(method || "GET").toUpperCase();
        if (kind !== "ws" && m !== "POST" && m !== "PUT" && m !== "PATCH") return;
        var u = new URL(String(url), location.href);
        if (u.protocol !== "https:" && u.protocol !== "wss:") return;
        var h = String(u.hostname || "").toLowerCase().replace(/^www\./, "");
        var ph = pageHost();
        if (!h || !ph || h === ph || h.endsWith("." + ph) || ph.endsWith("." + h)) return;
        if (isProductHost(h)) return;
        if (NOISE_PATH.test(u.pathname || "")) return;
        if (seen[h]) return;
        seen[h] = 1;
        queue.push({ host: h, kind: kind });
        if (!timer) timer = setTimeout(flush, 1500);
      } catch (_) {}
    }
    try {
      var prevFetch = window.fetch;
      if (typeof prevFetch === "function") {
        window.fetch = function (input, init) {
          try {
            var m = (init && init.method) || (input && input.method) || "GET";
            var u = typeof input === "string" ? input : (input && input.url) || String(input || "");
            note(u, m, "fetch");
          } catch (_) {}
          return prevFetch.apply(this, arguments);
        };
      }
    } catch (_) {}
    try {
      var prevOpen = XMLHttpRequest.prototype.open;
      var prevSend = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.open = function (method, url) {
        try { this._ggCompM = method; this._ggCompU = url; } catch (_) {}
        return prevOpen.apply(this, arguments);
      };
      XMLHttpRequest.prototype.send = function () {
        try { note(this._ggCompU, this._ggCompM, "xhr"); } catch (_) {}
        return prevSend.apply(this, arguments);
      };
    } catch (_) {}
    try {
      if (window.WebSocket && window.WebSocket.prototype) {
        var prevWsSend = window.WebSocket.prototype.send;
        window.WebSocket.prototype.send = function () {
          try { note(this.url, "POST", "ws"); } catch (_) {}
          return prevWsSend.apply(this, arguments);
        };
      }
    } catch (_) {}
    // navigator.sendBeacon is telemetry by design — intentionally not reported.
  })();



  if (typeof window !== "undefined") {

    window.__yp_test = {

      evaluateClientRules: evaluateClientRules,

      rewriteBody: rewriteBody,

      setComposerText: setComposerText,

      setDynamicRules: setDynamicRules

    };

  }



  console.log("[YP-Raksha] In-Browser DLP Engine Active: Prompts, Images, Files, WebSockets & Corporate AI Sessions Protected.");

})();



