/**
 * Reusable PDF export utility.
 *
 * Captures an array of DOM sections as images via html2canvas and composes
 * them into a multi-page A4 PDF with jsPDF. Libraries are dynamically
 * imported so they only load when actually needed.
 *
 * Usage:
 *   await generatePdf(
 *     [{ element: el, label: "Overview" }, ...],
 *     "dashboard-export",
 *   );
 */

export interface PdfSection {
	/** DOM element to capture */
	element: HTMLElement;
	/** Optional heading printed above the section in the PDF */
	label?: string;
}

export interface PdfBranding {
	/** Path to logo image (relative to public dir, e.g. "/header_logo.png") */
	logoSrc: string;
	/** Text shown next to the logo */
	text?: string;
}

export interface PdfOptions {
	/** Canvas scale factor (default 1.5) */
	scale?: number;
	/** JPEG quality 0-1 (default 0.92) */
	quality?: number;
	/** Page margin in mm (default 10) */
	margin?: number;
	/** Page orientation (default "portrait") */
	orientation?: "portrait" | "landscape";
	/** Branding shown at the bottom-right of every page */
	branding?: PdfBranding;
}

/** Load an image and return its data URL + natural dimensions. */
async function loadImage(src: string): Promise<{ dataUrl: string; width: number; height: number }> {
	return new Promise((resolve, reject) => {
		const img = new Image();
		img.crossOrigin = "anonymous";
		img.onload = () => {
			const canvas = document.createElement("canvas");
			canvas.width = img.naturalWidth;
			canvas.height = img.naturalHeight;
			const ctx = canvas.getContext("2d");
			ctx?.drawImage(img, 0, 0);
			resolve({
				dataUrl: canvas.toDataURL("image/png"),
				width: img.naturalWidth,
				height: img.naturalHeight,
			});
		};
		img.onerror = reject;
		img.src = src;
	});
}

/**
 * Collect non-overlapping vertical bands (in mm relative to `element`) for cards and table rows
 * so page breaks snap to gaps between cards/rows instead of slicing charts or text in half.
 */
function getVisualBandsMm(element: HTMLElement, imgHeightMm: number, usablePageHeightMm: number): Array<{ top: number; bottom: number }> {
	const elRect = element.getBoundingClientRect();
	if (elRect.height <= 0 || imgHeightMm <= 0) return [];
	const pxToMm = imgHeightMm / elRect.height;

	const rawCards = Array.from(element.querySelectorAll<HTMLElement>('[data-slot="card"]'));
	// Use top-level cards (not nested inside another card)
	const cards = rawCards.filter((card) => !rawCards.some((other) => other !== card && other.contains(card)));

	const rawIntervals: Array<{ top: number; bottom: number }> = [];
	for (const card of cards) {
		const rect = card.getBoundingClientRect();
		if (rect.height <= 0) continue;
		const top = Math.max(0, (rect.top - elRect.top) * pxToMm);
		const bottom = Math.min(imgHeightMm, (rect.bottom - elRect.top) * pxToMm);
		if (bottom - top > usablePageHeightMm) {
			// Oversized card (e.g. long table): break at table row boundaries instead
			const rows = Array.from(card.querySelectorAll<HTMLElement>("tr"));
			if (rows.length > 0) {
				for (const row of rows) {
					const rRect = row.getBoundingClientRect();
					if (rRect.height <= 0) continue;
					rawIntervals.push({
						top: Math.max(0, (rRect.top - elRect.top) * pxToMm),
						bottom: Math.min(imgHeightMm, (rRect.bottom - elRect.top) * pxToMm),
					});
				}
				continue;
			}
		}
		rawIntervals.push({ top, bottom });
	}

	if (rawIntervals.length === 0) return [];
	rawIntervals.sort((a, b) => a.top - b.top || a.bottom - b.bottom);

	// Merge overlapping intervals (e.g. side-by-side cards in a grid row)
	const merged: Array<{ top: number; bottom: number }> = [];
	for (const interval of rawIntervals) {
		const last = merged[merged.length - 1];
		if (last && interval.top < last.bottom - 0.5) {
			last.bottom = Math.max(last.bottom, interval.bottom);
		} else {
			merged.push({ ...interval });
		}
	}
	return merged;
}

export async function generatePdf(sections: PdfSection[], filename: string, options: PdfOptions = {}): Promise<void> {
	const { scale = 1.5, quality = 0.92, margin = 10, orientation = "portrait", branding } = options;

	const [{ default: html2canvas }, { jsPDF }] = await Promise.all([import("html2canvas-pro"), import("jspdf")]);

	// Pre-load branding logo if configured
	let logoData: { dataUrl: string; width: number; height: number } | null = null;
	if (branding?.logoSrc) {
		try {
			logoData = await loadImage(branding.logoSrc);
		} catch {
			// Logo failed to load — continue without it
		}
	}

	const pdf = new jsPDF({ orientation, unit: "mm", format: "a4" });
	const pageWidth = pdf.internal.pageSize.getWidth();
	const pageHeight = pdf.internal.pageSize.getHeight();
	const contentWidth = pageWidth - margin * 2;
	const bottomMargin = branding && (logoData || branding.text) ? Math.max(margin, 13) : margin;
	const usablePageHeight = pageHeight - margin - bottomMargin;
	let cursorY = margin;

	for (let i = 0; i < sections.length; i++) {
		const { element, label } = sections[i];

		// Yield between sections so the UI stays responsive
		await new Promise((r) => setTimeout(r, 0));

		const captureWidth = Math.max(element.scrollWidth, element.offsetWidth);
		const canvas = await html2canvas(element, {
			scale,
			useCORS: true,
			logging: false,
			backgroundColor: "#ffffff",
			width: captureWidth,
			windowWidth: Math.max(document.documentElement.clientWidth, captureWidth),
		});

		const imgHeight = (canvas.height * contentWidth) / canvas.width;
		const bands = getVisualBandsMm(element, imgHeight, usablePageHeight);
		const headingHeight = label ? 10 : 0;
		const firstBandHeight = bands.length > 0 ? Math.min(bands[0].bottom, usablePageHeight - headingHeight) : Math.min(20, imgHeight);

		// Start a new page if the heading + first card/row won't fit together
		if (cursorY > margin + 0.5 && cursorY + headingHeight + firstBandHeight > pageHeight - bottomMargin) {
			pdf.addPage();
			cursorY = margin;
		}

		if (label) {
			pdf.setFontSize(14);
			pdf.setTextColor(30, 30, 30);
			pdf.text(label, margin, cursorY + 5);
			cursorY += headingHeight;
		}

		// Slice the captured image at clean card/row boundaries
		let yOffset = 0;
		while (yOffset < imgHeight - 0.1) {
			const remainingOnPage = pageHeight - bottomMargin - cursorY;
			let sliceHeight: number;

			if (imgHeight - yOffset <= remainingOnPage + 0.2) {
				sliceHeight = imgHeight - yOffset;
			} else {
				// Find the last card/row boundary that fits completely in remainingOnPage
				let snapBottom: number | null = null;
				for (const band of bands) {
					if (band.bottom > yOffset + 1 && band.bottom - yOffset <= remainingOnPage) {
						snapBottom = band.bottom;
					}
				}

				if (snapBottom !== null) {
					// Add small padding past the card border so borders aren't clipped
					sliceHeight = Math.min(imgHeight - yOffset, snapBottom - yOffset + 0.8);
				} else if (cursorY > margin + 0.5) {
					// Next card doesn't fit on this page — move to a fresh page instead of slicing it
					pdf.addPage();
					cursorY = margin;
					continue;
				} else {
					sliceHeight = remainingOnPage;
				}
			}

			const sourceY = (yOffset / imgHeight) * canvas.height;
			const sourceH = (sliceHeight / imgHeight) * canvas.height;

			const sliceCanvas = document.createElement("canvas");
			sliceCanvas.width = canvas.width;
			sliceCanvas.height = Math.max(1, Math.round(sourceH));
			const ctx = sliceCanvas.getContext("2d");
			if (ctx) {
				// Always paint white first — empty/oversized captures otherwise become solid black pages.
				ctx.fillStyle = "#ffffff";
				ctx.fillRect(0, 0, sliceCanvas.width, sliceCanvas.height);
				ctx.drawImage(canvas, 0, sourceY, canvas.width, sourceH, 0, 0, canvas.width, sliceCanvas.height);
				const sliceImg = sliceCanvas.toDataURL("image/jpeg", quality);
				pdf.addImage(sliceImg, "JPEG", margin, cursorY, contentWidth, sliceHeight);
			}

			cursorY += sliceHeight;
			yOffset += sliceHeight;

			if (yOffset < imgHeight - 0.1) {
				pdf.addPage();
				cursorY = margin;
			}
		}

		// Small gap between sections
		cursorY += 4;
	}

	// Stamp branding on every page
	if (branding && (logoData || branding.text)) {
		const totalPages = pdf.getNumberOfPages();
		const brandingText = branding.text ?? "";
		const logoH = 3.5; // logo height in mm
		const logoW = logoData ? (logoData.width / logoData.height) * logoH : 0;
		const gap = logoData && brandingText ? 1.5 : 0;

		pdf.setFontSize(8);
		pdf.setTextColor(150, 150, 150);
		const textW = brandingText ? pdf.getTextWidth(brandingText) : 0;
		const totalW = textW + gap + logoW;

		for (let p = 1; p <= totalPages; p++) {
			pdf.setPage(p);
			const x = pageWidth - margin - totalW;
			const y = pageHeight - margin + 2;

			if (brandingText) {
				pdf.setFontSize(8);
				pdf.setTextColor(150, 150, 150);
				pdf.text(brandingText, x, y + logoH / 2 + 1);
			}

			if (logoData) {
				pdf.addImage(logoData.dataUrl, "PNG", x + textW + gap, y, logoW, logoH);
			}
		}
	}

	const now = new Date();
	const dateStamp = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
	pdf.save(`${filename}-${dateStamp}.pdf`);
}