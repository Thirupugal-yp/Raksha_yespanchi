import { ConnectorForm } from "../connectorForm";

interface BigQueryConnectorViewProps {
	onDelete?: () => void;
	isDeleting?: boolean;
}

export default function BigQueryConnectorView({ onDelete, isDeleting }: BigQueryConnectorViewProps) {
	return (
		<ConnectorForm
			name="bigquery"
			title="BigQuery"
			description="Stream inference logs into an existing BigQuery table. Unknown fields are rejected, so table columns must cover the exported trace fields."
			helperText="Core columns: trace_id, request_id, start_time, end_time, duration_ms, status, status_message, gen_ai_provider_name, gateway_provider_name, gen_ai_request_model, gen_ai_response_model, gen_ai_operation_name, gen_ai_usage_input_tokens, gen_ai_usage_output_tokens, gen_ai_usage_cost, http_status_code, error, dimensions, session_id, mcp_tools (JSON/STRING)."
			fields={[
				{ key: "project_id", label: "Project ID" },
				{ key: "dataset", label: "Dataset", placeholder: "gateway" },
				{ key: "table", label: "Table", placeholder: "llm_logs" },
				{ key: "credentials_json", label: "Service account JSON", type: "textarea", placeholder: '{"type":"service_account",...}' },
			]}
			onDelete={onDelete}
			isDeleting={isDeleting}
		/>
	);
}
