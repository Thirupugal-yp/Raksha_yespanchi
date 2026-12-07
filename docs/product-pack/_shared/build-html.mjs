#!/usr/bin/env node
/**
 * Convert product-pack Markdown manuals into print-ready HTML with title pages.
 */
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL, fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const packRoot = path.resolve(__dirname, "..");
const htmlDir = path.join(packRoot, "html");
fs.mkdirSync(htmlDir, { recursive: true });

const markedMod = await import(
  pathToFileURL(
    path.resolve(packRoot, "../../ui/node_modules/marked/lib/marked.esm.js"),
  ).href
);
const { marked } = markedMod;

const DOCS = [
  {
    file: "01-admin-manual.md",
    title: "Administrator Manual",
    subtitle: "Platform operations guide for administrators and sub-administrators",
  },
  {
    file: "02-user-manual.md",
    title: "User Manual",
    subtitle: "End-user workspace guide and Browser Guard employee install",
  },
  {
    file: "03-technical-document.md",
    title: "Technical Document",
    subtitle: "Architecture, deployment, security, and integration reference",
    architectureFull: true,
  },
  {
    file: "04-product-datasheet.md",
    title: "Product Datasheet",
    subtitle: "Executive capabilities, platform support, and deployment overview",
  },
  {
    file: "05-feature-document.md",
    title: "Feature Document",
    subtitle: "Complete feature reference for implementation and solution teams",
  },
];

const DATE = "December 2026";
const VERSION = "1.5";

function parseHeader(md) {
  const m = md.match(/<!--([\s\S]*?)-->/);
  const meta = { document: "", audience: "" };
  if (m) {
    for (const line of m[1].split("\n")) {
      const dm = line.match(/Document:\s*(.+)/i);
      const am = line.match(/Audience:\s*(.+)/i);
      if (dm) meta.document = dm[1].trim();
      if (am) meta.audience = am[1].trim();
    }
  }
  return meta;
}

function rewriteAssetPaths(html) {
  return html
    .replaceAll("../_shared/assets/", "../_shared/assets/")
    .replace(
      /src="\.\.\/_shared\/assets\/yp-raksha-architecture\.svg"/g,
      'src="../_shared/assets/yp-raksha-architecture.svg" class="arch-img"',
    );
}

function wrapArchitecture(html, full) {
  // Promote first architecture image to a dedicated figure block
  const re =
    /<p><img([^>]*yp-raksha-architecture\.svg[^>]*)><\/p>/i;
  let replaced = false;
  return html.replace(re, (_all, attrs) => {
    const cleaned = String(attrs)
      .replace(/\salt="[^"]*"/gi, "")
      .replace(/\sclass="[^"]*"/gi, "");
    if (replaced) {
      return `<div class="architecture-thumb"><img${cleaned} class="arch-img" alt="YP-Raksha architecture overview"><p class="caption">Figure: YP-Raksha architecture overview</p></div>`;
    }
    replaced = true;
    if (full) {
      return `<div class="architecture-full"><img${cleaned} class="arch-img" alt="YP-Raksha Full Architecture"><p class="caption">Figure 1 — YP-Raksha full architecture (Document Version ${VERSION})</p></div>`;
    }
    return `<div class="architecture-thumb"><img${cleaned} class="arch-img" alt="YP-Raksha Architecture"><p class="caption">Figure — YP-Raksha architecture overview</p></div>`;
  });
}

function stripLeadingH1(html) {
  return html.replace(/^\s*<h1[^>]*>[\s\S]*?<\/h1>\s*/i, "");
}

function buildHtml(doc, md) {
  const meta = parseHeader(md);
  const bodyMd = md.replace(/<!--[\s\S]*?-->/, "").trim();
  let body = marked.parse(bodyMd);
  body = rewriteAssetPaths(body);
  body = wrapArchitecture(body, !!doc.architectureFull);
  body = stripLeadingH1(body);

  // Mark first h2 (TOC) section for page break after — TOC is usually ## Table of Contents
  body = body.replace(
    /<h2[^>]*>\s*(Table of Contents|Table of contents)\s*<\/h2>/i,
    '<h2 id="toc">Table of Contents</h2>',
  );
  // Wrap TOC list until next h2
  body = body.replace(
    /(<h2 id="toc">Table of Contents<\/h2>)([\s\S]*?)(<h2)/i,
    '<div class="toc">$1$2</div>$3',
  );

  const audience = meta.audience || doc.subtitle;

  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>YP-Raksha — ${doc.title} (v${VERSION})</title>
  <link rel="stylesheet" href="../_shared/print.css" />
  <style>
    img.arch-img { max-width: 100%; height: auto; }
  </style>
</head>
<body>
  <section class="title-page">
    <div class="cover-inner">
      <img class="logo" src="../_shared/assets/yp-raksha-logo.png" alt="YP-Raksha" />
      <p class="brand">YP-Raksha</p>
      <div class="version-badge">Document Version ${VERSION}</div>
      <h1>${doc.title}</h1>
      <p class="doc-type">${doc.subtitle}</p>
      <div class="meta-card">
        <div class="row"><span class="label">Product</span><span class="value">YP-Raksha Enterprise AI Gateway &amp; Governance</span></div>
        <div class="row"><span class="label">Version</span><span class="value">${VERSION}</span></div>
        <div class="row"><span class="label">Date</span><span class="value">${DATE}</span></div>
        <div class="row"><span class="label">Audience</span><span class="value">${audience}</span></div>
        <div class="row"><span class="label">Classification</span><span class="value">Confidential — Client Delivery</span></div>
      </div>
    </div>
    <p class="footer-brand">YesPanchi · YP-Raksha Documentation Suite</p>
  </section>

  <section class="doc-control doc-body">
    <h2>Document control</h2>
    <p>This document is part of the official YP-Raksha client documentation pack. Use the matching PDF for formal distribution; Markdown and HTML sources are maintained for revision control.</p>
    <div class="control-grid">
      <div class="control-box"><strong>Document</strong><span>YP-Raksha — ${doc.title}</span></div>
      <div class="control-box"><strong>Version</strong><span>${VERSION}</span></div>
      <div class="control-box"><strong>Status</strong><span>Released for client delivery</span></div>
      <div class="control-box"><strong>Owner</strong><span>YesPanchi Product Documentation</span></div>
    </div>
    <table>
      <thead>
        <tr><th>Revision</th><th>Date</th><th>Summary</th></tr>
      </thead>
      <tbody>
        <tr><td>1.5</td><td>${DATE}</td><td>Client delivery pack — full ${doc.title.toLowerCase()} content</td></tr>
      </tbody>
    </table>
  </section>

  <main class="doc-body">
${body}
  </main>
</body>
</html>
`;
}

for (const doc of DOCS) {
  const mdPath = path.join(packRoot, doc.file);
  const md = fs.readFileSync(mdPath, "utf8");
  const html = buildHtml(doc, md);
  const outName = doc.file.replace(/\.md$/, ".html");
  const outPath = path.join(htmlDir, outName);
  fs.writeFileSync(outPath, html, "utf8");
  console.log("Wrote", outPath);
}

console.log("HTML build complete.");
