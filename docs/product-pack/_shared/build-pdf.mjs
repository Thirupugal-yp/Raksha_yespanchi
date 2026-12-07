#!/usr/bin/env node
/**
 * Professional PDF export:
 * - Page 1: full-bleed title cover (no header/footer / no page number)
 * - Page 2+: body with header + continuous page numbers (2, 3, 4...)
 */
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const packRoot = path.resolve(__dirname, "..");
const htmlDir = path.join(packRoot, "html");
const pdfDir = path.join(packRoot, "pdf");
const chrome =
  process.env.CHROME_PATH ||
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

fs.mkdirSync(pdfDir, { recursive: true });

function ensurePkg(name, version) {
  const require = createRequire(import.meta.url);
  try {
    return require.resolve(`${name}/package.json`);
  } catch {
    console.log(`Installing ${name}...`);
    const r = spawnSync(
      "npm",
      ["install", "--no-save", `${name}@${version}`],
      { cwd: __dirname, stdio: "inherit" },
    );
    if (r.status !== 0) process.exit(r.status || 1);
    return require.resolve(`${name}/package.json`);
  }
}

try {
  createRequire(import.meta.url).resolve("puppeteer-core/package.json");
  createRequire(import.meta.url).resolve("pdf-lib/package.json");
} catch {
  console.log("Installing puppeteer-core + pdf-lib...");
  const r = spawnSync(
    "npm",
    ["install", "--no-save", "puppeteer-core@24", "pdf-lib@1.17.1"],
    { cwd: __dirname, stdio: "inherit" },
  );
  if (r.status !== 0) process.exit(r.status || 1);
}

const require = createRequire(import.meta.url);
const puppeteer = require("puppeteer-core");
const { PDFDocument, StandardFonts, rgb } = require("pdf-lib");

const htmlFiles = (
  process.argv.length > 2
    ? process.argv.slice(2).map((f) => path.resolve(f))
    : fs
        .readdirSync(htmlDir)
        .filter((f) => f.endsWith(".html"))
        .sort()
        .map((f) => path.join(htmlDir, f))
);

if (!fs.existsSync(chrome)) {
  console.error("Chrome not found at", chrome);
  process.exit(1);
}

const browser = await puppeteer.launch({
  executablePath: chrome,
  headless: true,
  args: ["--no-sandbox", "--disable-gpu", "--font-render-hinting=none"],
});

const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), "yp-raksha-pdf-"));

async function printHtml(htmlPath, outPdf, opts) {
  const page = await browser.newPage();
  await page.setViewport({ width: 1240, height: 1754, deviceScaleFactor: 2 });
  await page.goto(pathToFileURL(htmlPath).href, {
    waitUntil: "networkidle0",
    timeout: 180000,
  });
  await page.evaluate(async () => {
    if (document.fonts?.ready) await document.fonts.ready;
  });
  await new Promise((r) => setTimeout(r, 200));
  await page.pdf({ path: outPdf, format: "A4", printBackground: true, ...opts });
  await page.close();
}

try {
  for (const htmlPath of htmlFiles) {
    const base = path.basename(htmlPath, ".html");
    const out = path.join(pdfDir, `${base}.pdf`);
    console.log(`Printing ${base} → ${out}`);

    let html = fs.readFileSync(htmlPath, "utf8");
    // Rewrite relative asset/CSS paths to absolute file URLs so temp copies still resolve
    const absShared = path.resolve(packRoot, "_shared");
    html = html
      .replaceAll(
        'href="../_shared/print.css"',
        `href="${pathToFileURL(path.join(absShared, "print.css")).href}"`,
      )
      .replaceAll(
        'src="../_shared/assets/',
        `src="${pathToFileURL(path.join(absShared, "assets")).href}/`,
      );

    const coverMatch = html.match(
      /<section class="title-page">[\s\S]*?<\/section>/i,
    );
    const headMatch = html.match(/<head>[\s\S]*?<\/head>/i);
    if (!coverMatch || !headMatch) {
      console.error("Invalid HTML structure:", htmlPath);
      process.exit(1);
    }

    const restHtml = html.replace(
      /<section class="title-page">[\s\S]*?<\/section>/i,
      "",
    );
    const coverHtml = `<!DOCTYPE html><html lang="en">${headMatch[0]}<body style="margin:0;padding:0;background:#0b1f33;">${coverMatch[0]}</body></html>`;

    const coverPath = path.join(tmpRoot, `${base}-cover.html`);
    const bodyPath = path.join(tmpRoot, `${base}-body.html`);
    const coverPdf = path.join(tmpRoot, `${base}-cover.pdf`);
    const bodyPdf = path.join(tmpRoot, `${base}-body.pdf`);
    fs.writeFileSync(coverPath, coverHtml);
    fs.writeFileSync(bodyPath, restHtml);

    const shortTitle = base
      .replace(/^\d+-/, "")
      .replace(/-/g, " ")
      .replace(/\b\w/g, (c) => c.toUpperCase());

    await printHtml(coverPath, coverPdf, {
      displayHeaderFooter: false,
      margin: { top: "0mm", bottom: "0mm", left: "0mm", right: "0mm" },
    });

    await printHtml(bodyPath, bodyPdf, {
      displayHeaderFooter: true,
      headerTemplate: `
        <div style="width:100%;font-size:8pt;color:#6b7785;padding:0 12mm;font-family:Avenir Next,Helvetica,Arial,sans-serif;display:flex;justify-content:space-between;align-items:flex-end;">
          <span style="font-weight:700;color:#16324f;letter-spacing:0.05em;">YP-RAKSHA</span>
          <span>${shortTitle}</span>
        </div>`,
      // Empty footer — we stamp continuous numbers after merge
      footerTemplate: `<div></div>`,
      margin: { top: "16mm", bottom: "14mm", left: "14mm", right: "14mm" },
    });

    const merged = await PDFDocument.create();
    const coverDoc = await PDFDocument.load(fs.readFileSync(coverPdf));
    const bodyDoc = await PDFDocument.load(fs.readFileSync(bodyPdf));
    const [coverPage] = await merged.copyPages(coverDoc, [0]);
    merged.addPage(coverPage);
    for (const p of await merged.copyPages(bodyDoc, bodyDoc.getPageIndices())) {
      merged.addPage(p);
    }

    const font = await merged.embedFont(StandardFonts.Helvetica);
    const pages = merged.getPages();
    for (let i = 1; i < pages.length; i++) {
      const page = pages[i];
      const { width } = page.getSize();
      const pageNo = i + 1; // cover = 1 (unnumbered), body starts at 2
      const left = "Document Version 1.5  ·  Confidential";
      const right = `Page ${pageNo}`;
      page.drawLine({
        start: { x: 40, y: 34 },
        end: { x: width - 40, y: 34 },
        thickness: 0.4,
        color: rgb(0.83, 0.86, 0.89),
      });
      page.drawText(left, {
        x: 40,
        y: 20,
        size: 8,
        font,
        color: rgb(0.36, 0.4, 0.45),
      });
      page.drawText(right, {
        x: width - 40 - font.widthOfTextAtSize(right, 8),
        y: 20,
        size: 8,
        font,
        color: rgb(0.36, 0.4, 0.45),
      });
    }

    fs.writeFileSync(out, await merged.save());
    console.log(`  OK ${fs.statSync(out).size} bytes (${pages.length} pages)`);
  }
} finally {
  await browser.close();
  fs.rmSync(tmpRoot, { recursive: true, force: true });
}

console.log("Done.");
