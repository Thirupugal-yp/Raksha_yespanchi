import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { getErrorMessage, useGetCoreConfigQuery, useUpdateCoreConfigMutation } from "@/lib/store";
import { CoreConfig, DefaultCoreConfig } from "@/lib/types/config";
import { parseArrayFromText } from "@/lib/utils/array";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import { Eye } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

export default function LoggingView() {
	const hasSettingsUpdateAccess =
		useRbacAny([RbacResource.LogsSettings, RbacResource.Settings], RbacOperation.Update);
	const { data: gatewayConfig, isLoading: isConfigLoading, isError: configFailed, error: configError, refetch } = useGetCoreConfigQuery({ fromDB: true });
	const config = gatewayConfig?.client_config;
	const [updateCoreConfig, { isLoading }] = useUpdateCoreConfigMutation();
	const [localConfig, setLocalConfig] = useState<CoreConfig>(DefaultCoreConfig);
	const [retentionDaysText, setRetentionDaysText] = useState<string>(String(DefaultCoreConfig.log_retention_days));
	const [loggingHeadersText, setLoggingHeadersText] = useState<string>("");

	useEffect(() => {
		if (config) {
			setLocalConfig(config);
			setRetentionDaysText(String(config.log_retention_days));
			setLoggingHeadersText(config.logging_headers?.join(", ") || "");
		}
	}, [config]);

	const hasChanges = useMemo(() => {
		if (!config) return false;
		return (
			localConfig.enable_logging !== config.enable_logging ||
			localConfig.disable_content_logging !== config.disable_content_logging ||
			localConfig.allow_per_request_content_storage_override !== config.allow_per_request_content_storage_override ||
			localConfig.allow_per_request_raw_override !== config.allow_per_request_raw_override ||
			localConfig.log_retention_days !== config.log_retention_days ||
			retentionDaysText.trim() !== String(config.log_retention_days) ||
			localConfig.hide_deleted_virtual_keys_in_filters !== config.hide_deleted_virtual_keys_in_filters ||
			JSON.stringify(localConfig.logging_headers || []) !== JSON.stringify(config.logging_headers || [])
		);
	}, [config, localConfig, retentionDaysText]);

	const handleConfigChange = useCallback((field: keyof CoreConfig, value: boolean | number | string[]) => {
		setLocalConfig((prev) => ({ ...prev, [field]: value }));
	}, []);

	const handleRetentionDaysChange = useCallback((value: string) => {
		setRetentionDaysText(value);
		const trimmed = value.trim();
		if (/^\d+$/.test(trimmed)) {
			const parsed = Number.parseInt(trimmed, 10);
			setLocalConfig((prev) => ({ ...prev, log_retention_days: parsed }));
		}
	}, []);

	const handleLoggingHeadersChange = useCallback((value: string) => {
		setLoggingHeadersText(value);
		setLocalConfig((prev) => ({ ...prev, logging_headers: parseArrayFromText(value) }));
	}, []);

	const handleSave = useCallback(async () => {
		if (!gatewayConfig) {
			toast.error("Configuration not loaded");
			return;
		}

		// Validate log retention days explicitly so an empty input never saves as 0
		const trimmedRetention = retentionDaysText.trim();
		if (!/^\d+$/.test(trimmedRetention)) {
			toast.error("Log retention days must be a non-negative whole number");
			return;
		}
		const retentionDays = Number.parseInt(trimmedRetention, 10);
		if (retentionDays < 0) {
			toast.error("Log retention days cannot be negative");
			return;
		}

		const nextConfig: CoreConfig = { ...localConfig, log_retention_days: retentionDays };
		try {
			const retentionChanged = retentionDays !== config?.log_retention_days;
			await updateCoreConfig({ ...gatewayConfig, client_config: nextConfig }).unwrap();
			if (retentionChanged && retentionDays === 0) {
				toast.info("Logging configuration updated (auto-delete disabled, logs retained indefinitely).");
			} else {
				toast.success("Logging configuration updated successfully.");
			}
		} catch (error) {
			toast.error(getErrorMessage(error));
		}
	}, [gatewayConfig, config, localConfig, retentionDaysText, updateCoreConfig]);

	if (isConfigLoading) return <p className="p-4 text-sm">Loading logs settings…</p>;
	if (configFailed || !config) {
		return (
			<div className="space-y-3 p-4">
				<p className="text-destructive text-sm">Failed to load logs settings{configError ? `: ${getErrorMessage(configError)}` : "."}</p>
				<Button variant="outline" onClick={() => void refetch()}>Retry</Button>
			</div>
		);
	}

	return (
		<div className="mx-auto w-full max-w-4xl space-y-4">
			<div>
				<h2 className="text-lg font-semibold tracking-tight">Logs Settings</h2>
				<p className="text-muted-foreground text-sm">Configure logging settings for requests and responses.</p>
			</div>

			{!hasSettingsUpdateAccess && (
				<div className="flex items-center gap-2 rounded-md bg-amber-500/10 border border-amber-500/30 px-3 py-2 text-xs text-amber-600 dark:text-amber-400 font-medium" data-testid="logging-view-only-banner">
					<Eye className="h-4 w-4 shrink-0" />
					<span>View-only access: configuration cannot be modified.</span>
				</div>
			)}

			<div className="space-y-4">
				{/* Enable Logs */}
				<div>
					<div className="flex items-center justify-between space-x-2 rounded-sm border p-4">
						<div className="space-y-0.5">
							<label htmlFor="enable-logging" className="text-sm font-medium">
								Enable Logs
							</label>
							<p className="text-muted-foreground text-sm">
								Enable logging of requests and responses to a SQL database. This can add 40-60mb of overhead to the system memory.
								{!gatewayConfig?.is_logs_connected && (
									<span className="text-destructive font-medium"> Requires logs store to be configured and enabled in config.json.</span>
								)}
							</p>
						</div>
						<Switch
							id="enable-logging"
							size="md"
							checked={localConfig.enable_logging && gatewayConfig?.is_logs_connected}
							disabled={!gatewayConfig?.is_logs_connected || !hasSettingsUpdateAccess}
							onCheckedChange={(checked) => {
								if (gatewayConfig?.is_logs_connected) {
									handleConfigChange("enable_logging", checked);
								}
							}}
						/>
					</div>
				</div>

				{/* Disable Content Logging - Only show when logging is enabled */}
				{localConfig.enable_logging && gatewayConfig?.is_logs_connected && (
					<div>
						<div className="flex items-center justify-between space-x-2 rounded-sm border p-4">
							<div className="space-y-0.5">
								<label htmlFor="disable-content-logging" className="text-sm font-medium">
									Disable Content Logging
								</label>
								<p className="text-muted-foreground text-sm">
									When enabled, only usage metadata (latency, cost, token count, status, routing IDs, etc.) is logged. Request/response
									content — messages, params, tool calls, and any raw provider bytes — is dropped from log records, even when{" "}
									<code className="text-xs">store_raw_request_response</code> is on. Raw-byte send-back to callers via{" "}
									<code className="text-xs">send_back_raw_*</code> is unaffected.
								</p>
							</div>
							<Switch
								id="disable-content-logging"
								size="md"
								checked={localConfig.disable_content_logging}
								onCheckedChange={(checked) => handleConfigChange("disable_content_logging", checked)}
								disabled={!hasSettingsUpdateAccess}
							/>
						</div>
					</div>
				)}

				{/* Allow Per-Request Content Storage Override - Only show when logging is enabled */}
				{localConfig.enable_logging && gatewayConfig?.is_logs_connected && (
					<div className="flex items-center justify-between space-x-2 rounded-sm border p-4">
						<div className="space-y-0.5">
							<label htmlFor="allow-per-request-content-storage-override" className="text-sm font-medium">
								Allow Per-Request Content Storage Override
							</label>
							<p className="text-muted-foreground text-sm">
								When enabled, individual requests can override the global content logging setting using the{" "}
								<code className="text-xs">x-uf-disable-content-logging</code> header or context key, and can opt-in to persisting raw
								provider bytes in logs using the <code className="text-xs">x-uf-store-raw-request-response</code> header. Raw-byte storage
								requires content logging to be on — either globally, or via{" "}
								<code className="text-xs">x-uf-disable-content-logging: false</code> on the same request. If content logging is off, raw
								bytes are dropped from the log record even when <code className="text-xs">x-uf-store-raw-request-response: true</code>. Does
								not control sending raw bytes back to callers — see Allow Per-Request Raw Override.
							</p>
						</div>
						<Switch
							id="allow-per-request-content-storage-override"
							data-testid="workspace-content-storage-override-switch"
							size="md"
							checked={localConfig.allow_per_request_content_storage_override}
							onCheckedChange={(checked) => handleConfigChange("allow_per_request_content_storage_override", checked)}
							disabled={!hasSettingsUpdateAccess}
						/>
					</div>
				)}

				{/* Allow Per-Request Raw Override */}
				<div className="flex items-center justify-between space-x-2 rounded-sm border p-4">
					<div className="space-y-0.5">
						<label htmlFor="allow-per-request-raw-override" className="text-sm font-medium">
							Allow Per-Request Raw Override
						</label>
						<p className="text-muted-foreground text-sm">
							When enabled, individual requests can send raw provider request/response bytes back to the caller using the{" "}
							<code className="text-xs">x-uf-send-back-raw-request</code> and <code className="text-xs">x-uf-send-back-raw-response</code>{" "}
							headers. Does not affect log storage — raw-byte persistence in logs is controlled by Allow Per-Request Content Storage
							Override.
						</p>
					</div>
					<Switch
						id="allow-per-request-raw-override"
						data-testid="workspace-raw-override-switch"
						size="md"
						checked={localConfig.allow_per_request_raw_override}
						onCheckedChange={(checked) => handleConfigChange("allow_per_request_raw_override", checked)}
						disabled={!hasSettingsUpdateAccess}
					/>
				</div>

				{/* Log Retention Days */}
				{gatewayConfig?.is_logs_connected && (
					<div className="flex items-center justify-between space-x-2 rounded-sm border p-4">
						<div className="space-y-0.5">
							<Label htmlFor="log-retention-days" className="text-sm font-medium">
								Log Retention Days
							</Label>
							<p className="text-muted-foreground text-sm">
								Number of days to retain logs in the database. Set to 0 to disable auto-deletion and retain indefinitely.
								Older logs are automatically pruned in the background without needing a restart.
							</p>
						</div>
						<Input
							id="log-retention-days"
							type="number"
							min="0"
							step="1"
							value={retentionDaysText}
							onChange={(e) => handleRetentionDaysChange(e.target.value)}
							disabled={!hasSettingsUpdateAccess}
							className="w-24"
						/>
					</div>
				)}

				<div className="flex items-center justify-between space-x-2 rounded-sm border p-4">
					<div className="space-y-0.5">
						<label htmlFor="hide-deleted-virtual-keys-in-filters" className="text-sm font-medium">
							Do Not Show Deleted VirtualKeys In Filters
						</label>
						<p className="text-muted-foreground text-sm">
							When enabled, deleted virtual keys are excluded from Virtual Keys filter options in Logs, Dashboard, and MCP Logs.
						</p>
					</div>
					<Switch
						id="hide-deleted-virtual-keys-in-filters"
						data-testid="hide-deleted-virtual-keys-in-filters-switch"
						size="md"
						checked={localConfig.hide_deleted_virtual_keys_in_filters}
						onCheckedChange={(checked) => handleConfigChange("hide_deleted_virtual_keys_in_filters", checked)}
						disabled={!hasSettingsUpdateAccess}
					/>
				</div>

				{/* Logging Headers */}
				{localConfig.enable_logging && gatewayConfig?.is_logs_connected && (
					<div className="space-y-2 rounded-sm border p-4">
						<label htmlFor="logging-headers" className="text-sm font-medium">
							Logging Headers
						</label>
						<p className="text-muted-foreground text-sm">
							Comma-separated list of request headers to capture in log metadata. Supports exact names and wildcard patterns (e.g.{" "}
							<code className="text-xs">x-custom-*</code> captures all headers with that prefix, <code className="text-xs">*</code> logs all
							headers — note that <code className="text-xs">*</code> will capture sensitive headers like Authorization). Values are
							extracted from incoming requests and stored in the metadata field of log entries. Headers with the{" "}
							<code className="text-xs">x-uf-lh-</code> prefix are always captured automatically.
						</p>
						<Textarea
							id="logging-headers"
							data-testid="workspace-logging-headers-textarea"
							className="h-24"
							placeholder="X-Tenant-ID, X-Request-Source, x-custom-*"
							value={loggingHeadersText}
							onChange={(e) => handleLoggingHeadersChange(e.target.value)}
							disabled={!hasSettingsUpdateAccess}
						/>
					</div>
				)}
			</div>

			<div className="flex justify-end pt-2">
				<Button onClick={handleSave} disabled={!hasChanges || isLoading || !hasSettingsUpdateAccess}>
					{isLoading ? "Saving..." : "Save Changes"}
				</Button>
			</div>
		</div>
	);
}
