import { QueryErrorBanner } from "@/components/queryErrorBanner";
import { DataTablePagination } from "@/components/table/dataTablePagination";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { getErrorMessage } from "@/lib/store";
import { RbacOperation, RbacResource, useRbacAny } from "@enterprise/lib";
import {
	useCreateAlertChannelMutation,
	useDeleteAlertChannelMutation,
	useGetAlertChannelsQuery,
	useTestAlertChannelMutation,
	useUpdateAlertChannelMutation,
} from "@enterprise/lib/store/apis/alertChannelsApi";
import { AlertChannel } from "@enterprise/lib/types/workspace";
import { Bell, Pencil, Plus, Send, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

function configKeyForType(type: string): "url" | "address" | "routing_key" {
	if (type === "email") return "address";
	if (type === "pagerduty") return "routing_key";
	return "url";
}

function configValueForType(type: string, config?: Record<string, any>): string {
	if (!config) return "";
	const key = configKeyForType(type);
	return String(config[key] ?? config.url ?? config.address ?? config.routing_key ?? "");
}

function configForType(type: string, value: string): Record<string, string> {
	return { [configKeyForType(type)]: value };
}

const emptyChannel = (): Omit<AlertChannel, "id"> => ({
	name: "",
	type: "webhook",
	enabled: true,
	config: { url: "" },
});

export default function AlertChannelsView() {
	const hasCreateAccess = useRbacAny([RbacResource.AlertChannels, RbacResource.Observability], RbacOperation.Create);
	const hasUpdateAccess = useRbacAny([RbacResource.AlertChannels, RbacResource.Observability], RbacOperation.Update);
	const hasDeleteAccess = useRbacAny([RbacResource.AlertChannels, RbacResource.Observability], RbacOperation.Delete);

	const [open, setOpen] = useState(false);
	const [editingChannel, setEditingChannel] = useState<AlertChannel | null>(null);
	const [form, setForm] = useState(emptyChannel());
	const [offset, setOffset] = useState(0);
	const [limit, setLimit] = useState(10);
	const { data, isLoading: loading, isError, error, refetch } = useGetAlertChannelsQuery();
	const [createChannel] = useCreateAlertChannelMutation();
	const [updateChannel] = useUpdateAlertChannelMutation();
	const [testChannel] = useTestAlertChannelMutation();
	const [deleteChannel] = useDeleteAlertChannelMutation();
	const channels = data?.channels || [];
	const pagedChannels = channels.slice(offset, offset + limit);

	const openCreate = () => {
		setEditingChannel(null);
		setForm(emptyChannel());
		setOpen(true);
	};

	const openEdit = (channel: AlertChannel) => {
		setEditingChannel(channel);
		const value = configValueForType(channel.type, channel.config);
		setForm({
			name: channel.name,
			type: channel.type,
			enabled: channel.enabled,
			config: configForType(channel.type, value),
		});
		setOpen(true);
	};

	const save = async () => {
		const normalizedConfig = configForType(form.type, configValueForType(form.type, form.config));
		try {
			if (editingChannel) {
				await updateChannel({
					id: editingChannel.id,
					name: form.name,
					type: form.type,
					enabled: form.enabled,
					config: normalizedConfig,
				}).unwrap();
				toast.success("Alert channel updated");
			} else {
				await createChannel({
					name: form.name,
					type: form.type,
					enabled: form.enabled,
					config: normalizedConfig,
				}).unwrap();
				toast.success("Alert channel created");
			}
			setOpen(false);
			setEditingChannel(null);
			setForm(emptyChannel());
		} catch (err) {
			toast.error(getErrorMessage(err));
		}
	};

	const toggle = async (channel: AlertChannel) => {
		try {
			await updateChannel({ ...channel, enabled: !channel.enabled }).unwrap();
		} catch (err) {
			toast.error(getErrorMessage(err));
		}
	};

	const test = async (id: number) => {
		try {
			const res = await testChannel(id).unwrap();
			if (res.ok) {
				toast.success(res.message || "Test alert delivered");
			} else {
				toast.error(res.message || "Test alert failed");
			}
		} catch (err) {
			toast.error(getErrorMessage(err));
		}
	};

	const remove = async (id: number) => {
		try {
			await deleteChannel(id).unwrap();
			toast.success("Channel deleted");
		} catch (err) {
			toast.error(getErrorMessage(err));
		}
	};

	const targetValue = configValueForType(form.type, form.config);

	return (
		<div className="flex w-full flex-col gap-6 p-1">
			<div className="flex items-center justify-between">
				<div>
					<h1 className="flex items-center gap-2 text-2xl font-semibold">
						<Bell className="h-6 w-6" />
						Alert Channels
					</h1>
					<p className="text-muted-foreground mt-1 text-sm">
						Webhook, Slack, email, or PagerDuty destinations. Enabled channels receive circuit breaker trips, exhausted budgets,
						guardrail blocks, and rate-limit hits (each incident at most once per 10 minutes).
					</p>
				</div>
				{hasCreateAccess && (
					<Button onClick={openCreate}>
						<Plus className="h-4 w-4" />
						Add channel
					</Button>
				)}
			</div>

			{isError ? (
				<div className="flex flex-col gap-2">
					<QueryErrorBanner testId="alert-channels-query-error" message={getErrorMessage(error) || "Failed to load alert channels."} />
					<Button type="button" size="sm" variant="outline" className="w-fit" onClick={() => void refetch()}>
						Retry
					</Button>
				</div>
			) : loading ? (
				<p className="text-muted-foreground text-sm">Loading channels…</p>
			) : channels.length === 0 ? (
				<div className="rounded-xl border border-dashed p-10 text-center">
					<p className="font-medium">No alert channels</p>
					<p className="text-muted-foreground mt-1 text-sm">Add a destination to start receiving operational alerts.</p>
				</div>
			) : (
				<div className="rounded-md border">
					<Table>
						<TableHeader>
							<TableRow>
								<TableHead>Name</TableHead>
								<TableHead>Type</TableHead>
								<TableHead>Enabled</TableHead>
								<TableHead className="text-right">Actions</TableHead>
							</TableRow>
						</TableHeader>
						<TableBody>
							{pagedChannels.map((channel) => (
								<TableRow key={channel.id}>
									<TableCell className="font-medium">{channel.name}</TableCell>
									<TableCell>
										<Badge variant="secondary">{channel.type}</Badge>
									</TableCell>
									<TableCell>
										<Switch checked={channel.enabled} disabled={!hasUpdateAccess} onCheckedChange={() => void toggle(channel)} />
									</TableCell>
									<TableCell className="text-right">
										{hasUpdateAccess && (
											<>
												<Button size="icon" variant="ghost" title="Edit" onClick={() => openEdit(channel)}>
													<Pencil className="h-4 w-4" />
												</Button>
												<Button size="icon" variant="ghost" title="Send test alert" onClick={() => void test(channel.id)}>
													<Send className="h-4 w-4" />
												</Button>
											</>
										)}
										{hasDeleteAccess && (
											<Button size="icon" variant="ghost" title="Delete" onClick={() => void remove(channel.id)}>
												<Trash2 className="h-4 w-4" />
											</Button>
										)}
									</TableCell>
								</TableRow>
							))}
						</TableBody>
					</Table>
					<DataTablePagination
						offset={offset}
						limit={limit}
						totalCount={channels.length}
						onOffsetChange={setOffset}
						onLimitChange={(newLimit) => {
							setLimit(newLimit);
							setOffset(0);
						}}
						itemLabel="channels"
						perPageLabel="Channels per page"
						dataTestId="alert-channels-pagination"
					/>
				</div>
			)}

			<Dialog
				open={open}
				onOpenChange={(nextOpen) => {
					setOpen(nextOpen);
					if (!nextOpen) {
						setEditingChannel(null);
						setForm(emptyChannel());
					}
				}}
			>
				<DialogContent>
					<DialogHeader>
						<DialogTitle>{editingChannel ? "Edit alert channel" : "New alert channel"}</DialogTitle>
					</DialogHeader>
					<div className="space-y-3 py-2">
						<div className="space-y-1">
							<Label>Name</Label>
							<Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
						</div>
						<div className="space-y-1">
							<Label>Type</Label>
							<select
								value={form.type}
								onChange={(e) => {
									const nextType = e.target.value;
									setForm({
										...form,
										type: nextType,
										config: configForType(nextType, targetValue === "<redacted>" ? "" : targetValue),
									});
								}}
								className="border-input bg-background h-9 w-full rounded-md border px-3 text-sm"
							>
								<option value="webhook">Webhook</option>
								<option value="slack">Slack</option>
								<option value="email">Email</option>
								<option value="pagerduty">PagerDuty</option>
							</select>
						</div>
						<div className="space-y-1">
							<Label>{form.type === "email" ? "Email address" : form.type === "pagerduty" ? "Routing key" : "URL"}</Label>
							<Input
								value={targetValue}
								onChange={(e) => setForm({ ...form, config: configForType(form.type, e.target.value) })}
							/>
						</div>
					</div>
					<DialogFooter>
						<Button variant="outline" onClick={() => setOpen(false)}>
							Cancel
						</Button>
						<Button onClick={() => void save()}>{editingChannel ? "Save" : "Create"}</Button>
					</DialogFooter>
				</DialogContent>
			</Dialog>
		</div>
	);
}
