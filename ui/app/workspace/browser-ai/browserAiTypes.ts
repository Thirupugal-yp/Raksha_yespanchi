import type { HostRole } from "./relatedHosts";

export type RelatedHostEntry = { host: string; role: HostRole };

export type GuardRuleAction = "BLOCK" | "REDACT" | "WARN";

export type GuardRuleSeverity = "CRITICAL" | "HIGH" | "MEDIUM";

export type GuardRuleNoticeCopy = {
	label: string;
	placeholder: string;
	hint: string;
	listLabel: string;
};

export type SecurityVerdictTone = "ok" | "bad" | "warn" | "neutral";

export type SecurityVerdict = {
	title: string;
	detail: string;
	tone: SecurityVerdictTone;
};

export type PlatformBadgeInfo = {
	label: string;
	className: string;
};

/** Minimal log fields for site-block detection and action badges. */
export type SiteBlockLogFields = {
	user_prompt_preview?: string;
	user_prompt_full?: string;
	rule_triggered?: string;
	predicted_category?: string;
};

export type LogActionBadgeFields = SiteBlockLogFields & {
	action?: string;
	status?: string;
	user_prompt_preview?: string;
};

export type GuardBotModelPickerProps = {
	provider: string;
	value: string;
	onChange: (model: string) => void;
	disabled?: boolean;
};

export type GuardRuleEvalMode = "ai" | "regex";

