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
			description="Stream inference logs into an existing BigQuery table. Its columns must match the exported fields. Connection tests insert a synthetic row."
			fields={[
				{ key: "project_id", label: "Project ID" },
				{ key: "dataset", label: "Dataset", placeholder: "gateway" },
				{ key: "table", label: "Table", placeholder: "llm_logs" },
				{ key: "credentials_json", label: "Service account JSON", type: "password" },
			]}
			onDelete={onDelete}
			isDeleting={isDeleting}
		/>
	);
}
