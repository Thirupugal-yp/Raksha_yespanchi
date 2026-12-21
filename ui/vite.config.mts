import tailwindcss from "@tailwindcss/vite";
import { tanstackRouter } from "@tanstack/router-plugin/vite";
import react from "@vitejs/plugin-react";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, loadEnv } from "vite";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const isEnterpriseBuild = fs.existsSync(path.join(__dirname, "app", "enterprise"));

/** Prefer GATEWAY_* then legacy GATEWAY_* from .env (loadEnv + process.env). */
function gatewayEnv(env: Record<string, string>, key: string): string {
	const k = key.replace(/^(GATEWAY_|GATEWAY_)/, "");
	return String(
		env[`GATEWAY_${k}`] ||
			env[`GATEWAY_${k}`] ||
			process.env[`GATEWAY_${k}`] ||
			process.env[`GATEWAY_${k}`] ||
			"",
	).trim();
}

export default defineConfig(({ mode }) => {
	const rootDir = path.resolve(__dirname, "..");
	const env = loadEnv(mode, rootDir, "");

	const serverDomain = (env.SERVER_DOMAIN || gatewayEnv(env, "SERVER_DOMAIN") || "").trim().replace(/\/+$/, "");
	const backendPort = env.APP_PORT || gatewayEnv(env, "PORT") || "";
	// Never hardcode 6000 / localhost — set APP_PORT / SERVER_DOMAIN / GATEWAY_BACKEND_URL in .env.
	const localBackend = backendPort ? `http://127.0.0.1:${backendPort}` : "";
	const configuredBackend =
		serverDomain || gatewayEnv(env, "BACKEND_URL") || env.GATEWAY_BACKEND_URL || localBackend || "";
	if (mode === "development" && !configuredBackend) {
		throw new Error(
			"Missing APP_PORT or SERVER_DOMAIN / GATEWAY_BACKEND_URL in .env — required for Vite proxy (no hardcoded backend URL).",
		);
	}
	const backendTarget =
		mode === "development" && !env.USE_REMOTE_BACKEND ? localBackend || configuredBackend : configuredBackend;
	const brandName = gatewayEnv(env, "BRAND_NAME") || env.GATEWAY_BRAND_NAME || "";
	const uiPortRaw = (env.UI_PORT || process.env.UI_PORT || "").trim();
	if (!uiPortRaw) {
		throw new Error("Missing UI_PORT in .env — required for Vite (no hardcoded UI port).");
	}
	const uiPort = Number(uiPortRaw);
	if (!Number.isFinite(uiPort) || uiPort < 1 || uiPort > 65535) {
		throw new Error(`Invalid UI_PORT in .env: ${uiPortRaw}`);
	}
	const adminEmail = (env.ADMIN_EMAIL || gatewayEnv(env, "ADMIN_EMAIL") || "").trim();
	const companyName = gatewayEnv(env, "COMPANY_NAME") || env.GATEWAY_COMPANY_NAME || "";
	const companyShortName = gatewayEnv(env, "COMPANY_SHORT_NAME") || env.GATEWAY_COMPANY_SHORT_NAME || "";
	const companyLogo = gatewayEnv(env, "COMPANY_LOGO") || env.GATEWAY_COMPANY_LOGO || "";
	const productName = gatewayEnv(env, "PRODUCT_NAME") || env.PRODUCT_NAME || env.GATEWAY_PRODUCT_NAME || "";
	const productFullName =
		gatewayEnv(env, "PRODUCT_FULL_NAME") ||
		gatewayEnv(env, "PRODUCT_SUBTITLE") ||
		env.GATEWAY_PRODUCT_SUBTITLE ||
		"";
	const footerCopyright = gatewayEnv(env, "FOOTER_COPYRIGHT") || env.GATEWAY_FOOTER_COPYRIGHT || "";
	const footerSubtitle = gatewayEnv(env, "FOOTER_SUBTITLE") || env.GATEWAY_FOOTER_SUBTITLE || "";
	const isEnterprise = gatewayEnv(env, "IS_ENTERPRISE");
	const disableProfiler = gatewayEnv(env, "DISABLE_PROFILER");
	const trialExpiry =
		gatewayEnv(env, "ENTERPRISE_TRIAL_EXPIRY") || String(process.env.ENTERPRISE_TRIAL_EXPIRY ?? "").trim();

	const appHost = env.APP_HOST || gatewayEnv(env, "HOST") || "0.0.0.0";
	const proxyPort = env.PROXY_PORT || gatewayEnv(env, "PROXY_PORT") || "";
	const containerName = env.CONTAINER_NAME || gatewayEnv(env, "CONTAINER_NAME") || "";
	const gatewayProxyAddr = env.GATEWAY_PROXY_ADDR || gatewayEnv(env, "GATEWAY_PROXY_ADDR") || "";
	const pacHttpPort = env.PAC_HTTP_PORT || gatewayEnv(env, "PAC_HTTP_PORT") || "";
	const mitmWebPort = env.MITM_WEB_PORT || gatewayEnv(env, "MITM_WEB_PORT") || "";
	const networkProxyContainerName = env.NETWORK_PROXY_CONTAINER_NAME || gatewayEnv(env, "NETWORK_PROXY_CONTAINER_NAME") || "";
	const dockerNetwork = env.DOCKER_NETWORK || gatewayEnv(env, "DOCKER_NETWORK") || "";

	return {
		plugins: [
		tanstackRouter({
			target: "react",
			routesDirectory: "./app",
			generatedRouteTree: "./app/routeTree.gen.ts",
			// All routes live in layout.tsx files. page.tsx files are pure view
			// components imported by their sibling layout.tsx (Next-style mental
			// model preserved for content, but routing config lives in one place).
			routeToken: "layout",
			// Treat ONLY layout.tsx / __root.tsx as routes; everything else under app/
			// (page.tsx, views, components, helpers) is ignored.
			// Directory entries have no extension and are not matched, so recursion still works.
			routeFileIgnorePattern: "^(?!layout\\.tsx$|__root\\.tsx$).+\\.(tsx|ts|jsx|js)$",
			autoCodeSplitting: true,
		}),
		react(),
		tailwindcss(),
	],
	optimizeDeps: {
		include: ["react-is", "recharts"],
	},
	resolve: {
		// Enterprise UI source is symlinked into ./app/enterprise; preserving symlinks
		// keeps module resolution rooted here so deps like zod / @phosphor-icons/react
		// resolve against this ui/node_modules rather than the symlink target's tree.
		preserveSymlinks: true,
		alias: {
			"@": path.resolve(__dirname),
			"@enterprise": isEnterpriseBuild
				? path.resolve(__dirname, "app", "enterprise")
				: path.resolve(__dirname, "app", "_fallbacks", "enterprise"),
			"@schemas": isEnterpriseBuild
				? path.resolve(__dirname, "app", "enterprise", "lib", "schemas")
				: path.resolve(__dirname, "app", "_fallbacks", "enterprise", "lib", "schemas"),
		},
	},
	define: {
		"process.env.NODE_ENV": JSON.stringify(process.env.NODE_ENV ?? "production"),
		"process.env.SERVER_DOMAIN": JSON.stringify(serverDomain),
		"process.env.GATEWAY_BRAND_NAME": JSON.stringify(brandName),
		"process.env.GATEWAY_IS_ENTERPRISE": JSON.stringify(isEnterpriseBuild ? "true" : isEnterprise || "false"),
		"process.env.GATEWAY_DISABLE_PROFILER": JSON.stringify(disableProfiler),
		"process.env.GATEWAY_ENTERPRISE_TRIAL_EXPIRY": JSON.stringify(trialExpiry),
		"process.env.GATEWAY_PRODUCT_NAME": JSON.stringify(productName),
		"process.env.GATEWAY_PRODUCT_FULL_NAME": JSON.stringify(productFullName),
		"process.env.GATEWAY_COMPANY_NAME": JSON.stringify(companyName),
		"process.env.GATEWAY_COMPANY_SHORT_NAME": JSON.stringify(companyShortName),
		"process.env.GATEWAY_COMPANY_LOGO": JSON.stringify(companyLogo),
		"process.env.GATEWAY_FOOTER_COPYRIGHT": JSON.stringify(footerCopyright),
		"process.env.GATEWAY_FOOTER_SUBTITLE": JSON.stringify(footerSubtitle),
		"process.env.GATEWAY_PORT": JSON.stringify(backendPort),
		"process.env.APP_PORT": JSON.stringify(backendPort),
		"process.env.APP_HOST": JSON.stringify(appHost),
		"process.env.PROXY_PORT": JSON.stringify(proxyPort),
		"process.env.CONTAINER_NAME": JSON.stringify(containerName),
		"process.env.GATEWAY_PROXY_ADDR": JSON.stringify(gatewayProxyAddr),
		"process.env.PAC_HTTP_HOST": JSON.stringify(env.PAC_HTTP_HOST || gatewayEnv(env, "PAC_HTTP_HOST") || ""),
		"process.env.PAC_HTTP_PORT": JSON.stringify(pacHttpPort),
		"process.env.MITM_WEB_PORT": JSON.stringify(mitmWebPort),
		"process.env.NETWORK_PROXY_CONTAINER_NAME": JSON.stringify(networkProxyContainerName),
		"process.env.DOCKER_NETWORK": JSON.stringify(dockerNetwork),
		"process.env.GATEWAY_BACKEND_URL": JSON.stringify(backendTarget),
		"process.env.UI_PORT": JSON.stringify(String(uiPort)),
		"process.env.ADMIN_EMAIL": JSON.stringify(adminEmail),
	},
	server: {
		host: "0.0.0.0",
		port: uiPort,
		proxy: {
			"/metrics": {
				target: backendTarget,
				changeOrigin: true,
				secure: false,
			},
			"/api": {
				target: backendTarget,
				changeOrigin: true,
				secure: false,
				// Guard suite ZIP ~150MB — default proxy timeouts abort → browser "Failed to fetch".
				timeout: 600_000,
				proxyTimeout: 600_000,
			},
			"/v1": {
				target: backendTarget,
				changeOrigin: true,
				secure: false,
			},
			"/ws": {
				target: backendTarget,
				changeOrigin: true,
				secure: false,
				ws: true,
			},
		},
	},
	build: {
		outDir: "out",
		emptyOutDir: true,
	},
	};
});
