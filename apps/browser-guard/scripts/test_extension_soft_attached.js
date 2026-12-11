#!/usr/bin/env node
/* Regression: Send card must keep Allowed/Warned files whose chip has no readable name.
 *
 * ChatGPT image thumbnails carry no file name, so reconcileStagedFilesWithDOM() used to prune every
 * Allowed screenshot and the "File check on send" card listed only the Blocked one.
 * _softStagedStillAttached() is the extra "still attached?" evidence; this test pulls the REAL
 * functions out of extension/page_hook.js (no copy) and runs them against a jsdom composer.
 *
 * Run:  mkdir -p /tmp/jsd && (cd /tmp/jsd && npm i jsdom@24)
 *       cd apps/browser-guard && NODE_PATH=/tmp/jsd/node_modules node scripts/test_extension_soft_attached.js
 */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

let JSDOM;
try { ({ JSDOM } = require("jsdom")); } catch (e) {
  console.error("jsdom missing. Install it and set NODE_PATH (see header comment).");
  process.exit(2);
}

const SRC = fs.readFileSync(path.join(__dirname, "..", "extension", "page_hook.js"), "utf8");

function extractFunction(name) {
  // page_hook.js is one IIFE; top-level helpers are indented 2 spaces and end with "\n  }\n".
  const start = SRC.indexOf("\n  function " + name + "(");
  if (start < 0) throw new Error("function not found in page_hook.js: " + name);
  const end = SRC.indexOf("\n  }\n", start + 1);
  if (end < 0) throw new Error("end of function not found: " + name);
  return SRC.slice(start + 1, end + 4);
}

const FUNCS = ["_fileKey", "_normMatchText", "_aliasKey", "_stagedNameList", "_softStagedStillAttached",
  "_composerChipUnits", "_composerChipUnitsIn", "_chipUnitText", "_chipTextMatchesFile", "_findGhostStagedByChips"];

function makeEnv(html, stagedImages) {
  const dom = new JSDOM(html);
  const document = dom.window.document;
  const sandbox = {
    document, window: dom.window, console,
    stagedImages: stagedImages || [],
    querySelectorAllDeep: (sel) => Array.from(document.querySelectorAll(sel)),
    _composerRootForChips: () => document.querySelector("form") || document.body,
    stagedFiles: [], _CHIP_GRACE_MS: 4000, _chipUnitsEverSeenAt: 0,
  };
  vm.createContext(sandbox);
  vm.runInContext(FUNCS.map(extractFunction).join("\n"), sandbox);
  return { sandbox, dom };
}

const results = [];
function check(name, got, want) {
  const ok = got === want;
  results.push(ok);
  console.log((ok ? "PASS" : "FAIL") + "  " + name + (ok ? "" : "  got=" + got + " want=" + want));
}

const NAME = "Screenshot 2026-12-11 at 4.14.19\u202fPM.png";

// 1) Chip text contains the exact file name (narrow no-break space in the staged name) -> attached.
{
  const { sandbox } = makeEnv(
    '<form><div class="group" aria-label="Screenshot 2026-12-11 at 4.14.19 PM.png"></div></form>');
  check("exact-name chip keeps file", sandbox._softStagedStillAttached({ name: NAME }), true);
}

// 2) ChatGPT image thumbnail: no readable name, but staged image data URL is still in stagedImages.
{
  const { sandbox } = makeEnv('<form><div class="relative"><img src="blob:x"></div></form>', ["data:image/png;base64,AAA"]);
  check("nameless thumbnail + staged data URL keeps file",
    sandbox._softStagedStillAttached({ name: NAME, _dataUrl: "data:image/png;base64,AAA" }), true);
}

// 3) File input still holds the file -> attached.
{
  const { sandbox, dom } = makeEnv('<form><input type="file" id="f"></form>');
  const inp = dom.window.document.getElementById("f");
  Object.defineProperty(inp, "files", { value: [{ name: NAME }] });
  check("file input match keeps file", sandbox._softStagedStillAttached({ name: NAME }), true);
}

// 4) User removed the file: no chip, no input, image data URL gone -> NOT attached (no ghost).
{
  const { sandbox } = makeEnv("<form><div class='group'>other.png</div></form>", []);
  check("removed file is dropped (no ghost)",
    sandbox._softStagedStillAttached({ name: NAME, _dataUrl: "data:image/png;base64,AAA" }), false);
}

// 5) A sibling screenshot chip must NOT keep a different removed screenshot alive (no prefix match).
{
  const { sandbox } = makeEnv(
    '<form><div class="group" aria-label="Screenshot 2026-12-11 at 4.20.00 PM.png"></div></form>');
  check("sibling screenshot chip does not resurrect removed file",
    sandbox._softStagedStillAttached({ name: NAME }), false);
}

// 6) Chip inside chat history / YP card is ignored.
{
  const { sandbox } = makeEnv(
    '<form><div id="yp-raksha-alert-card"><div class="group">' + NAME + "</div></div></form>");
  check("YP-Raksha own card is ignored", sandbox._softStagedStillAttached({ name: NAME }), false);
}


// ───────── Ghost files: staged in Guard but chip no longer in the composer (all sites) ─────────
function ghosts(html, staged, everSeen) {
  const { sandbox } = makeEnv(html, []);
  const old = Date.now() - 60000; // older than the chip-render grace
  sandbox.stagedFiles = staged.map((f, i) => Object.assign({ timestamp: old + i, verdict: "allowed" }, f));
  if (everSeen) sandbox._chipUnitsEverSeenAt = Date.now() - 10000;
  return sandbox._findGhostStagedByChips().map((f) => f.name).sort().join(" | ");
}
const S1 = "Screenshot 2026-12-11 at 2.21.46\u202fPM.png";
const S2 = "Screenshot 2026-12-11 at 4.14.19\u202fPM.png";
const S3 = "Screenshot 2026-12-11 at 4.47.32\u202fPM.png";
const PDF = "YP-Raksha-Full-Architecture.pdf";

// G1) Gemini case from the bug report: only the PDF chip (truncated, no extension) is left,
//     3 screenshots (2 Blocked, 1 Allowed) were removed -> exactly those 3 are ghosts, PDF stays.
check("Gemini: removed screenshots dropped, truncated PDF chip keeps the PDF",
  ghosts('<form><uploader-file-preview class="file-preview"><div>PDF</div><div>YP-Raksha-\u2026chitecture</div></uploader-file-preview></form>', [
    { name: S1, verdict: "blocked", is_blocked: true }, { name: S2, verdict: "blocked", is_blocked: true },
    { name: S3 }, { name: PDF }]),
  [S1, S2, S3].sort().join(" | "));

// G2) 3 files with full names, user removes one chip -> only that file is a ghost (warning shows 2).
check("3 files, 1 removed: only the removed one is a ghost",
  ghosts('<form><div class="file-card">a.pdf</div><div class="file-card">c.docx</div></form>',
    [{ name: "a.pdf" }, { name: "b.txt" }, { name: "c.docx" }]),
  "b.txt");

// G3) ChatGPT nameless thumbnails: 3 chips, 3 staged images -> nothing dropped.
check("nameless thumbnails keep all staged images",
  ghosts('<form><div class="attachment"><img src="x"></div><div class="attachment"><img src="y"></div><div class="attachment"><img src="z"></div></form>',
    [{ name: S1 }, { name: S2 }, { name: S3 }]), "");

// G4) 2 nameless thumbnails but 3 staged (1 Blocked): Blocked is kept (fail-closed), oldest Allowed dropped.
check("fewer thumbnails than staged: Allowed dropped, Blocked kept",
  ghosts('<form><div class="attachment"><img src="x"></div><div class="attachment"><img src="y"></div></form>',
    [{ name: S1 }, { name: S2, verdict: "blocked", is_blocked: true }, { name: S3 }]), S1);

// G5) No chip found and none ever seen on this page -> unknown, never prune.
check("no chips ever seen: inconclusive, nothing dropped",
  ghosts("<form><textarea></textarea></form>", [{ name: S1 }]), "");

// G6) Chips were visible before, now none (user removed the last file) -> all ghosts.
check("last chip removed: everything is a ghost",
  ghosts("<form><textarea></textarea></form>", [{ name: S1, verdict: "blocked", is_blocked: true }, { name: S2 }], true),
  [S1, S2].sort().join(" | "));

// G7) A file attached a second ago has no chip yet -> not a ghost (grace).
{
  const { sandbox } = makeEnv('<form><div class="file-card">a.pdf</div></form>', []);
  sandbox.stagedFiles = [{ name: "a.pdf", timestamp: Date.now() - 60000, verdict: "allowed" }, { name: "new.pdf", timestamp: Date.now() - 500 }];
  check("brand-new attach is not dropped before its chip renders",
    sandbox._findGhostStagedByChips().map((f) => f.name).join(","), "");
}

// G8) Our own YP-Raksha card and the Add-files button are not chips.
check("YP card / buttons are not chips",
  ghosts('<form><div id="yp-raksha-alert-card"><div class="attachment">' + S1 + '</div></div><button class="attachment-btn">Add files</button><div class="file-card">a.pdf</div></form>',
    [{ name: S1 }, { name: "a.pdf" }]), S1);

// G9) Several chips share one truncated prefix: only as many files as chips survive.
check("same truncated prefix: extra staged file is a ghost",
  ghosts('<form><div class="file-card">Screenshot 2026-12-11 at\u2026</div><div class="file-card">Screenshot 2026-12-11 at\u2026</div></form>',
    [{ name: S1 }, { name: S2 }, { name: S3 }]).split(" | ").length, 1);

const failed = results.filter((r) => !r).length;
console.log(`\n${results.length - failed}/${results.length} passed`);
process.exit(failed ? 1 : 0);
