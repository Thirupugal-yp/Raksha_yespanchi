import React, { useMemo, useState } from "react";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { re2ToJsRegExp } from "@/lib/utils/re2";

function guardAnchorPositions(body: string): number[] {
	const pos: number[] = [];
	let inClass = false;
	let classOpenAt = -1;
	for (let i = 0; i < body.length; i++) {
		const c = body.charAt(i);
		if (c === "\\") {
			i++;
			continue;
		}
		if (inClass) {
			if (c === "]" && i !== classOpenAt) inClass = false;
		} else if (c === "[") {
			inClass = true;
			classOpenAt = body.charAt(i + 1) === "^" ? i + 2 : i + 1;
		} else if (c === "^" || c === "$") {
			pos.push(i);
		}
	}
	return pos;
}

/** Runtime parity: ^X$ / ^X / X$ mean "X as its own token" inside a prompt, not the whole prompt. */
function guardNormalizeAnchors(body: string): string {
	if (body.length < 2) return body;
	const pos = guardAnchorPositions(body);
	const last = body.length - 1;
	const starts = pos.includes(0);
	const ends = pos.includes(last);
	if (!starts && !ends) return body;
	if (pos.some((k) => !(starts && k === 0) && !(ends && k === last))) return body;
	const core = body.slice(starts ? 1 : 0, ends ? last : body.length);
	if (!core) return body;
	return `${starts ? "(?<![0-9A-Za-z_])" : ""}(?:${core})${ends ? "(?![0-9A-Za-z_])" : ""}`;
}

/** Same partial mask the extension / proxy / backend apply to REDACT matches. */
function maskSensitiveValue(val: string): string {
	if (!val) return val;
	if (val.includes("@") && /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/.test(val)) {
		const [user, domain] = val.split("@");
		const maskedUser =
			user.length <= 2 ? user[0] + (user.length > 1 ? "*" : "") : user[0] + "*".repeat(user.length - 2) + user[user.length - 1];
		return `${maskedUser}@${domain}`;
	}
	if (/^[A-Za-z]{5}[0-9]{4}[A-Za-z]$/.test(val)) return `${val.substring(0, 5)}XXXX${val.substring(9)}`;
	const dCount = (val.match(/[0-9]/g) || []).length;
	if (dCount >= 4) {
		let visibleFromStart = Math.floor((dCount + 1) / 2);
		let visibleFromEnd = 0;
		if (dCount === 12) visibleFromStart = 6;
		else if (dCount >= 13 && dCount <= 19) {
			visibleFromStart = 6;
			visibleFromEnd = 4;
		} else if (dCount === 10) visibleFromStart = 5;
		else if (dCount === 9) visibleFromStart = 3;
		let dIdx = 0;
		let res = "";
		for (const c of val) {
			if (c >= "0" && c <= "9") {
				res += dIdx < visibleFromStart || dIdx >= dCount - visibleFromEnd ? c : "X";
				dIdx++;
			} else res += c;
		}
		return res;
	}
	if (dCount > 0 && !/[A-Za-z]/.test(val)) return val.replace(/[0-9]/g, "X");
	let firstSeen = false;
	let out = "";
	for (const c of val) {
		if (/[A-Za-z0-9]/.test(c)) {
			out += firstSeen ? "X" : c;
			firstSeen = true;
		} else out += c;
	}
	return out;
}

/** Try a prompt against the regex that will be saved. Shows the rule action, not only match/no match. */
export function RegexLiveTestPanel({ pattern, action }: { pattern: string; action?: string }) {
	const [sample, setSample] = useState("");
	const result = useMemo(() => {
		const p = (pattern || "").trim();
		const s = sample;
		if (!p) return { hit: false as const, msg: "Enter a regex first, then paste a prompt here." };
		if (!s.trim()) return { hit: false as const, msg: "Paste a prompt to see if this regex would catch it." };
		try {
			const compiled = re2ToJsRegExp(p);
			const re = new RegExp(guardNormalizeAnchors(compiled.source), compiled.flags);
			const m = re.exec(s);
			if (!m) {
				return { hit: false as const, msg: "ALLOWED — this prompt does not match the regex." };
			}
			const act = (action || "BLOCK").toUpperCase();
			const matched = m[0];
			if (act === "REDACT") {
				const globalRe = new RegExp(re.source, re.flags.includes("g") ? re.flags : `${re.flags}g`);
				const redacted = s.replace(globalRe, (hit) => maskSensitiveValue(hit));
				return { hit: true as const, msg: `REDACT — matched “${matched}”.\nPrompt sent on:\n${redacted}` };
			}
			if (act === "WARN") {
				return { hit: true as const, msg: `WARN — matched “${matched}”. The prompt is allowed, and a warning is shown.` };
			}
			return { hit: true as const, msg: `BLOCK — matched “${matched}”. This prompt would be blocked.` };
		} catch (e) {
			return { hit: false as const, msg: `Invalid regex: ${e instanceof Error ? e.message : "error"}` };
		}
	}, [pattern, sample, action]);

	return (
		<div className="space-y-2 rounded-lg border border-border bg-muted/20 p-3">
			<Label className="text-xs">Test this regex with a prompt</Label>
			<Textarea
				placeholder="Paste a prompt, for example: my post code is 613002"
				value={sample}
				onChange={(e) => setSample(e.target.value)}
				rows={3}
				className="text-xs"
			/>
			<p className={`whitespace-pre-wrap text-[11px] font-medium ${result.hit ? "text-emerald-700 dark:text-emerald-400" : "text-amber-800 dark:text-amber-300"}`}>
				{result.msg}
			</p>
		</div>
	);
}
