import { describe, it, expect } from "vitest";
import JSZip from "jszip";
import * as XLSX from "xlsx";
import { extractPromptFileText } from "./extractFileText";
import { extractZipInnerFiles } from "./extractZip";
import { Message, MessageRole, type MessageContent } from "@/lib/message";

describe("Live Testing: All File Types Extraction & Prompt Repo Compatibility", () => {
  // 1. CSV Testing
  it("extracts and parses CSV files accurately", async () => {
    const csvContent = "Region,Q1_Revenue,Q2_Revenue,Growth\nNorth,50000,65000,30%\nSouth,40000,48000,20%\nWest,80000,92000,15%";
    const file = new File([csvContent], "sales_report.csv", { type: "text/csv" });
    const extracted = await extractPromptFileText(file, "text/csv");
    
    expect(extracted).not.toBeNull();
    expect(extracted).toContain("Region,Q1_Revenue,Q2_Revenue,Growth");
    expect(extracted).toContain("North,50000,65000,30%");
    expect(extracted).toContain("West,80000,92000,15%");
  });

  // 2. HTML Testing
  it("extracts clean plain text from HTML documents", async () => {
    const htmlContent = `
      <!DOCTYPE html>
      <html>
        <head><title>System Security Audit</title></head>
        <body>
          <h1>Security Audit Report 2026</h1>
          <p>The security assessment completed with <strong>Zero Critical Vulnerabilities</strong> found.</p>
          <ul>
            <li>Firewall: Passed</li>
            <li>Encryption at Rest: AES-256 Verified</li>
          </ul>
        </body>
      </html>
    `;
    const file = new File([htmlContent], "audit.html", { type: "text/html" });
    const extracted = await extractPromptFileText(file, "text/html");

    expect(extracted).not.toBeNull();
    expect(extracted).toContain("Security Audit Report 2026");
    expect(extracted).toContain("Zero Critical Vulnerabilities");
    expect(extracted).toContain("Encryption at Rest: AES-256 Verified");
    // Ensure HTML tags were stripped
    expect(extracted).not.toContain("<strong>");
    expect(extracted).not.toContain("<body>");
  });

  // 3. EXCEL (.xlsx) Testing
  it("extracts multi-sheet tables from real XLSX workbooks", async () => {
    const wb = XLSX.utils.book_new();
    const wsData = [
      ["Employee", "Role", "Department"],
      ["Rajesh Kumar", "Security Architect", "Cybersecurity"],
      ["Ananya Sharma", "AI Engineer", "Machine Learning"]
    ];
    const ws = XLSX.utils.aoa_to_sheet(wsData);
    XLSX.utils.book_append_sheet(wb, ws, "TeamDirectory");

    const buf = XLSX.write(wb, { type: "array", bookType: "xlsx" });
    const file = new File([buf], "company_roster.xlsx", {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    });

    const extracted = await extractPromptFileText(file, file.type);
    expect(extracted).not.toBeNull();
    expect(extracted).toContain("TeamDirectory");
    expect(extracted).toContain("Rajesh Kumar");
    expect(extracted).toContain("Security Architect");
    expect(extracted).toContain("Ananya Sharma");
  });

  // 4. WORD (.docx) Testing
  it("extracts document paragraphs and sections from DOCX packages", async () => {
    const zip = new JSZip();
    zip.file("[Content_Types].xml", `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>`);
    zip.file("word/document.xml", `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Confidential Project Raksha Architecture Plan</w:t></w:r></w:p><w:p><w:r><w:t>All endpoints are monitored in real time with automated policy guardrails.</w:t></w:r></w:p></w:body></w:document>`);

    const buf = await zip.generateAsync({ type: "arraybuffer" });
    const file = new File([buf], "project_plan.docx", {
      type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    });

    const extracted = await extractPromptFileText(file, file.type);
    expect(extracted).not.toBeNull();
    expect(extracted).toContain("Project Raksha Architecture Plan");
    expect(extracted).toContain("automated policy guardrails");
  });

  // 5. POWERPOINT (.pptx) Testing
  it("extracts slides and speaker notes from PPTX packages", async () => {
    const zip = new JSZip();
    zip.file("[Content_Types].xml", `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>`);
    zip.file("ppt/slides/slide1.xml", `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Executive Presentation: Q4 Strategic Roadmaps</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>`);
    zip.file("ppt/slides/slide2.xml", `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Target Milestone: Zero False Positives in DLP Interception</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>`);
    zip.file("ppt/notesSlides/notesSlide1.xml", `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:notes xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Remember to highlight enterprise customer growth numbers.</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:notes>`);

    const buf = await zip.generateAsync({ type: "arraybuffer" });
    const file = new File([buf], "strategy.pptx", {
      type: "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    });

    const extracted = await extractPromptFileText(file, file.type);
    expect(extracted).not.toBeNull();
    expect(extracted).toContain("Slide 1");
    expect(extracted).toContain("Executive Presentation: Q4 Strategic Roadmaps");
    expect(extracted).toContain("Slide 2");
    expect(extracted).toContain("Zero False Positives in DLP Interception");
    expect(extracted).toContain("Notes 1");
    expect(extracted).toContain("highlight enterprise customer growth");
  });

  // 6. JSON & JSONL Testing
  it("extracts and formats structured JSON documents", async () => {
    const rawJson = JSON.stringify({
      product: "Raksha AI Gateway",
      version: "2.4.0",
      features: ["DLP Inspection", "Multi-file Prompt Repo", "Voice Realtime"]
    });
    const file = new File([rawJson], "config.json", { type: "application/json" });
    const extracted = await extractPromptFileText(file, "application/json");

    expect(extracted).not.toBeNull();
    expect(extracted).toContain("Raksha AI Gateway");
    expect(extracted).toContain("DLP Inspection");
    expect(extracted).toContain("Multi-file Prompt Repo");
  });

  // 7. RTF Testing
  it("extracts text from Rich Text Format (.rtf) documents", async () => {
    const rtfContent = "{\\rtf1\\ansi\\deff0 {\\fonttbl {\\f0 Calibri;}}\\f0\\fs24 Legal Compliance Addendum\\par This document binds all sub-processors to GDPR standards.\\par}";
    const file = new File([rtfContent], "agreement.rtf", { type: "application/rtf" });
    const extracted = await extractPromptFileText(file, "application/rtf");

    expect(extracted).not.toBeNull();
    expect(extracted).toContain("Legal Compliance Addendum");
    expect(extracted).toContain("GDPR standards");
    expect(extracted).not.toContain("\\rtf1");
  });

  // 8. JUPYTER NOTEBOOK (.ipynb) Testing
  it("extracts code cells and markdown explanations from Jupyter Notebooks", async () => {
    const notebook = JSON.stringify({
      cells: [
        { cell_type: "markdown", source: ["### Customer Churn Prediction Model\n", "This notebook trains a Random Forest classifier."] },
        { cell_type: "code", source: ["from sklearn.ensemble import RandomForestClassifier\n", "model = RandomForestClassifier(n_estimators=100)\n", "model.fit(X_train, y_train)"] }
      ]
    });
    const file = new File([notebook], "churn_model.ipynb", { type: "application/x-ipynb+json" });
    const extracted = await extractPromptFileText(file, file.type);

    expect(extracted).not.toBeNull();
    expect(extracted).toContain("Customer Churn Prediction Model");
    expect(extracted).toContain("```python");
    expect(extracted).toContain("RandomForestClassifier(n_estimators=100)");
  });

  // 9. SOURCE CODE & SCRIPTS Testing (Python, TypeScript, SQL, Bash)
  it("extracts programming and scripting files without alteration", async () => {
    const pyCode = "def authenticate_user(token: str) -> bool:\n    return len(token) > 32\n";
    const pyFile = new File([pyCode], "auth.py", { type: "text/x-python" });
    const pyExtracted = await extractPromptFileText(pyFile, "text/x-python");
    expect(pyExtracted).toContain("def authenticate_user");

    const sqlCode = "SELECT customer_id, SUM(order_total) FROM orders GROUP BY customer_id HAVING SUM(order_total) > 10000;";
    const sqlFile = new File([sqlCode], "analytics.sql", { type: "text/plain" });
    const sqlExtracted = await extractPromptFileText(sqlFile, "text/plain");
    expect(sqlExtracted).toContain("SELECT customer_id, SUM(order_total)");
  });

  // 10. ARCHIVE (.zip) Testing with multiple inner files
  it("unpacks zip archives and extracts inner files cleanly", async () => {
    const zip = new JSZip();
    zip.file("contracts/nda.txt", "Mutual Non-Disclosure Agreement dated November 2026.");
    zip.file("data/inventory.csv", "Item,Stock\nServerBlade,45\nSwitch48Port,12");

    const buf = await zip.generateAsync({ type: "arraybuffer" });
    const zipFile = new File([buf], "archive_bundle.zip", { type: "application/zip" });

    const inner = await extractZipInnerFiles(zipFile);
    expect(inner.errors).toHaveLength(0);
    expect(inner.files).toHaveLength(2);

    const names = inner.files.map((f) => f.name).sort();
    expect(names).toEqual(["inventory.csv", "nda.txt"]);

    const text1 = await inner.files.find((f) => f.name === "nda.txt")?.text();
    expect(text1).toContain("Mutual Non-Disclosure Agreement");
  });

  // 11. Multi-File Question Answering Pipeline
  it("unifies all 7 different file types into a single executive prompt for the AI model", async () => {
    const filesToTest = [
      { name: "document.pdf", text: "Quarterly earnings reached $4.2M with a 18% profit margin." },
      { name: "presentation.pptx", text: "Roadmap: Launching version 2.0 in North America." },
      { name: "agreement.docx", text: "Terms: 3-year enterprise license with 24/7 dedicated support." },
      { name: "financials.xlsx", text: "Sheet: PnL\nRevenue: $4,200,000, OPEX: $3,100,000" },
      { name: "metrics.csv", text: "Metric,Score\nLatency,18ms\nUptime,99.99%" },
      { name: "changelog.html", text: "Updated real-time streaming parser and file extractors." },
      { name: "metadata.json", text: "{\"deployment\": \"production\", \"region\": \"ap-south-1\"}" }
    ];

    const attachments: MessageContent[] = filesToTest.map((f) => ({
      type: "text",
      text: `Attached file: ${f.name}\n\n--- extracted content ---\n${f.text}`
    }));

    const userQuestion = "Based on all attached documents, summarize the financial performance and technical milestones.";
    const userMsg = Message.request(userQuestion, 0, attachments);

    // Context resolution
    const context = Message.compactFileAttachmentsForQuestion([userMsg], userQuestion);
    expect(context.compacted).toBe(false); // Entire dataset fits within 200k char context

    // API Payload generation
    const apiMessages = Message.toAPIMessages(context.messages, "gpt-4o", "openai");
    expect(apiMessages.length).toBe(1);

    const finalContent = String(apiMessages[0].content);
    // Checks that the master overview manifest contains all 7 files
    expect(finalContent).toContain("[ATTACHED ITEMS OVERVIEW - 7 item(s) provided for analysis]");
    expect(finalContent).toContain("document.pdf");
    expect(finalContent).toContain("presentation.pptx");
    expect(finalContent).toContain("agreement.docx");
    expect(finalContent).toContain("financials.xlsx");
    expect(finalContent).toContain("metrics.csv");
    expect(finalContent).toContain("changelog.html");
    expect(finalContent).toContain("metadata.json");

    // Check that each file's exact content is delivered within distinct section fences
    for (let i = 0; i < filesToTest.length; i++) {
      const f = filesToTest[i];
      expect(finalContent).toContain(`<<< FILE ${i + 1} OF 7: "${f.name}"`);
      expect(finalContent).toContain(f.text);
      expect(finalContent).toContain(`<<< END OF FILE ${i + 1}: "${f.name}"`);
    }

    // Check user question is placed at the top
    expect(finalContent).toContain(userQuestion);
  });
});

