/**
 * Image-generation intent detection for the Prompt Repository (ChatGPT / Gemini style):
 * catches any natural phrasing ("generate a man image", "i need real images pls",
 * "oru car photo venum", "logo design pannu", "படம் வரைஞ்சு கொடு"), resolves follow-ups
 * ("make it realistic", "i need real images") from the earlier request, and never fires
 * for questions about an uploaded image or for documents / code.
 */

const NOUN =
	/\b(images?|pictures?|pics?|photos?|photographs?|drawings?|illustrations?|artworks?|paintings?|wallpapers?|portraits?|sketch(?:es)?|logos?|posters?|banners?|thumbnails?|avatars?|icons?|cartoons?|anime|renders?|selfies?|clip\s?art|padam|padangal)\b|படம்|படங்கள்|ஓவியம்|புகைப்படம்/i;

const VERB =
	/\b(generate|generat\w*|genetae|genrate|create|creat\w*|make|draw|paint|design|render|produce|illustrate|imagine|show|give|send|need|want|get|provide|can\s+you|could\s+you|please|pls|plz|venum|vendum|vaenum|kudu|kudunga|kodu|podu|pannu|panni|pannunga|thaa|tha|thanga|varai|varanju|varainju)\b|வரை|வரைஞ்சு|பண்ணு|கொடு|வேண்டும்|வேணும்|உருவாக்கு/i;

/** Asking ABOUT an image (analysis / OCR) — not generating one. */
const ANALYSE =
	/\b(describe|analy[sz]e|analysis|explain|what(?:'s| is| are)?\s+(?:in|on|this)|read|extract|ocr|caption|identify|recogni[sz]e|summar\w*|translate|compare|check|review|whose|who\s+is)\b/i;
const THIS_IMAGE = /\b(this|the|attached|uploaded|above|given|my|these|those)\s+(images?|pictures?|photos?|screenshots?|pics?)\b/i;

/** Requests that belong to documents / code, even if they mention images. */
const NOT_IMAGE =
	/\b(pdf|ppt|pptx|powerpoint|slides?|presentation|deck|excel|xlsx|spreadsheet|word|docx|document|csv|json|html|css|react|python|javascript|typescript|component|function|code|script|ascii|regex|sql|prompt\s+for|prompts?\s+to)\b/i;

const IMAGE_ASSET_CONTEXT =
	/\b(?:images?|pictures?|pics?|photos?|photographs?|illustrations?|artworks?|paintings?|posters?|banners?|logos?|icons?|thumbnails?|avatars?|infographics?)\b\s*(?:for|in|on|to use in|inside)\s*(?:my\s+|the\s+|a\s+|an\s+)?\b(?:pdf|pptx?|powerpoint|slides?|presentation|deck|document)\b|\b(?:pdf|pptx?|powerpoint|slides?|presentation|deck|document)\b\s*(?:cover|hero|background|slide)?\s*\b(?:images?|pictures?|photos?|illustrations?|artworks?|posters?|banners?|logos?|icons?|thumbnails?|avatars?|infographics?)\b/i;
const IMAGE_EDIT_VERB = /\b(edit|edited|editing|modify|modified|modifying|change|changed|changing|replace|recolor|remove|add|adjust|retouch|restore|upscale|crop|background|pannu|pannunga|maathu|maathi|maathunga|thiruthu|thiruthunga)\b|மாற்று|திருத்து/i;
const IMAGE_STYLE_FOLLOW_UP =
	/^(?:(?:please\s+)?(?:make|keep|turn|change|edit|modify)\s+)?(?:(?:it|this|that|the\s+image|the\s+same\s+image)\s+)?(?:more\s+|less\s+)?(?:real|realistic|photorealistic|brighter|darker|sharper|softer|warmer|cooler|cleaner|simpler|colorful|vibrant|cinematic|professional|high\s+quality)(?:\s+(?:please|pls))?[.!?]*$/i;

const VIDEO = /\b(videos?|animation|animated|gif|clip|reel|movie)\b/i;

const GENERIC_SUBJECT =
	/^(?:an?\s+|the\s+|some\s+|more\s+)?(?:real(?:istic)?|actual|proper|original|hd|high\s*quality|good|nice|better|another|different|new|same|one|it|that|this|them|those|images?|pictures?|photos?|pics?)?(?:\s+(?:one|ones|images?|pictures?|photos?|pics?|version|again|instead|now|please|pls|plz))*\s*$/i;

const FILLER =
	/\b(please|pls|plz|kindly|can\s+you|could\s+you|would\s+you|i\s+(?:need|want|would\s+like)|i'd\s+like|give\s+me|show\s+me|send\s+me|get\s+me|for\s+me|me|generate|generat\w*|genetae|genrate|create|creat\w*|make|draw|paint|design|render|produce|illustrate|imagine|provide|venum|vendum|vaenum|kudu|kudunga|kodu|podu|pannu|panni|pannunga|thaa|tha|thanga|varai|varanju|varainju|oru|an?|the|of|for|with\s+me)\b|வரை|வரைஞ்சு|பண்ணு|கொடு|வேண்டும்|வேணும்|உருவாக்கு|[!?.]+/gi;

const NOUN_WORDS =
	/\b(images?|pictures?|pics?|photos?|photographs?|drawings?|illustrations?|artworks?|paintings?|clip\s?art|padam|padangal)\b|படம்|படங்கள்|ஓவியம்|புகைப்படம்/gi;

const REALISTIC = /\b(real|realistic|photo|photos|photograph|photographic|photoreal\w*|lifelike|hd|4k|8k|dslr|camera)\b|புகைப்படம்/i;

export interface ImageRequest {
	/** prompt for the image model */
	prompt: string;
	/** user asked for a real photo / photorealistic result */
	realistic: boolean;
	/** subject came from an earlier message (follow-up like "i need real images") */
	fromHistory: boolean;
	/** user wants an existing image edited rather than a new one generated */
	edit: boolean;
}

function subjectOf(text: string): string {
	return text
		.replace(NOUN_WORDS, " ")
		.replace(/\b(?:pptx?|powerpoint|slides?|presentation|deck|pdf|document)\b/gi, " ")
		.replace(/\b(?:my|this|that|attached|uploaded|about)\b/gi, " ")
		.replace(FILLER, " ")
		.replace(/\s+/g, " ")
		.trim();
}

/** True when `text` asks to generate an image (no history needed). */
export function isImageRequest(text: string, hasImageAttachment = false): boolean {
	const t = (text || "").trim();
	if (!t || t.length > 2000) return false;
	if ((NOT_IMAGE.test(t) && !IMAGE_ASSET_CONTEXT.test(t)) || VIDEO.test(t)) return false;
	const noun = NOUN.test(t);
	const verb = VERB.test(t) || IMAGE_EDIT_VERB.test(t);
	const drawOnly = /^(?:please\s+|pls\s+)?(?:draw|paint|sketch)\b/i.test(t);
	if (!noun && !drawOnly) return false;
	// "describe this image", "what is in the photo" → analysis, not generation
	if ((ANALYSE.test(t) || THIS_IMAGE.test(t)) && !/\b(generate|create|draw|make|design|paint|render|edit|modify|change|replace|recolor|remove|add|adjust|retouch|restore|upscale|crop)\b/i.test(t)) return false;
	if (hasImageAttachment && !/\b(generate|create|draw|make|design|paint|render|edit|modify|change|replace|recolor|remove|add|adjust|retouch|restore|upscale|crop|new|similar|like\s+this)\b/i.test(t)) return false;
	if (drawOnly || verb) return true;
	// Short noun phrase: "a man image", "cat photo", "sunset wallpaper"
	return t.split(/\s+/).length <= 6;
}

/**
 * Image request in the latest message, using earlier user messages for follow-ups.
 * `history` = previous user messages, oldest → newest (latest excluded).
 */
export function detectImageRequest(text: string, history: string[] = [], hasImageAttachment = false): ImageRequest | null {
	const t = (text || "").trim();
	const attachedImageEdit = hasImageAttachment && (IMAGE_EDIT_VERB.test(t) || IMAGE_STYLE_FOLLOW_UP.test(t));
	const contextualFollowUp =
		!hasImageAttachment &&
		(IMAGE_EDIT_VERB.test(t) || IMAGE_STYLE_FOLLOW_UP.test(t)) &&
		history.some((previous) => {
			const prior = previous || "";
			return NOUN.test(prior) && (!NOT_IMAGE.test(prior) || prior.includes("[attached image]"));
		});
	if (!isImageRequest(t, hasImageAttachment) && !contextualFollowUp && !attachedImageEdit) return null;
	const realistic = REALISTIC.test(t);
	let subject = subjectOf(t);
	let fromHistory = false;
	if (!subject || GENERIC_SUBJECT.test(subject) || contextualFollowUp || subject.split(/\s+/).length < 1) {
		// Follow-up ("i need real images pls") → reuse the last thing the user wanted pictured.
		for (let i = history.length - 1; i >= 0; i--) {
			const prev = (history[i] || "").trim();
			if (!prev || NOT_IMAGE.test(prev)) continue;
			const s = subjectOf(prev);
			if (s && !GENERIC_SUBJECT.test(s) && (NOUN.test(prev) || VERB.test(prev))) {
				subject = s;
				fromHistory = true;
				break;
			}
		}
	}
	if (!subject || GENERIC_SUBJECT.test(subject)) {
		subject = IMAGE_ASSET_CONTEXT.test(t) ? "professional presentation visual, clean composition, no text" : t;
	}
	const edit = contextualFollowUp || IMAGE_EDIT_VERB.test(t) || hasImageAttachment;
	const style = realistic || (fromHistory && REALISTIC.test(t))
		? ", photorealistic photograph, natural lighting, sharp focus, high detail"
		: "";
	const prompt = edit
		? `Edit the provided image according to this instruction: "${t}" Preserve the original framing and aspect ratio unless I explicitly request a different format.${fromHistory ? ` The image subject is ${subject}.` : ""}`
		: `${subject}${style}`.trim();
	return { prompt, realistic, fromHistory, edit };
}
