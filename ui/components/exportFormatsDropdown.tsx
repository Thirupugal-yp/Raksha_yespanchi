"use client";

import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdownMenu";
import { buildCSV, downloadCSV } from "@/lib/utils/csv";
import {
	downloadDocTable,
	downloadExcelTable,
	downloadPdfTable,
	type ExportTableColumn,
	type ExportTableRow,
} from "@/lib/utils/tableExport";
import { Braces, Download, FileSpreadsheet, FileText, Loader2 } from "lucide-react";
import { useCallback, useState } from "react";
import { toast } from "sonner";

export type ExportFormatsPayload = {
	filename: string;
	title: string;
	subtitle?: string;
	columns: ExportTableColumn[];
	rows: ExportTableRow[];
	/** Optional raw JSON for the JSON export item (defaults to rows). */
	json?: unknown;
};

interface ExportFormatsDropdownProps {
	/** Resolve rows/columns when the user picks a format (can be async). */
	getPayload: () => ExportFormatsPayload | Promise<ExportFormatsPayload>;
	disabled?: boolean;
	size?: "default" | "sm" | "lg" | "icon";
	className?: string;
	testId?: string;
	/** Include JSON in the menu (default true). */
	includeJson?: boolean;
}

function downloadJsonFile(filename: string, data: unknown) {
	const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
	const url = URL.createObjectURL(blob);
	const link = document.createElement("a");
	link.href = url;
	link.download = filename.endsWith(".json") ? filename : `${filename}.json`;
	document.body.appendChild(link);
	link.click();
	link.remove();
	setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ExportFormatsDropdown({
	getPayload,
	disabled,
	size = "default",
	className,
	testId = "export-formats-trigger",
	includeJson = true,
}: ExportFormatsDropdownProps) {
	const [exporting, setExporting] = useState(false);

	const run = useCallback(
		async (format: "pdf" | "excel" | "doc" | "json" | "csv") => {
			setExporting(true);
			await new Promise((r) => requestAnimationFrame(r));
			try {
				const payload = await getPayload();
				if (format === "json") {
					downloadJsonFile(payload.filename || "export", payload.json ?? payload.rows);
					return;
				}
				if (!payload.columns.length || !payload.rows.length) {
					toast.info("Nothing to export");
					return;
				}
				if (format === "csv") {
					const headers = payload.columns.map((c) => c.header);
					const data = payload.rows.map((row) =>
						payload.columns.map((c) => {
							const v = row[c.key];
							return v === null || v === undefined ? "" : v;
						})
					);
					const csv = buildCSV(headers, data);
					downloadCSV(csv, payload.filename || "export");
					return;
				}
				if (format === "pdf") {
					await downloadPdfTable(payload);
				} else if (format === "excel") {
					await downloadExcelTable({
						filename: payload.filename,
						sheetName: "Export",
						title: payload.title,
						subtitle: payload.subtitle,
						columns: payload.columns,
						rows: payload.rows,
					});
				} else {
					await downloadDocTable(payload);
				}
			} catch (err) {
				toast.error(err instanceof Error && err.message ? `Export failed: ${err.message}` : "Export failed");
			} finally {
				setExporting(false);
			}
		},
		[getPayload],
	);

	return (
		<DropdownMenu>
			<DropdownMenuTrigger asChild>
				<Button
					variant="outline"
					size={size}
					disabled={disabled || exporting}
					className={className}
					data-testid={testId}
				>
					{exporting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
					{exporting ? "Exporting..." : "Export"}
				</Button>
			</DropdownMenuTrigger>
			<DropdownMenuContent align="end">
				<DropdownMenuItem onClick={() => void run("csv")} data-testid="export-csv-item">
					<FileSpreadsheet className="h-4 w-4" />
					CSV
				</DropdownMenuItem>
				<DropdownMenuItem onClick={() => void run("excel")} data-testid="export-excel-item">
					<FileSpreadsheet className="h-4 w-4" />
					Excel
				</DropdownMenuItem>
				<DropdownMenuItem onClick={() => void run("pdf")} data-testid="export-pdf-item">
					<FileText className="h-4 w-4" />
					PDF
				</DropdownMenuItem>
				<DropdownMenuItem onClick={() => void run("doc")} data-testid="export-doc-item">
					<FileText className="h-4 w-4" />
					DOC
				</DropdownMenuItem>
				{includeJson ? (
					<DropdownMenuItem onClick={() => void run("json")} data-testid="export-json-item">
						<Braces className="h-4 w-4" />
						JSON
					</DropdownMenuItem>
				) : null}
			</DropdownMenuContent>
		</DropdownMenu>
	);
}
