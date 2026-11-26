import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { AlertCircle, Eye, EyeOff, FileArchive, FileSpreadsheet, FileText, Lock, Unlock } from "lucide-react";
import React, { useEffect, useRef, useState } from "react";
import { type FilePasswordRequest, subscribePasswordModal, submitFilePassword } from "../utils/filePasswordService";

function getFileIcon(type?: string, name?: string) {
	const lower = (name || "").toLowerCase();
	if (type === "excel" || lower.endsWith(".xlsx") || lower.endsWith(".xls") || lower.endsWith(".xlsb")) {
		return <FileSpreadsheet className="h-6 w-6 text-emerald-600 dark:text-emerald-400" />;
	}
	if (type === "archive" || lower.endsWith(".zip") || lower.endsWith(".rar") || lower.endsWith(".7z") || lower.endsWith(".tar")) {
		return <FileArchive className="h-6 w-6 text-amber-600 dark:text-amber-400" />;
	}
	return <FileText className="h-6 w-6 text-blue-600 dark:text-blue-400" />;
}

export function FilePasswordModal() {
	const [request, setRequest] = useState<FilePasswordRequest | null>(null);
	const [password, setPassword] = useState("");
	const [showPassword, setShowPassword] = useState(false);
	const inputRef = useRef<HTMLInputElement>(null);

	useEffect(() => {
		const unsubscribe = subscribePasswordModal((req) => {
			setRequest(req);
			setPassword("");
			setShowPassword(false);
		});
		return unsubscribe;
	}, []);

	useEffect(() => {
		if (request) {
			const timer = setTimeout(() => {
				inputRef.current?.focus();
				inputRef.current?.select();
			}, 100);
			return () => clearTimeout(timer);
		}
	}, [request]);

	if (!request) return null;

	const handleUnlock = (e: React.FormEvent) => {
		e.preventDefault();
		if (!password) return;
		submitFilePassword(request.id, password);
	};

	const handleCancel = () => {
		submitFilePassword(request.id, null);
	};

	const isIncorrect = request.reason === "incorrect_password";

	return (
		<Dialog
			open={Boolean(request)}
			onOpenChange={(open) => {
				if (!open) handleCancel();
			}}
		>
			<DialogContent className="sm:max-w-md border-border bg-card shadow-2xl p-6" disableOutsideClick>
				<form onSubmit={handleUnlock}>
					<DialogHeader className="gap-2">
						<div className="flex items-center gap-3">
							<div className="p-2.5 rounded-full bg-primary/10 text-primary border border-primary/20">
								<Lock className="h-5 w-5" />
							</div>
							<div>
								<DialogTitle className="text-lg font-semibold text-foreground flex items-center gap-2">
									Enter Password to Decrypt
								</DialogTitle>
								<DialogDescription className="text-xs text-muted-foreground mt-0.5">
									This document is password-protected and encrypted.
								</DialogDescription>
							</div>
						</div>
					</DialogHeader>

					<div className="my-4 space-y-4">
						{/* File info card */}
						<div className="flex items-center gap-3 p-3 rounded-lg bg-muted/50 border border-border">
							{getFileIcon(request.fileType, request.fileName)}
							<div className="flex-1 min-w-0">
								<p className="text-sm font-medium text-foreground truncate" title={request.fileName}>
									{request.fileName}
								</p>
								<p className="text-xs text-muted-foreground">
									{request.fileType ? request.fileType.toUpperCase() : "Encrypted File"}
								</p>
							</div>
							<Badge variant="outline" className="text-xs border-amber-500/40 text-amber-600 dark:text-amber-400 bg-amber-500/10">
								Encrypted
							</Badge>
						</div>

						{/* Incorrect password warning */}
						{isIncorrect && (
							<Alert variant="destructive" className="py-2.5 px-3 border-destructive/50 bg-destructive/10">
								<AlertCircle className="h-4 w-4 text-destructive" />
								<AlertDescription className="text-xs font-medium text-destructive ml-2">
									Incorrect password. Please verify and try again.
								</AlertDescription>
							</Alert>
						)}

						{/* Password input */}
						<div className="space-y-1.5">
							<Label htmlFor="file-password-input" className="text-xs font-medium text-foreground">
								Password
							</Label>
							<div className="relative">
								<Input
									id="file-password-input"
									ref={inputRef}
									type={showPassword ? "text" : "password"}
									placeholder="Enter file passwordâ€¦"
									value={password}
									onChange={(e) => setPassword(e.target.value)}
									className="pr-10 text-sm h-10"
									autoComplete="off"
								/>
								<button
									type="button"
									onClick={() => setShowPassword(!showPassword)}
									className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground transition-colors p-1"
									title={showPassword ? "Hide password" : "Show password"}
									tabIndex={-1}
								>
									{showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
								</button>
							</div>
						</div>
					</div>

					<DialogFooter className="gap-2 sm:gap-2 pt-2">
						<Button type="button" variant="outline" size="sm" onClick={handleCancel}>
							Cancel / Skip
						</Button>
						<Button type="submit" size="sm" disabled={!password.trim()} className="gap-1.5 font-medium">
							<Unlock className="h-4 w-4" />
							Unlock &amp; Decrypt
						</Button>
					</DialogFooter>
				</form>
			</DialogContent>
		</Dialog>
	);
}

