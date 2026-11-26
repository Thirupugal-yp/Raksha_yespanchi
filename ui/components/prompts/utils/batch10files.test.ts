import { describe, it, expect } from "vitest";
import { Message, MessageRole, type MessageContent } from "@/lib/message";

describe("Prompt Repository 10-File Batch Analysis", () => {
  it("formats 10 files into a unified manifest and sends them without errors", () => {
    const attachments: MessageContent[] = [];
    
    // Simulate 10 extracted files of different types
    for (let i = 1; i <= 10; i++) {
      const ext = i % 2 === 0 ? "pdf" : "docx";
      attachments.push({
        type: "text",
        text: `Attached file: document_${i}.${ext}\n\n--- extracted content ---\n[Page 1 of 2]\nThis is the extracted body of document ${i}. Key metric: value_${i * 100}`
      });
    }

    expect(attachments.length).toBe(10);

    const userMessage = Message.request("Please analyze all 10 documents and summarize their metrics.", 0, attachments);
    const messages = [userMessage];

    // Compact file check
    const fileContext = Message.compactFileAttachmentsForQuestion(messages, "Please analyze all 10 documents");
    expect(fileContext.compacted).toBe(false); // under 200,000 chars -> kept 100% full text

    // API Messages formatting
    const apiMessages = Message.toAPIMessages(fileContext.messages, "gpt-4o", "openai");
    expect(apiMessages.length).toBe(1);
    expect(apiMessages[0].role).toBe(MessageRole.USER);

    const content = String(apiMessages[0].content);
    expect(content).toContain("[USER QUESTION / INSTRUCTION]");
    expect(content).toContain("[ATTACHED ITEMS OVERVIEW - 10 item(s) provided for analysis]");
    
    // Verify all 10 files are present in the final prompt payload sent to the LLM
    for (let i = 1; i <= 10; i++) {
      expect(content).toContain(`document_${i}`);
      expect(content).toContain(`<<< FILE ${i} OF 10:`);
      expect(content).toContain(`value_${i * 100}`);
      expect(content).toContain(`<<< END OF FILE ${i}:`);
    }
  });
});

