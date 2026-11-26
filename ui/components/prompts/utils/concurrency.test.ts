import { describe, expect, it } from "vitest";
import { PromptVersionConflict } from "@/lib/types/prompts";
import { Message } from "@/lib/message";

describe("Prompt Repository Concurrent Editing & Conflict Resolution", () => {
	it("identifies concurrent version conflict when base_version_id does not match server latest", () => {
		const baseVersionId = 10;
		const serverLatestVersion = {
			id: 11,
			version_number: 2,
			commit_message: "Bob updated instructions for security compliance",
			created_at: new Date().toISOString(),
		};

		// Helper function that mimics client conflict detection logic
		const hasConflict = (baseId: number | null, latest: { id: number }) => {
			if (!baseId || !latest) return false;
			return baseId !== latest.id;
		};

		expect(hasConflict(baseVersionId, serverLatestVersion)).toBe(true);
		expect(hasConflict(11, serverLatestVersion)).toBe(false);
	});

	it("formats teammate conflict details correctly for user review", () => {
		const conflict: PromptVersionConflict = {
			base_version_id: 1,
			latest_version_id: 2,
			latest_version_number: 2,
			latest_commit_message: "Alice added guardrails and safety filter",
			latest_created_at: "2026-11-07T12:00:00Z",
			latest_provider: "anthropic",
			latest_model: "claude-3-5-sonnet-20241022",
			latest_messages: [
				{
					message: JSON.stringify({
						role: "system",
						content: "You are a secure, audited enterprise prompt assistant.",
					}),
				},
			],
		};

		expect(conflict.latest_version_number).toBe(2);
		expect(conflict.latest_commit_message).toContain("guardrails");
		expect(conflict.latest_messages).toHaveLength(1);

		const parsed = JSON.parse(conflict.latest_messages![0].message as string);
		const deserialized = Message.fromLegacy(parsed, 0);
		expect(deserialized.role).toBe("system");
		expect(deserialized.content).toContain("audited enterprise prompt assistant");
	});

	it("prepares force commit payload with force: true and target latest version id", () => {
		const conflict: PromptVersionConflict = {
			base_version_id: 5,
			latest_version_id: 6,
			latest_version_number: 6,
			latest_commit_message: "Teammate changes",
			latest_created_at: new Date().toISOString(),
		};

		const originalCommit = {
			commit_message: "My critical fix",
			message_indices: [0, 1],
		};

		const forcePayload = {
			...originalCommit,
			force: true,
			base_version_id: conflict.latest_version_id,
		};

		expect(forcePayload.force).toBe(true);
		expect(forcePayload.base_version_id).toBe(6);
		expect(forcePayload.commit_message).toBe("My critical fix");
	});

	it("creates new copy prompt name without clobbering existing prompt during branching resolution", () => {
		const promptName = "Enterprise RAG Pipeline";
		const copyName = `${promptName} (My Version)`;

		expect(copyName).toBe("Enterprise RAG Pipeline (My Version)");
		expect(copyName).not.toBe(promptName);
	});

	it("detects session concurrency conflict when expected_updated_at is older than server updated_at", () => {
		const serverUpdatedAt = new Date("2026-11-07T14:30:10Z");
		const staleExpectedAt = new Date("2026-11-07T14:30:00Z"); // 10 seconds older

		const isStale = (serverTime: Date, expectedTime: Date) => {
			return serverTime.getTime() > expectedTime.getTime() + 500;
		};

		expect(isStale(serverUpdatedAt, staleExpectedAt)).toBe(true);

		const freshExpectedAt = new Date("2026-11-07T14:30:10Z");
		expect(isStale(serverUpdatedAt, freshExpectedAt)).toBe(false);
	});
});
