/** Service to request passwords for encrypted files (PDF, Excel, Word, Zip) in the UI. */

export interface FilePasswordRequest {
	id: string;
	fileName: string;
	fileType?: "pdf" | "excel" | "word" | "powerpoint" | "archive" | string;
	reason?: "need_password" | "incorrect_password";
	attempt?: number;
}

type PasswordResolver = (password: string | null) => void;

let activeListener: ((req: FilePasswordRequest | null) => void) | null = null;
const pendingRequests = new Map<string, PasswordResolver>();
let mockPasswordProvider: ((fileName: string, reason?: string) => string | null | Promise<string | null>) | null = null;

/** Hook for UI components to listen for password requests */
export function subscribePasswordModal(listener: (req: FilePasswordRequest | null) => void): () => void {
	activeListener = listener;
	return () => {
		if (activeListener === listener) {
			activeListener = null;
		}
	};
}

/** Submit or cancel a password prompt from the UI modal */
export function submitFilePassword(requestId: string, password: string | null) {
	const resolver = pendingRequests.get(requestId);
	if (resolver) {
		pendingRequests.delete(requestId);
		resolver(password);
	}
	if (activeListener) {
		activeListener(null);
	}
}

/** Set a programmatic password provider (useful for automated tests) */
export function setMockPasswordProvider(
	provider: ((fileName: string, reason?: string) => string | null | Promise<string | null>) | null,
) {
	mockPasswordProvider = provider;
}

let requestSeq = 0;

/**
 * Request password for an encrypted file.
 * Returns the entered password or null if cancelled/unavailable.
 */
export async function requestFilePassword(params: {
	fileName: string;
	fileType?: "pdf" | "excel" | "word" | "powerpoint" | "archive" | string;
	reason?: "need_password" | "incorrect_password";
	attempt?: number;
}): Promise<string | null> {
	if (mockPasswordProvider) {
		return Promise.resolve(mockPasswordProvider(params.fileName, params.reason));
	}

	if (!activeListener) {
		return null;
	}

	const id = `pwd_req_${Date.now()}_${++requestSeq}`;
	return new Promise<string | null>((resolve) => {
		pendingRequests.set(id, resolve);
		activeListener?.({
			id,
			fileName: params.fileName,
			fileType: params.fileType,
			reason: params.reason || "need_password",
			attempt: params.attempt || 1,
		});
	});
}

