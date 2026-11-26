import { describe, expect, it } from "vitest";
import { detectImageRequest, isImageRequest } from "./imageIntent";

describe("image generation intent — any phrasing", () => {
	it.each([
		"generate a man image",
		"create an image of a cat on the moon",
		"i need real images pls",
		"give me a picture of the taj mahal at sunset",
		"draw a dragon",
		"can you make a logo for YesPanchi",
		"design a poster for diwali sale",
		"oru car photo venum",
		"sunset wallpaper",
		"a man image",
		"show me a realistic photo of a lion",
		"cartoon of a happy dog pannu",
		"படம் வரைஞ்சு கொடு ஒரு யானை",
		"i want an illustration of a robot teacher",
		"generate images of mountains",
	])("generates: %s", (text) => {
		expect(isImageRequest(text)).toBe(true);
	});

	it.each([
		"describe this image",
		"what is in the photo?",
		"analyse the attached picture and extract text",
		"make a ppt with images about solar",
		"create a pdf report",
		"write python code to resize an image",
		"make a react image component",
		"how are you",
		"generate a video of a cat",
		"give me an ascii art of a man",
	])("does not generate: %s", (text) => {
		expect(isImageRequest(text)).toBe(false);
	});

	it("question about an uploaded image is analysis", () => {
		expect(isImageRequest("what colour is the car", true)).toBe(false);
		expect(isImageRequest("make a similar image", true)).toBe(true);
	});

	it("follow-up reuses the earlier subject and asks for a photo", () => {
		const r = detectImageRequest("i need real images pls", ["generate a man image"]);
		expect(r?.fromHistory).toBe(true);
		expect(r?.prompt).toMatch(/^man\b/);
		expect(r?.prompt).toMatch(/photorealistic/);
		expect(r?.realistic).toBe(true);
	});

	it("keeps the described subject", () => {
		expect(detectImageRequest("create an image of a cat on the moon")?.prompt).toBe("cat on moon");
		expect(detectImageRequest("draw a dragon")?.prompt).toBe("dragon");
	});
});
